"""FFmpeg video processing service: trim, merge, resize (9:16, 1:1, 16:9), multi-track studio render, probe, and export.
Commands are always passed as argument lists (never shell strings). Temp files are always cleaned up."""
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from ..database import SessionLocal
from ..models.media import MediaFile
from ..models.user import utcnow
from ..models.video import VideoJob

ASPECT_DIMENSIONS = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}
MAX_DURATION_SEC = 180.0
TEMPLATE_DURATION_CAPS = {
    "custom": MAX_DURATION_SEC,
    "vertical_30s": 30.0,
    "square_15s": 15.0,
    "landscape_clean": 60.0,
}


def _find_tool(name: str) -> str | None:
    exe = shutil.which(name)
    if exe:
        return exe
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        winget_link = Path(local_app) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
        if winget_link.is_file():
            return str(winget_link)
        packages = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if packages.is_dir():
            for match in packages.glob(f"Gyan.FFmpeg*/**/bin/{name}.exe"):
                if match.is_file():
                    return str(match)
    return None


def find_ffmpeg() -> str | None:
    return _find_tool("ffmpeg")


def find_ffprobe() -> str | None:
    return _find_tool("ffprobe")


def _has_audio_stream(ffprobe_bin: str | None, path: Path) -> bool:
    if not ffprobe_bin:
        return False
    proc = subprocess.run(
        [ffprobe_bin, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
        shell=False,
    )
    return proc.returncode == 0 and "audio" in proc.stdout


def build_ffmpeg_args(
    ffmpeg_bin: str,
    input_paths: list[Path],
    output_path: Path,
    *,
    aspect_ratio: str,
    start_sec: float | None,
    end_sec: float | None,
    max_duration: float,
    has_audio_flags: list[bool],
) -> list[str]:
    width, height = ASPECT_DIMENSIONS[aspect_ratio]
    scale_crop = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps=30,format=yuv420p"

    if len(input_paths) == 1:
        args = [ffmpeg_bin, "-y"]
        if start_sec is not None and start_sec > 0:
            args.extend(["-ss", f"{start_sec:.2f}"])
        args.extend(["-i", str(input_paths[0])])
        if end_sec is not None:
            clip_len = min(max_duration, max(0.5, end_sec - (start_sec or 0.0)))
        else:
            clip_len = max_duration
        args.extend(["-t", f"{clip_len:.2f}", "-vf", scale_crop, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"])
        if has_audio_flags[0]:
            args.extend(["-c:a", "aac", "-b:a", "128k"])
        else:
            args.append("-an")
        args.extend(["-movflags", "+faststart", str(output_path)])
        return args

    # Multi-clip merge: normalize every clip to identical WxH + 30fps, then concat video (+ audio if all have audio)
    args = [ffmpeg_bin, "-y"]
    for p in input_paths:
        args.extend(["-i", str(p)])
    all_audio = all(has_audio_flags)
    filters = []
    concat_inputs = []
    for i in range(len(input_paths)):
        filters.append(f"[{i}:v]{scale_crop}[v{i}]")
        if all_audio:
            filters.append(f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")
    a_flag = "1" if all_audio else "0"
    filters.append(f"{''.join(concat_inputs)}concat=n={len(input_paths)}:v=1:a={a_flag}[vout]" + ("[aout]" if all_audio else ""))

    args.extend(["-filter_complex", ";".join(filters), "-map", "[vout]"])
    if all_audio:
        args.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "128k"])
    else:
        args.append("-an")
    args.extend(["-t", f"{max_duration:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-movflags", "+faststart", str(output_path)])
    return args


def run_video_job(
    job_id: int,
    media_dir: Path,
    *,
    start_sec: float | None = None,
    end_sec: float | None = None,
    db_factory: sessionmaker[Session] = SessionLocal,
) -> None:
    db = db_factory()
    try:
        job = db.get(VideoJob, job_id)
        if not job:
            return
        job.status = "processing"
        db.commit()

        ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin:
            job.status = "failed"
            job.error_message = "FFmpeg is not installed on the server."
            job.finished_at = utcnow()
            db.commit()
            return

        ids = [int(x) for x in job.source_media_ids.split(",") if x.strip()]
        media_map = {m.id: m for m in db.query(MediaFile).filter(MediaFile.id.in_(ids), MediaFile.user_id == job.user_id).all()}
        input_paths: list[Path] = []
        for mid in ids:
            item = media_map.get(mid)
            if not item or item.kind != "video":
                raise ValueError("One of the selected source videos is missing.")
            p = media_dir / str(item.user_id) / item.stored_name
            if not p.is_file():
                raise ValueError("Source video file is missing from disk.")
            input_paths.append(p)

        ffprobe_bin = find_ffprobe()
        audio_flags = [_has_audio_stream(ffprobe_bin, p) for p in input_paths]
        max_dur = TEMPLATE_DURATION_CAPS.get(job.template, MAX_DURATION_SEC)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_out = Path(tmp_dir) / "export.mp4"
            cmd = build_ffmpeg_args(
                ffmpeg_bin,
                input_paths,
                tmp_out,
                aspect_ratio=job.aspect_ratio,
                start_sec=start_sec,
                end_sec=end_sec,
                max_duration=max_dur,
                has_audio_flags=audio_flags,
            )
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, shell=False)
            if proc.returncode != 0 or not tmp_out.is_file():
                raise RuntimeError("FFmpeg could not process this video.")

            dest_dir = media_dir / str(job.user_id)
            dest_dir.mkdir(parents=True, exist_ok=True)
            stored_name = f"{uuid.uuid4().hex}.mp4"
            dest_path = dest_dir / stored_name
            current_count = db.query(MediaFile).filter(MediaFile.user_id == job.user_id).count()
            if current_count >= 500:
                raise RuntimeError("Your Media library is full (500 files). Delete some files before exporting.")
            shutil.move(str(tmp_out), str(dest_path))

            out_item = MediaFile(
                user_id=job.user_id,
                original_name=job.output_name[:255],
                stored_name=stored_name,
                kind="video",
                mime="video/mp4",
                size_bytes=dest_path.stat().st_size,
                tags=f"edited, {job.aspect_ratio}",
                suggested_tags="",
            )
            db.add(out_item)
            db.flush()
            job.output_media_id = out_item.id
            job.status = "succeeded"
            job.finished_at = utcnow()
            db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(VideoJob, job_id)
        if job:
            job.status = "failed"
            job.error_message = str(exc)[:500] or "Video export failed."
            job.finished_at = utcnow()
            db.commit()
    finally:
        db.close()


def probe_media_file(path: Path, kind: str) -> dict:
    """Inspect duration, resolution, and audio presence using ffprobe."""
    ffprobe_bin = find_ffprobe()
    info = {"duration_sec": 5.0 if kind == "image" else None, "width": None, "height": None, "has_audio": False}
    if not ffprobe_bin or not path.is_file():
        return info
    try:
        proc = subprocess.run(
            [ffprobe_bin, "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_type", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        if proc.returncode != 0:
            return info
        data = json.loads(proc.stdout or "{}")
        dur = data.get("format", {}).get("duration")
        if dur is not None:
            info["duration_sec"] = round(float(dur), 2)
        for stream in data.get("streams", []):
            if stream.get("codec_type") == "video" and not info["width"]:
                info["width"] = stream.get("width")
                info["height"] = stream.get("height")
            elif stream.get("codec_type") == "audio":
                info["has_audio"] = True
    except Exception:
        pass
    return info


def extract_audio_mp3(ffmpeg_bin: str, source_path: Path, out_mp3: Path, max_sec: float = 180.0) -> None:
    """Extract mono 16kHz MP3 audio for speech transcription."""
    proc = subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(source_path), "-t", f"{max_sec:.2f}", "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(out_mp3)],
        capture_output=True,
        text=True,
        timeout=60,
        shell=False,
    )
    if proc.returncode != 0 or not out_mp3.is_file():
        raise RuntimeError("Could not extract audio from this video (it may have no audio track).")


def _srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _write_srt(subtitles: list[dict], srt_path: Path) -> None:
    lines: list[str] = []
    for idx, sub in enumerate(subtitles, start=1):
        start = float(sub.get("start_sec") or 0.0)
        end = max(start + 0.3, float(sub.get("end_sec") or start + 2.0))
        text = str(sub.get("text") or "").strip().replace("\r", " ").replace("\n", " ")
        if not text:
            continue
        lines.extend([str(idx), f"{_srt_ts(start)} --> {_srt_ts(end)}", text, ""])
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def _escape_filter_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace(",", "\\,")
    )


def _escape_filter_path(path: Path) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _filter_preset_expr(preset: str) -> str:
    if preset == "warm":
        return "eq=saturation=1.18:brightness=0.03,colorbalance=rs=0.06:bs=-0.05"
    if preset == "cool":
        return "eq=saturation=1.08,colorbalance=rs=-0.05:bs=0.08"
    if preset == "bw":
        return "hue=s=0,eq=contrast=1.12"
    if preset == "vivid":
        return "eq=saturation=1.35:contrast=1.08"
    return ""


def _atempo_chain(speed: float) -> str:
    # FFmpeg atempo supports 0.5..2.0 per stage.
    clamped = min(2.0, max(0.5, float(speed or 1.0)))
    return f"atempo={clamped:.3f}"


def render_studio_project(
    job_id: int,
    media_dir: Path,
    spec: dict,
    *,
    db_factory: sessionmaker[Session] = SessionLocal,
) -> None:
    """Execute a full multi-track studio render job with FFmpeg and save the result to Media Library."""
    db = db_factory()
    try:
        job = db.get(VideoJob, job_id)
        if not job:
            return
        job.status = "processing"
        db.commit()

        ffmpeg_bin = find_ffmpeg()
        ffprobe_bin = find_ffprobe()
        if not ffmpeg_bin:
            raise RuntimeError("FFmpeg is not installed on the server.")

        main_clips = spec.get("main_clips") or []
        if not main_clips:
            raise ValueError("Add at least one video or image to the Main Video track before exporting.")

        width = int(spec.get("width") or 1080)
        height = int(spec.get("height") or 1920)
        width = max(320, min(1920, width - (width % 2)))
        height = max(320, min(1920, height - (height % 2)))
        fps = int(spec.get("fps") or 30)
        fps = 24 if fps <= 24 else (60 if fps >= 60 else 30)
        quality = spec.get("quality") or "balanced"
        crf = "18" if quality == "high" else ("28" if quality == "compact" else "23")
        fmt = spec.get("output_format") or "mp4"
        if fmt not in ("mp4", "mov", "webm"):
            fmt = "mp4"

        all_ids = {int(c["media_id"]) for c in main_clips}
        for ov in spec.get("overlay_clips") or []:
            all_ids.add(int(ov["media_id"]))
        for au in spec.get("audio_clips") or []:
            all_ids.add(int(au["media_id"]))

        media_map = {
            m.id: m
            for m in db.query(MediaFile).filter(MediaFile.id.in_(all_ids), MediaFile.user_id == job.user_id).all()
        }

        def _resolve_media(mid: int) -> tuple[MediaFile, Path]:
            row = media_map.get(mid)
            if not row:
                raise ValueError(f"Media #{mid} was not found.")
            p = media_dir / str(row.user_id) / row.stored_name
            if not p.is_file():
                raise ValueError(f"Media file '{row.original_name}' is missing from disk.")
            return row, p

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            args: list[str] = [ffmpeg_bin, "-y"]
            filter_parts: list[str] = []
            concat_nodes: list[str] = []
            input_idx = 0
            total_timeline_sec = 0.0

            # 1. Main video / image sequence
            for idx, clip in enumerate(main_clips[:12]):
                row, path = _resolve_media(int(clip["media_id"]))
                start = max(0.0, float(clip.get("start_sec") or 0.0))
                end = float(clip.get("end_sec") or (start + 5.0))
                dur = max(0.5, min(MAX_DURATION_SEC, end - start))
                speed = min(2.0, max(0.5, float(clip.get("speed") or 1.0)))
                vol = 0.0 if clip.get("mute") else min(2.0, max(0.0, float(clip.get("volume") if clip.get("volume") is not None else 1.0)))
                rotate = int(clip.get("rotate") or 0)
                preset = str(clip.get("filter_preset") or "none")
                transition = str(clip.get("transition") or "none")

                if row.kind == "image":
                    args.extend(["-loop", "1", "-t", f"{dur:.2f}", "-i", str(path)])
                    has_aud = False
                else:
                    if start > 0:
                        args.extend(["-ss", f"{start:.2f}"])
                    args.extend(["-t", f"{dur:.2f}", "-i", str(path)])
                    has_aud = _has_audio_stream(ffprobe_bin, path)

                out_dur = dur / speed
                total_timeline_sec += out_dur
                vf_steps = [f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps={fps},format=yuv420p"]
                if rotate == 90:
                    vf_steps.append("transpose=1")
                elif rotate == 180:
                    vf_steps.append("transpose=1,transpose=1")
                elif rotate == 270:
                    vf_steps.append("transpose=2")
                if rotate in (90, 270):
                    vf_steps.append(f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1")
                if row.kind != "image" and abs(speed - 1.0) > 0.01:
                    vf_steps.append(f"setpts=PTS/{speed:.3f}")
                preset_expr = _filter_preset_expr(preset)
                if preset_expr:
                    vf_steps.append(preset_expr)
                if transition == "fade" and out_dur >= 1.0:
                    vf_steps.append("fade=t=in:st=0:d=0.35")

                filter_parts.append(f"[{input_idx}:v]{','.join(vf_steps)}[mv{idx}]")
                if has_aud and vol > 0:
                    af = f"[{input_idx}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,{_atempo_chain(speed)},volume={vol:.2f}[ma{idx}]"
                    filter_parts.append(af)
                else:
                    filter_parts.append(f"anullsrc=channel_layout=stereo:sample_rate=44100,atrim=duration={out_dur:.2f}[ma{idx}]")

                concat_nodes.append(f"[mv{idx}][ma{idx}]")
                input_idx += 1

            total_timeline_sec = min(MAX_DURATION_SEC, max(0.5, total_timeline_sec))
            filter_parts.append(f"{''.join(concat_nodes)}concat=n={len(main_clips[:12])}:v=1:a=1[vbase][abase]")
            v_cur = "[vbase]"
            a_cur = "[abase]"

            # 2. Overlay video / image clips
            for idx, ov in enumerate((spec.get("overlay_clips") or [])[:6]):
                row, path = _resolve_media(int(ov["media_id"]))
                t_start = max(0.0, float(ov.get("timeline_start") or 0.0))
                dur = max(0.5, min(60.0, float(ov.get("duration_sec") or 3.0)))
                scale_pct = min(1.0, max(0.15, float(ov.get("scale") or 0.35)))
                opacity = min(1.0, max(0.1, float(ov.get("opacity") or 1.0)))
                ov_w = max(64, int(width * scale_pct) - (int(width * scale_pct) % 2))
                x_pct = min(0.95, max(0.0, float(ov.get("x_pct") if ov.get("x_pct") is not None else 0.6)))
                y_pct = min(0.95, max(0.0, float(ov.get("y_pct") if ov.get("y_pct") is not None else 0.1)))
                x_px = int(width * x_pct)
                y_px = int(height * y_pct)

                if row.kind == "image":
                    args.extend(["-loop", "1", "-t", f"{dur:.2f}", "-i", str(path)])
                else:
                    args.extend(["-ss", f"{max(0.0, float(ov.get('start_sec') or 0.0)):.2f}", "-t", f"{dur:.2f}", "-i", str(path)])

                ov_chain = f"[{input_idx}:v]scale={ov_w}:-2,format=rgba,colorchannelmixer=aa={opacity:.2f},setpts=PTS-STARTPTS+{t_start:.2f}/TB[ov{idx}]"
                filter_parts.append(ov_chain)
                filter_parts.append(f"{v_cur}[ov{idx}]overlay=x={x_px}:y={y_px}:enable='between(t,{t_start:.2f},{t_start + dur:.2f})'[vov{idx}]")
                v_cur = f"[vov{idx}]"
                input_idx += 1

            # 3. Text overlays (drawtext)
            font_opt = "fontfile='C\\:/Windows/Fonts/arial.ttf':" if Path("C:/Windows/Fonts/arial.ttf").is_file() else ""
            for idx, txt in enumerate((spec.get("text_overlays") or [])[:12]):
                content = _escape_filter_text(str(txt.get("text") or "").strip()[:120])
                if not content:
                    continue
                t_start = max(0.0, float(txt.get("start_sec") or 0.0))
                t_end = max(t_start + 0.4, float(txt.get("end_sec") or (t_start + 3.0)))
                fsize = min(96, max(18, int(txt.get("font_size") or 42)))
                color = str(txt.get("color") or "#FFFFFF")
                if not color.startswith("#") or len(color) not in (4, 7):
                    color = "white"
                pos = str(txt.get("position") or "top")
                y_expr = "h*0.12" if pos == "top" else ("(h-text_h)/2" if pos == "center" else "h*0.78")
                filter_parts.append(
                    f"{v_cur}drawtext={font_opt}text='{content}':fontsize={fsize}:fontcolor={color}:"
                    f"box=1:boxcolor=black@0.45:boxborderw=10:x=(w-text_w)/2:y={y_expr}:"
                    f"enable='between(t,{t_start:.2f},{t_end:.2f})'[vtxt{idx}]"
                )
                v_cur = f"[vtxt{idx}]"

            # 4. Burned-in subtitles (.srt)
            subtitles = [s for s in (spec.get("subtitles") or []) if str(s.get("text") or "").strip()]
            if subtitles:
                srt_path = tmp_path / "subs.srt"
                _write_srt(subtitles, srt_path)
                srt_escaped = _escape_filter_path(srt_path)
                filter_parts.append(
                    f"{v_cur}subtitles='{srt_escaped}':force_style='FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2'[vsub]"
                )
                v_cur = "[vsub]"

            # 5. Background audio / music mixing
            audio_clips = [a for a in (spec.get("audio_clips") or [])[:4] if not a.get("mute")]
            if audio_clips:
                mix_labels = [a_cur]
                for idx, ac in enumerate(audio_clips):
                    _, apath = _resolve_media(int(ac["media_id"]))
                    a_start = max(0.0, float(ac.get("start_sec") or 0.0))
                    a_dur = max(0.5, min(MAX_DURATION_SEC, float(ac.get("duration_sec") or total_timeline_sec)))
                    t_delay_ms = int(max(0.0, float(ac.get("timeline_start") or 0.0)) * 1000)
                    a_vol = min(2.0, max(0.0, float(ac.get("volume") if ac.get("volume") is not None else 0.4)))
                    fade_in = min(10.0, max(0.0, float(ac.get("fade_in") or 0.0)))
                    fade_out = min(10.0, max(0.0, float(ac.get("fade_out") or 0.0)))

                    args.extend(["-ss", f"{a_start:.2f}", "-t", f"{a_dur:.2f}", "-i", str(apath)])
                    achain = [f"aresample=44100", "aformat=sample_fmts=fltp:channel_layouts=stereo", f"volume={a_vol:.2f}"]
                    if fade_in > 0:
                        achain.append(f"afade=t=in:st=0:d={fade_in:.2f}")
                    if fade_out > 0 and a_dur > fade_out:
                        achain.append(f"afade=t=out:st={max(0.0, a_dur - fade_out):.2f}:d={fade_out:.2f}")
                    if t_delay_ms > 0:
                        achain.append(f"adelay={t_delay_ms}|{t_delay_ms}")
                    filter_parts.append(f"[{input_idx}:a]{','.join(achain)}[bg{idx}]")
                    mix_labels.append(f"[bg{idx}]")
                    input_idx += 1

                filter_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2[amixout]")
                a_cur = "[amixout]"

            # Rename final video/audio pads
            filter_parts.append(f"{v_cur}null[vfinal]")
            filter_parts.append(f"{a_cur}anull[afinal]")

            out_file = tmp_path / f"export.{fmt}"
            args.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vfinal]", "-map", "[afinal]"])
            if fmt == "webm":
                args.extend(["-c:v", "libvpx-vp9", "-crf", crf, "-b:v", "0", "-c:a", "libopus"])
            else:
                args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"])
            args.extend(["-t", f"{total_timeline_sec:.2f}", str(out_file)])

            proc = subprocess.run(args, capture_output=True, text=True, timeout=240, shell=False)
            if proc.returncode != 0 or not out_file.is_file():
                err_tail = (proc.stderr or "")[-260:].strip()
                raise RuntimeError(f"FFmpeg could not render this project. {err_tail}")

            dest_dir = media_dir / str(job.user_id)
            dest_dir.mkdir(parents=True, exist_ok=True)
            stored_name = f"{uuid.uuid4().hex}.{fmt}"
            dest_path = dest_dir / stored_name
            current_count = db.query(MediaFile).filter(MediaFile.user_id == job.user_id).count()
            if current_count >= 500:
                raise RuntimeError("Your Media library is full (500 files). Delete some files before exporting.")
            shutil.move(str(out_file), str(dest_path))

            mime = "video/webm" if fmt == "webm" else ("video/quicktime" if fmt == "mov" else "video/mp4")
            out_item = MediaFile(
                user_id=job.user_id,
                original_name=job.output_name[:255],
                stored_name=stored_name,
                kind="video",
                mime=mime,
                size_bytes=dest_path.stat().st_size,
                tags=f"edited, studio, {job.aspect_ratio}",
                suggested_tags="",
            )
            db.add(out_item)
            db.flush()
            job.output_media_id = out_item.id
            job.status = "succeeded"
            job.finished_at = utcnow()
            db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(VideoJob, job_id)
        if job:
            job.status = "failed"
            job.error_message = str(exc)[:500] or "Video export failed."
            job.finished_at = utcnow()
            db.commit()
    finally:
        db.close()

