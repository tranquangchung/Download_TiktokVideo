"""A persistent count of downloads. Nothing about the visitors is stored."""
import json
import threading
from pathlib import Path


class Stats:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self.people = self.downloads = 0
        if path.exists():
            data = json.loads(path.read_text())
            self.people, self.downloads = int(data["people"]), int(data["downloads"])

    def add(self, new_person: bool) -> None:
        with self._lock:
            self.downloads += 1
            self.people += new_person
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.as_dict()))
            temp.replace(self._path)

    def as_dict(self) -> dict[str, int]:
        return {"people": self.people, "downloads": self.downloads}
