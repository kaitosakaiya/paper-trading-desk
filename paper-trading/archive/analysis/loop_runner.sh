#!/bin/bash
# Zero-AI scheduler: runs run_learn_cycle.py every INTERVAL_SEC (default 1200 = 20 min). PAPER ONLY.
# Single instance (flock), pidfile, heartbeat, capped log. Start/repair with ensure_loop.sh.
BASE=/workspace/paper-trading
LOGDIR=$BASE/logs
mkdir -p "$LOGDIR"
LOG=$LOGDIR/loop.log
PIDF=$LOGDIR/loop.pid
HB=$LOGDIR/loop.heartbeat
INTERVAL=${INTERVAL_SEC:-1200}
MAXLOG=${MAX_LOG_BYTES:-1048576}
exec 9>"$LOGDIR/loop.runner.lock"
flock -n 9 || { echo "loop_runner already running"; exit 0; }
echo $$ > "$PIDF"
trap '[ -n "$SLEEP_PID" ] && kill $SLEEP_PID 2>/dev/null; rm -f "$PIDF"; echo "[$(date "+%F %T")] loop stopped" >> "$LOG"; exit 0' TERM INT
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
rotate() {
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt "$MAXLOG" ]; then
    mv -f "$LOG" "$LOG.1"
  fi
}
log "loop started pid=$$ interval=${INTERVAL}s"
fail=0
while true; do
  start=$(date +%s)
  rotate
  date +%s > "$HB"
  log "--- run start"
  out=$(cd "$BASE" && timeout 900 python3 run_learn_cycle.py 2>&1 9>&-); rc=$?
  # keep log compact: header + summary lines only, full detail is in learn_runs.jsonl
  echo "$out" | grep -E "^(===|\[A|\[B|\[C|\[D|\(HTTP|別の|Traceback|.*Error)" | tail -n 12 >> "$LOG"
  if [ $rc -ne 0 ]; then fail=$((fail+1)); log "run exit code $rc (consecutive failures: $fail)"; else fail=0; fi
  date +%s > "$HB"
  elapsed=$(( $(date +%s) - start ))
  wait_s=$(( INTERVAL - elapsed ))
  # backoff when the cycle keeps failing (e.g. API outage): up to +10 min
  if [ $fail -gt 0 ]; then extra=$(( fail * 120 )); [ $extra -gt 600 ] && extra=600; wait_s=$(( wait_s + extra )); fi
  [ $wait_s -lt 60 ] && wait_s=60
  log "run done rc=$rc elapsed=${elapsed}s next in ${wait_s}s"
  sleep "$wait_s" 9>&- &
  SLEEP_PID=$!
  wait $SLEEP_PID
done
