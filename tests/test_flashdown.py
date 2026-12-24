import subprocess

import pytest
from fastapi.testclient import TestClient

from flashdown import config, jobs, server
from flashdown.downloader import find_url, friendly_error
from flashdown.media import UserError, clean_video, find_leftovers, identifiers, probe

VIDEO_ID = "7700000000000000001"
USER = "secret_user_name"
URL = f"https://www.tiktok.com/@{USER}/video/{VIDEO_ID}"


@pytest.fixture
def dirty_video(tmp_path):
    """A video with IDs in its tags, handler names, SEI data and a trailing box."""
    path = tmp_path / "dirty.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=160x284", "-f", "lavfi", "-i", "sine=d=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-bsf:v", f"h264_metadata=sei_user_data=086f3693b7b34f2c965321492feee5b8+{USER}-{VIDEO_ID}",
         "-metadata", f"comment=vid:v{VIDEO_ID}", "-metadata", f"artist={USER}",
         "-metadata:s:v", f"handler_name={USER}", str(path)], check=True)
    box = b"uuid" + bytes(16) + f"{USER} {VIDEO_ID}".encode()
    with path.open("ab") as file:
        file.write((len(box) + 4).to_bytes(4, "big") + box)
    return path


def content_hash(path):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "md5", "-"],
                          check=True, capture_output=True).stdout


def test_clean_video_removes_ids_and_keeps_content(dirty_video, tmp_path):
    needles = identifiers({"id": VIDEO_ID, "uploader": USER}, URL)
    assert {VIDEO_ID.encode(), USER.encode()} <= find_leftovers(dirty_video, needles)
    clean = tmp_path / "clean.mp4"
    clean_video(dirty_video, clean, needles)
    assert not find_leftovers(clean, needles)
    assert probe(clean).audio == "aac"
    assert content_hash(clean) == content_hash(dirty_video)


@pytest.mark.parametrize("text, platform", [
    (URL, "tiktok"),
    ("Look at this https://vt.tiktok.com/ZSabc/ wow", "tiktok"),
    ("youtu.be/abc", "youtube"),
    ("https://m.facebook.com/reel/1", "facebook"),
])
def test_find_url_accepts_supported_links(text, platform):
    assert find_url(text)[1] == platform


@pytest.mark.parametrize("text", ["", "http://[bad", "http://127.0.0.1/", "https://youtube.com.evil.com/a",
                                  "https://evil.com/youtube.com"])
def test_find_url_rejects_other_links(text):
    with pytest.raises(UserError):
        find_url(text)


def test_unknown_errors_do_not_leak_details():
    assert VIDEO_ID not in friendly_error(RuntimeError(f"[TikTok] {VIDEO_ID}: boom"))


@pytest.mark.parametrize("message, expected", [
    ("HTTP Error 429: Too Many Requests", "blocking"),
    ("HTTP Error 404: Not Found", "removed"),
    ("[TikTok] 7742940400000000000: boom", "Could not download"),
])
def test_friendly_errors(message, expected):
    assert expected in friendly_error(RuntimeError(message))


@pytest.fixture
def client(monkeypatch, tmp_path, dirty_video):
    def fake_download(url, platform, folder, unlimited, on_percent):
        raw = folder / "raw.mp4"
        raw.write_bytes(dirty_video.read_bytes())
        return raw, {"id": VIDEO_ID, "uploader": USER}

    monkeypatch.setattr(jobs, "download", fake_download)
    monkeypatch.setattr(config, "STATS_FILE", tmp_path / "stats.json")
    monkeypatch.setattr(config, "ADMIN_KEY", "admin-key")
    with TestClient(server.app) as client:
        yield client


def run_job(client, **body):
    job = client.post("/api/jobs", json={"url": URL, **body}).json()
    for pool in (server.app.state.jobs._guests, server.app.state.jobs._admins):
        pool.submit(lambda: None).result()
    while (job := client.get(f"/api/jobs/{job['id']}").json())["status"] not in ("done", "error"):
        pass
    return job


def test_download_count_and_delete(client):
    job = run_job(client, first=True)
    assert job["status"] == "done" and USER not in job["filename"]
    path = f"/api/jobs/{job['id']}"
    for _ in range(2):
        response = client.get(path + "/file")
        assert len(response.content) == job["size"] and USER.encode() not in response.content
    assert client.get("/api/stats").json() == {"people": 1, "downloads": 1}
    assert client.delete(path).status_code == 200
    assert client.get(path + "/file").status_code == 404


def test_admin_downloads_are_not_counted(client):
    job = run_job(client, admin="admin-key")
    assert client.get(f"/api/jobs/{job['id']}/file").status_code == 200
    assert client.get("/api/stats").json() == {"people": 0, "downloads": 0}


def test_hourly_limit_applies_to_guests_only(client, monkeypatch):
    monkeypatch.setattr(config, "HOURLY_PER_IP", 1)
    run_job(client)
    assert client.post("/api/jobs", json={"url": URL}).status_code == 429
    assert client.post("/api/jobs", json={"url": URL}, headers={"cf-connecting-ip": "192.0.2.1"}).status_code == 200
    assert client.post("/api/jobs", json={"url": URL, "admin": "admin-key"}).status_code == 200


def test_expired_files_are_removed(client, monkeypatch):
    job = run_job(client)
    monkeypatch.setattr(config, "KEEP_SECONDS", -1)
    server.app.state.jobs.remove_expired()
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_wrong_admin_key_is_rejected(client):
    assert client.post("/api/admin", json={"key": "wrong"}).status_code == 403
