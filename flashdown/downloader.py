"""Fetch one video from YouTube, TikTok or Facebook with yt-dlp."""
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .config import MAX_BYTES, MAX_DURATION
from .media import UserError, probe

PLATFORMS = {
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "tiktok.com": "tiktok",
    "facebook.com": "facebook",
    "fb.watch": "facebook",
}
DEFAULT_FORMAT = "bv*+ba/b"
FORMATS = {
    # TikTok's "download" format is watermarked with the logo and @username. Prefer formats
    # with built-in sound: the separate audio track is only the music, without the voice.
    "tiktok": "b[format_id!=download]/bv*[format_id!=download]+ba",
}
ATTEMPTS = 3


class SilentLogger:
    """Keep links and video IDs out of the server log."""

    def debug(self, message):
        pass

    info = warning = error = debug


def find_url(text: str) -> tuple[str, str]:
    """Return (url, platform) for the first link in the text, which may include a share caption."""
    match = re.search(r"https?://\S+", text)
    url = match.group(0) if match else "https://" + text.strip()
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    for domain, platform in PLATFORMS.items():
        if host == domain or host.endswith("." + domain):
            return url, platform
    raise UserError("Only YouTube, TikTok and Facebook links are supported.")


def check_video(info: dict, unlimited: bool) -> None:
    # Facebook posts are reported as playlists even when they hold a single video.
    if info.get("playlist_id") and info.get("extractor_key") != "Facebook":
        raise UserError("This is a channel or playlist link. Paste a link to a single video.")
    if info.get("is_live"):
        raise UserError("Live streams cannot be downloaded.")
    if not unlimited and (info.get("duration") or 0) > MAX_DURATION:
        raise UserError(f"This video is longer than {MAX_DURATION // 60} minutes.")


def is_network_error(error: Exception) -> bool:
    text = str(error).lower()
    return any(s in text for s in ("timed out", "connection", "ssl", "error reading response"))


def friendly_error(error: Exception) -> str:
    if isinstance(error, UserError):
        return str(error)
    text = str(error).lower()
    if any(s in text for s in ("not a bot", "ip address is blocked", "error 429")):
        return "The platform is blocking this server right now. Please try again later."
    if any(s in text for s in ("private", "log in", "login", "sign in", "cookies")):
        return "This video is private or requires a login."
    if any(s in text for s in ("requested format", "no video formats")):
        return "This link has no video (it may be a photo post)."
    if any(s in text for s in ("unavailable", "not available", "error 404")):
        return "This video does not exist or was removed."
    if is_network_error(error):
        return "The platform is responding too slowly. Please try again."
    return "Could not download this video. Check the link and try again."


def download(url: str, platform: str, folder: Path, unlimited: bool,
             on_percent: Callable[[int], None]) -> tuple[Path, dict]:
    """Download the video into the folder and return its path and yt-dlp's info."""

    def on_progress(progress: dict) -> None:
        done = progress.get("downloaded_bytes") or 0
        if not unlimited and (progress.get("total_bytes") or done) > MAX_BYTES:
            raise UserError("This video is too large.")
        total = progress.get("total_bytes") or progress.get("total_bytes_estimate")
        if progress["status"] == "downloading" and total:
            on_percent(min(99, int(done * 100 / total)))

    options = {
        "outtmpl": str(folder / "raw.%(ext)s"),
        "format": FORMATS.get(platform, DEFAULT_FORMAT),
        "format_sort": ["vcodec:h264", "res:1080", "acodec:aac"],  # plays on every device
        "merge_output_format": "mp4",
        "noplaylist": True,
        "playlist_items": "1",
        "match_filter": lambda info, incomplete=False: check_video(info, unlimited),
        # Stop short links from redirecting to other sites.
        "allowed_extractors": [r"youtube.*", r"(vm\.)?tiktok.*", r"facebook.*"],
        "progress_hooks": [on_progress],
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 20,
        "cachedir": False,
        "logger": SilentLogger(),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    result = _extract(url, options)
    # Facebook wraps a single video in a playlist.
    info = next((entry for entry in result.get("entries") or [] if entry), result)

    raw = next((path for path in folder.glob("raw.*") if path.suffix != ".part"), None)
    if raw is None:
        raise UserError("No video found at this link.")
    if probe(raw).duration < (info.get("duration") or 0) - 3:
        raise UserError("The download was incomplete. Please try again.")
    return raw, info


def _extract(url: str, options: dict) -> dict:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with YoutubeDL(options) as ydl:
                return ydl.extract_info(url, download=True) or {}
        except DownloadError as error:
            if attempt == ATTEMPTS or not is_network_error(error):
                raise
            time.sleep(1)
    raise AssertionError("unreachable")
