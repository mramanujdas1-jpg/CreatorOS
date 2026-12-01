from pathlib import Path

from app.routers import media as media_router
from conftest import auth

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24
MOV_BYTES = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 24
WEBM_BYTES = b"\x1a\x45\xdf\xa3" + b"\x00" * 24


def _onboard(client, mint, sub="user_1", role="creator"):
    token = mint(sub=sub)
    r = client.post("/api/me/onboard", json={"name": sub, "role": role}, headers=auth(token))
    assert r.status_code == 201
    return auth(token)


def test_upload_list_serve_filter_and_tags(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    headers = _onboard(client, mint, "creator_a")

    r_img = client.post(
        "/api/media",
        files={"file": ("shoot\\cover.png", PNG_BYTES, "image/png")},
        headers=headers,
    )
    assert r_img.status_code == 201
    img = r_img.json()
    assert img["name"] == "cover.png"
    assert img["kind"] == "image"
    assert img["size_bytes"] == len(PNG_BYTES)

    r_vid = client.post(
        "/api/media",
        files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")},
        headers=headers,
    )
    assert r_vid.status_code == 201
    vid = r_vid.json()
    assert vid["kind"] == "video"

    # Signed URL serves file bytes without Authorization header
    token_path = img["url"].split("/api/media/file/", 1)[1]
    served = client.get(f"/api/media/file/{token_path}")
    assert served.status_code == 200
    assert served.content == PNG_BYTES

    # Tag update & normalization
    tagged = client.patch(f"/api/media/{img['id']}", json={"tags": "Travel, travel, Gear "}, headers=headers)
    assert tagged.status_code == 200
    assert tagged.json()["tags"] == "travel, gear"

    # Filter by kind and search by tag/name
    assert len(client.get("/api/media?kind=video", headers=headers).json()) == 1
    by_tag = client.get("/api/media?q=gear", headers=headers).json()
    assert [item["id"] for item in by_tag] == [img["id"]]


def test_media_isolation_between_users(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    h1 = _onboard(client, mint, "user_one")
    h2 = _onboard(client, mint, "user_two")

    uploaded = client.post("/api/media", files={"file": ("mine.png", PNG_BYTES, "image/png")}, headers=h1)
    assert uploaded.status_code == 201
    media_id = uploaded.json()["id"]

    assert client.get("/api/media", headers=h2).json() == []
    assert client.patch(f"/api/media/{media_id}", json={"tags": "stolen"}, headers=h2).status_code == 404
    assert client.delete(f"/api/media/{media_id}", headers=h2).status_code == 404
    assert len(client.get("/api/media", headers=h1).json()) == 1


def test_wrong_file_type_and_spoofed_bytes_rejected(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    headers = _onboard(client, mint, "user_type")

    bad_ext = client.post("/api/media", files={"file": ("notes.txt", b"hello", "text/plain")}, headers=headers)
    assert bad_ext.status_code == 415

    spoofed = client.post("/api/media", files={"file": ("fake.png", b"MZnotapngfile0000", "image/png")}, headers=headers)
    assert spoofed.status_code == 415
    assert list(tmp_path.rglob("*")) == []


def test_oversize_file_rejected_and_cleaned_up(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(media_router, "LIMITS", {"image": 16, "video": 64})
    headers = _onboard(client, mint, "user_size")

    res = client.post("/api/media", files={"file": ("big.png", PNG_BYTES, "image/png")}, headers=headers)
    assert res.status_code == 413
    # Partial file must not remain on disk
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_delete_removes_db_row_and_disk_file(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    headers = _onboard(client, mint, "user_del")

    uploaded = client.post("/api/media", files={"file": ("gone.png", PNG_BYTES, "image/png")}, headers=headers).json()
    files_on_disk = [p for p in Path(tmp_path).rglob("*") if p.is_file()]
    assert len(files_on_disk) == 1

    deleted = client.delete(f"/api/media/{uploaded['id']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get("/api/media", headers=headers).json() == []
    assert [p for p in Path(tmp_path).rglob("*") if p.is_file()] == []

    token_path = uploaded["url"].split("/api/media/file/", 1)[1]
    assert client.get(f"/api/media/file/{token_path}").status_code == 404


def test_video_formats_empty_file_and_deployed_origin(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    headers = _onboard(client, mint, "video_user")

    # Valid MOV upload
    r_mov = client.post("/api/media", files={"file": ("clip.mov", MOV_BYTES, "video/quicktime")}, headers=headers)
    assert r_mov.status_code == 201
    mov = r_mov.json()
    assert mov["kind"] == "video"
    assert mov["mime"] == "video/quicktime"
    assert mov["size_bytes"] == len(MOV_BYTES)

    # Valid WebM upload
    r_webm = client.post("/api/media", files={"file": ("clip.webm", WEBM_BYTES, "video/webm")}, headers=headers)
    assert r_webm.status_code == 201
    webm = r_webm.json()
    assert webm["kind"] == "video"
    assert webm["mime"] == "video/webm"

    # Empty file rejected with 400
    r_empty = client.post("/api/media", files={"file": ("empty.mp4", b"", "video/mp4")}, headers=headers)
    assert r_empty.status_code == 400
    assert "empty" in r_empty.json()["detail"].lower()

    # Mismatched declared content-type rejected with 415
    r_bad_ct = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "text/plain")}, headers=headers)
    assert r_bad_ct.status_code == 415

    # Deployed origin + forwarded host produces public HTTPS URL and CORS header
    r_dep = client.post(
        "/api/media",
        files={"file": ("prod.mp4", MP4_BYTES, "video/mp4")},
        headers={
            **headers,
            "Origin": "https://creatoros-frontend-theta.vercel.app",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "creatoros-7wyv.onrender.com",
        },
    )
    assert r_dep.status_code == 201
    assert r_dep.headers.get("access-control-allow-origin") == "https://creatoros-frontend-theta.vercel.app"
    assert r_dep.json()["url"].startswith("https://creatoros-7wyv.onrender.com/api/media/file/")

    # Clerk azp accepts deployed Vercel origin as well
    prod_token = mint(sub="video_user", azp="https://creatoros-frontend-theta.vercel.app")
    assert client.get("/api/me", headers=auth(prod_token)).status_code == 200
