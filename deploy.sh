#!/usr/bin/env bash
# ./deploy.sh          start the app and connect it to the public site
# ./deploy.sh stop     stop both
# ./deploy.sh publish  upload the cloudflare/ folder (only needed after changing it)
set -e
cd "$(dirname "$0")"
umask 077
mkdir -p .deploy
export PORT="${PORT:-8000}" HOST=127.0.0.1 SITE="${SITE:-flashdown.pages.dev}"
CF_TOKEN_FILE="${CF_TOKEN_FILE:-$HOME/.cf_token}"
APP_PATTERN='run\.sh\|flashdown\.server'
RELAY_PATTERN='flashdown\.relay'

secret() { # print the secret stored in file $1, creating it on first use
  [ -s "$1" ] || python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$1"
  cat "$1"
}
running() { # is the process saved as $1 alive, with $2 in its command line?
  local pid
  pid=$(cat ".deploy/$1.pid" 2> /dev/null) || return 1
  [ -r "/proc/$pid/cmdline" ] && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q -- "$2"
}
start() { # run a command in the background: start <name> <command...>
  local name=$1
  shift
  setsid nohup "$@" > ".deploy/$name.log" 2>&1 < /dev/null &
  echo $! > ".deploy/$name.pid"
}
port_open() { (echo > "/dev/tcp/127.0.0.1/$PORT") 2> /dev/null; }
wait_for() { # retry a command for up to $1 seconds
  local seconds=$1
  shift
  for _ in $(seq "$seconds"); do
    "$@" && return
    sleep 1
  done
  return 1
}
stop_all() {
  if running relay "$RELAY_PATTERN"; then kill "$(cat .deploy/relay.pid)"; fi
  if running app "$APP_PATTERN"; then kill "$(cat .deploy/app.pid)"; fi
  rm -f .deploy/*.pid
}
fail() { echo "$1"; stop_all; exit 1; }

publish() {
  [ -x .tools/node_modules/.bin/wrangler ] || npm install --no-audit --no-fund --cache .tools/cache --prefix .tools node@22 wrangler@4
  export PATH="$PWD/.tools/node_modules/.bin:$PATH" CI=1 WRANGLER_SEND_METRICS=false
  CLOUDFLARE_API_TOKEN="$(cat "$CF_TOKEN_FILE")"
  export CLOUDFLARE_API_TOKEN
  echo "RELAY_KEY=$(secret .deploy/relay_key)" > .deploy/relay.env
  (cd cloudflare/relay && wrangler deploy --secrets-file ../../.deploy/relay.env)
  (cd cloudflare/pages && wrangler pages deploy --branch main --commit-dirty=true)
}

case "$1" in
  stop) stop_all; echo "Stopped."; exit ;;
  publish) publish; exit ;;
  "") ;;
  *) sed -n '2,4s/^# //p' "$0"; exit 1 ;;
esac

if running relay "$RELAY_PATTERN" || running app "$APP_PATTERN"; then
  echo "Already running. Use ./deploy.sh stop first."
  exit 1
fi
if port_open; then
  echo "Port $PORT is in use. Try PORT=8001 ./deploy.sh"
  exit 1
fi

ADMIN_KEY="$(secret .deploy/admin_key)"
RELAY_KEY="$(secret .deploy/relay_key)"
ADMIN_KEY="$ADMIN_KEY" start app ./run.sh
wait_for 90 port_open || fail "The app did not start. See .deploy/app.log"
RELAY_KEY="$RELAY_KEY" start relay .venv/bin/python -m flashdown.relay
wait_for 40 grep -q "Connected to" .deploy/relay.log || fail "Could not reach Cloudflare. See .deploy/relay.log"
echo "Site:        https://$SITE"
echo "Admin link:  https://$SITE/#admin=$ADMIN_KEY  (keep it private)"
