"""Remove identifying data from a video file and verify the result."""
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


class UserError(Exception):
    """An error whose message is safe to show to visitors."""


@dataclass(frozen=True)
class MediaInfo:
    video: str | None
    audio: str | None
    duration: float


INFO_KEYS = ("id", "display_id", "uploader", "uploader_id", "channel", "channel_id", "creator", "artist")
TIKTOK_MARKERS = {b"vid:v", b"vid_md5", b"aigc_info"}
# NAL unit types that carry SEI, where encoders can hide data inside the video stream.
SEI_TYPES = {"h264": "6", "hevc": "39-40"}
MIN_IDENTIFIER_BYTES = 7  # shorter strings match compressed video data by chance


def probe(path: Path) -> MediaInfo:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name:format=duration",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    data = json.loads(result.stdout)
    codecs: dict[str, str] = {}
    for stream in data.get("streams", []):
        codecs.setdefault(stream.get("codec_type"), stream.get("codec_name"))
    return MediaInfo(codecs.get("video"), codecs.get("audio"), float(data["format"].get("duration") or 0))


def identifiers(info: dict, url: str) -> set[bytes]:
    """Collect every string that could point back to the uploader or the original video."""
    values = {str(info[key]) for key in INFO_KEYS if info.get(key)}
    values.update(re.findall(r"@[\w.-]+|\d{8,}", url))
    values |= {value.lstrip("@") for value in values}
    return {value.encode() for value in values if len(value.encode()) >= MIN_IDENTIFIER_BYTES}


def find_leftovers(path: Path, needles: set[bytes]) -> set[bytes]:
    needles = needles | TIKTOK_MARKERS
    overlap = max(map(len, needles))
    found: set[bytes] = set()
    tail = b""
    with path.open("rb") as file:
        while block := file.read(4 * 1024 * 1024):
            data = tail + block
            found |= {needle for needle in needles if needle in data}
            tail = data[-overlap:]
    return found


def clean_video(raw: Path, clean: Path, needles: set[bytes]) -> None:
    """Copy only audio and video to a new file, without re-encoding, then scan the result."""
    before = probe(raw)
    if not before.video:
        raise UserError("This link has no video (it may be a photo post).")

    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(raw),
               "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy"]
    if sei := SEI_TYPES.get(before.video):
        command += ["-bsf:v", f"filter_units=remove_types={sei}"]
    command += ["-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
                "-metadata:s:v", "handler_name=VideoHandler", "-metadata:s:a", "handler_name=SoundHandler",
                "-fflags", "+bitexact", "-movflags", "+faststart", str(clean)]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=300)

    after = probe(clean)
    same_codecs = (after.video, after.audio) == (before.video, before.audio)
    if not same_codecs or abs(after.duration - before.duration) > 1:
        raise UserError("The downloaded file is damaged. Please try again.")
    if find_leftovers(clean, needles):
        raise UserError("Uploader info could not be fully removed, so this file was discarded.")
