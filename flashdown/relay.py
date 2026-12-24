"""Connect the local app to the public site through one outgoing WebSocket."""
import json
import logging
import os
import struct
import threading
import time

import requests
from websockets.sync.client import connect

SITE = os.environ.get("SITE", "flashdown.pages.dev")
ORIGIN = f"http://127.0.0.1:{os.environ.get('PORT', '8000')}"
CHUNK = 256 * 1024
WINDOW = 8  # chunks sent before waiting for the browser to receive one
KEEP_HEADERS = {"content-type", "content-length", "content-disposition", "content-range",
                "accept-ranges", "etag", "last-modified"}


class Transfer:
    def __init__(self):
        self.window = threading.Semaphore(WINDOW)
        self.cancelled = False


def handle(ws, msg, transfer, transfers):
    rid = msg["id"]
    try:
        with requests.Session() as session:
            session.trust_env = False  # never use a proxy to reach the app on this machine
            with session.request(msg["method"], ORIGIN + msg["path"], data=msg["body"].encode() or None,
                                 headers={**msg["headers"], "Accept-Encoding": "identity"},
                                 stream=True, timeout=25, allow_redirects=False) as res:
                headers = {k.lower(): v for k, v in res.headers.items() if k.lower() in KEEP_HEADERS}
                nobody = msg["method"] == "HEAD" or res.status_code in (204, 304)
                ws.send(json.dumps({"id": rid, "status": res.status_code, "headers": headers, "nobody": nobody}))
                for chunk in () if nobody else res.iter_content(CHUNK):
                    if not transfer.window.acquire(timeout=120) or transfer.cancelled:
                        raise ConnectionError("browser stopped receiving")
                    ws.send(struct.pack(">I", rid) + chunk)
                ws.send(json.dumps({"id": rid, "end": True}))
    except Exception as err:
        if not transfer.cancelled:
            logging.warning("Request failed: %s", type(err).__name__)
            try:
                ws.send(json.dumps({"id": rid, "error": True}))
            except Exception:
                pass
    finally:
        transfers.pop(rid, None)


def serve():
    with connect(f"wss://{SITE}/__agent", additional_headers={"X-Relay-Key": os.environ["RELAY_KEY"]},
                 max_size=2**20, open_timeout=20, ping_interval=20, ping_timeout=20) as ws:
        logging.info("Connected to %s", SITE)
        transfers = {}
        try:
            for raw in ws:
                msg = json.loads(raw)
                transfer = transfers.get(msg["id"])
                if msg.get("ack") or msg.get("cancel"):
                    if transfer:
                        transfer.cancelled |= bool(msg.get("cancel"))
                        transfer.window.release()
                    continue
                transfers[msg["id"]] = transfer = Transfer()
                threading.Thread(target=handle, args=(ws, msg, transfer, transfers), daemon=True).start()
        finally:
            for transfer in list(transfers.values()):
                transfer.cancelled = True
                transfer.window.release()


def main():
    while True:
        started = time.time()
        try:
            serve()
        except Exception as err:
            logging.warning("Disconnected: %s", str(err)[:200])
        time.sleep(2 if time.time() - started > 60 else 8)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    main()
