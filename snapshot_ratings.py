#!/usr/bin/env python3
"""Append today's team ratings snapshot for the History page.

Forward-only, starting at launch (Dec 21, 2026). One row per
team per snapshot date in data/ratings_snapshots_2026_27.csv:
snapshot_date (Chicago build date), data_through (last game
date in the ratings), rank, team, adj_o, adj_d, net, adj_t, gp.

Idempotent: if rows for today's snapshot_date already exist,
nothing is appended and the script exits 0, so re-running the
daily update the same day never duplicates or overwrites the
first snapshot of the day. There are no snapshots before
launch and no prior seasons; the History page says so plainly
instead of backfilling a past that was never recorded.
"""
import csv
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
OUT = DATA / "ratings_snapshots_2026_27.csv"
FIELDS = ["snapshot_date", "data_through", "rank", "team",
          "adj_o", "adj_d", "net", "adj_t", "gp"]


def main():
    today = datetime.now(ZoneInfo("America/Chicago")).strftime(
        "%Y-%m-%d")
    if OUT.exists():
        with open(OUT, newline="") as f:
            existing = list(csv.DictReader(f))
        if any(r["snapshot_date"] == today for r in existing):
            print(f"ratings snapshot for {today} already "
                  f"recorded, not appending")
            return 0
    doc = json.loads((DATA / "teams_2026_27.json").read_text())
    games = json.loads((DATA / "games_2026_27.json").read_text())
    played = [g for g in games
              if not (g["home_score"] == 0
                      and g["away_score"] == 0)
              and not g.get("stats_missing")]
    last = max(g["date"] for g in played) if played else ""
    through = (f"{last[:4]}-{last[4:6]}-{last[6:]}" if last
               else "")
    rows = []
    ranked = sorted(doc["teams"].items(),
                    key=lambda kv: kv[1]["net"], reverse=True)
    for i, (name, t) in enumerate(ranked, 1):
        rows.append({
            "snapshot_date": today,
            "data_through": through,
            "rank": i,
            "team": name,
            "adj_o": round(t["adj_o"], 2),
            "adj_d": round(t["adj_d"], 2),
            "net": round(t["net"], 2),
            "adj_t": round(t["adj_t"], 2),
            "gp": t["games"],
        })
    write_header = not OUT.exists()
    with open(OUT, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            w.writeheader()
        w.writerows(rows)
    print(f"ratings snapshot {today} (data through {through}): "
          f"{len(rows)} teams appended")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
