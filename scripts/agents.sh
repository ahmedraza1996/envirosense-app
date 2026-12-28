#!/bin/sh
# Start, stop or check the agent services on 127.0.0.1 (each its own process, logs in runs/logs/agent_*.log):
#   tool server (MCP)        :8104   the only way an agent reaches EnviroSense data
#   report drafter (A2A)     :8101
#   incident investigator    :8102
#   audit assistant          :8103
#   risk identifier          :8105
#   risk assessor            :8106
#   compliance analyst       :8107
#   template agents          :8108   every agent made in the agent studio, each under /a/<key>
# Usage: sh app/scripts/agents.sh start|stop|status
# The language-model settings (any OpenAI-compatible server) come from app/.env (git-ignored, mode 600; template app/.env.example). Traces go to Jaeger (:4318) when it is running (scripts/jaeger.sh).
# Each service refuses to start when the host has less than 1.5 GB available, so the agents never push the shared server towards swapping.
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
SERVICES="tools report_drafter incident_investigator audit_assistant risk_identifier risk_assessor compliance_analyst templates"

avail_mb() {   # host memory available in MB (Linux /proc/meminfo; macOS vm_stat free + inactive + purgeable pages)
  if [ -r /proc/meminfo ]; then awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo
  else vm_stat | awk '/page size of/ {ps=$8} /Pages (free|inactive|purgeable)/ {gsub("\\.","",$NF); n+=$NF} END {print int(n*ps/1048576)}'; fi
}

start() {
  for s in $SERVICES; do
    pidf="runs/logs/agent_$s.pid"
    if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then echo "agent_$s already running (pid $(cat "$pidf"))"; continue; fi
    if [ "$(avail_mb)" -lt 1500 ]; then echo "not starting agent_$s: only $(avail_mb) MB available"; exit 1; fi
    otel=""
    if curl -s -o /dev/null -m 2 http://127.0.0.1:4318/ 2>/dev/null || [ -n "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ]; then otel="OTEL_EXPORTER_OTLP_ENDPOINT=${OTEL_EXPORTER_OTLP_ENDPOINT:-http://127.0.0.1:4318}"; fi
    sh scripts/bg.sh "agent_$s" env TORCH_DISABLE_NATIVE_JIT=1 CUDA_VISIBLE_DEVICES= $otel "$root/.venv/bin/python" -m app.agents.serve "$s"
    sleep 2
  done
}

stop() {
  for s in $SERVICES; do
    pidf="runs/logs/agent_$s.pid"
    [ -f "$pidf" ] && kill "$(cat "$pidf")" 2>/dev/null && echo "stopped agent_$s" || true
    rm -f "$pidf"
  done
}

status() {
  for s in $SERVICES; do
    pidf="runs/logs/agent_$s.pid"
    if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then
      rss=$(ps -o rss= -p "$(cat "$pidf")" | awk '{print int($1/1024)}')
      echo "agent_$s running (pid $(cat "$pidf"), ${rss} MB)"
    else
      echo "agent_$s stopped"
    fi
  done
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "usage: $0 start|stop|status"; exit 2 ;;
esac
