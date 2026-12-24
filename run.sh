#!/usr/bin/env bash
# Run the app on this machine only: http://localhost:8000
set -e
cd "$(dirname "$0")"
for tool in uv ffmpeg; do
  command -v "$tool" > /dev/null || { echo "Please install $tool first."; exit 1; }
done
[ -d .venv ] || uv venv --python 3.12 .venv
# The platforms change often, so update yt-dlp on every start.
uv pip install -q -p .venv -U -r requirements.txt || echo "Update failed, using the installed versions."
export PATH="$PWD/.venv/bin:$PATH"
exec uvicorn flashdown.server:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
