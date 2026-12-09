/** Pure timeline operations shared by the editor and its Node regression tests. */
export function reorderMainClips(clips, selectedId, targetSec) {
  const from = clips.findIndex((clip) => clip.id === selectedId);
  if (from < 0) return clips.slice();

  const next = clips.map((clip) => ({ ...clip }));
  const [moving] = next.splice(from, 1);
  const target = Math.max(0, Number(targetSec) || 0);
  const to = next.findIndex((clip) => {
    const duration = Math.max(0, (clip.end_sec - clip.start_sec) / (clip.speed || 1));
    return target < clip.timeline_start + duration / 2;
  });
  next.splice(to < 0 ? next.length : to, 0, moving);

  let cursor = 0;
  next.forEach((clip) => {
    clip.timeline_start = Number(cursor.toFixed(2));
    cursor += Math.max(0, (clip.end_sec - clip.start_sec) / (clip.speed || 1));
  });
  return next;
}

export function cloneTimelineClip(track, clip, newId) {
  const copy = { ...clip, id: newId };
  if (track === "text" || track === "subtitles") {
    const duration = Math.max(0.5, clip.end_sec - clip.start_sec);
    copy.start_sec = Number((clip.end_sec + 0.1).toFixed(2));
    copy.end_sec = Number((copy.start_sec + duration).toFixed(2));
  } else if (track !== "main_video") {
    copy.timeline_start = Number(((clip.timeline_start || 0) + (clip.duration_sec || 5) + 0.1).toFixed(2));
  }
  return copy;
}

export function splitTimelineClip(track, clip, playheadSec, newId) {
  const textTrack = track === "text" || track === "subtitles";
  const timedTrack = track === "overlay" || track === "images" || track === "audio";
  const timelineStart = textTrack ? clip.start_sec : (clip.timeline_start || 0);
  const duration = textTrack ? clip.end_sec - clip.start_sec
    : track === "main_video" ? (clip.end_sec - clip.start_sec) / (clip.speed || 1)
      : (clip.duration_sec || 5);
  const elapsed = Number(playheadSec) - timelineStart;
  if (!Number.isFinite(elapsed) || elapsed <= 0.4 || elapsed >= duration - 0.4) return null;

  const left = { ...clip };
  const right = { ...clip, id: newId };
  if (track === "main_video") {
    const sourceCut = clip.start_sec + elapsed * (clip.speed || 1);
    left.end_sec = Number(sourceCut.toFixed(2));
    right.start_sec = Number(sourceCut.toFixed(2));
  } else if (timedTrack) {
    left.duration_sec = Number(elapsed.toFixed(2));
    right.timeline_start = Number(Number(playheadSec).toFixed(2));
    right.start_sec = Number(((clip.start_sec || 0) + elapsed).toFixed(2));
    right.duration_sec = Number((duration - elapsed).toFixed(2));
  } else {
    left.end_sec = Number(Number(playheadSec).toFixed(2));
    right.start_sec = Number(Number(playheadSec).toFixed(2));
  }
  return { left, right };
}
