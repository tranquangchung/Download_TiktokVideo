import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATS_FILE = Path(os.environ.get("STATS_FILE", ROOT / "data" / "stats.json"))
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")

WORKERS = 3
KEEP_SECONDS = 10 * 60  # finished files are deleted from the server after this

# Guest limits. Admins skip all of them.
MAX_DURATION = 30 * 60  # seconds
MAX_BYTES = 400 * 1024 * 1024  # per audio or video stream
MAX_PENDING = 20
MAX_KEPT = 60  # finished and unfinished jobs together
ACTIVE_PER_IP = 2
HOURLY_PER_IP = 30
