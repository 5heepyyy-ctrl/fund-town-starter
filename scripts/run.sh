#!/bin/bash
# The town's runner. PAPER MONEY ONLY. Mac/Linux: bash. Windows: Git Bash.
#   ./scripts/run.sh mech     no AI: fills, prices, stops, patrol, reports, town page. Once a day, after the US close
#   ./scripts/run.sh degen    no AI: the Degen's hourly tick. Also runs the news scan every 3rd hour, his research
#                             round at 04h and a health check at 05h
#   ./scripts/run.sh scan     no AI: news, SEC filings, macro, earnings
#   ./scripts/run.sh check    health check: Python, packages, books. Trades nothing
#   ./scripts/run.sh daily    the full day with the AI meeting (needs the `claude` command; uses your Claude plan)
#   ./scripts/run.sh weekly   the weekly review (same)
# mech, daily and weekly commit or push the books only if town.toml says so. Output is also kept in logs/.
set -u
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -f .venv/Scripts/python.exe ] && PY=.venv/Scripts/python.exe     # Windows venv layout
[ -x "$PY" ] || { echo "No Python environment here yet. Do the setup steps in README.md first."; exit 1; }
export PYTHONUTF8=1                                                 # notes are UTF-8; Windows Python needs this
LOG="logs/$(date +%Y-%m-%d)-${1:-mech}.log"
mkdir -p logs
BOOKS="data memos stocks Home.md Reports Degen Meetings Ops People Research Scanner"     # what the runs write

mech() {
  echo "== mechanical run $(date) =="
  $PY -m fund.portfolio fill-pending
  $PY -m fund.data update
  echo "updating prices for the whole S&P 500 (the first time takes several minutes)"
  $PY -m fund.data universe-update || echo "universe update failed (non-fatal)"   # screen ranks on these
  $PY -m fund.signals --log-eps || echo "forward EPS log failed (non-fatal)"      # baseline for the EPS JUMP flag
  $PY -m fund.stops
  $PY -m fund.portfolio sleeve
  $PY -m fund.patrol
  $PY -m fund.degen_live tick
  $PY -m fund.reports evening > /dev/null     # residents' reports
  $PY -m fund.reports quiet                   # quiet night logged by code; no-op if a meeting is needed
  $PY -m fund.goals > /dev/null
  $PY -m fund.review > /dev/null
  $PY -m fund.tokens > /dev/null
  echo "updating the price archive (the first time takes several minutes)"
  { $PY -m fund.archive update && $PY -m fund.verify && $PY -m fund.clean audit && $PY -m fund.intel surveil && $PY -m fund.intel dossiers && $PY -m fund.intel brief; } || echo "archive/verify failed (non-fatal)"
  $PY -m fund.vault all                       # every report as a note
  $PY -m fund.dashboard
  save "mechanical run"
}

setting() { $PY -c "import sys; from fund import config as C; sys.exit(C.TOWN.get('$1') is not True)"; }

save() {           # commit the books (nothing else), then push, if town.toml allows it. Never fails the run
  setting auto_commit || return 0
  local up p paths=()
  if ! up=$(git rev-parse --show-cdup 2> /dev/null) || [ -n "$up" ]; then
    echo "auto_commit is on, but this folder is not its own git repo: nothing committed"; return 0
  fi
  for p in $BOOKS; do
    [ -e "$p" ] && git -c core.safecrlf=false add -- "$p"     # no line-ending warnings
    [ -n "$(git ls-files -- "$p")" ] && paths+=("$p")
  done
  [ ${#paths[@]} -gt 0 ] || return 0
  if git diff --cached --quiet -- "${paths[@]}"; then echo "no change in the books to commit"
  else git -c core.safecrlf=false commit -qm "$1 $(date +%Y-%m-%d)" -- "${paths[@]}" || { echo "commit failed (see above)"; return 0; }
  fi
  if setting auto_push; then push; fi
  return 0
}

push() {
  git remote get-url origin > /dev/null 2>&1 || { echo "auto_push is on, but there is no 'origin' remote"; return 0; }
  if ! secret_guard; then echo "push BLOCKED: possible secret in the commits above. A false alarm? Then push once by hand"; return 0; fi
  # no password prompts: a scheduled run has nobody to answer them. Push once by hand first
  GIT_TERMINAL_PROMPT=0 GCM_INTERACTIVE=never git push -q origin HEAD < /dev/null || echo "push failed (tries again next run)"
}

secret_guard() {   # looks at every commit that is not on origin yet, so a secret deleted later is found too
  local hits
  hits=$(git log -m --diff-filter=d --format='commit %h' --name-only HEAD --not --remotes=origin \
    -- secrets data/degen/pin.txt '.env*' '*/.env*') || return 1
  hits+=$(git log -m --format='commit %h' --name-only --extended-regexp \
    -G'((^|[^A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}|gh[opsu]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)' \
    HEAD --not --remotes=origin) || return 1
  [ -z "$hits" ] || { echo "$hits"; return 1; }
}

degen() {
  echo "== degen tick $(date) =="
  $PY -m fund.degen_live tick
  $PY -m fund.vault degen
  $PY -m fund.vault home
  case "$(date +%H)" in
    00|03|06|09|12|15|18|21) scan ;;
    04) $PY -m fund.research round || echo "research round failed (non-fatal)" ;;   # skips itself unless 40h+ since the last
    05) check >> "logs/$(date +%Y-%m-%d)-check.log" 2>&1 || echo "health check FAILED (see the check log)" ;;   # fund.brief flags it
  esac
  $PY -m fund.dashboard > /dev/null
}

scan() {
  echo "== news scan $(date) =="
  $PY -m fund.scanner
  $PY -m fund.vault home
  $PY -m fund.dashboard > /dev/null
}

check() {
  echo "== health check $(date) =="
  local ok=0
  $PY --version || ok=1
  $PY -c "import sys, numpy, pandas, yfinance, matplotlib, lxml; print('packages OK; UTF-8 mode', sys.flags.utf8_mode)" || ok=1
  $PY -m fund.selftest || ok=1
  $PY -m fund.gate selftest || ok=1
  $PY -m fund.research selftest || ok=1
  $PY -m fund.portfolio status || ok=1
  $PY -m fund.degen_live status || ok=1
  [ $ok -eq 0 ] && echo "CHECK OK" || echo "CHECK FAILED (see above)"
  return $ok
}

ai() {
  if ! command -v claude > /dev/null 2>&1; then
    echo "The claude command isn't installed. Open this folder in Claude Code and type /$1 instead."
    return 2
  fi
  # Nobody is there to click Allow, and a web page can carry hidden instructions. So this run may use the fund's own
  # scripts, read the web and write the notes listed here. dontAsk refuses the rest: code, settings, rules and the books.
  # Only this project's settings count: a wide "allow" rule or a connector in your own Claude setup must not widen this run.
  claude -p "/$1" --setting-sources project --strict-mcp-config --permission-mode dontAsk --disallowedTools "Read(./data/degen/pin.txt)" "Read(./secrets/**)" \
    --allowedTools "Bash(.venv/bin/python -m fund.*)" WebSearch WebFetch \
    "Edit(./memos/**)" "Edit(./stocks/**)" "Edit(./data/decisions.md)" "Edit(./data/watchlist.csv)" \
    "Edit(./data/assignments.json)" "Edit(./data/chatter_extra.json)" "Edit(./data/events/_last.txt)" < /dev/null
}

case "${1:-mech}" in
  mech)   mech 2>&1 | tee -a "$LOG" ;;
  degen)  degen 2>&1 | tee -a "$LOG" ;;
  scan)   scan 2>&1 | tee -a "$LOG" ;;
  check)  check 2>&1 | tee -a "$LOG"; exit "${PIPESTATUS[0]}" ;;
  daily)  { ai daily-run && save "daily run"; } 2>&1 | tee -a "$LOG"; exit "${PIPESTATUS[0]}" ;;
  weekly) { ai weekly-review && save "weekly review"; } 2>&1 | tee -a "$LOG"; exit "${PIPESTATUS[0]}" ;;
  *) echo "usage: $0 mech|degen|scan|check|daily|weekly"; exit 1 ;;
esac
