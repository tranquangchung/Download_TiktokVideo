"""Download jobs: queueing, guest limits, temporary files and cleanup."""
import logging
import secrets
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .downloader import download, friendly_error
from .media import clean_video, identifiers

log = logging.getLogger("uvicorn.error")


class LimitError(Exception):
    """A guest has reached a limit."""


class JobBusyError(Exception):
    """The job is still being processed."""


@dataclass
class Job:
    url: str
    platform: str
    ip: str
    first: bool  # this browser has not downloaded anything before
    admin: bool
    id: str = field(default_factory=lambda: secrets.token_hex(12))
    status: str = "queued"  # queued, downloading, cleaning, done or error
    percent: int = 0
    filename: str | None = None
    size: int | None = None
    error: str | None = None
    finished: float | None = None
    counted: bool = False

    def public(self) -> dict:
        return {key: getattr(self, key) for key in ("id", "status", "percent", "filename", "size", "error")}


class JobManager:
    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._recent: dict[str, list[float]] = {}  # IP -> request times in the last hour, memory only
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._guests = ThreadPoolExecutor(config.WORKERS)
        self._admins = ThreadPoolExecutor(config.WORKERS)  # admins do not queue behind guests
        self._temp = Path(tempfile.mkdtemp(prefix="flashdown_"))
        threading.Thread(target=self._cleanup_loop, daemon=True).start()

    def create(self, url: str, platform: str, ip: str, first: bool, admin: bool) -> Job:
        job = Job(url, platform, ip, first, admin)
        with self._lock:
            if not admin:
                self._check_limits(ip)
            self._jobs[job.id] = job
        (self._admins if admin else self._guests).submit(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def file(self, job: Job) -> Path:
        return self._temp / job.id / "clean.mp4"

    def claim_count(self, job: Job) -> bool:
        """Return True once per guest job, so repeated downloads are counted once."""
        with self._lock:
            if job.counted or job.admin:
                return False
            job.counted = True
            return True

    def delete(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if not job.finished:
                raise JobBusyError
            del self._jobs[job_id]
        shutil.rmtree(self._temp / job.id, ignore_errors=True)

    def close(self) -> None:
        self._stop.set()
        for pool in (self._guests, self._admins):
            pool.shutdown(wait=False, cancel_futures=True)
        shutil.rmtree(self._temp, ignore_errors=True)

    def _check_limits(self, ip: str) -> None:
        now = time.time()
        guests = [job for job in self._jobs.values() if not job.admin]
        active = [job for job in guests if not job.finished]
        if len(active) >= config.MAX_PENDING or len(guests) >= config.MAX_KEPT:
            raise LimitError("Too many people are downloading right now. Please try again in a few minutes.")
        if sum(job.ip == ip for job in active) >= config.ACTIVE_PER_IP:
            raise LimitError("You already have downloads in progress. Wait for them to finish first.")
        times = [t for t in self._recent.get(ip, []) if now - t < 3600]
        if len(times) >= config.HOURLY_PER_IP:
            raise LimitError("You have reached the hourly download limit. Please try again later.")
        self._recent[ip] = [*times, now]

    def _run(self, job: Job) -> None:
        folder = self._temp / job.id
        try:
            folder.mkdir()
            job.status = "downloading"
            raw, info = download(job.url, job.platform, folder, job.admin,
                                 lambda percent: setattr(job, "percent", percent))
            job.status = "cleaning"
            clean_video(raw, self.file(job), identifiers(info, job.url))
            raw.unlink()
            job.filename = f"{job.platform}_{time.strftime('%Y%m%d_%H%M%S')}_{job.id[:4]}.mp4"
            job.size = self.file(job).stat().st_size
            job.percent = 100
            status = "done"
        except Exception as error:
            shutil.rmtree(folder, ignore_errors=True)
            # Log only the type: yt-dlp messages contain the video ID.
            log.warning("Download failed (%s): %s", job.platform, type(error).__name__)
            job.error = friendly_error(error)
            status = "error"
        job.finished = time.time()
        job.status = status

    def _cleanup_loop(self) -> None:
        while not self._stop.wait(60):
            self.remove_expired()

    def remove_expired(self) -> None:
        now = time.time()
        with self._lock:
            self._recent = {ip: times for ip, times in self._recent.items() if now - times[-1] < 3600}
            expired = [job.id for job in self._jobs.values()
                       if job.finished and now - job.finished > config.KEEP_SECONDS]
        for job_id in expired:
            self.delete(job_id)
