"""Player profiles from the raw ESPN summaries already on disk.

Reads data/raw/summary/{event_id}.json, which holds the full box
score per game, and aggregates per player, per season, per team.

What each raw summary carries, per team in boxscore.players:
  athlete id, displayName, shortName, jersey, position abbreviation,
  headshot URL, starter flag, didNotPlay flag, and a stats array in
  this order: MIN, PTS, FG, 3PT, FT, REB, AST, TO, STL, BLK, OREB,
  DREB, PF. FG / 3PT / FT are "made-attempted" strings.

What it does NOT carry: height, weight, experience. Those come
from the roster pull (fetch_rosters.py). When
data/rosters_2026_27.json exists, each profile gets
experience_years, is_rookie (experience.years == 0, first NBA
season), age, height_in, and weight_lbs from it, matched by
athlete_id, never by name alone. Until rosters land, those
fields are None / False and are not invented.

Season assignment comes from the parsed games on disk, never from
the raw header date (the header date is UTC and can be a day off):
  data/games_{season}.json (consolidated) and
  data/parsed/{season}/{YYYYMMDD}.json (per date).
A raw file whose event_id is in no parsed game is skipped and
counted as unmapped. That happens for a date the background pull
is still fetching: its summaries land before its parsed file is
written. Re-run after the pull finishes and those games appear.

Formulas (standard, documented here so they can be checked):
  FG%  = FGM / FGA
  3P%  = 3PM / 3PA
  FT%  = FTM / FTA
  eFG% = (FGM + 0.5 * 3PM) / FGA
  TS%  = PTS / (2 * (FGA + 0.44 * FTA))
  per game = total / GP
  per 40   = total / MIN * 40 (kept for comparability)
  per 36   = total / MIN * 36 (NBA standard)
Percentages are None when the denominator is zero, never 0 by
default, so a player with no attempts is not shown as a 0% shooter.

Ratings (added Nov 10, 2026, KenPom-style, from the same box scores):
  ORtg (approx) = 100 * PTS / possessions used, where possessions
      used = FGA + 0.44 * FTA + TO. This is the simplest form of
      Dean Oliver's offensive rating ("points produced divided by
      possessions used"). It gives no credit for assists and no
      adjustment for offensive rebounds, unlike KenPom's full
      formula, so it underrates playmakers. Labeled approx in the
      output. Anything over 110 is good, 120 excellent for a
      workhorse. Always read it with %Poss, as KenPom instructs.
  %Poss (usage) = Basketball-Reference usage formula:
      100 * (player poss used * (team MIN / 5))
          / (player MIN * team poss used)
      20% is average, 25% a go-to guy, 15% a limited role.
  %Min = player MIN / (team games x 48), the share of one roster
      spot's available minutes. NBA games are 48 minutes, not 40.
      Slightly high in overtime games.
  RPR = our own single-number rating, in the
      spirit of KenPom's kPOY but a different, documented formula
      (kPOY itself is proprietary and not published):
      (ORtg - 100) * poss used per game / 100
          + 0.5 * (AST - TO) per game
          + (STL + BLK) per game
          + 0.25 * REB per game
      Rough scale in v1: a star is about +6 to +10, an average rotation
      player about +1 to +3, below average about 0 or negative.
      (v1.2 recenters that scale, see below.)
      None when ORtg is None (no possessions used).

  RPR v1.2 (Nov 20, 2026; audit fix): the same formula, but the
  counting terms are now centered on the league average, so an
  average player scores about 0 instead of about +2.4. In v1.1
  the scoring term was centered (ORtg minus 100, league ORtg
  100.25) but the counting terms were not: 0.5*(AST-TO), STL+BLK
  and 0.25*REB per game are almost always positive, so only 8
  of 469 players had a negative RPR and the median was 2.2.
  A player was credited about 4.49 per 36 minutes just for
  playing at league-average counting rates. v1.2 removes that
  free credit. Each counting term is a per-36 rate minus the
  league-average per-36 rate for that term, scaled by the
  player's minutes per game over 36, so a player at league
  rates contributes 0 from that term at any minutes load, and
  a player above league rates contributes in proportion to how
  much he plays:
    scoring    = (ORtg_adj - league ORtg) * poss used per game / 100
    playmaking = (0.5*(AST36 - TO36) - play_center) * MPG / 36
    defense    = ((STL36 + BLK36) - defense_center) * MPG / 36
    rebounding = (0.25*REB36 - rebounding_center) * MPG / 36
  The centers are minutes-weighted league per-36 rates from
  this season's own profiles (on the Nov 20 run: play 0.88,
  defense 1.98, rebounding 1.63 per 36, total 4.49). They are
  league-wide, not position-specific, by design: a rebound or a
  block is worth the same whoever gets it, and position
  centering would erase the real difference between a center
  who rebounds and a guard who does not. The scoring center is
  the season league ORtg, not 100, so the two scales are never
  mixed: player ORtg lives on the player-possession scale
  (league 100.18 on the Nov 22 run, computed from this season,
  never a fixed 100.25), team efficiency lives on the team scale
  (league 111.08), and v1.2 only ever subtracts a player-scale
  average from a player-scale ORtg. Rough scale in v1.2: a star
  is about +3 to +7, an average rotation player about 0, below
  average negative; median -0.09, 257 of 469 negative on the
  Nov 20 run. The old values are kept in parallel as rpr_v1
  and rpr_v1_1, and ratings.rpr IS v1.2. RPR_value = RPR v1.2
  * GP / 82 is reported separately ("how much value delivered
  so far") and is never baked into the rating.

  RPR v1.3 (Nov 23, 2026; fresh-eyes audit fix): v1.2 with
  defense half-weighted (0.5, not 1.0), counting terms shrunk
  by total minutes (MIN / (MIN + 150)), a floor of GP 5 and
  50 total minutes in the rating itself, and OppAdj K = 150
  not 500. On the Nov 22 data (248 games, 476 players) this
  moves Wembanyama 7.76 to 5.23 with defense 27% of his RPR
  (was 46%), Dyson Daniels out of the top 10 to #22, Curry
  to #4, Shai 1.43 to 1.49, Durant 0.18 to 0.56, and floors
  Anthony Edwards (4 GP) and the 1-2 minute players, who now
  have no RPR instead of a per-36 extrapolation. Trae Young
  stays near 0 (-0.12): his playmaking (+1.67) is offset by
  genuinely poor scoring efficiency (ORtg_adj 95.4), which
  is the honest reading, not a bug. v1.2's split-half r was
  0.625, below v1.1's 0.691, while its team aggregation was
  0.729 vs 0.67: v1.2 was more honest at team level and less
  stable player to player, and the site now says so instead
  of calling v1.2 an unqualified improvement. The v1.2 and v1.3
  split-half and team aggregation numbers are published in
  data/validation.json by validate_rpr_v11.py, which computes
  both versions the same way this file does. The scoring center is
  the current season league ORtg (100.18 on the Nov 22 run,
  not the stale 100.25 quoted in older text). ratings.rpr
  IS v1.2; rpr_v13 is kept in parallel. Headline reverted to
  v1.2 on 28 Nov 2026 (defense full-weighted again, per Ron's
  26 Nov decision); v1.3 stays computed in parallel. TS% and 3P% are also shrunk
  toward league rates for display (TS% m = 170 scoring attempts,
  3P% m = 750 attempts): ts_pct_shrunk, fg3_pct_shrunk. The 3P%
  shrinkage is very strong early in the season (a player on
  about 80 attempts is shown about 90% league average), so the
  site shows the raw 3P% next to the shrunk one wherever it
  shows either. No
  black-box metric (EPM, LEBRON, BPM, tracking) enters v1.2.

DNP handling: a player with didNotPlay true, or with an empty stats
array, does not count as a game played and contributes nothing.

Stdlib only. No network calls. Reads data/raw/ only.

Usage:
    python3 player_profiles.py
        Writes data/players_2026_27.json (NBA, 2026-27 only),
        one file per season found in the parsed games on disk.
    python3 player_profiles.py --season 2026-27 --team Illinois
        Prints the Illinois profiles for that season.
    python3 player_profiles.py --season 2026-27 --player "Boakye"
        Prints matching players.
    python3 player_profiles.py --season 2026-27 --top pts_per_game --limit 10
        Prints the top 10 scorers (min 1 game; add --min-games 2 to
        require at least 2 games). Leaderboards have a minutes floor:
        a player must have played at least 40% of his team's minutes
        to qualify, so a two-minute cameo cannot top the ORtg list.
        Use --min-min-pct 0 to turn the floor off, or another number
        to change it.
    python3 player_profiles.py --season 2025-26 --out /tmp/p.json
        Writes only that season to the given path.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
RAW_DIR = DATA / "raw" / "summary"

STAT_NAMES = ["MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO",
              "STL", "BLK", "OREB", "DREB", "PF", "+/-"]  # NBA adds +/-; ignored, indexed by name

# RPR v1.1 shrinkage constants (see module docstring for how they
# were chosen). K_ORtg = 200 possessions used; TS% m = 170 scoring
# attempts; 3P% m = 750 attempts (reliability 0.7, report section 2.0).
# RPR v1.3 (Nov 23, 2026; fresh-eyes audit fix): K_OPP_ADJ is 150,
# not 500. K = 500 was calibrated for a full season, but in
# November a player has faced only about 100-230 possessions, so
# the adjustment was crushed to mean |OppAdj| 0.11, a decoration.
# K = 150 is the November recalibration; re-check it at mid-season
# when possessions faced pass 500. The defense term is also
# half-weighted (0.5, not 1.0) in v1.3: STL+BLK is the noisiest
# counting term, steals reward gambling and blocks are only a
# rim-protection proxy, and at full weight it was 46% of
# Wembanyama's RPR and put Dyson Daniels 9th on steals alone.
# Counting terms are shrunk by total minutes,
# shrink = MIN / (MIN + 150), so a 2-minute cameo contributes
# almost nothing. RPR itself has a floor: GP < 5 or MIN < 50
# gives no RPR at all (None, not 0), so Lawson Lovering's
# 1 block in 2 minutes no longer ranks #108.
RPR_V11_K_ORTG = 200.0
RPR_V13_K_OPP_ADJ = 150.0
RPR_V11_K_OPP_ADJ = RPR_V13_K_OPP_ADJ  # old name, same value now
RPR_V11_M_TS = 170.0
RPR_V11_M_FG3 = 750.0
RPR_V13_DEF_WEIGHT = 0.5
RPR_V13_COUNT_SHRINK_MIN = 150.0
RPR_MIN_GP = 5
RPR_MIN_MIN = 50

# Totals fields, in the order they are stored on a profile.
TOTAL_FIELDS = ["gp", "gs", "min", "pts", "fgm", "fga", "fg3m", "fg3a",
                "ftm", "fta", "reb", "oreb", "dreb", "ast", "to",
                "stl", "blk", "pf"]


def _parse_int(value):
    """Parse an int from a string like '29' or an int. None on failure."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _parse_made_attempted(value):
    """Parse 'made-attempted' like '9-13' into (made, attempted)."""
    if not value or not isinstance(value, str) or "-" not in value:
        return (0, 0)
    made, _, att = value.partition("-")
    m = _parse_int(made)
    a = _parse_int(att)
    return (m if m is not None else 0, a if a is not None else 0)


def _pct(made, att):
    """A shooting percentage, or None when there were no attempts."""
    if not att:
        return None
    return made / att


def possessions_used(totals):
    """Possessions a player used: shots, free-throw trips, turnovers."""
    return totals["fga"] + 0.44 * totals["fta"] + totals["to"]


def compute_ortg(totals):
    """Simplified ORtg: points per 100 possessions used.

    No assist credit and no offensive-rebound adjustment, unlike
    KenPom's full Dean Oliver formula, so it underrates
    playmakers. None when the player used no possessions.
    """
    poss = possessions_used(totals)
    if not poss:
        return None
    return 100 * totals["pts"] / poss


def compute_usage(totals, team):
    """%Poss (usage), Basketball-Reference formula.

    team is {"fga", "fta", "to", "min"} for the player's team and
    season, from the parsed games (shots/turnovers) and the player
    minutes in this file. None when a denominator is zero.
    """
    player_poss = possessions_used(totals)
    team_poss = team["fga"] + 0.44 * team["fta"] + team["to"]
    if not player_poss or not team_poss:
        return None
    if not totals["min"] or not team["min"]:
        return None
    return 100 * (player_poss * (team["min"] / 5)) / (
        totals["min"] * team_poss)


def compute_rpr(ortg, poss_used_per_game, per_game):
    """RPR: our own single-number player rating.

    (ORtg - 100) * possessions used per game / 100
        + 0.5 * (AST - TO) per game
        + (STL + BLK) per game
        + 0.25 * REB per game
    Baseline ORtg 100 is about average. None when ORtg is None,
    except for a player who used zero possessions per game:
    then the scoring term is exactly 0 whatever ORtg would be,
    so the rating is just the counting terms (Nov 22, 2026 fix
    for the six 1-2 minute, 0-point players whose RPR showed
    as "-" because ORtg is undefined with no possessions used).
    This is NOT KenPom's kPOY; that formula is proprietary.
    v1 passes the raw ORtg; v1.1 passes ORtg_adj (shrunk and
    opponent-adjusted). The formula itself is unchanged.
    """
    if ortg is None:
        if poss_used_per_game:
            return None
        return (0.5 * (per_game["ast"] - per_game["to"])
                + (per_game["stl"] + per_game["blk"])
                + 0.25 * per_game["reb"])
    return ((ortg - 100) * poss_used_per_game / 100
            + 0.5 * (per_game["ast"] - per_game["to"])
            + (per_game["stl"] + per_game["blk"])
            + 0.25 * per_game["reb"])


def compute_rpr_v12(ortg_adj, league_ortg, poss_used_per_game,
                    per_36, mpg, centers):
    """RPR v1.2: the v1.1 formula with the counting terms centered.

    Scoring is centered on the season league ORtg (player scale,
    not 100 and not the team-scale 111.08). Each counting term
    is a per-36 rate minus the league-average per-36 rate for
    that term, scaled by MPG / 36, so a league-average player
    contributes about 0 from every term at any minutes load.
    centers is {"play_per36", "defense_per36",
    "rebounding_per36"} (minutes-weighted league per-36 rates).
    Returns (rpr, components dict) or (None, None) when ORtg is
    None. The weights (0.5, 1, 0.25) are unchanged from v1: the
    fix is centering, not re-weighting, so no weight was fitted
    to make the leaderboard look right. Exception (Nov 22, 2026):
    a player who used zero possessions per game has scoring 0
    exactly, so RPR is the centered counting terms alone and
    ORtg itself stays None (no efficiency was observed, so none
    is invented); that fixes the six 1-2 minute, 0-point players
    whose RPR showed as "-".
    """
    if ortg_adj is None and poss_used_per_game:
        return None, None
    scale = mpg / 36.0 if mpg else 0.0
    components = {
        "scoring": (((ortg_adj - league_ortg) * poss_used_per_game
                     / 100.0) if ortg_adj is not None else 0.0),
        "playmaking": (0.5 * (per_36["ast"] - per_36["to"])
                       - centers["play_per36"]) * scale,
        "defense": ((per_36["stl"] + per_36["blk"])
                    - centers["defense_per36"]) * scale,
        "rebounding": (0.25 * per_36["reb"]
                       - centers["rebounding_per36"]) * scale,
    }
    return sum(components.values()), components


def compute_rpr_v13(ortg_adj, league_ortg, poss_used_per_game,
                    per_36, mpg, centers, total_min=0, gp=0):
    """RPR v1.3 (Nov 23, 2026): v1.2 with three audit fixes.

    1. Defense half-weighted: the defense term is
       0.5 * ((STL36 + BLK36) - defense_center) * MPG / 36,
       not full weight. STL+BLK is the noisiest counting term
       and at full weight it dominated the rating.
    2. Counting terms shrunk by minutes: playmaking, defense
       and rebounding are each multiplied by
       total_min / (total_min + 150), so a rate built on a
       handful of minutes contributes almost nothing. Scoring
       is not shrunk again here: it is already shrunk through
       ORtg_adj (K = 200 possessions used).
    3. Minutes floor in the rating itself: GP < 5 or total
       minutes < 50 returns (None, None). No RPR is shown for
       those players, instead of a per-36 extrapolation from
       1-2 minutes. A player who used zero possessions per
       game still gets scoring 0 and the (shrunk) counting
       terms alone, as in v1.2, provided he clears the floor.
    Returns (rpr, components dict) with components summing
    exactly to rpr, or (None, None) under the floor / with no
    ORtg and possessions used.
    """
    if gp < RPR_MIN_GP or total_min < RPR_MIN_MIN:
        return None, None
    if ortg_adj is None and poss_used_per_game:
        return None, None
    scale = mpg / 36.0 if mpg else 0.0
    shrink = (total_min / (total_min + RPR_V13_COUNT_SHRINK_MIN)
              if total_min else 0.0)
    components = {
        "scoring": (((ortg_adj - league_ortg) * poss_used_per_game
                     / 100.0) if ortg_adj is not None else 0.0),
        "playmaking": (0.5 * (per_36["ast"] - per_36["to"])
                       - centers["play_per36"]) * scale * shrink,
        "defense": (RPR_V13_DEF_WEIGHT
                    * ((per_36["stl"] + per_36["blk"])
                       - centers["defense_per36"])) * scale * shrink,
        "rebounding": (0.25 * per_36["reb"]
                       - centers["rebounding_per36"]) * scale * shrink,
    }
    return sum(components.values()), components


def _game_possessions(game):
    """Possessions in a parsed game, mean of both sides.

    Same definition as team_ratings.possessions: FGA - ORB + TOV
    + 0.44 * FTA. None when the stats are missing or zero.
    """
    poss = []
    for side in ("home", "away"):
        stats = (game or {}).get(f"{side}_stats") or {}
        try:
            p = (stats["fga"] - stats["orb"] + stats["tov"]
                 + 0.44 * stats["fta"])
        except (KeyError, TypeError):
            return None
        poss.append(p)
    if not poss or min(poss) <= 0:
        return None
    return sum(poss) / len(poss)


def _shrink_rate(makes, attempts, league_rate, m):
    """(makes + m * league_rate) / (attempts + m), or None."""
    if not attempts:
        return None
    return (makes + m * league_rate) / (attempts + m)


def load_roster_map(data_dir=DATA):
    """athlete_id -> roster record, or {} if rosters not pulled yet.

    Matched by athlete_id only: players can change teams
    mid-season (e.g. Carson Cooper), so a roster's team
    name must never override the team a player played for
    in the box scores.
    A player on no current roster (waived, etc.) gets no record
    and keeps experience_years None / is_rookie False.
    """
    path = Path(data_dir) / "rosters_2026_27.json"
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text())
    except ValueError:
        return {}
    return {str(r["athlete_id"]): r
            for r in payload.get("roster", []) or []
            if r.get("athlete_id")}


def load_game_map(data_dir=DATA):
    """event_id -> parsed game record, from consolidated and per-date files.

    Both sources are read so a season still being pulled (parsed per
    date, no consolidated file yet) maps its finished dates too.
    """
    game_map = {}
    files = sorted(data_dir.glob("games_*.json"))
    for parsed_dir in sorted((data_dir / "parsed").glob("*")):
        if parsed_dir.is_dir():
            files.extend(sorted(parsed_dir.glob("*.json")))
    for path in files:
        try:
            games = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(games, list):
            continue
        for game in games:
            event_id = str(game.get("event_id", ""))
            if event_id and event_id not in game_map:
                game_map[event_id] = game
    return game_map


def _blank_totals():
    return {field: 0 for field in TOTAL_FIELDS}


def aggregate_players(data_dir=DATA, season_filter=None):
    """Aggregate raw summaries into per-player, per-season profiles.

    Returns (profiles_by_season, report) where profiles_by_season is
    {season: [profile, ...]} sorted by total points descending, and
    report is a dict of counts for logging and verification.
    """
    game_map = load_game_map(data_dir)
    raw_dir = Path(data_dir) / "raw" / "summary"
    raw_files = sorted(raw_dir.glob("*.json")) if raw_dir.is_dir() else []

    report = {
        "raw_files": len(raw_files),
        "failed_json": 0,
        "unmapped_events": 0,
        "games_included": {},
        "players_skipped_dnp": 0,
        "player_rows": 0,
        "multi_team_athlete_ids": [],
    }
    # (athlete_id, season, team_id) -> working totals + identity
    working = {}
    # athlete_id -> set of (season, team_id), to flag mid-season moves
    teams_by_athlete = {}
    # RPR v1.1 opponent exposure: (athlete_id, season, team_id) ->
    # [(opponent team name, possessions faced in that game)].
    # Possessions faced = game possessions * (player minutes /
    # team minutes in that game). Filled during the raw loop below.
    exposure = {}

    for raw_path in raw_files:
        event_id = raw_path.stem
        try:
            summary = json.loads(raw_path.read_text())
        except (OSError, ValueError):
            # The background pull may be mid-write on this file.
            report["failed_json"] += 1
            continue
        game = game_map.get(event_id)
        if game is None:
            report["unmapped_events"] += 1
            continue
        season = game.get("season")
        if season_filter and season != season_filter:
            continue
        if season is None:
            report["unmapped_events"] += 1
            continue
        report["games_included"][season] = (
            report["games_included"].get(season, 0) + 1)

        players = summary.get("boxscore", {}).get("players", []) or []
        game_poss = _game_possessions(game)
        for team_entry in players:
            team = team_entry.get("team", {}) or {}
            team_id = str(team.get("id", ""))
            team_name = team.get("displayName", "")
            # Opponent for this game, and this team's total minutes
            # in it, for the v1.1 opponent-exposure tracking.
            opp_name = None
            for other in players:
                if other is not team_entry:
                    opp_name = ((other.get("team", {}) or {})
                                .get("displayName", ""))
                    break
            team_min_game = 0
            for _g in team_entry.get("statistics", []) or []:
                _names = _g.get("names", []) or STAT_NAMES
                _idx = {n: i for i, n in enumerate(_names)}
                for _row in _g.get("athletes", []) or []:
                    if _row.get("didNotPlay") or not _row.get("stats"):
                        continue
                    _i = _idx.get("MIN")
                    if _i is not None and _i < len(_row["stats"]):
                        team_min_game += _parse_int(_row["stats"][_i]) or 0
            for group in team_entry.get("statistics", []) or []:
                names = group.get("names", []) or STAT_NAMES
                idx = {name: i for i, name in enumerate(names)}
                for athlete_row in group.get("athletes", []) or []:
                    if athlete_row.get("didNotPlay"):
                        report["players_skipped_dnp"] += 1
                        continue
                    stats = athlete_row.get("stats") or []
                    if not stats:
                        report["players_skipped_dnp"] += 1
                        continue
                    athlete = athlete_row.get("athlete", {}) or {}
                    athlete_id = str(athlete.get("id", ""))
                    if not athlete_id:
                        continue
                    key = (athlete_id, season, team_id)
                    if key not in working:
                        working[key] = {
                            "athlete_id": athlete_id,
                            "name": athlete.get("displayName", ""),
                            "short_name": athlete.get("shortName", ""),
                            "team": team_name,
                            "team_id": team_id,
                            "season": season,
                            "jersey": athlete.get("jersey", ""),
                            "position": (athlete.get("position", {}) or {}
                                         ).get("abbreviation", ""),
                            "headshot": (athlete.get("headshot", {}) or {}
                                         ).get("href", ""),
                            "totals": _blank_totals(),
                        }
                    totals = working[key]["totals"]
                    totals["gp"] += 1
                    if athlete_row.get("starter"):
                        totals["gs"] += 1
                    minutes = _parse_int(stats[idx["MIN"]]) \
                        if "MIN" in idx and idx["MIN"] < len(stats) else None
                    totals["min"] += minutes if minutes is not None else 0
                    totals["pts"] += _parse_int(stats[idx["PTS"]]) or 0 \
                        if "PTS" in idx and idx["PTS"] < len(stats) else 0
                    fgm, fga = _parse_made_attempted(
                        stats[idx["FG"]] if "FG" in idx
                        and idx["FG"] < len(stats) else "")
                    totals["fgm"] += fgm
                    totals["fga"] += fga
                    tpm, tpa = _parse_made_attempted(
                        stats[idx["3PT"]] if "3PT" in idx
                        and idx["3PT"] < len(stats) else "")
                    totals["fg3m"] += tpm
                    totals["fg3a"] += tpa
                    ftm, fta = _parse_made_attempted(
                        stats[idx["FT"]] if "FT" in idx
                        and idx["FT"] < len(stats) else "")
                    totals["ftm"] += ftm
                    totals["fta"] += fta
                    for name, field in (("REB", "reb"), ("OREB", "oreb"),
                                        ("DREB", "dreb"), ("AST", "ast"),
                                        ("TO", "to"), ("STL", "stl"),
                                        ("BLK", "blk"), ("PF", "pf")):
                        if name in idx and idx[name] < len(stats):
                            totals[field] += _parse_int(stats[idx[name]]) or 0
                    report["player_rows"] += 1
                    teams_by_athlete.setdefault(athlete_id, set()).add(
                        (season, team_id))
                    if (opp_name and game_poss and team_min_game
                            and minutes):
                        exposure.setdefault(key, []).append(
                            (opp_name,
                             game_poss * minutes / team_min_game))

    for athlete_id, teams in teams_by_athlete.items():
        seasons = {}
        for season, team_id in teams:
            seasons.setdefault(season, set()).add(team_id)
        for season, team_ids in seasons.items():
            if len(team_ids) > 1:
                report["multi_team_athlete_ids"].append(
                    {"athlete_id": athlete_id, "season": season,
                     "team_ids": sorted(team_ids)})

    profiles_by_season = {}
    for (athlete_id, season, team_id), entry in working.items():
        totals = entry["totals"]
        gp = totals["gp"]
        minutes = totals["min"]
        profile = dict(entry)
        profile["totals"] = totals
        profile["per_game"] = {
            field: (totals[field] / gp if gp else 0.0)
            for field in ("min", "pts", "reb", "oreb", "dreb", "ast",
                          "to", "stl", "blk", "pf")
        }
        profile["per_40"] = {
            field: (totals[field] / minutes * 40 if minutes else 0.0)
            for field in ("pts", "reb", "oreb", "dreb", "ast",
                          "to", "stl", "blk", "pf")
        }
        profile["per_36"] = {
            field: (totals[field] / minutes * 36 if minutes else 0.0)
            for field in ("pts", "reb", "oreb", "dreb", "ast",
                          "to", "stl", "blk", "pf")
        }
        profile["shooting"] = {
            "fg_pct": _pct(totals["fgm"], totals["fga"]),
            "fg3_pct": _pct(totals["fg3m"], totals["fg3a"]),
            "ft_pct": _pct(totals["ftm"], totals["fta"]),
            "efg_pct": ((totals["fgm"] + 0.5 * totals["fg3m"])
                        / totals["fga"] if totals["fga"] else None),
            "ts_pct": (totals["pts"] / (2 * (totals["fga"]
                        + 0.44 * totals["fta"]))
                       if totals["fga"] + totals["fta"] else None),
        }
        profiles_by_season.setdefault(season, []).append(profile)

    # Team totals per (season, team) for usage and %Min. Shots and
    # turnovers come from the parsed games (deduplicated by event in
    # game_map); minutes come from the player totals themselves.
    # %Min is minutes played over minutes available to one roster
    # spot, games * 48. NBA games are 48 minutes, not 40: a
    # starter playing 30 minutes a game shows about 62%. It is
    # slightly high in overtime games, where a spot really has 53
    # minutes available, but that is under a point across a season.
    team_totals = {}
    for game in game_map.values():
        season = game.get("season")
        if season_filter and season != season_filter:
            continue
        if season is None:
            continue
        for side in ("home", "away"):
            name = game.get(side)
            if not name:
                continue
            stats = game.get(f"{side}_stats") or {}
            team = team_totals.setdefault(
                (season, name), {"fga": 0, "fta": 0, "to": 0, "min": 0,
                                 "games": 0})
            team["fga"] += stats.get("fga") or 0
            team["fta"] += stats.get("fta") or 0
            team["to"] += stats.get("tov") or 0
            team["games"] += 1
    for season, profiles in profiles_by_season.items():
        for profile in profiles:
            key = (season, profile["team"])
            team_totals.setdefault(key, {"fga": 0, "fta": 0, "to": 0,
                                         "min": 0, "games": 0})
            team_totals[key]["min"] += profile["totals"]["min"]
    # --- RPR v1.1 inputs: league priors and opponent AdjD. ---
    # League-average simple ORtg / TS% / 3P% per season, from the
    # profiles themselves (no prior season exists in this project).
    league_prior = {}
    for season, profiles in profiles_by_season.items():
        tot_pts = sum(p["totals"]["pts"] for p in profiles)
        tot_pu = sum(possessions_used(p["totals"]) for p in profiles)
        tot_tsa = sum(p["totals"]["fga"] + 0.44 * p["totals"]["fta"]
                      for p in profiles)
        tot_fg3m = sum(p["totals"]["fg3m"] for p in profiles)
        tot_fg3a = sum(p["totals"]["fg3a"] for p in profiles)
        league_prior[season] = {
            "ortg": (100 * tot_pts / tot_pu if tot_pu else 110.0),
            # Points per scoring attempt (TSA = FGA + 0.44*FTA);
            # TS% = (PTS / TSA) / 2.
            "ppa": (tot_pts / tot_tsa if tot_tsa else 1.0),
            "fg3_pct": (tot_fg3m / tot_fg3a if tot_fg3a else 0.35),
        }
    # RPR v1.2 league centers: minutes-weighted league per-36
    # rates per season, from the profiles themselves. A center is
    # the per-36 rate of a league-average minute played, so a
    # player at league rates contributes 0 from that term.
    league_centers = {}
    for season, profiles in profiles_by_season.items():
        tot_min = sum(p["totals"]["min"] for p in profiles)
        def _mw(field):
            return (sum(p["per_36"][field] * p["totals"]["min"]
                        for p in profiles) / tot_min) if tot_min else 0.0
        league_centers[season] = {
            "play_per36": 0.5 * (_mw("ast") - _mw("to")),
            "defense_per36": _mw("stl") + _mw("blk"),
            "rebounding_per36": 0.25 * _mw("reb"),
        }
    # Opponent AdjD from the same solve team_ratings.py runs
    # (damped Gauss-Seidel, prior weight 300 possessions, margin
    # cap 20, home court estimated from the data). If the solve
    # cannot run or does not converge, stop: a silent OppAdj = 0
    # fallback would ship a rating that claims an opponent
    # adjustment it never computed.
    adj_d_by_team = {}
    league_adj_d = None
    try:
        import team_ratings as _tr
        _games_path = Path(data_dir) / "games_2026_27.json"
        _games = json.loads(_games_path.read_text())
        _games = [g for g in _games
                  if not (g.get("home_score") == 0
                          and g.get("away_score") == 0)
                  and not g.get("stats_missing")]
        _hc = _tr.estimate_home_court(_games)
        _teams, _league_o, _league_t, _info = _tr.solve(
            _games, margin_cap=_tr.DEFAULT_MARGIN_CAP,
            home_court=_hc, return_info=True)
        if not _info.get("converged"):
            raise RuntimeError(
                f"team_ratings solve did not converge "
                f"({_info.get('iterations')} iterations)")
        adj_d_by_team = {n: t["adj_d"] for n, t in _teams.items()}
        if adj_d_by_team:
            league_adj_d = (sum(adj_d_by_team.values())
                            / len(adj_d_by_team))
    except Exception as exc:  # noqa: BLE001 - fail loudly, see above
        raise SystemExit(
            f"RPR: team_ratings solve unavailable ({exc}); "
            f"opponent adjustment cannot be computed, stopping "
            f"instead of shipping OppAdj = 0")

    roster_map = load_roster_map(data_dir)
    for season, profiles in profiles_by_season.items():
        prior = league_prior.get(season, {"ortg": 110.0, "ppa": 1.0,
                                          "fg3_pct": 0.35})
        for profile in profiles:
            totals = profile["totals"]
            team = team_totals.get((season, profile["team"]),
                                   {"fga": 0, "fta": 0, "to": 0, "min": 0,
                                    "games": 0})
            rec = roster_map.get(profile["athlete_id"], {})
            profile["experience_years"] = rec.get("experience_years")
            # Only an explicit 0 counts as a rookie. A missing
            # experience value (e.g. Johni Broome, whose ESPN
            # roster entry carries no experience) is not a
            # rookie by default; it is unknown, shown as False.
            profile["is_rookie"] = rec.get("is_rookie") is True
            profile["age"] = rec.get("age")
            profile["height_in"] = rec.get("height_in")
            profile["weight_lbs"] = rec.get("weight_lbs")
            ortg = compute_ortg(totals)
            poss_used = possessions_used(totals)
            poss_used_pg = (poss_used / totals["gp"]
                            if totals["gp"] else 0.0)
            team_games = team["games"]
            # RPR v1.1: shrink ORtg toward the league-average
            # prior, then adjust for the defences faced.
            if ortg is None:
                ortg_shrunk = None
                ortg_adj = None
                opp_adj = None
                opp_adj_raw = None
                poss_faced = 0.0
            else:
                ortg_shrunk = (
                    (poss_used * ortg
                     + RPR_V11_K_ORTG * prior["ortg"])
                    / (poss_used + RPR_V11_K_ORTG))
                _exp = exposure.get(
                    (profile["athlete_id"], season, profile["team_id"]),
                    [])
                poss_faced = sum(pf for _, pf in _exp)
                if poss_faced and league_adj_d is not None:
                    opp_adj_raw = sum(
                        (adj_d_by_team.get(opp, league_adj_d)
                         - league_adj_d) * pf
                        for opp, pf in _exp) / poss_faced
                    opp_adj = (opp_adj_raw * poss_faced
                               / (poss_faced + RPR_V11_K_OPP_ADJ))
                else:
                    opp_adj_raw = 0.0
                    opp_adj = 0.0
                ortg_adj = ortg_shrunk - opp_adj
            rpr_v1 = compute_rpr(ortg, poss_used_pg, profile["per_game"])
            rpr_v11 = compute_rpr(ortg_adj, poss_used_pg,
                                  profile["per_game"])
            # RPR v1.3 kept in parallel for comparison; ratings.rpr
            # IS v1.2 (headline since 28 Nov 2026): same scoring input (ORtg_adj),
            # counting terms centered on the league per-36 centers,
            # defense full-weighted, no minutes shrink, no minutes floor.
            _centers = league_centers.get(
                season, {"play_per36": 0.0, "defense_per36": 0.0,
                         "rebounding_per36": 0.0})
            rpr_v12, rpr_comp_v12 = compute_rpr_v12(
                ortg_adj, prior["ortg"], poss_used_pg,
                profile["per_36"], profile["per_game"]["min"],
                _centers)
            rpr_v13, rpr_comp_v13 = compute_rpr_v13(
                ortg_adj, prior["ortg"], poss_used_pg,
                profile["per_36"], profile["per_game"]["min"],
                _centers, total_min=totals["min"], gp=totals["gp"])
            # Shrunk shooting percentages for display (TS% shrunk
            # in points-per-scoring-attempt space, m = 170
            # attempts; 3P% m = 750 attempts, report section 2.0).
            _tsa = totals["fga"] + 0.44 * totals["fta"]
            profile["shooting"]["ts_pct_shrunk"] = (
                ((totals["pts"] + RPR_V11_M_TS * prior["ppa"])
                 / (_tsa + RPR_V11_M_TS) / 2)
                if _tsa else None)
            profile["shooting"]["fg3_pct_shrunk"] = _shrink_rate(
                totals["fg3m"], totals["fg3a"], prior["fg3_pct"],
                RPR_V11_M_FG3)
            profile["ratings"] = {
                "ortg": ortg,
                "ortg_shrunk": ortg_shrunk,
                "ortg_adj": ortg_adj,
                "opp_adj": opp_adj,
                "opp_adj_raw": opp_adj_raw,
                "poss_faced": round(poss_faced, 1),
                "poss_pct": compute_usage(totals, team),
                "min_pct": (100 * totals["min"] / (team_games * 48)
                            if team_games else None),
                # ratings.rpr IS RPR v1.2; rpr_v13, rpr_v1 and
                # rpr_v1_1 are the old values kept in parallel so
                # regressions are visible.
                "rpr": rpr_v12,
                "rpr_v13": rpr_v13,
                "rpr_v12": rpr_v12,
                "rpr_v1": rpr_v1,
                "rpr_v11": rpr_v11,
                "rpr_v1_1": rpr_v11,
                "rpr_components_v13": rpr_comp_v13,
                "rpr_components_v12": rpr_comp_v12,
                "league_ortg": prior["ortg"],
                "rpr_centers_per36": _centers,
                "rpr_value": (rpr_v12 * totals["gp"] / 82
                              if rpr_v12 is not None else None),
            }

    for season in profiles_by_season:
        profiles_by_season[season].sort(
            key=lambda p: (p["totals"]["pts"], p["totals"]["min"]),
            reverse=True)
    return profiles_by_season, report


def write_players_json(season, profiles, games_included, out_path):
    """Write one season of profiles to a JSON file."""
    payload = {
        "season": season,
        "games_included": games_included,
        "players": profiles,
        "player_count": len(profiles),
        "players_with_minutes": sum(
            1 for p in profiles if p["totals"]["min"] > 0),
        "notes": (
            "Totals and derived stats from ESPN raw box scores on disk. "
            "NBA 2026-27, 48-minute games, %Min over games x 48. "
            "experience_years / is_rookie / age / height_in / "
            "weight_lbs come from data/rosters_2026_27.json when it "
            "exists (is_rookie means experience.years == 0, first "
            "NBA season); they are None / False when rosters have "
            "not been pulled or the player is on no current roster. "
            "Percentages are null when the denominator is "
            "zero. DNP players are excluded. A player who used "
            "zero possessions has no "
            "ORtg, but does have an RPR: scoring 0, counting terms "
            "only. RPR v1.2 has no minutes floor. ratings.ortg is a "
            "simplified ORtg (points per 100 possessions used, no "
            "assist credit), an approximation of KenPom's full Dean "
            "Oliver formula. ratings.rpr IS RPR v1.2 (headline since "
            "28 Nov 2026): "
            "ORtg shrunk toward the league-average ORtg (K = 200 "
            "possessions used; prior is this season's league average, "
            "no prior season exists in this project) and adjusted "
            "for the defences faced (OppAdj, shrunk toward 0 with "
            "K = 150 possessions faced in November, re-check at "
            "mid-season; see player_profiles.py docstring), with "
            "the counting terms centered on the league-average "
            "per-36 rates (rpr_centers_per36), defense full-weighted, "
            "no minutes shrink and no minutes floor, so an average "
            "player scores about 0. ratings.rpr_v13, ratings.rpr_v1 and "
            "ratings.rpr_v1_1 are the old values, kept "
            "in parallel. ratings.rpr_value "
            "= RPR v1.2 * GP / 82 (value delivered so far, "
            "separate from the per-game rating). shooting.ts_pct_shrunk "
            "and fg3_pct_shrunk are shrunk toward league rates "
            "(m = 170 / 750 attempts). RPR is our own single-number "
            "rating, not KenPom's proprietary kPOY."
        ),
    }
    Path(out_path).write_text(json.dumps(payload, separators=(",", ":")))
    return out_path


def write_players_csv(season, profiles, out_path):
    """Write one season of profiles to a compact CSV file.

    CSV keeps totals plus per-game PTS/REB/AST and shooting
    percentages, rounded to 2 decimals. Per-40 numbers and headshot
    URLs are in the JSON only; per-40 can be recomputed from totals
    and minutes, and the headshot URL is deterministic from the
    ESPN athlete id. CSV exists because the full JSON is too large
    for the GitHub snapshot push route (HTTP 413 above about 5 MB).
    """
    fields = ["athlete_id", "name", "team", "season", "jersey",
              "position", "gp", "gs", "min", "pts", "fgm", "fga",
              "fg3m", "fg3a", "ftm", "fta", "reb", "oreb", "dreb",
              "ast", "to", "stl", "blk", "pf", "pts_pg", "reb_pg",
              "ast_pg", "pts_per36", "fg_pct", "fg3_pct", "ft_pct", "efg_pct",
              "ts_pct", "ts_pct_shrunk", "fg3_pct_shrunk",
              "ortg", "ortg_shrunk", "ortg_adj", "opp_adj",
              "poss_pct", "min_pct", "rpr", "rpr_v1", "rpr_v1_1",
              "rpr_v12", "rpr_v13", "rpr_value",
              "experience_years", "is_rookie", "age", "height_in",
              "weight_lbs"]
    with open(out_path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for profile in profiles:
            totals = profile["totals"]
            per_game = profile["per_game"]
            shooting = profile["shooting"]
            row = {
                "athlete_id": profile["athlete_id"],
                "name": profile["name"],
                "team": profile["team"],
                "season": season,
                "jersey": profile["jersey"],
                "position": profile["position"],
                "gp": totals["gp"],
                "gs": totals["gs"],
                "min": totals["min"],
                "pts": totals["pts"],
                "fgm": totals["fgm"],
                "fga": totals["fga"],
                "fg3m": totals["fg3m"],
                "fg3a": totals["fg3a"],
                "ftm": totals["ftm"],
                "fta": totals["fta"],
                "reb": totals["reb"],
                "oreb": totals["oreb"],
                "dreb": totals["dreb"],
                "ast": totals["ast"],
                "to": totals["to"],
                "stl": totals["stl"],
                "blk": totals["blk"],
                "pf": totals["pf"],
                "pts_pg": round(per_game["pts"], 2),
                "reb_pg": round(per_game["reb"], 2),
                "ast_pg": round(per_game["ast"], 2),
                "pts_per36": round(profile["per_36"]["pts"], 2),
                "fg_pct": (round(shooting["fg_pct"], 3)
                           if shooting["fg_pct"] is not None else ""),
                "fg3_pct": (round(shooting["fg3_pct"], 3)
                            if shooting["fg3_pct"] is not None else ""),
                "ft_pct": (round(shooting["ft_pct"], 3)
                           if shooting["ft_pct"] is not None else ""),
                "efg_pct": (round(shooting["efg_pct"], 3)
                            if shooting["efg_pct"] is not None else ""),
                "ts_pct": (round(shooting["ts_pct"], 3)
                           if shooting["ts_pct"] is not None else ""),
                "ts_pct_shrunk": (
                    round(shooting["ts_pct_shrunk"], 3)
                    if shooting.get("ts_pct_shrunk") is not None else ""),
                "fg3_pct_shrunk": (
                    round(shooting["fg3_pct_shrunk"], 3)
                    if shooting.get("fg3_pct_shrunk") is not None else ""),
                "ortg": (round(profile["ratings"]["ortg"], 1)
                         if profile["ratings"]["ortg"] is not None
                         else ""),
                "ortg_shrunk": (
                    round(profile["ratings"]["ortg_shrunk"], 1)
                    if profile["ratings"]["ortg_shrunk"] is not None
                    else ""),
                "ortg_adj": (
                    round(profile["ratings"]["ortg_adj"], 1)
                    if profile["ratings"]["ortg_adj"] is not None
                    else ""),
                "opp_adj": (
                    round(profile["ratings"]["opp_adj"], 2)
                    if profile["ratings"]["opp_adj"] is not None
                    else ""),
                "poss_pct": (round(profile["ratings"]["poss_pct"], 1)
                             if profile["ratings"]["poss_pct"] is not None
                             else ""),
                "min_pct": (round(profile["ratings"]["min_pct"], 1)
                            if profile["ratings"]["min_pct"] is not None
                            else ""),
                "rpr": (round(profile["ratings"]["rpr"], 2)
                        if profile["ratings"]["rpr"] is not None else ""),
                "rpr_v1": (round(profile["ratings"]["rpr_v1"], 2)
                           if profile["ratings"]["rpr_v1"] is not None
                           else ""),
                "rpr_v1_1": (
                    round(profile["ratings"]["rpr_v1_1"], 2)
                    if profile["ratings"].get("rpr_v1_1") is not None
                    else ""),
                "rpr_v12": (
                    round(profile["ratings"]["rpr_v12"], 2)
                    if profile["ratings"].get("rpr_v12") is not None
                    else ""),
                "rpr_v13": (
                    round(profile["ratings"]["rpr_v13"], 2)
                    if profile["ratings"].get("rpr_v13") is not None
                    else ""),
                "rpr_value": (
                    round(profile["ratings"]["rpr_value"], 2)
                    if profile["ratings"]["rpr_value"] is not None
                    else ""),
                "experience_years": (
                    profile.get("experience_years")
                    if profile.get("experience_years") is not None
                    else ""),
                "is_rookie": 1 if profile.get("is_rookie") else 0,
                "age": profile.get("age") or "",
                "height_in": profile.get("height_in") or "",
                "weight_lbs": profile.get("weight_lbs") or "",
            }
            writer.writerow(row)
    return out_path


def _fmt_pct(value):
    return f"{100 * value:.1f}%" if value is not None else "-"


def player_field(profile, field):
    """Value of one leaderboard field for one profile.

    Raises KeyError for an unknown field.
    """
    if field in profile["totals"]:
        return profile["totals"][field]
    if field.endswith("_per_game"):
        return profile["per_game"].get(field[:-len("_per_game")], 0)
    if field.endswith("_per40"):
        return profile["per_40"].get(field[:-len("_per40")], 0)
    if field.endswith("_per36"):
        return profile["per_36"].get(field[:-len("_per36")], 0)
    if field in profile["shooting"]:
        return profile["shooting"][field] or 0
    if field in profile.get("ratings", {}):
        return profile["ratings"][field] or 0
    raise KeyError(field)


def rank_players(profiles, field, min_games=1, min_min_pct=40.0):
    """Leaderboard: players meeting the games and minutes floors,
    sorted best-first by field.

    The minutes floor is the KenPom-style fix for tiny-sample
    leaderboards: a player must have played at least min_min_pct
    percent of his team's minutes to qualify, so a two-minute
    cameo cannot top the ORtg list. Pass min_min_pct=0 to turn
    the floor off.
    """
    selected = [p for p in profiles if p["totals"]["gp"] >= min_games]
    if min_min_pct > 0:
        selected = [p for p in selected
                    if (p.get("ratings") or {}).get("min_pct") is not None
                    and p["ratings"]["min_pct"] >= min_min_pct]
    selected.sort(key=lambda p: player_field(p, field), reverse=True)
    return selected


def print_profile(profile):
    """One compact line per player, plus a shooting line."""
    t = profile["totals"]
    pg = profile["per_game"]
    s = profile["shooting"]
    print(f'{profile["name"]} ({profile["position"] or "?"}, '
          f'#{profile["jersey"] or "-"}, {profile["team"]}) '
          f'GP {t["gp"]} GS {t["gs"]} MIN {t["min"]} '
          f'PTS {pg["pts"]:.1f} REB {pg["reb"]:.1f} '
          f'AST {pg["ast"]:.1f} STL {pg["stl"]:.1f} '
          f'BLK {pg["blk"]:.1f} TO {pg["to"]:.1f} PF {pg["pf"]:.1f}')
    print(f'    FG {_fmt_pct(s["fg_pct"])} 3P {_fmt_pct(s["fg3_pct"])} '
          f'FT {_fmt_pct(s["ft_pct"])} eFG {_fmt_pct(s["efg_pct"])} '
          f'TS {_fmt_pct(s["ts_pct"])} | per 40: '
          f'PTS {profile["per_40"]["pts"]:.1f} '
          f'REB {profile["per_40"]["reb"]:.1f} '
          f'AST {profile["per_40"]["ast"]:.1f}')
    r = profile.get("ratings") or {}
    ortg = r.get("ortg")
    poss = r.get("poss_pct")
    min_pct = r.get("min_pct")
    rpr = r.get("rpr")
    print(f'    ORtg {"%.1f" % ortg if ortg is not None else "-"} (approx) '
          f'%Poss {"%.1f%%" % poss if poss is not None else "-"} '
          f'%Min {"%.1f%%" % min_pct if min_pct is not None else "-"} '
          f'RPR v1.2 {"%.2f" % rpr if rpr is not None else "-"} '
          f'(v1.1 {"%.2f" % r.get("rpr_v1_1") if r.get("rpr_v1_1") is not None else "-"}, '
          f'v1 {"%.2f" % r.get("rpr_v1") if r.get("rpr_v1") is not None else "-"})')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build player profiles from raw ESPN summaries.")
    parser.add_argument("--season", default=None,
                        help="season to use, e.g. 2026-27 (default: all)")
    parser.add_argument("--team", default=None,
                        help="filter to team names containing this text")
    parser.add_argument("--player", default=None,
                        help="filter to player names containing this text")
    parser.add_argument("--top", default=None,
                        help="rank by this field, e.g. pts_per_game, "
                             "pts, min, reb, ast, pts_per40")
    parser.add_argument("--limit", type=int, default=10,
                        help="how many rows to print with --top")
    parser.add_argument("--min-games", type=int, default=1,
                        help="minimum GP for --top (default 1)")
    parser.add_argument("--min-min-pct", type=float, default=40.0,
                        help="minimum %%Min for --top (default 40, "
                             "KenPom-style floor; 0 turns it off)")
    parser.add_argument("--out", default=None,
                        help="write the selected season JSON to this path")
    parser.add_argument("--data-dir", default=str(DATA),
                        help="data directory (default data/)")
    args = parser.parse_args(argv)

    profiles_by_season, report = aggregate_players(
        Path(args.data_dir), season_filter=args.season)

    seasons = sorted(profiles_by_season)
    if not seasons:
        print("No player profiles found. Is data/raw/summary/ populated?")
        return 1

    if args.out:
        if len(seasons) != 1:
            print("Use --season with --out so exactly one season is written.")
            return 1
        season = seasons[0]
        write_players_json(season, profiles_by_season[season],
                           report["games_included"].get(season, 0),
                           args.out)
        print(f"Wrote {args.out}: {len(profiles_by_season[season])} players, "
              f"{report['games_included'].get(season, 0)} games")
    else:
        for season in seasons:
            out_path = Path(args.data_dir) / (
                f"players_{season.replace('-', '_')}.json")
            write_players_json(season, profiles_by_season[season],
                               report["games_included"].get(season, 0),
                               out_path)
            csv_path = Path(args.data_dir) / (
                f"players_{season.replace('-', '_')}.csv")
            write_players_csv(season, profiles_by_season[season],
                              csv_path)
            print(f"Wrote {out_path}: "
                  f"{len(profiles_by_season[season])} players, "
                  f"{report['games_included'].get(season, 0)} games")

    print(f"Raw files read: {report['raw_files']}, "
          f"failed JSON: {report['failed_json']}, "
          f"unmapped events: {report['unmapped_events']}, "
          f"DNP rows skipped: {report['players_skipped_dnp']}, "
          f"player rows counted: {report['player_rows']}")
    if report["multi_team_athlete_ids"]:
        print("Athletes on two teams in one season: "
              f"{report['multi_team_athlete_ids']}")

    # Query mode: print matching profiles, or a leaderboard.
    selected = [p for season in seasons
                for p in profiles_by_season[season]]
    if args.team:
        selected = [p for p in selected
                    if args.team.lower() in p["team"].lower()]
    if args.player:
        selected = [p for p in selected
                    if args.player.lower() in p["name"].lower()]
    if args.top:
        try:
            selected = rank_players(selected, args.top,
                                    min_games=args.min_games,
                                    min_min_pct=args.min_min_pct)
        except KeyError:
            print(f"Unknown --top field: {args.top}")
            return 1
        print(f"Top {args.limit} by {args.top} "
              f"(min {args.min_games} GP, "
              f"min {args.min_min_pct:g}% of team minutes):")
        for profile in selected[:args.limit]:
            print_profile(profile)
    elif args.team or args.player:
        for profile in selected:
            print_profile(profile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
