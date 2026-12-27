#!/bin/sh
# Start, stop or check the training runner (app/training/runner.py): it starts approved training runs one at a time and records them.
#   log runs/logs/trainer.log   pid runs/logs/trainer.pid   each run's output runs/logs/train_<id>.log
# Usage: sh app/scripts/trainer.sh start|stop|status
# The runner reads the database settings like the application (.env.db). It refuses to start a run with less than 2 GB of memory free, caps a
# run at 60% of a GPU, runs one at a time and never retries a failed run. Stopping the runner does not stop a run in progress: the runner
# follows it again when it starts (cancel a run from the Training page).
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
pidf="runs/logs/trainer.pid"

avail_mb() {   # host memory available in MB (Linux /proc/meminfo; macOS vm_stat free + inactive + purgeable pages)
  if [ -r /proc/meminfo ]; then awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo
  else vm_stat | awk '/page size of/ {ps=$8} /Pages (free|inactive|purgeable)/ {gsub("\\.","",$NF); n+=$NF} END {print int(n*ps/1048576)}'; fi
}

start() {
  if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then echo "trainer already running (pid $(cat "$pidf"))"; return; fi
  if [ "$(avail_mb)" -lt 1000 ]; then echo "not starting the trainer: only $(avail_mb) MB available"; exit 1; fi
  sh scripts/bg.sh trainer "$root/.venv/bin/python" -m app.training.runner
}

stop() {
  if [ -f "$pidf" ] && kill "$(cat "$pidf")" 2>/dev/null; then echo "stopped trainer (a run in progress keeps running)"; else echo "trainer was not running"; fi
  rm -f "$pidf"
}

status() {
  if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then
    rss=$(ps -o rss= -p "$(cat "$pidf")" | awk '{print int($1/1024)}')
    echo "trainer running (pid $(cat "$pidf"), ${rss} MB)"
  else
    echo "trainer stopped"
  fi
  [ -f runs/logs/trainer.heartbeat ] && echo "last look: $(cat runs/logs/trainer.heartbeat)" || true
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "usage: $0 start|stop|status"; exit 2 ;;
esac
