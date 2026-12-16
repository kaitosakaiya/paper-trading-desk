#!/bin/bash
# Idempotent: starts loop_runner.sh if it is not alive (or its heartbeat is stale). Silent when healthy with --quiet.
# Also (re)starts loop_watchdog.sh if it is not alive (2026-12-16).
# Usage: bash ensure_loop.sh [--quiet]   (exit 0 = loop alive)
BASE=/workspace/paper-trading
LOGDIR=$BASE/logs
mkdir -p "$LOGDIR"
PIDF=$LOGDIR/loop.pid
HB=$LOGDIR/loop.heartbeat
INTERVAL=${INTERVAL_SEC:-1200}
QUIET=0; [ "$1" = "--quiet" ] && QUIET=1
exec 8>"$LOGDIR/ensure.lock"
flock -w 20 8 || { echo "ensure_loop: lock busy"; exit 1; }
# watchdog (mutual supervision); idempotent and silent
[ -f "$BASE/loop_watchdog.sh" ] && bash "$BASE/loop_watchdog.sh" --ensure 8>&- >/dev/null 2>&1
alive() {
  [ -f "$PIDF" ] || return 1
  p=$(cat "$PIDF" 2>/dev/null); [ -n "$p" ] || return 1
  kill -0 "$p" 2>/dev/null || return 1
  tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q loop_runner.sh
}
stale() {
  [ -f "$HB" ] || return 1
  age=$(( $(date +%s) - $(cat "$HB") ))
  # new runner refreshes the heartbeat every ~15s while waiting and ~30s while running,
  # so > STALE_SEC (default 900s) means frozen/hung. Legacy runners (no logs/loop.v2 marker) keep the old limit.
  if [ -f "$LOGDIR/loop.v2" ]; then limit=${STALE_SEC:-900}; else limit=$(( INTERVAL * 3 + 900 )); fi
  [ $age -gt $limit ]
}
if alive && ! stale; then
  [ $QUIET -eq 1 ] || echo "OK: loop alive pid=$(cat $PIDF) last_heartbeat=$(( $(date +%s) - $(cat $HB 2>/dev/null || echo 0) ))s ago"
  exit 0
fi
if alive && stale; then
  p=$(cat "$PIDF"); echo "ensure_loop: heartbeat stale ($(( $(date +%s) - $(cat $HB) ))s), restarting loop pid=$p"
  pkill -CONT -P "$p" 2>/dev/null; kill -CONT "$p" 2>/dev/null
  pkill -TERM -P "$p" 2>/dev/null; kill "$p" 2>/dev/null; sleep 2
  pkill -KILL -P "$p" 2>/dev/null; kill -9 "$p" 2>/dev/null
fi
rm -f "$PIDF"
touch "$LOGDIR/loop.v2"
( cd "$BASE" && exec setsid nohup bash "$BASE/loop_runner.sh" >/dev/null 2>&1 < /dev/null 8>&- ) 8>&- &
sleep 3
if alive; then echo "ensure_loop: started loop pid=$(cat $PIDF)"; exit 0; else echo "ensure_loop: FAILED to start"; exit 1; fi
