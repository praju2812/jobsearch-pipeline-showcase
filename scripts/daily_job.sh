#!/bin/bash
# Control the daily pipeline job (launchd agent com.jobsearch.daily-pull, 08:00 daily).
#
#   scripts/daily_job.sh install    # write ~/Library/LaunchAgents/com.jobsearch.daily-pull.plist and load it
#   scripts/daily_job.sh pause      # stop the 08:00 runs (stays off across reboots) until resume
#   scripts/daily_job.sh resume     # turn the 08:00 runs back on
#   scripts/daily_job.sh status     # loaded? disabled? last exit code, next steps
#   scripts/daily_job.sh run-now    # start the job immediately through launchd (once a day: see daily_pull.py)
#   scripts/daily_job.sh uninstall  # unload and delete the plist from ~/Library/LaunchAgents
set -euo pipefail

LABEL="com.jobsearch.daily-pull"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-$(command -v python3)}"
TEMPLATE="$REPO/scripts/launchd/$LABEL.plist"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

case "${1:-status}" in
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$REPO/pipeline/logs"
    # | as the sed delimiter: both paths contain slashes; escape & for safety
    sed -e "s|__PYTHON__|${PYTHON//&/\\&}|g" -e "s|__REPO__|${REPO//&/\\&}|g" "$TEMPLATE" > "$DEST"
    plutil -lint "$DEST" >/dev/null
    loaded && launchctl bootout "$DOMAIN/$LABEL" || true
    launchctl enable "$DOMAIN/$LABEL"
    launchctl bootstrap "$DOMAIN" "$DEST"
    echo "Installed $DEST (python: $PYTHON). Runs daily at 08:00, or on next wake if asleep."
    ;;
  pause)
    launchctl disable "$DOMAIN/$LABEL"
    loaded && launchctl bootout "$DOMAIN/$LABEL" || true
    echo "Paused: no 08:00 runs until 'scripts/daily_job.sh resume'."
    ;;
  resume)
    launchctl enable "$DOMAIN/$LABEL"
    loaded || launchctl bootstrap "$DOMAIN" "$DEST"
    echo "Resumed: next run at 08:00."
    ;;
  status)
    [ -f "$DEST" ] && echo "plist: $DEST" || echo "plist: not installed"
    if launchctl print-disabled "$DOMAIN" 2>/dev/null | grep -q "\"$LABEL\" => \(true\|disabled\)"; then
      echo "state: PAUSED (disabled)"
    elif loaded; then
      echo "state: loaded"
      launchctl print "$DOMAIN/$LABEL" | grep -E "last exit code|runs =|state =" | sed 's/^\s*/  /'
    else
      echo "state: not loaded"
    fi
    ls -t "$REPO"/pipeline/logs/daily_*.log 2>/dev/null | head -1 | sed 's/^/latest log: /' || true
    ;;
  run-now)
    launchctl kickstart "$DOMAIN/$LABEL"
    echo "Started. Follow: tail -f \"$REPO/pipeline/logs/launchd.log\""
    ;;
  uninstall)
    loaded && launchctl bootout "$DOMAIN/$LABEL" || true
    rm -f "$DEST"
    echo "Uninstalled (logs and pipeline files kept)."
    ;;
  *)
    sed -n '2,10p' "$0"; exit 2
    ;;
esac
