#!/bin/bash
# Zero-AI scheduler: runs run_learn_cycle.py every INTERVAL_SEC (default 1200 = 20 min). PAPER ONLY.
# Single instance (flock), pidfile, heartbeat, capped log. Start/repair with ensure_loop.sh.
# 2026-12-16 resilience update:
#  - the wait between cycles uses short wall-clock-checked slices (default 15s) instead of one long sleep.
#    The box VM is paused/snapshotted when idle and sleep timers do not advance while paused, so a long
#    sleep could be delayed for hours of wall time. With slices, the next cycle starts within ~SLICE s
#    after the VM resumes once the wall-clock deadline has passed.
#  - heartbeat is refreshed during waits and every 30s during a run, so a stale heartbeat means
#    "stopped/frozen", not "waiting".
#  - resumes, backward clock jumps and stalls are written to logs/loop.log.
#  - starts loop_watchdog.sh (mutual supervision).
BASE=/workspace/paper-trading
LOGDIR=$BASE/logs
mkdir -p "$LOGDIR"
LOG=$LOGDIR/loop.log
PIDF=$LOGDIR/loop.pid
HB=$LOGDIR/loop.heartbeat
INTERVAL=${INTERVAL_SEC:-1200}
SLICE=${LOOP_SLICE_SEC:-15}
MAXLOG=${MAX_LOG_BYTES:-1048576}
JUMP_LOG_SEC=${LOOP_JUMP_LOG_SEC:-120}
exec 9>"$LOGDIR/loop.runner.lock"
flock -n 9 || { echo "loop_runner already running"; exit 0; }
echo $$ > "$PIDF"
SLEEP_PID=""; HB_PID=""
cleanup() {
  trap - TERM INT
  [ -n "$HB_PID" ] && kill $HB_PID 2>/dev/null
  [ -n "$SLEEP_PID" ] && kill $SLEEP_PID 2>/dev/null
  rm -f "$PIDF"
  echo "[$(date "+%F %T")] loop stopped" >> "$LOG"
  exit 0
}
trap cleanup TERM INT
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
fmt_dur() { local s=$1; printf '%dh%02dm' $(( s / 3600 )) $(( (s % 3600) / 60 )); }
rotate() {
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt "$MAXLOG" ]; then
    mv -f "$LOG" "$LOG.1"
  fi
}
beat() { date +%s > "$HB"; }
# refresh heartbeat while a cycle runs (cycle itself is capped by timeout 900)
hb_keeper() {
  local parent=$1 t=0
  while kill -0 "$parent" 2>/dev/null; do
    beat
    sleep 30 9>&- &
    HB_SLEEP=$!
    wait $HB_SLEEP
    t=$((t+30)); [ $t -ge 1200 ] && exit 0
  done
}
# wait until wall-clock time $1, in short slices; returns when deadline passed
wait_until() {
  local deadline=$1 prev now dt
  prev=$(date +%s)
  while :; do
    now=$(date +%s)
    dt=$(( now - prev ))
    if [ $dt -ge $JUMP_LOG_SEC ]; then
      log "resume/clock jump detected: ${dt}s ($(fmt_dur $dt)) of wall time passed during a ${SLICE}s wait slice (VM paused/snapshotted?)"
    elif [ $dt -lt -60 ]; then
      log "clock moved backwards by $(( -dt ))s"
    fi
    prev=$now
    beat
    # mutual supervision: revive the watchdog if it died (cheap pid check, at most every slice)
    if [ "${LOOP_NO_WATCHDOG:-0}" != 1 ]; then
      wp=$(cat "$LOGDIR/watchdog.pid" 2>/dev/null)
      if [ -z "$wp" ] || ! kill -0 "$wp" 2>/dev/null; then
        log "watchdog not running -> starting it"
        ( exec 9>&- 8>&-; bash "$BASE/loop_watchdog.sh" --ensure ) >/dev/null 2>&1 &
      fi
    fi
    [ $now -ge $deadline ] && return 0
    local s=$SLICE; [ $(( deadline - now )) -lt $SLICE ] && s=$(( deadline - now ))
    [ $s -lt 1 ] && s=1
    sleep "$s" 9>&- &
    SLEEP_PID=$!
    wait $SLEEP_PID
    SLEEP_PID=""
  done
}
log "loop started pid=$$ interval=${INTERVAL}s slice=${SLICE}s"
# make sure the watchdog is running (it supervises this runner)
if [ "${LOOP_NO_WATCHDOG:-0}" != 1 ]; then
  ( exec 9>&- 8>&-; bash "$BASE/loop_watchdog.sh" --ensure ) >/dev/null 2>&1 &
fi
fail=0
prev_done=""
while true; do
  start=$(date +%s)
  if [ -n "$prev_done" ] && [ $(( start - prev_done )) -ge 3600 ]; then
    log "gap: no cycle for $(( start - prev_done ))s ($(fmt_dur $(( start - prev_done )))) before this run"
  fi
  rotate
  beat
  log "--- run start"
  hb_keeper $$ 9>&- & HB_PID=$!
  out=$(cd "$BASE" && timeout 900 python3 run_learn_cycle.py 2>&1 9>&-); rc=$?
  kill $HB_PID 2>/dev/null; wait $HB_PID 2>/dev/null; HB_PID=""
  # keep log compact: header + summary lines only, full detail is in learn_runs.jsonl
  echo "$out" | grep -E "^(===|\[A|\[B|\[C|\[D|\(HTTP|別の|Traceback|.*Error)" | tail -n 12 >> "$LOG"
  if [ $rc -ne 0 ]; then fail=$((fail+1)); log "run exit code $rc (consecutive failures: $fail)"; else fail=0; fi
  beat
  end=$(date +%s)
  prev_done=$end
  elapsed=$(( end - start ))
  [ $elapsed -lt 0 ] && elapsed=0
  wait_s=$(( INTERVAL - elapsed ))
  # backoff when the cycle keeps failing (e.g. API outage): up to +10 min
  if [ $fail -gt 0 ]; then extra=$(( fail * 120 )); [ $extra -gt 600 ] && extra=600; wait_s=$(( wait_s + extra )); fi
  [ $wait_s -lt 60 ] && wait_s=60
  log "run done rc=$rc elapsed=${elapsed}s next in ${wait_s}s"
  wait_until $(( end + wait_s ))
done
