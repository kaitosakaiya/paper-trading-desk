#!/bin/bash
# Zero-AI watchdog for loop_runner.sh. PAPER ONLY. Checks every WATCHDOG_CHECK_SEC (default 60s) of wall clock.
#  - runner dead (process gone, e.g. killed or box restarted and something revived only the watchdog) -> ensure_loop.sh
#  - runner alive but heartbeat older than WATCHDOG_STALE_SEC (default 600s): runner frozen (SIGSTOP), hung, or just
#    resumed from a VM pause. It is given one more check (~60s) to refresh the heartbeat by itself (the runner wakes
#    within ~15s after a resume); if still stale, the runner is killed and restarted via ensure_loop.sh.
#  - writes logs/watchdog.heartbeat so loop_runner.sh can restart the watchdog if it dies.
# Single instance via flock. Start/repair: bash loop_watchdog.sh --ensure (idempotent, silent when healthy)
# or via ensure_loop.sh.
BASE=/workspace/paper-trading
LOGDIR=$BASE/logs
mkdir -p "$LOGDIR"
LOG=$LOGDIR/loop.log
PIDF=$LOGDIR/loop.pid
HB=$LOGDIR/loop.heartbeat
WDHB=$LOGDIR/watchdog.heartbeat
CHECK=${WATCHDOG_CHECK_SEC:-60}
STALE=${WATCHDOG_STALE_SEC:-600}
MAXLOG=${MAX_LOG_BYTES:-1048576}
log() { echo "[$(date '+%F %T')] watchdog: $*" >> "$LOG"; }
fmt_dur() { local s=$1; printf '%dh%02dm' $(( s / 3600 )) $(( (s % 3600) / 60 )); }
wd_alive() {
  local p; p=$(cat "$LOGDIR/watchdog.pid" 2>/dev/null) || return 1
  [ -n "$p" ] || return 1
  kill -0 "$p" 2>/dev/null || return 1
  tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q loop_watchdog.sh
}
if [ "$1" = "--ensure" ]; then
  if wd_alive; then exit 0; fi
  exec 7>"$LOGDIR/watchdog.ensure.lock"
  flock -w 10 7 || exit 1
  wd_alive && exit 0
  ( cd "$BASE" && exec setsid nohup bash "$BASE/loop_watchdog.sh" >/dev/null 2>&1 < /dev/null 7>&- ) 7>&- &
  exit 0
fi
exec 6>"$LOGDIR/watchdog.lock"
flock -n 6 || exit 0
echo $$ > "$LOGDIR/watchdog.pid"
trap 'rm -f "$LOGDIR/watchdog.pid"; echo "[$(date "+%F %T")] watchdog stopped" >> "$LOG"; exit 0' TERM INT
runner_alive() {
  [ -f "$PIDF" ] || return 1
  local p; p=$(cat "$PIDF" 2>/dev/null); [ -n "$p" ] || return 1
  kill -0 "$p" 2>/dev/null || return 1
  tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q loop_runner.sh
}
hb_age() {
  if [ -f "$HB" ]; then echo $(( $(date +%s) - $(cat "$HB" 2>/dev/null || echo 0) )); else echo 999999; fi
}
restart_runner() {
  local why=$1 p
  if runner_alive; then
    p=$(cat "$PIDF")
    log "$why -> killing runner pid=$p (and its children) and restarting"
    pkill -CONT -P "$p" 2>/dev/null; kill -CONT "$p" 2>/dev/null
    pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null
    sleep 3
    pkill -KILL -P "$p" 2>/dev/null; kill -KILL "$p" 2>/dev/null
  else
    log "$why -> runner not alive, starting it"
  fi
  rm -f "$PIDF"
  bash "$BASE/ensure_loop.sh" >> "$LOG" 2>&1 6>&-
}
log "watchdog started pid=$$ check=${CHECK}s stale=${STALE}s"
pending=""
prev=$(date +%s)
while true; do
  date +%s > "$WDHB"
  now=$(date +%s)
  if [ $(( now - prev )) -ge $(( CHECK + 120 )) ]; then
    log "resume detected: $(( now - prev ))s ($(fmt_dur $(( now - prev )))) of wall time between checks"
  fi
  prev=$now
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt "$MAXLOG" ]; then mv -f "$LOG" "$LOG.1"; fi
  if ! runner_alive; then
    restart_runner "runner dead"
    pending=""
  else
    age=$(hb_age)
    if [ "$age" -gt "$STALE" ]; then
      if [ -n "$pending" ]; then
        restart_runner "runner heartbeat stale (${age}s) on two consecutive checks"
        pending=""
      else
        pending=1
        log "runner heartbeat stale (${age}s); re-checking in ${CHECK}s before restart"
      fi
    else
      pending=""
    fi
  fi
  # also keep the runner's own supervisor relationship: nothing else to do
  sleep "$CHECK" 6>&- &
  SP=$!
  wait $SP
done
