#!/bin/bash
# NBA Ratings daily updater.
#
# Fetches the last few days of 2026-27 games, rebuilds player
# profiles, team ratings, the eval layer, the GM board, the team
# needs / trade fit evaluator, runs the RPR validator, regenerates
# the run summary and README numbers, and rebuilds the site
# (the split pages index.html, ratings.html, players.html,
# gm-board.html, team-needs.html, how-to-read.html, plus one
# page per team under teams/), then
# pushes all of those files to GitHub in batches (see Batched
# push below): the rebuilt CSVs and JSONs, the validation and
# run-summary outputs, the README and the research page, the
# split pages (including live.html and predictions.html with
# betting display), signal scores and betting grabs, every
# teams/*.html page, and every players/*.html
# profile page. The sync record lists exactly the paths in
# each batch manifest, so it never lies about what a push
# contained. rpr-research.html is NOT rebuilt by this script;
# it is a static snapshot stamped with its date (see the
# stamp in that file), and it is pushed as-is.
#
# Why the last 3 days, not just yesterday: a date fetched in
# the morning is marked done, but games played that evening
# are not in yet. Each run re-fetches the last 3 days of
# scoreboards AND summaries fresh (cached scoreboard files for
# those dates are deleted first, the dates are removed from
# done_dates, and the raw summary files for the window's events
# are deleted so the box scores are re-pulled, not reused), so
# evening games and late box-score corrections land on the next
# morning's run. Rosters are re-fetched weekly (see below).
# The validator runs after the rebuild and stops the push on a
# regression; the run summary regenerates the README numbers.
#
# Dates are Chicago dates (TZ=America/Chicago). ESPN's
# scoreboard is keyed by date the same way the original pull
# was done, and a 3-day window absorbs late west-coast games
# that roll to the next date.
#
# Push modes (live since Dec 21, 2026: public repo, Pages on,
# cron-job.org triggers the workflows, America/Chicago):
# - default: Muse github push-files in batches, Ron's approval
#   tap per batch (17 batches at current size). Local only.
# - --no-push: rebuild locally, push nothing. Local testing.
# - --push-git: plain git add/commit/push of the same manifest
#   in ONE commit, no approval taps. This is the GitHub Actions
#   mode (.github/workflows/daily-update.yml runs exactly this,
#   daily 6:30 AM CT via cron-job.org), and it no-ops cleanly
#   when nothing changed. Validator gates above the push still
#   stop the run before anything is committed.
#
# Usage:
#   daily_update.sh [--no-push | --push-git]
#   DAILY_UPDATE_PUSH=0 daily_update.sh
set -u
# Script dir, not a hardcoded home path: Actions checks the repo
# out somewhere else, and the local path still resolves here.
cd "$(dirname "$0")" || exit 1

NO_PUSH=0
PUSH_GIT=0
for arg in "$@"; do
  case "$arg" in
    --no-push) NO_PUSH=1 ;;
    --push-git) PUSH_GIT=1 ;;
    *) echo "unknown argument: $arg"; exit 2 ;;
  esac
done
if [ "${DAILY_UPDATE_PUSH:-1}" = "0" ]; then
  NO_PUSH=1
fi
if [ "$NO_PUSH" -eq 1 ] && [ "$PUSH_GIT" -eq 1 ]; then
  echo "--no-push and --push-git conflict"; exit 2
fi

# push_changes: one manifest, three modes. --no-push reports and
# returns 0. --push-git (Actions) commits the manifest with plain
# git in one commit and pushes with rebase retry, no-op when
# nothing changed; only files that exist are added, so a missing
# optional file never breaks the commit, and data/raw plus
# data/parsed are never in the manifest (cache only, never repo).
# Default mode is the local Muse batched push below.
push_changes() {
  if [ "$NO_PUSH" -eq 1 ]; then
    echo "push skipped (--no-push), files rebuilt locally"
    return 0
  fi
# The manifest is the rebuilt CSVs and JSONs, the run summary and
# validation outputs, the README and research page, the index, and
# every team page build_page.py just wrote. nullglob so an
# (impossible after a successful build) empty teams/ dir would
# expand to nothing instead of a literal "teams/*.html".
shopt -s nullglob
BETTING_GRABS=(data/betting-history/propline/*.json data/betting-history/playbook_splits/*.json)
TEAM_PAGES=(teams/*.html)
PLAYER_PAGES=(players/*.html)
MANIFEST=(data/players_2026_27.csv data/players_2026_27.json data/players_2026_27_eval.csv data/players_2026_27_eval.json data/not_played_2026_27.json data/sharp_2026_27.csv data/sharp_2026_27.json data/gm_board_2026_27.csv data/gm_board_2026_27.json data/team_needs_2026_27.csv data/team_needs_2026_27.json data/salaries_2026_27.csv data/salaries_2026_27.json data/buck_2026_27.csv data/buck_2026_27.json data/teams_2026_27.json data/games_2026_27.json data/rosters_2026_27.json data/fetch_state.json data/run_summary.json data/validation.json data/predictions_2026_27.csv data/predictions_backtest.json data/predictions_scored_2026_27.json data/signal_scores.csv data/ratings_snapshots_2026_27.csv README.md rpr-research.html distributions.html buck.html best-mvp.html index.html ratings.html players.html live.html predictions.html history.html gm-board.html team-needs.html how-to-read.html live_page.py betting.py collect_betting.py track_signals.py snapshot_ratings.py test_live_page.py test_betting.py .gitignore prepared/daily-update.yml prepared/betting-data.yml prepared/market-lines.yml prepared/CRON_SETUP.md "${BETTING_GRABS[@]}" "${TEAM_PAGES[@]}" "${PLAYER_PAGES[@]}")

if [ "$PUSH_GIT" -eq 1 ]; then
  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  for f in "${MANIFEST[@]}"; do
    if [ -e "$f" ]; then git add -- "$f"; fi
  done
  if git diff --cached --quiet; then
    echo "no changes to commit, nothing pushed (git mode no-op)"
    return 0
  fi
  echo "staged for commit: $(git diff --cached --name-only | wc -l) files"
  git commit -m "Daily update: $GAMES_AFTER games (run $TODAY)" || return 1
  attempt=1
  while [ $attempt -le 3 ]; do
    if git push origin main; then
      echo "pushed daily update in one git commit ($GAMES_AFTER games, run $TODAY)"
      return 0
    fi
    if [ $attempt -eq 3 ]; then
      echo "git push failed after 3 attempts"
      return 1
    fi
    echo "push attempt $attempt failed, pulling with rebase and retrying"
    git pull --rebase --autostash origin main || return 1
    sleep 10
    attempt=$((attempt + 1))
  done
fi
printf '%s\0' "${MANIFEST[@]}" > /home/hatch/workspace/nba-ratings-push-manifest.bin

# Batched push (Nov 23, 2026 audit fix): the full site is about
# 20 MB across ~530 files, and a single push-files call fails
# with HTTP 413. Split the manifest into batches of at most
# 90 files / 1.7 MB each (same limits as RonPom), keeping the
# manifest order: index + data first, then team pages, then
# player pages. Each batch is pushed and recorded separately,
# so a timeout mid-push leaves an exact record of what landed.
# Ron's approval tap is still required for every batch.
BATCH_DIR=$(mktemp -d /tmp/nba-push-batches.XXXXXX)
N_BATCHES=$(python3 - "$BATCH_DIR" <<'PYEOF'
import sys
from pathlib import Path
base = Path('/home/hatch/workspace/nba-ratings')
manifest = Path('/home/hatch/workspace/nba-ratings-push-manifest.bin').read_bytes()
paths = [p for p in manifest.decode('utf-8').split('\0') if p]
batch_dir = Path(sys.argv[1])
batches, cur, size = [], [], 0
for p in paths:
    f = base / p
    sz = f.stat().st_size if f.exists() else 0
    if cur and (len(cur) >= 90 or size + sz > 1_700_000):
        batches.append(cur)
        cur, size = [], 0
    cur.append(p)
    size += sz
if cur:
    batches.append(cur)
for i, b in enumerate(batches, 1):
    (batch_dir / f'batch-{i:02d}.bin').write_bytes(
        '\0'.join(b).encode('utf-8') + b'\0')
print(len(batches))
PYEOF
)
echo "pushing $N_BATCHES batches (index+data first, then teams, then players)"

# Sync-base check: the branch head must match the last sync
# record entry, or someone else pushed since our last run.
# If it moved, stop and let a human reconcile; never push
# blind over an unknown head.
SYNC_RECORD=/home/hatch/workspace/nba-ratings.muse-github-snapshot-sync.json
LAST_SHA=$(python3 -c "import json; print(json.load(open('$SYNC_RECORD'))[-1]['commit_sha'])")
LIVE_SHA=$(/opt/hatch/bin/github call-read-tool --name list_commits --arguments-json '{"owner":"RD3-LIL","repo":"nba-ratings","branch":"main","perPage":1}' 2>/dev/null | python3 -c "import sys, json; d = json.load(sys.stdin); print(json.loads(d['result']['content'][0]['text'])[0]['sha'])")
if [ "$LIVE_SHA" != "$LAST_SHA" ]; then
  echo "branch head moved ($LAST_SHA -> $LIVE_SHA), stopping without pushing"
  return 1
fi

for i in $(seq 1 "$N_BATCHES"); do
  BATCH_FILE=$(printf '%s/batch-%02d.bin' "$BATCH_DIR" "$i")
  BATCH_N=$(python3 -c "import sys; print(len([p for p in open(sys.argv[1], 'rb').read().decode('utf-8').split(chr(0)) if p]))" "$BATCH_FILE")
  echo "batch $i/$N_BATCHES: $BATCH_N files"
  PUSH_OUT=$(/opt/hatch/bin/github push-files --owner RD3-LIL --repo nba-ratings --branch main \
    --message "Daily update: $GAMES_AFTER games (run $TODAY, batch $i/$N_BATCHES)" \
    --source-dir /home/hatch/workspace/nba-ratings \
    --paths-file "$BATCH_FILE" 2>&1) || {
    echo "batch $i/$N_BATCHES push failed or was not approved; files are rebuilt locally"
    echo "batches 1..$((i - 1)) are already on the branch and recorded; re-run to push the rest"
    echo "$PUSH_OUT"
    return 1
  }
  NEW_SHA=$(echo "$PUSH_OUT" | python3 -c "import sys, json; d = json.load(sys.stdin); print(json.loads(d['result']['content'][0]['text'])['object']['sha'])" 2>/dev/null)
  if [ -z "$NEW_SHA" ]; then
    echo "batch $i/$N_BATCHES push output did not include a commit SHA; sync record NOT updated for this batch"
    echo "$PUSH_OUT"
    return 1
  fi
  # Record this batch's SHA before the next batch runs, so a
  # later timeout leaves an exact record of what landed.
  BATCH_MANIFEST="$BATCH_FILE" python3 - "$NEW_SHA" <<'PYEOF'
import json, os, sys, uuid
from pathlib import Path
rec_path = '/home/hatch/workspace/nba-ratings.muse-github-snapshot-sync.json'
records = json.load(open(rec_path))
# Paths come from the batch manifest just pushed, not a
# hardcoded list, so the record matches the commit exactly.
manifest = Path(os.environ['BATCH_MANIFEST']).read_bytes()
paths = [p for p in manifest.decode('utf-8').split('\0') if p]
records.append({
    'owner': 'RD3-LIL', 'repo': 'nba-ratings', 'branch': 'main',
    'source_dir': '/home/hatch/workspace/nba-ratings',
    'commit_sha': sys.argv[1],
    'paths': paths,
})
tmp = rec_path + '.tmp-' + uuid.uuid4().hex[:8]
with open(tmp, 'w') as f:
    json.dump(records, f, indent=2)
os.replace(tmp, rec_path)
print(f'sync record updated, head {sys.argv[1][:8]}')
PYEOF
done
rm -rf "$BATCH_DIR"
echo "pushed daily update in $N_BATCHES batches ($GAMES_AFTER games, run $TODAY)"
  return 0

}


export TZ=America/Chicago
TODAY=$(date +%Y%m%d)
START=$(date -d "$TODAY -3 days" +%Y%m%d)
echo "$(date -Iseconds) daily update: window $START..$TODAY"

GAMES_BEFORE=0
if [ -f data/games_2026_27.json ]; then
  GAMES_BEFORE=$(python3 -c "import json; print(len(json.load(open('data/games_2026_27.json'))))")
fi

# Clear the window's cached scoreboards and done_dates so the
# fetch re-pulls those dates fresh. Also delete the raw summary
# files for the window's events, so the box scores are re-fetched
# too (a cached summary would otherwise be reused and a late
# box-score correction would never land). Parsed files for the
# window are rewritten by the fetch, since the dates leave
# done_dates.
python3 - "$START" "$TODAY" <<'PYEOF'
import json, sys
from datetime import date, timedelta
from pathlib import Path
start = date(int(sys.argv[1][:4]), int(sys.argv[1][4:6]), int(sys.argv[1][6:8]))
end = date(int(sys.argv[2][:4]), int(sys.argv[2][4:6]), int(sys.argv[2][6:8]))
days = []
d = start
while d <= end:
    days.append(d.strftime('%Y%m%d'))
    d += timedelta(days=1)
for ds in days:
    p = Path(f'data/raw/scoreboard/2026-27/{ds}.json')
    if p.exists():
        p.unlink()
        print(f'  cleared cached scoreboard {ds}')
# Raw summaries for events in the window (from the games file,
# which is the pre-fetch snapshot; pre-game events have no
# summary file and are skipped silently).
games_path = Path('data/games_2026_27.json')
n_sum = 0
if games_path.exists():
    games = json.loads(games_path.read_text())
    for g in games:
        if g["date"] in days:
            sp = Path(f"data/raw/summary/{g['event_id']}.json")
            if sp.exists():
                sp.unlink()
                n_sum += 1
print(f'  cleared {n_sum} cached summaries in window')
state_path = Path('data/fetch_state.json')
state = json.loads(state_path.read_text())
sstate = state.get('season_2026-27', {})
done = set(sstate.get('done_dates', []))
removed = sorted(set(days) & done)
sstate['done_dates'] = sorted(done - set(days))
state['season_2026-27'] = sstate
state_path.write_text(json.dumps(state, indent=2))
print(f'  removed {len(removed)} dates from done_dates: {removed}')
PYEOF
# The heredoc terminator above must stand alone on its line, so
# the guard is a $? check, not "PYEOF || ...". A corrupt
# fetch_state.json used to make this step raise and the script
# carry on, skipping already-done dates and exiting 0 with
# "no new games" while updating nothing.
if [ "$?" -ne 0 ]; then
  echo "failed to clear scoreboards / fetch state, stopping: fetch_state.json may be corrupt, fix it before re-running"
  exit 1
fi

# Rosters weekly: if the roster file is older than 7 days, clear
# the raw roster cache and re-pull. A roster change (a debut, a
# mid-season signing, a corrected experience value) forces a
# rebuild even with no new games, so the hash is compared below.
ROSTER_HASH_BEFORE=""
if [ -f data/rosters_2026_27.json ]; then
  ROSTER_HASH_BEFORE=$(sha256sum data/rosters_2026_27.json | cut -d' ' -f1)
fi
ROSTERS_CHANGED=0
if [ ! -f data/rosters_2026_27.json ] || [ -n "$(find data/rosters_2026_27.json -mtime +7 -print 2>/dev/null)" ]; then
  echo "rosters older than 7 days (or missing), re-fetching"
  rm -f data/raw/roster/*.json
  python3 fetch_rosters.py || {
    echo "roster fetch failed, stopping (rosters feed is_rookie/age/height/weight)"
    exit 1
  }
  ROSTER_HASH_AFTER=$(sha256sum data/rosters_2026_27.json | cut -d' ' -f1)
  if [ "$ROSTER_HASH_AFTER" != "$ROSTER_HASH_BEFORE" ]; then
    ROSTERS_CHANGED=1
    echo "rosters changed, rebuild will run even with no new games"
  fi
fi

# Salaries every 3 days (was 7 days before Nov 23, 2026, so
# salaries refresh on the same cadence as games): same pattern
# as rosters, but best effort, not fatal. Salaries are display
# only on the team pages and team_needs.py builds cleanly
# without them (every salary field null), so a blocked
# Basketball-Reference fetch must not stop the daily game
# update. fetch_salaries.py reuses its raw cache when it is
# under 3 days old, so this is cheap on a daily run.
SALARY_HASH_BEFORE=""
if [ -f data/salaries_2026_27.json ]; then
  SALARY_HASH_BEFORE=$(sha256sum data/salaries_2026_27.json | cut -d' ' -f1)
fi
SALARIES_CHANGED=0
if [ ! -f data/salaries_2026_27.json ] || [ -n "$(find data/salaries_2026_27.json -mtime +3 -print 2>/dev/null)" ]; then
  echo "salaries older than 3 days (or missing), re-fetching"
  python3 fetch_salaries.py || {
    echo "salary fetch failed, continuing without fresh salaries (display only)"
  }
  if [ -f data/salaries_2026_27.json ]; then
    SALARY_HASH_AFTER=$(sha256sum data/salaries_2026_27.json | cut -d' ' -f1)
    if [ "$SALARY_HASH_AFTER" != "$SALARY_HASH_BEFORE" ]; then
      SALARIES_CHANGED=1
      echo "salaries changed, rebuild will run even with no new games"
    fi
  fi
fi

# Fetch failures are logged, not fatal, to fetch_nba.py, so a
# partial fetch would otherwise rebuild and push a partial day.
# Record the failure count before the fetch and stop if it grew.
FAILURES_BEFORE=0
if [ -f data/fetch_failures.jsonl ]; then
  FAILURES_BEFORE=$(wc -l < data/fetch_failures.jsonl)
fi

python3 fetch_nba.py --season 2026-27 --start "$START" --end "$TODAY" || {
  echo "fetch failed, stopping (state is checkpointed, retry tomorrow)"
  exit 1
}

FAILURES_AFTER=0
if [ -f data/fetch_failures.jsonl ]; then
  FAILURES_AFTER=$(wc -l < data/fetch_failures.jsonl)
fi
if [ "$FAILURES_AFTER" -gt "$FAILURES_BEFORE" ]; then
  echo "fetch had $((FAILURES_AFTER - FAILURES_BEFORE)) new failure(s) (see data/fetch_failures.jsonl), stopping before rebuild"
  exit 1
fi

GAMES_AFTER=$(python3 -c "import json; print(len(json.load(open('data/games_2026_27.json'))))")
echo "games: $GAMES_BEFORE -> $GAMES_AFTER"
# Shrink guard: fetch_nba.py rebuilds the games file from
# data/parsed/. On a cold Actions cache with no bootstrap,
# parsed/ is empty and a 3-day fetch would rebuild a 3-day
# games file over the full season. Never rebuild or push a
# shrunken season; fail loudly so the bootstrap gets fixed.
if [ "$GAMES_AFTER" -lt "$GAMES_BEFORE" ]; then
  echo "ERROR: games file shrank ($GAMES_BEFORE -> $GAMES_AFTER), stopping before rebuild and push (cold cache without bootstrap?)"
  exit 1
fi
# Stale-site guard: the no-new-games shortcut below only
# refreshes predictions/history/live, so it must never run when
# the checked-out pages predate the current builders or data.
# First Actions run is exactly that case: bootstrap rewrites the
# games file before GAMES_BEFORE is read, so counts match while
# index.html is still the old build. Disclaimer footer plus the
# games-count stamp are the markers; either missing forces the
# full rebuild below.
SITE_STALE=0
if ! grep -q "Disclaimer:" index.html 2>/dev/null || ! grep -q "($GAMES_AFTER games)" index.html 2>/dev/null; then
  SITE_STALE=1
  echo "site pages are stale (old build or games stamp mismatch), forcing full rebuild"
fi
if [ "$GAMES_AFTER" -eq "$GAMES_BEFORE" ] && [ "$ROSTERS_CHANGED" -eq 0 ] && [ "$SALARIES_CHANGED" -eq 0 ] && [ "$SITE_STALE" -eq 0 ]; then
  echo "no new games, no roster change, and no salary change; refreshing predictions only"
  python3 score_predictions.py || exit 1
  python3 track_signals.py || exit 1
  python3 predict.py || exit 1
  python3 predict.py --check || exit 1
  python3 snapshot_ratings.py || exit 1
  # Live fallback and History follow the newest scored rows.
  python3 -c "import build_page as bp; bp.DATA_THROUGH = bp.data_through(); bp.write_history(); bp.write_live()" || exit 1
  push_changes
  exit $?
fi

python3 player_profiles.py --season 2026-27 || exit 1
python3 not_played.py || exit 1
python3 team_ratings.py || exit 1
python3 player_eval.py || exit 1
python3 sharp_rating.py || exit 1
python3 gm_board.py || exit 1
python3 team_needs.py || exit 1
python3 buck.py || exit 1
# Validator gate: stops the run (and the push) on a regression.
# validate_rpr_v11.py exits 1 if a gate fails.
python3 validate_rpr_v11.py || {
  echo "RPR validation failed, stopping before site build and push"
  exit 1
}
python3 generate_run_summary.py || exit 1
# Daily ratings snapshot for History, before the page build so
# today is on the page. Idempotent per Chicago date.
python3 snapshot_ratings.py || exit 1
python3 build_page.py || exit 1
python3 build_player_pages.py || exit 1
python3 build_distributions.py || exit 1
# Predictions (Phase 2): score finished forward predictions first
# so the page shows the current forward record, then snapshot the
# upcoming slate and rebuild predictions.html. The check is the
# validator gate for the predictions page and backtest sample.
python3 score_predictions.py || exit 1
# Betting signals (Phase 4): grade locked signals forward from
# Playbook grabs. No grabs yet is a clean header-only run; the
# collector itself runs on the betting cadence in Phase 5, not
# here, so this script never spends provider budget.
python3 track_signals.py || exit 1
python3 predict.py || exit 1
python3 predict.py --check || exit 1
# Live page (Phase 3) and History are written by build_page.py
# above, but scoring runs after it: rewrite both so History
# shows the finals scored in this run, not yesterday's.
python3 -c "import build_page as bp; bp.DATA_THROUGH = bp.data_through(); bp.write_history(); bp.write_live()" || exit 1

push_changes
exit $?

