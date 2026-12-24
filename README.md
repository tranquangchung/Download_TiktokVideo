# Flashdown

Paste a YouTube, TikTok or Facebook link and get a clean MP4, with no user ID or video ID in the file.

Live site: https://flashdown.pages.dev

## What it does

- Downloads single videos as H.264 MP4 when available, up to 1080p. TikTok videos come without the TikTok watermark.
- Removes all metadata and hidden SEI data without re-encoding, then scans the file for the uploader's name and the video ID. A file that still contains them is discarded.
- Gives files neutral names such as `tiktok_20261224_041145_d9a0.mp4`.
- Deletes files from the server after 10 minutes, or right away with **Delete video**.
- Counts downloads without storing anything about visitors.

Text the uploader placed inside the picture cannot be removed. Private videos, live streams, channels and photo posts are not supported.

## Run locally

You need [uv](https://docs.astral.sh/uv/) and `ffmpeg`.

```bash
./run.sh
```

Open http://localhost:8000.

## Put it online

Cloudflare Pages cannot run Python or ffmpeg, so the app stays on your machine and opens an outgoing WebSocket to Cloudflare:

```
browser -> Pages (cloudflare/pages) -> Durable Object (cloudflare/relay) <- WebSocket <- your machine
```

1. Save a Cloudflare API token that can edit Pages and Workers in `~/.cf_token`.
2. Create a Pages project. To use another name, change it in `cloudflare/pages/wrangler.toml` and set `SITE=<name>.pages.dev` when you run `deploy.sh`.
3. Upload the Cloudflare part once (needs `npm`): `./deploy.sh publish`
4. Start the app: `./deploy.sh`

`./deploy.sh` prints the site address and a private admin link. Stop everything with `./deploy.sh stop`. Run `./deploy.sh` again after a reboot, or when downloads start failing, because it also updates yt-dlp.

Secrets and logs are kept in `.deploy/`, which is not committed.

## Limits

Guests can run 2 downloads at a time and 30 per hour, for videos up to 30 minutes and 400 MB per stream. The admin link removes these limits. Change them in `flashdown/config.py`.

## Code

| Path | Purpose |
|---|---|
| `flashdown/server.py` | HTTP API |
| `flashdown/jobs.py` | Queue, limits and cleanup |
| `flashdown/downloader.py` | yt-dlp download |
| `flashdown/media.py` | Metadata removal and checks |
| `flashdown/stats.py` | Download counter |
| `flashdown/relay.py` | Connection to Cloudflare |
| `static/index.html` | Web page |
| `cloudflare/` | Pages site and relay Worker |

Run the tests:

```bash
uv pip install -p .venv -r requirements-dev.txt
.venv/bin/python -m pytest
```

Only download videos you have the right to save.
