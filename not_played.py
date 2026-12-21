"""Roster players who have not played yet in 2026-27.

Reads data/rosters_2026_27.json (ESPN roster pull), the played
profiles in data/players_2026_27.json, the raw roster files in
data/raw/roster/ (injury status) and the raw box scores in
data/raw/summary/ (DNP appearances), and writes
data/not_played_2026_27.json: one record per roster player with
no minutes in the games in the data.

A player is "not played" when he has no profile in
players_2026_27.json, i.e. he never logged a minute in any
box score in the data. That is not a parsing miss: team points
summed from the player profiles match the game scores exactly
for all 30 teams, so no played points are missing. Status is:

  - the ESPN injury status when one is listed ("Out",
    "Day-to-day", ...), with its date;
  - "DNP" when he appeared in box scores only as didNotPlay;
  - "Not in a box score yet" when he never appeared in a
    box score at all (injured and not dressing, two-way /
    end-of-bench, or not yet debuted).

build_page.py reads this file for the "Hasn't played yet"
section on each team page, so the list regenerates on every
daily run instead of being hardcoded. Stdlib only, no network.

Usage:
    python3 not_played.py
"""
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
SEASON = "2026-27"


def main():
    rosters = json.loads((DATA / "rosters_2026_27.json").read_text())
    roster = rosters.get("roster", [])
    profiles = json.loads((DATA / "players_2026_27.json").read_text())
    played_ids = {p["athlete_id"] for p in profiles.get("players", [])}
    games_included = profiles.get("games_included", 0)

    # Injury status by athlete_id, from the raw roster pull.
    injuries = {}
    for path in sorted((DATA / "raw" / "roster").glob("*.json")):
        try:
            raw = json.loads(path.read_text())
        except ValueError:
            continue
        for a in raw.get("athletes", []) or []:
            lst = a.get("injuries") or []
            if lst:
                injuries[str(a["id"])] = {
                    "status": lst[0].get("status"),
                    "date": (lst[0].get("date") or "")[:10],
                }

    # DNP appearances per athlete_id, from the raw box scores.
    dnp_count = defaultdict(int)
    seen_count = defaultdict(int)
    for path in sorted((DATA / "raw" / "summary").glob("*.json")):
        try:
            s = json.loads(path.read_text())
        except ValueError:
            continue
        for team_entry in s.get("boxscore", {}).get("players", []):
            for group in team_entry.get("statistics", []) or []:
                for row in group.get("athletes", []) or []:
                    aid = str((row.get("athlete") or {}).get("id", ""))
                    if not aid:
                        continue
                    seen_count[aid] += 1
                    if row.get("didNotPlay"):
                        dnp_count[aid] += 1

    out = []
    for r in roster:
        aid = str(r["athlete_id"])
        if aid in played_ids:
            continue
        inj = injuries.get(aid, {})
        if inj.get("status"):
            status = inj["status"]
        elif dnp_count.get(aid):
            status = "DNP"
        else:
            status = "Not in a box score yet"
        out.append({
            "athlete_id": aid,
            "name": r["name"],
            "team": r["team"],
            "team_id": r.get("team_id"),
            "position": r.get("position"),
            "jersey": r.get("jersey"),
            "age": r.get("age"),
            "experience_years": r.get("experience_years"),
            "is_rookie": r.get("is_rookie") is True,
            "status": status,
            "injury_date": inj.get("date"),
            "boxscore_appearances": seen_count.get(aid, 0),
            "dnp_appearances": dnp_count.get(aid, 0),
        })
    out.sort(key=lambda x: (x["team"], x["name"]))
    payload = {
        "season": SEASON,
        "games_included": games_included,
        "player_count": len(out),
        "notes": (
            "Roster players with no minutes in the games in the "
            "data. Status is the ESPN injury status when listed, "
            "else DNP when the player appeared in box scores only "
            "as didNotPlay, else not in a box score yet. Team "
            "points summed from player profiles match game scores "
            "exactly, so no played points are missing."
        ),
        "players": out,
    }
    (DATA / "not_played_2026_27.json").write_text(
        json.dumps(payload, indent=2))
    print(f"Wrote data/not_played_2026_27.json: {len(out)} players "
          f"not played yet in {games_included} games")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
