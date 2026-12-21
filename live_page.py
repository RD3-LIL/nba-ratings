"""Live scoreboard page (live.html), Phase 3 of the NBA RonPom clone.

Ported from RonPom's live_page.py (college, Dec 18, 2026) and
adapted to the NBA: 4 quarters of 12 minutes, overtime periods of
5 minutes, and one append-only predictions snapshot file,
data/predictions_2026_27.csv, instead of one file per day.

The page is static HTML with browser JavaScript: it fetches ESPN's
public NBA scoreboard endpoint directly every 30 seconds while the
tab is visible (the endpoint sends Access-Control-Allow-Origin: *,
verified Dec 21, 2026), so scores stay current with no backend.

Model numbers come from the predictions CSV served by the site
itself. The browser fetches data/predictions_2026_27.csv on the
first cycle and every 10th cycle after that (5 minute cache
bucket), keeps the latest snapshot per event_id, and overlays it
on the ESPN slate by event_id first, then by normalized home and
away names (swapped orientation handled). A build-time snapshot of
the same payload is embedded as a fallback if that fetch fails.

This module is separate from build_page.py on purpose: importing
build_page is heavy, while these helpers are pure and unit-testable
(test_live_page.py). No pregame model formula lives here, only
display arithmetic. The integrator calls write_live_page with the
shared nav and CSS; this module never imports build_page.

Live recalc, same as RonPom: during a game the card shows a live
model spread and total, the projected final margin and total from
the current score plus the pregame expectation pro-rated by the
fraction of the 48 minute game left. Simple clock pro-rate only,
no pace blending and no fouling adjustment, and no probability:
points only, not a proven live betting edge. Overtime counts as
its 5 minutes pro-rated against the 48 minute game. Tapping
Matchup details lazily fetches predictions.html from this site and
expands that game's pregame matchup panel inside the card.

Card color, same as RonPom: an in-progress card border follows the
spread pace, green when the live projection is on pace to cover
the saved pregame line and red when it is projected short, neutral
when there is no projection or line to judge against. The Spread
and Total pace lines are labeled separately and each colored by
its own pace. Upcoming and final cards keep a neutral border; on
finals the two lines show the result, colored the same way.

Projected record, same as RonPom: each today record box also shows
a projected record under the actual finals record, the finals
tally plus the in-progress games graded at their current pace by
the same projection and cushion rules that color the cards.
Upcoming games do not count, and a live game with no matched
prediction, no saved line or total, no lean, or no usable clock is
left out of that box, same as it gets no pace color.

Market line on the card: ESPN's current DraftKings odds when the
scoreboard carries them, labeled "DraftKings now"; otherwise the
line saved in the latest predictions snapshot, labeled "Saved
line (ESPN pickcenter)". Pace and record grading always use the
saved pregame line, never the moving live line. Labels always
name the team and the points, never a bare signed number.
Postponed and canceled games show their status text and get no
pace lines and no grading.
"""

import csv
import html
import json
import re
import unicodedata
from pathlib import Path

ESPN_SCOREBOARD = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/"
    "nba/scoreboard")
PREDICTIONS_CSV_URL = "data/predictions_2026_27.csv"
REFRESH_MS = 30000


def norm_name(name):
    """Team name -> matching key: lowercase ASCII words only."""
    s = unicodedata.normalize("NFKD", name or "")
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = s.replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def latest_snapshot_rows(rows):
    """One row per game: the latest snapshot row for it.

    The predictions file is append-only, so a game can appear many
    times as lines move. Keyed by event_id when present, else by
    date and teams. Latest snapshot_at wins; on a tie the later
    row in the file wins, since appends land in time order.
    """
    best = {}
    for i, r in enumerate(rows):
        event_id = str(r.get("event_id") or "").strip()
        if event_id:
            key = ("id", event_id)
        else:
            key = ("teams", r.get("date", ""), r.get("home", ""),
                   r.get("away", ""))
        rank = (r.get("snapshot_at") or "", i)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, i, r)
    return [r for _, _, r in sorted(best.values(),
                                     key=lambda t: t[1])]


def payload_from_rows(rows):
    """Predictions CSV rows -> the compact overlay payload.

    Only the fields the Live page shows. margin is the model
    margin for the home team (positive means home favored);
    market_spread is the saved home-team line (negative means
    home favored), matching predict.py's convention.
    """
    games = []
    for r in latest_snapshot_rows(rows):
        games.append({
            "event_id": str(r.get("event_id") or ""),
            "date": r.get("date", ""),
            "tipoff": r.get("tipoff", ""),
            "home": r.get("home", ""),
            "away": r.get("away", ""),
            "home_short": r.get("home_short") or r.get("home", ""),
            "away_short": r.get("away_short") or r.get("away", ""),
            "neutral": str(r.get("neutral_site", "")).lower()
                       in ("true", "1", "yes"),
            "margin": _float(r.get("margin")),
            "total": _float(r.get("total")),
            "home_pts": _float(r.get("home_pts")),
            "away_pts": _float(r.get("away_pts")),
            "market_spread": _float(r.get("market_spread")),
            "market_total": _float(r.get("market_total")),
            "snapshot_at": r.get("snapshot_at", ""),
        })
    return games


def payload_from_csv(path):
    """Overlay payload from a predictions CSV path, [] if absent."""
    if path is None or not Path(path).exists():
        return []
    with open(path, newline="") as f:
        return payload_from_rows(list(csv.DictReader(f)))


def match_prediction(games, home_name, away_name, date="",
                     event_id=""):
    """Find the prediction for an ESPN game, or None.

    Exact event_id match first (the CSV and the scoreboard share
    ESPN event ids). Then normalized home/away names, exact
    orientation first, then swapped (neutral-site listings
    sometimes flip home and away). Returns (game, swapped). A
    same-date name match beats a different-date rematch between
    the same teams. When an event_id match has names that match
    neither orientation, the id wins and swapped is False.
    """
    event_id = str(event_id or "").strip()
    if event_id:
        for g in games:
            if str(g.get("event_id") or "") == event_id:
                home_key = norm_name(home_name)
                away_key = norm_name(away_name)
                swapped = (
                    (norm_name(g.get("home")),
                     norm_name(g.get("away")))
                    == (away_key, home_key)
                    and home_key != away_key)
                return g, swapped
    home_key, away_key = norm_name(home_name), norm_name(away_name)
    best = None
    for g in games:
        gh, ga = norm_name(g.get("home")), norm_name(g.get("away"))
        if (gh, ga) == (home_key, away_key):
            swapped = False
        elif (gh, ga) == (away_key, home_key):
            swapped = True
        else:
            continue
        score = (0 if date and g.get("date") == date else 1,
                 1 if swapped else 0)
        if best is None or score < best[0]:
            best = (score, g, swapped)
    if best is None:
        return None
    return best[1], best[2]


def plain_spread(home_short, away_short, margin):
    """Model margin (home positive) in plain words.

    "Bulls by 5.0", never a bare signed number. A margin that
    rounds to zero is a pick'em.
    """
    if margin is None:
        return ""
    if abs(margin) < 0.05:
        return "Pick'em"
    team = home_short if margin > 0 else away_short
    return f"{team} by {abs(margin):.1f}"


def plain_line(home_short, away_short, home_line):
    """Market home-team line (home favorite negative) in words."""
    if home_line is None:
        return ""
    if abs(home_line) < 0.05:
        return "Pick'em"
    team = home_short if home_line < 0 else away_short
    return f"{team} by {abs(home_line):.1f}"


def cover_text(margin, home_line, home_score, away_score,
               final=False):
    """Live cover status for our pick, plain arithmetic only.

    margin is the model margin for the home team, home_line the
    market home-team line. Returns "" when there is no line to
    judge against. No grade, no confidence call: just where the
    current score sits against the line right now.
    """
    if margin is None or home_line is None:
        return ""
    current = home_score - away_score
    home_cover_by = current + home_line
    pick_by = home_cover_by if margin >= 0 else -home_cover_by
    if abs(pick_by) < 0.05:
        return ("Our pick finished exactly on the line" if final
                else "Our pick is exactly on the line right now")
    if pick_by > 0:
        return (f"Our pick covered by {pick_by:.1f}" if final
                else f"Our pick is covering by {pick_by:.1f} "
                     "right now")
    return (f"Our pick missed covering by {abs(pick_by):.1f}"
            if final
            else f"Our pick is {abs(pick_by):.1f} points short "
                 "of covering right now")


def parse_clock_seconds(clock):
    """ESPN displayClock -> seconds left in the period, or None.

    Handles "12:34", "0:45.6", and a bare "45.6" (ESPN drops the
    minutes late in a period). Anything else is None, so the card
    shows no recalc rather than a wrong number.
    """
    if clock is None:
        return None
    s = str(clock).strip()
    if not s:
        return None
    if ":" in s:
        parts = s.split(":")
        if len(parts) != 2:
            return None
        try:
            minutes = int(parts[0])
            seconds = float(parts[1])
        except ValueError:
            return None
        if minutes < 0 or not 0 <= seconds < 60:
            return None
        return minutes * 60 + seconds
    try:
        seconds = float(s)
    except ValueError:
        return None
    if not 0 <= seconds < 60:
        return None
    return seconds


def fraction_remaining(period, clock, status_name=""):
    """Share of the 48 minute game left, 1.0 at tip, 0.0 at end.

    NBA clock: 4 quarters of 12 minutes (2880 seconds), overtime
    periods of 5 minutes. Halftime is 0.5. Q1 with sec left in
    the quarter: (2160 + sec) / 2880. Q2: (1440 + sec) / 2880.
    Q3: (720 + sec) / 2880. Q4: sec / 2880. Overtime (period 5
    and up): (sec / 300) * (5 / 48), so a full OT period still
    to play is 5/48 of the pregame expectation. A clock past the
    period length (720 regulation, 300 OT) is unusable: None,
    so the card shows no pace rather than a wrong number. End
    of quarter clocks of 0:00 land exactly on 0.75, 0.5, 0.25,
    and 0.0.
    """
    if "HALFTIME" in str(status_name or "").upper():
        return 0.5
    try:
        period = int(period)
    except (TypeError, ValueError):
        return None
    seconds = parse_clock_seconds(clock)
    if seconds is None or period < 1:
        return None
    if period <= 4:
        if seconds > 720:
            return None
        return ((4 - period) * 720 + seconds) / 2880
    if seconds > 300:
        return None
    return (seconds / 300) * (5 / 48)


def live_projection(margin, total, home_score, away_score,
                    period, clock, status_name="", state="in"):
    """Projected final margin and total from right now.

    margin is the pregame model margin for the home team (already
    flipped by the caller for swapped neutral-site listings).
    Current score plus the pregame expectation for the time left.
    None when the game is not in progress or the clock is missing.
    """
    if state != "in":
        return None
    frac = fraction_remaining(period, clock, status_name)
    if frac is None or (margin is None and total is None):
        return None
    proj_margin = (None if margin is None
                   else (home_score - away_score) + margin * frac)
    proj_total = (None if total is None
                  else (home_score + away_score) + total * frac)
    proj_home = proj_away = None
    if proj_margin is not None and proj_total is not None:
        proj_home = (proj_total + proj_margin) / 2
        proj_away = (proj_total - proj_margin) / 2
    return {"fraction_remaining": frac,
            "projected_margin": proj_margin,
            "projected_total": proj_total,
            "projected_home": proj_home,
            "projected_away": proj_away}


def projected_cover_cushion(projected_margin, model_margin,
                            saved_home_line):
    """Projected cover cushion for our pick, in points.

    Positive means the live projection finishes covering the
    saved pregame line, negative means projected short. None
    when there is no projection, no pick, or no saved line.
    """
    if (projected_margin is None or model_margin is None
            or saved_home_line is None or model_margin == 0):
        return None
    home_by = projected_margin + saved_home_line
    return home_by if model_margin > 0 else -home_by


def pace_class(cushion):
    """Card color class from the projected cover cushion.

    Green on pace to cover, red projected short, neutral for
    an exact projected push or nothing to judge against.
    """
    if cushion is None or abs(cushion) < 0.05:
        return ""
    return "pace-cover" if cushion > 0 else "pace-short"


def projected_cover_text(projected_margin, model_margin,
                         saved_home_line):
    """Spread pace line: projected finish vs the saved line."""
    pick_by = projected_cover_cushion(projected_margin,
                                      model_margin,
                                      saved_home_line)
    if pick_by is None:
        return ("Spread: no saved pregame line to judge "
                "against")
    if abs(pick_by) < 0.05:
        return ("Spread: projected to finish exactly on the "
                "pregame line")
    if pick_by > 0:
        return (f"Spread: projected to cover the pregame line "
                f"by {pick_by:.1f}")
    return (f"Spread: projected short of the pregame line "
            f"by {abs(pick_by):.1f}")


def total_pace_cushion(projected_total, model_total,
                       saved_market_total):
    """Total pace cushion for our over/under lean, in points.

    The lean is Over when the pregame model total is above the
    saved pregame market total, Under when below, no lean when
    exactly equal (same rule as grading finals). Positive means
    the live projected total is on pace for the lean, negative
    means off pace. None when there is no lean or nothing to
    judge against.
    """
    if (projected_total is None or model_total is None
            or saved_market_total is None
            or model_total == saved_market_total):
        return None
    diff = projected_total - saved_market_total
    return diff if model_total > saved_market_total else -diff


def projected_total_text(projected_total, model_total,
                         saved_market_total):
    """Total pace line: lean named, pace in plain over/under."""
    if projected_total is None:
        return ""
    if model_total is None or saved_market_total is None:
        return ("Total: no saved pregame total to judge "
                "against")
    diff = projected_total - saved_market_total
    if model_total == saved_market_total:
        lean = "no lean"
    elif model_total > saved_market_total:
        lean = "Over lean"
    else:
        lean = "Under lean"
    if abs(diff) < 0.05:
        return (f"Total: {lean}, projected right on the "
                "pregame total")
    side = "over" if diff > 0 else "under"
    return (f"Total: {lean}, projected {abs(diff):.1f} {side} "
            "the pregame total")


def final_spread_text(model_margin, saved_home_line,
                      home_score, away_score):
    """Final Spread result line, graded like the record boxes."""
    cushion = projected_cover_cushion(home_score - away_score,
                                      model_margin,
                                      saved_home_line)
    if cushion is None:
        return ("Spread: no saved pregame line to judge "
                "against")
    if abs(cushion) < 0.05:
        return "Spread: push"
    if cushion > 0:
        return f"Spread: covered by {cushion:.1f}"
    return f"Spread: missed covering by {abs(cushion):.1f}"


def final_total_text(model_total, saved_market_total,
                     home_score, away_score):
    """Final Total result line, lean named, plain over/under."""
    if model_total is None or saved_market_total is None:
        return ("Total: no saved pregame total to judge "
                "against")
    actual = home_score + away_score
    diff = actual - saved_market_total
    if model_total == saved_market_total:
        lean = "no lean"
    elif model_total > saved_market_total:
        lean = "Over lean"
    else:
        lean = "Under lean"
    if abs(diff) < 0.05:
        return (f"Total: {lean}, push, finished right on the "
                "pregame total")
    side = "over" if diff > 0 else "under"
    if lean == "no lean":
        return (f"Total: no lean, finished {abs(diff):.1f} "
                f"{side} the pregame total")
    hit = (diff > 0) == (lean == "Over lean")
    result = "hit" if hit else "missed"
    return (f"Total: {lean} {result}, finished "
            f"{abs(diff):.1f} {side} the pregame total")


def grade_final(model_margin, saved_home_line, model_total,
                market_total, home_score, away_score):
    """Grade one final for the today record boxes.

    All inputs are in ESPN home orientation (the caller flips
    swapped neutral-site listings). Spread: our pick is the
    model side against the saved pregame line. Over/under: the
    model total lean against the saved pregame market total,
    no lean when they are exactly equal. Returns (spread, ou),
    each "W", "L", "P", or None when not graded. This grades
    against the saved pregame line in the latest snapshot, not
    any official morning-line scoring.
    """
    cushion = projected_cover_cushion(home_score - away_score,
                                      model_margin,
                                      saved_home_line)
    if cushion is None:
        spread = None
    elif abs(cushion) < 0.05:
        spread = "P"
    else:
        spread = "W" if cushion > 0 else "L"
    if (model_total is None or market_total is None
            or model_total == market_total):
        ou = None
    else:
        actual = home_score + away_score
        if abs(actual - market_total) < 0.05:
            ou = "P"
        else:
            went_over = actual > market_total
            lean_over = model_total > market_total
            ou = "W" if went_over == lean_over else "L"
    return spread, ou


def tally_today(entries, today):
    """W-L-P tallies for today's finals from graded entries.

    entries are dicts with date, state, spread, and ou (from
    grade_final). Only finals dated today count. Pushes are
    counted apart, never in the W-L or the percent.
    """
    out = {"spread": {"w": 0, "l": 0, "p": 0},
           "ou": {"w": 0, "l": 0, "p": 0}}
    for e in entries:
        if e.get("date") != today or e.get("state") != "post":
            continue
        for key in ("spread", "ou"):
            result = e.get(key)
            if result in ("W", "L", "P"):
                out[key][result.lower()] += 1
    return out


def _cushion_result(cushion):
    """W, L, or P from a pace cushion, None with no cushion."""
    if cushion is None:
        return None
    if abs(cushion) < 0.05:
        return "P"
    return "W" if cushion > 0 else "L"


def grade_live(model_margin, saved_home_line, model_total,
               market_total, home_score, away_score, period,
               clock, status_name=""):
    """Grade one in-progress game at its current pace.

    Same rules that color the card: the live projection from
    the current score and clock, spread judged by the projected
    cover cushion against the saved pregame line, over/under by
    the total pace cushion against the saved pregame total and
    our lean. Returns (spread, ou), each "W", "L", "P", or None
    when that side has nothing to judge against (no saved line
    or total, no lean, a pick'em model, or no usable clock).
    No model margin means no projection on the card at all, so
    neither side counts, matching the card.
    """
    proj = live_projection(model_margin, model_total, home_score,
                           away_score, period, clock, status_name,
                           state="in")
    if proj is None or proj["projected_margin"] is None:
        return None, None
    spread = _cushion_result(projected_cover_cushion(
        proj["projected_margin"], model_margin, saved_home_line))
    ou = _cushion_result(total_pace_cushion(
        proj["projected_total"], model_total, market_total))
    return spread, ou


def tally_projected(entries, today):
    """Projected W-L-P tallies: today's finals plus live pace.

    entries are dicts with date, state, spread, and ou (finals
    from grade_final, in-progress from grade_live). Only finals
    and in-progress games dated today count; upcoming games
    never do. Each tally also carries "live", how many
    in-progress games were counted in that box, which can
    differ between spread and over/under when one side has no
    line or lean to judge against.
    """
    out = {"spread": {"w": 0, "l": 0, "p": 0, "live": 0},
           "ou": {"w": 0, "l": 0, "p": 0, "live": 0}}
    for e in entries:
        if e.get("date") != today:
            continue
        if e.get("state") not in ("post", "in"):
            continue
        for key in ("spread", "ou"):
            result = e.get(key)
            if result in ("W", "L", "P"):
                out[key][result.lower()] += 1
                if e.get("state") == "in":
                    out[key]["live"] += 1
    return out


def projected_record_text(tally):
    """Projected line for a record box, plain words.

    "Projected: 1-3 · 25% · 2 live counted", pushes shown as a
    third number when present and left out of the percent, the
    same convention as the actual record. With no live games
    counted it still shows, equal to the actual record, so it
    is clear the line is working.
    """
    record = f"{tally['w']}-{tally['l']}"
    if tally.get("p"):
        record += f"-{tally['p']}"
    text = f"Projected: {record}"
    counted = tally["w"] + tally["l"]
    if counted:
        pct = int(1000 * tally["w"] / counted + 0.5) / 10
        text += f" · {pct:g}%"
    live = tally.get("live", 0)
    if live:
        text += f" · {live} live counted"
    else:
        text += " · no live games counted"
    return text


def find_matchup_row(rows, away, home, tip_text=""):
    """Index of a game's row in Predictions, or None.

    Fallback for the matchup detail lookup when the event_id row
    is not there. rows are dicts with the row's data-search text
    and tip cell. Both full team names must appear in
    data-search, in either orientation. When the same teams meet
    on different dates the tip text picks the right row.
    Ambiguous with no tip match is None, never a guessed panel.
    """
    away_key = f" {norm_name(away)} "
    home_key = f" {norm_name(home)} "
    candidates = [i for i, r in enumerate(rows)
                  if away_key in f" {norm_name(r.get('search'))} "
                  and home_key in f" {norm_name(r.get('search'))} "]
    if not candidates:
        return None
    if tip_text:
        tip_key = norm_name(tip_text)
        hits = [i for i in candidates
                if norm_name(rows[i].get("tip")) == tip_key]
        if hits:
            return hits[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


LIVE_CSS = """
.live-controls { display: flex; flex-wrap: wrap; gap: 8px;
  align-items: center; margin: 14px 0; }
.live-controls button { background: #11161d; color: #e8ecf1;
  border: 1px solid #232b36; border-radius: 999px;
  padding: 7px 14px; font-weight: 600; font-size: 14px;
  cursor: pointer; }
.live-controls button.active { background: #0f2a1a;
  border-color: #7ee787; color: #7ee787; }
.live-controls input { background: #11161d; color: #e8ecf1;
  border: 1px solid #232b36; border-radius: 999px;
  padding: 7px 14px; font-size: 14px; min-width: 180px; }
.live-meta { color: #9aa7b4; font-size: 14px; margin: 6px 0; }
.live-record { display: grid; gap: 12px; margin: 14px 0 4px;
  grid-template-columns: 1fr 1fr; }
.live-record-box { background: #11161d; border: 1px solid #232b36;
  border-radius: 10px; padding: 12px 14px; text-align: center; }
.live-record-label { color: #9aa7b4; font-size: 12px;
  font-weight: 700; text-transform: uppercase;
  letter-spacing: .04em; }
.live-record-big { font-size: 30px; font-weight: 800;
  margin: 4px 0 2px; font-variant-numeric: tabular-nums; }
.live-record-sub { color: #9aa7b4; font-size: 13px; }
.live-record-projected { color: #e8ecf1; font-size: 13px;
  font-weight: 700; margin-top: 6px;
  font-variant-numeric: tabular-nums; }
.live-error { border: 1px solid #e3b341; background: #2a2113;
  color: #ffd479; border-radius: 8px; padding: 10px 12px;
  margin: 10px 0; }
.live-grid { display: grid; gap: 12px;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); }
.live-card { background: #11161d; border: 1px solid #232b36;
  border-radius: 10px; padding: 12px 14px; }
.live-card.pace-cover { border-color: #7ee787; }
.live-card.pace-short { border-color: #f85149; }
.pace-cover-text { color: #7ee787; font-weight: 700; }
.pace-short-text { color: #ff7b72; font-weight: 700; }
.live-status { display: flex; justify-content: space-between;
  gap: 8px; font-size: 12px; font-weight: 700;
  text-transform: uppercase; letter-spacing: .04em;
  color: #9aa7b4; margin-bottom: 8px; }
.live-status .now { color: #7ee787; }
.live-team { display: flex; align-items: center; gap: 8px;
  padding: 3px 0; }
.live-team img { width: 24px; height: 24px; object-fit: contain; }
.live-team .name { flex: 1; font-weight: 600; }
.live-team .score { font-size: 20px; font-weight: 700;
  font-variant-numeric: tabular-nums; }
.live-team.winner .name, .live-team.winner .score { color: #7ee787; }
.live-venue { color: #9aa7b4; font-size: 12px; margin-top: 6px; }
.live-model { border-top: 1px solid #232b36; margin-top: 10px;
  padding-top: 8px; font-size: 14px; }
.live-model p { margin: 3px 0; }
.live-model .label { color: #9aa7b4; }
.live-cover { font-weight: 700; }
.live-recalc { font-weight: 700; }
.matchup-toggle { background: #11161d; color: #7ee787;
  border: 1px solid #232b36; border-radius: 999px;
  padding: 7px 14px; font-weight: 700; font-size: 14px;
  cursor: pointer; margin-top: 10px; }
.matchup-toggle-bottom { display: block; width: 100%;
  padding: 11px 14px; margin-top: 12px; }
.live-matchup-detail { border-top: 1px solid #232b36;
  margin-top: 10px; padding-top: 8px; overflow-wrap: anywhere; }
.live-detail-label { color: #9aa7b4; font-size: 12px;
  font-weight: 700; text-transform: uppercase;
  letter-spacing: .04em; margin: 0 0 6px; }
.live-card { min-width: 0; scroll-margin-top: 64px; }
.live-matchup-detail .matchup-detail { max-width: 100%; }
.live-matchup-detail .line-grid { min-width: 0; }
.live-matchup-detail .matchup-summary { padding: 10px; }
.live-matchup-detail img { max-width: 100%; }
@media (max-width: 600px) {
  .live-record { grid-template-columns: 1fr 1fr; }
}
"""

# Browser code. Plain string, no f-string: the braces are JS.
LIVE_JS = r"""
(function () {
  "use strict";
  var ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard";
  var PREDICTIONS_URL = "data/predictions_2026_27.csv";
  var REFRESH_MS = 30000;
  var embedded = (typeof LIVE_EMBEDDED !== "undefined")
    ? LIVE_EMBEDDED : {games: []};
  var state = {filter: "all", search: "", events: [],
               games: embedded.games || [], updated: null,
               error: "", cycles: 0, expanded: {},
               detailCache: {}, detailStatus: {},
               cardGames: {}, predictionsDoc: null,
               predictionsPromise: null};

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function norm(s) {
    return String(s || "").toLowerCase().replace(/&/g, " and ")
      .replace(/[^a-z0-9]+/g, " ").trim();
  }
  function chicagoDate(offsetDays) {
    var d = new Date(Date.now() + (offsetDays || 0) * 86400000);
    var parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Chicago", year: "numeric",
      month: "2-digit", day: "2-digit"}).formatToParts(d);
    var m = {};
    parts.forEach(function (p) { m[p.type] = p.value; });
    return {ymd: m.year + m.month + m.day};
  }
  function fmtTimeCT(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return "";
    return new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Chicago", hour: "numeric",
      minute: "2-digit"}).format(d) + " CT";
  }
  function parseCSV(text) {
    var rows = [], row = [], field = "", quoted = false;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (quoted) {
        if (c === '"') {
          if (text[i + 1] === '"') { field += '"'; i++; }
          else quoted = false;
        } else field += c;
      } else if (c === '"') quoted = true;
      else if (c === ",") { row.push(field); field = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(field); field = "";
        if (row.length > 1 || row[0] !== "") rows.push(row);
        row = [];
      } else field += c;
    }
    if (field !== "" || row.length) { row.push(field); rows.push(row); }
    if (!rows.length) return [];
    var head = rows[0];
    return rows.slice(1).map(function (r) {
      var o = {};
      head.forEach(function (h, j) { o[h] = r[j] || ""; });
      return o;
    });
  }
  function num(v) {
    if (v == null || v === "") return null;
    var n = parseFloat(v);
    return isNaN(n) ? null : n;
  }
  function rowToGame(r) {
    return {event_id: String(r.event_id || ""),
      date: r.date || "", tipoff: r.tipoff || "",
      home: r.home || "", away: r.away || "",
      home_short: r.home_short || r.home || "",
      away_short: r.away_short || r.away || "",
      neutral: String(r.neutral_site).toLowerCase() === "true",
      margin: num(r.margin), total: num(r.total),
      home_pts: num(r.home_pts), away_pts: num(r.away_pts),
      market_spread: num(r.market_spread),
      market_total: num(r.market_total),
      snapshot_at: r.snapshot_at || ""};
  }
  function mergeGames(lists) {
    var best = {};
    lists.forEach(function (games) {
      games.forEach(function (g) {
        var key = g.event_id
          ? "id|" + g.event_id
          : g.date + "|" + norm(g.home) + "|" + norm(g.away);
        if (!best[key] ||
            (g.snapshot_at || "") >= (best[key].snapshot_at || "")) {
          best[key] = g;
        }
      });
    });
    return Object.keys(best).map(function (k) { return best[k]; });
  }
  function fetchPredictions() {
    var bucket = Math.floor(Date.now() / 300000);
    return fetch(PREDICTIONS_URL + "?v=" + bucket)
      .then(function (r) {
        if (!r.ok) throw new Error("csv " + r.status);
        return r.text();
      }).then(function (t) {
        var games = parseCSV(t).map(rowToGame);
        if (games.length) {
          state.games = mergeGames([embedded.games || [], games]);
        }
      }).catch(function () {
        // Keep the embedded or last good payload.
      });
  }
  function matchGame(homeName, awayName, dateYmd, eventId) {
    var hk = norm(homeName), ak = norm(awayName), best = null;
    var id = String(eventId || "");
    if (id) {
      for (var i = 0; i < state.games.length; i++) {
        var g = state.games[i];
        if (String(g.event_id || "") === id) {
          var swapped = norm(g.home) === ak &&
            norm(g.away) === hk && hk !== ak;
          return {game: g, swapped: swapped, byId: true};
        }
      }
    }
    state.games.forEach(function (g) {
      var gh = norm(g.home), ga = norm(g.away), swapped;
      if (gh === hk && ga === ak) swapped = false;
      else if (gh === ak && ga === hk) swapped = true;
      else return;
      var score = (g.date === dateYmd ? 0 : 2) + (swapped ? 1 : 0);
      if (!best || score < best.score) {
        best = {game: g, swapped: swapped, score: score,
                byId: false};
      }
    });
    return best;
  }
  function plainSpread(homeShort, awayShort, margin) {
    if (margin == null) return "";
    if (Math.abs(margin) < 0.05) return "Pick'em";
    return (margin > 0 ? homeShort : awayShort) + " by " +
      Math.abs(margin).toFixed(1);
  }
  function plainLine(homeShort, awayShort, homeLine) {
    if (homeLine == null) return "";
    if (Math.abs(homeLine) < 0.05) return "Pick'em";
    return (homeLine < 0 ? homeShort : awayShort) + " by " +
      Math.abs(homeLine).toFixed(1);
  }
  function coverText(margin, homeLine, homeScore, awayScore, final) {
    if (margin == null || homeLine == null) return "";
    var homeBy = (homeScore - awayScore) + homeLine;
    var pickBy = margin >= 0 ? homeBy : -homeBy;
    if (Math.abs(pickBy) < 0.05) {
      return final ? "Our pick finished exactly on the line"
        : "Our pick is exactly on the line right now";
    }
    if (pickBy > 0) {
      return final ? "Our pick covered by " + pickBy.toFixed(1)
        : "Our pick is covering by " + pickBy.toFixed(1) +
          " right now";
    }
    return final
      ? "Our pick missed covering by " + Math.abs(pickBy).toFixed(1)
      : "Our pick is " + Math.abs(pickBy).toFixed(1) +
        " points short of covering right now";
  }
  function parseClockSeconds(clock) {
    if (clock == null) return null;
    var s = String(clock).trim();
    if (!s) return null;
    if (s.indexOf(":") !== -1) {
      var parts = s.split(":");
      if (parts.length !== 2) return null;
      var minutes = parseInt(parts[0], 10);
      var seconds = parseFloat(parts[1]);
      if (isNaN(minutes) || isNaN(seconds) || minutes < 0 ||
          seconds < 0 || seconds >= 60) return null;
      return minutes * 60 + seconds;
    }
    var bare = parseFloat(s);
    if (isNaN(bare) || bare < 0 || bare >= 60) return null;
    return bare;
  }
  function fractionRemaining(period, clock, statusName) {
    if (String(statusName || "").toUpperCase()
          .indexOf("HALFTIME") !== -1) return 0.5;
    var p = parseInt(period, 10);
    var seconds = parseClockSeconds(clock);
    if (isNaN(p) || seconds == null || p < 1) return null;
    if (p <= 4) {
      if (seconds > 720) return null;
      return ((4 - p) * 720 + seconds) / 2880;
    }
    if (seconds > 300) return null;
    return (seconds / 300) * (5 / 48);
  }
  function liveProjection(margin, total, homeScore, awayScore,
                          period, clock, statusName, stateName) {
    if (stateName !== "in") return null;
    var frac = fractionRemaining(period, clock, statusName);
    if (frac == null || (margin == null && total == null)) {
      return null;
    }
    var projMargin = margin == null ? null
      : (homeScore - awayScore) + margin * frac;
    var projTotal = total == null ? null
      : (homeScore + awayScore) + total * frac;
    var projHome = null, projAway = null;
    if (projMargin != null && projTotal != null) {
      projHome = (projTotal + projMargin) / 2;
      projAway = (projTotal - projMargin) / 2;
    }
    return {fractionRemaining: frac,
            projectedMargin: projMargin,
            projectedTotal: projTotal,
            projectedHome: projHome,
            projectedAway: projAway};
  }
  function projectedCoverCushion(projectedMargin, modelMargin,
                                 savedHomeLine) {
    if (projectedMargin == null || modelMargin == null ||
        savedHomeLine == null || modelMargin === 0) return null;
    var homeBy = projectedMargin + savedHomeLine;
    return modelMargin > 0 ? homeBy : -homeBy;
  }
  function paceClass(cushion) {
    if (cushion == null || Math.abs(cushion) < 0.05) return "";
    return cushion > 0 ? "pace-cover" : "pace-short";
  }
  function projectedCoverText(projectedMargin, modelMargin,
                              savedHomeLine) {
    var pickBy = projectedCoverCushion(projectedMargin,
                                       modelMargin,
                                       savedHomeLine);
    if (pickBy == null) {
      return "Spread: no saved pregame line to judge against";
    }
    if (Math.abs(pickBy) < 0.05) {
      return "Spread: projected to finish exactly on the " +
        "pregame line";
    }
    if (pickBy > 0) {
      return "Spread: projected to cover the pregame line by " +
        pickBy.toFixed(1);
    }
    return "Spread: projected short of the pregame line by " +
      Math.abs(pickBy).toFixed(1);
  }
  function totalPaceCushion(projectedTotal, modelTotal,
                            savedMarketTotal) {
    if (projectedTotal == null || modelTotal == null ||
        savedMarketTotal == null ||
        modelTotal === savedMarketTotal) return null;
    var diff = projectedTotal - savedMarketTotal;
    return modelTotal > savedMarketTotal ? diff : -diff;
  }
  function projectedTotalText(projectedTotal, modelTotal,
                              savedMarketTotal) {
    if (projectedTotal == null) return "";
    if (modelTotal == null || savedMarketTotal == null) {
      return "Total: no saved pregame total to judge against";
    }
    var diff = projectedTotal - savedMarketTotal;
    var lean = modelTotal === savedMarketTotal ? "no lean"
      : (modelTotal > savedMarketTotal ? "Over lean"
                                       : "Under lean");
    if (Math.abs(diff) < 0.05) {
      return "Total: " + lean +
        ", projected right on the pregame total";
    }
    return "Total: " + lean + ", projected " +
      Math.abs(diff).toFixed(1) +
      (diff > 0 ? " over" : " under") + " the pregame total";
  }
  function finalSpreadText(modelMargin, savedHomeLine,
                           homeScore, awayScore) {
    var cushion = projectedCoverCushion(homeScore - awayScore,
                                        modelMargin,
                                        savedHomeLine);
    if (cushion == null) {
      return "Spread: no saved pregame line to judge against";
    }
    if (Math.abs(cushion) < 0.05) return "Spread: push";
    if (cushion > 0) {
      return "Spread: covered by " + cushion.toFixed(1);
    }
    return "Spread: missed covering by " +
      Math.abs(cushion).toFixed(1);
  }
  function finalTotalText(modelTotal, savedMarketTotal,
                          homeScore, awayScore) {
    if (modelTotal == null || savedMarketTotal == null) {
      return "Total: no saved pregame total to judge against";
    }
    var diff = homeScore + awayScore - savedMarketTotal;
    var lean = modelTotal === savedMarketTotal ? "no lean"
      : (modelTotal > savedMarketTotal ? "Over lean"
                                       : "Under lean");
    if (Math.abs(diff) < 0.05) {
      return "Total: " + lean +
        ", push, finished right on the pregame total";
    }
    var side = diff > 0 ? "over" : "under";
    if (lean === "no lean") {
      return "Total: no lean, finished " +
        Math.abs(diff).toFixed(1) + " " + side +
        " the pregame total";
    }
    var hit = (diff > 0) === (lean === "Over lean");
    return "Total: " + lean + (hit ? " hit" : " missed") +
      ", finished " + Math.abs(diff).toFixed(1) + " " + side +
      " the pregame total";
  }
  function scoreFinal(modelMargin, savedHomeLine, modelTotal,
                      marketTotal, homeScore, awayScore) {
    var cushion = projectedCoverCushion(homeScore - awayScore,
                                        modelMargin,
                                        savedHomeLine);
    var spread = null;
    if (cushion != null) {
      spread = Math.abs(cushion) < 0.05 ? "P"
        : (cushion > 0 ? "W" : "L");
    }
    var ou = null;
    if (modelTotal != null && marketTotal != null &&
        modelTotal !== marketTotal) {
      var actual = homeScore + awayScore;
      if (Math.abs(actual - marketTotal) < 0.05) ou = "P";
      else {
        ou = (actual > marketTotal) ===
          (modelTotal > marketTotal) ? "W" : "L";
      }
    }
    return {spread: spread, ou: ou};
  }
  function cushionResult(cushion) {
    if (cushion == null) return null;
    if (Math.abs(cushion) < 0.05) return "P";
    return cushion > 0 ? "W" : "L";
  }
  function scoreLive(modelMargin, savedHomeLine, modelTotal,
                     marketTotal, homeScore, awayScore, period,
                     clock, statusName) {
    var proj = liveProjection(modelMargin, modelTotal, homeScore,
      awayScore, period, clock, statusName, "in");
    if (!proj || proj.projectedMargin == null) {
      return {spread: null, ou: null};
    }
    return {
      spread: cushionResult(projectedCoverCushion(
        proj.projectedMargin, modelMargin, savedHomeLine)),
      ou: cushionResult(totalPaceCushion(
        proj.projectedTotal, modelTotal, marketTotal))};
  }
  function isVoid(type) {
    var text = String((type && type.name) || "") + " " +
      String((type && type.detail) || "") + " " +
      String((type && type.shortDetail) || "");
    return /POSTPONED|CANCELED|CANCELLED/i.test(text);
  }
  function voidText(type) {
    var text = String((type && type.name) || "") + " " +
      String((type && type.detail) || "") + " " +
      String((type && type.shortDetail) || "");
    if (/CANCELED|CANCELLED/i.test(text)) return "Canceled";
    return "Postponed";
  }
  function competitorsOf(ev) {
    var comp = (ev.competitions || [])[0] || {};
    var home = null, away = null;
    (comp.competitors || []).forEach(function (c) {
      if (c.homeAway === "home") home = c; else away = c;
    });
    return {comp: comp, home: home, away: away};
  }
  function dailyRecord(dateYmd) {
    var out = {
      spread: {w: 0, l: 0, p: 0,
               projected: {w: 0, l: 0, p: 0, live: 0}},
      ou: {w: 0, l: 0, p: 0,
           projected: {w: 0, l: 0, p: 0, live: 0}}};
    state.events.forEach(function (ev) {
      var parts = competitorsOf(ev);
      var comp = parts.comp, home = parts.home, away = parts.away;
      var status = comp.status || {};
      var type = status.type || {};
      if (isVoid(type)) return;
      if (type.state !== "post" && type.state !== "in") return;
      if (!home || !away) return;
      var m = matchGame(home.team.displayName,
                        away.team.displayName, dateYmd, ev.id);
      if (!m) return;
      if (!m.byId && m.game.date !== dateYmd) return;
      var g = m.game, s = m.swapped ? -1 : 1;
      var margin = g.margin == null ? null : s * g.margin;
      var savedLine = g.market_spread == null
        ? null : s * g.market_spread;
      var homeScore = parseInt(home.score, 10) || 0;
      var awayScore = parseInt(away.score, 10) || 0;
      var scored = type.state === "post"
        ? scoreFinal(margin, savedLine, g.total, g.market_total,
                     homeScore, awayScore)
        : scoreLive(margin, savedLine, g.total, g.market_total,
                    homeScore, awayScore, status.period,
                    status.displayClock, type.name);
      ["spread", "ou"].forEach(function (key) {
        var r = scored[key];
        if (r !== "W" && r !== "L" && r !== "P") return;
        out[key].projected[r.toLowerCase()]++;
        if (type.state === "post") {
          out[key][r.toLowerCase()]++;
        } else {
          out[key].projected.live++;
        }
      });
    });
    return out;
  }
  function projectedRecordText(tally) {
    var proj = tally.projected || tally;
    var record = proj.w + "-" + proj.l +
      (proj.p ? "-" + proj.p : "");
    var text = "Projected: " + record;
    var counted = proj.w + proj.l;
    if (counted) {
      text += " · " +
        Math.round(1000 * proj.w / counted) / 10 + "%";
    }
    text += proj.live
      ? " · " + proj.live + " live counted"
      : " · no live games counted";
    return text;
  }
  function recordBox(label, tally) {
    var counted = tally.w + tally.l;
    var big = counted
      ? Math.round(1000 * tally.w / counted) / 10 + "%"
      : "0-0";
    var sub = counted
      ? tally.w + "-" + tally.l + " · " + counted +
        (counted === 1 ? " final" : " finals") + " counted"
      : "no finals counted yet";
    if (tally.p) {
      sub += " · " + tally.p +
        (tally.p === 1 ? " push" : " pushes");
    }
    return '<div class="live-record-box">' +
      '<div class="live-record-label">' + label + "</div>" +
      '<div class="live-record-big">' + big + "</div>" +
      '<div class="live-record-sub">' + sub + "</div>" +
      '<div class="live-record-projected">' +
      projectedRecordText(tally) + "</div>" +
      '<div class="live-record-sub">both vs saved ' +
      "pregame line</div></div>";
  }
  function fmtTipRow(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return "";
    return new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Chicago", weekday: "short",
      hour: "2-digit", minute: "2-digit"}).format(d)
      .replace(",", "");
  }
  function findMatchupRow(rows, away, home, tipText) {
    var awayKey = " " + norm(away) + " ";
    var homeKey = " " + norm(home) + " ";
    var candidates = [];
    rows.forEach(function (r, i) {
      var hay = " " + norm(r.search) + " ";
      if (hay.indexOf(awayKey) !== -1 &&
          hay.indexOf(homeKey) !== -1) candidates.push(i);
    });
    if (!candidates.length) return -1;
    if (tipText) {
      var tipKey = norm(tipText);
      for (var j = 0; j < candidates.length; j++) {
        if (norm(rows[candidates[j]].tip) === tipKey) {
          return candidates[j];
        }
      }
    }
    return candidates.length === 1 ? candidates[0] : -1;
  }
  function detailHtmlFromRow(row) {
    if (!row) return null;
    var detailRow = row.nextElementSibling;
    if (!detailRow || !detailRow.classList ||
        !detailRow.classList.contains("pred-detail")) return null;
    var detail = detailRow.querySelector(".matchup-detail");
    if (detail) {
      var clone = detail.cloneNode(true);
      if (clone.querySelectorAll) {
        clone.querySelectorAll("[id]").forEach(function (el) {
          el.removeAttribute("id");
        });
      }
      return clone.outerHTML;
    }
    // Fallback for a detail cell with no .matchup-detail wrapper:
    // clone the cell, drop the summary line, unwrap <details>.
    var td = detailRow.querySelector("td");
    if (!td || !td.cloneNode) return null;
    var cell = td.cloneNode(true);
    var summary = cell.querySelector
      ? cell.querySelector("summary") : null;
    if (summary && summary.remove) summary.remove();
    var inner = cell.querySelector
      ? cell.querySelector("details") : null;
    var html = inner ? inner.innerHTML : cell.innerHTML;
    if (!html) return null;
    return '<div class="matchup-detail">' + html + "</div>";
  }
  function extractMatchupDetail(doc, g) {
    if (g.event_id) {
      var byId = doc.querySelectorAll(
        'tr.pred-row[data-event-id="' +
        String(g.event_id).replace(/"/g, "") + '"]');
      if (byId && byId.length) {
        var hit = detailHtmlFromRow(byId[0]);
        if (hit) return hit;
      }
    }
    var rowEls = doc.querySelectorAll("tr.pred-row[data-search]");
    var rows = [];
    rowEls.forEach(function (row) {
      var cells = row.querySelectorAll("td");
      rows.push({search: row.getAttribute("data-search") || "",
                 tip: cells.length ? cells[0].textContent : ""});
    });
    var idx = findMatchupRow(rows, g.away, g.home,
                             fmtTipRow(g.tipoff));
    if (idx < 0) return null;
    return detailHtmlFromRow(rowEls[idx]);
  }
  function loadPredictionsDoc() {
    if (state.predictionsDoc) {
      return Promise.resolve(state.predictionsDoc);
    }
    if (state.predictionsPromise) return state.predictionsPromise;
    var bucket = Math.floor(Date.now() / 300000);
    state.predictionsPromise = fetch(
      "predictions.html?v=" + bucket).then(function (r) {
        if (!r.ok) throw new Error("predictions " + r.status);
        return r.text();
      }).then(function (text) {
        state.predictionsDoc = new DOMParser()
          .parseFromString(text, "text/html");
        return state.predictionsDoc;
      }).catch(function (err) {
        state.predictionsPromise = null;
        throw err;
      });
    return state.predictionsPromise;
  }
  function hideMatchupButton(gameId) {
    return '<button type="button" class="matchup-toggle ' +
      'matchup-toggle-bottom" data-matchup-toggle="' +
      esc(gameId) + '" data-matchup-hide-bottom="1" ' +
      'aria-expanded="true">Hide matchup details</button>';
  }
  function toggleMatchup(gameId) {
    if (state.expanded[gameId]) {
      delete state.expanded[gameId];
      if (state.detailStatus[gameId] === "error") {
        delete state.detailStatus[gameId];
      }
      return false;
    }
    state.expanded[gameId] = true;
    var g = state.cardGames[gameId];
    if (g) ensureDetail(gameId, g);
    return true;
  }
  function ensureDetail(gameId, g) {
    if (state.detailCache[gameId] ||
        state.detailStatus[gameId] === "loading") return;
    state.detailStatus[gameId] = "loading";
    loadPredictionsDoc().then(function (doc) {
      var html = extractMatchupDetail(doc, g);
      if (html) {
        state.detailCache[gameId] =
          '<div class="live-matchup-detail">' +
          '<p class="live-detail-label">Pregame matchup detail ' +
          "from Predictions</p>" + html + "</div>";
        delete state.detailStatus[gameId];
      } else {
        state.detailStatus[gameId] = "error";
      }
      render();
    }).catch(function () {
      state.detailStatus[gameId] = "error";
      render();
    });
  }
  function teamRow(comp, stateName, winner, hideScore) {
    var team = comp.team || {};
    var name = team.shortDisplayName || team.displayName || "";
    var logo = (team.logo && team.logo.indexOf("https://") === 0)
      ? '<img src="' + esc(team.logo) + '" alt="">' : "";
    var score = (stateName === "pre" || hideScore)
      ? "" : esc(comp.score || "0");
    return '<div class="live-team' + (winner ? " winner" : "") +
      '">' + logo + '<span class="name">' + esc(name) +
      '</span><span class="score">' + score + "</span></div>";
  }
  function card(ev, dateYmd) {
    var parts = competitorsOf(ev);
    var comp = parts.comp, home = parts.home, away = parts.away;
    var status = comp.status || {};
    var type = status.type || {};
    var voidGame = isVoid(type);
    var stateName = voidGame ? "pre" : (type.state || "pre");
    if (!home || !away) return "";
    var homeScore = parseInt(home.score, 10) || 0;
    var awayScore = parseInt(away.score, 10) || 0;
    var networks = [];
    (comp.broadcasts || []).forEach(function (b) {
      (b.names || []).forEach(function (n) { networks.push(n); });
    });
    var statusText;
    if (voidGame) statusText = voidText(type);
    else if (stateName === "post") {
      var detail = type.shortDetail || type.detail || "";
      statusText = /^final/i.test(detail) ? detail : "Final";
    } else if (stateName === "in") {
      statusText = type.shortDetail || type.detail || "Live";
    } else statusText = fmtTimeCT(ev.date);
    var pace = "";
    var m = matchGame(home.team.displayName,
                      away.team.displayName, dateYmd, ev.id);
    var gameId = String(ev.id ||
      (norm(away.team.displayName) + " at " +
       norm(home.team.displayName) + " " + dateYmd));
    var modelHtml = "";
    if (m) {
      var g = m.game, s = m.swapped ? -1 : 1;
      var homeShort = m.swapped ? g.away_short : g.home_short;
      var awayShort = m.swapped ? g.home_short : g.away_short;
      var margin = g.margin == null ? null : s * g.margin;
      var homePts = m.swapped ? g.away_pts : g.home_pts;
      var awayPts = m.swapped ? g.home_pts : g.away_pts;
      var odds = (comp.odds || [])[0] || {};
      var dkLine = num(odds.spread);
      var dkTotal = num(odds.overUnder);
      var provider = (odds.provider && odds.provider.name) || "";
      var savedLine = g.market_spread == null
        ? null : s * g.market_spread;
      var line = dkLine != null ? dkLine : savedLine;
      var marketTotal = dkTotal != null ? dkTotal : g.market_total;
      var lineLabel = dkLine != null
        ? (provider ? provider + " now" : "DraftKings now")
        : "Saved line (ESPN pickcenter)";
      var totalLabel = dkTotal != null
        ? (provider ? provider + " now" : "DraftKings now")
        : "saved, ESPN pickcenter";
      var lines = [];
      var modelLine = plainSpread(homeShort, awayShort, margin);
      if (modelLine) {
        var pred = (homePts != null && awayPts != null)
          ? " · predicted " + Math.round(awayPts) + "-" +
            Math.round(homePts)
          : "";
        lines.push('<p><span class="label">Model:</span> ' +
          esc(modelLine) + esc(pred) + "</p>");
      }
      if (line != null) {
        lines.push('<p><span class="label">' + esc(lineLabel) +
          ":</span> " +
          esc(plainLine(homeShort, awayShort, line)) + "</p>");
      }
      if (g.total != null) {
        var tot = '<p><span class="label">Totals:</span> model ' +
          g.total.toFixed(1);
        if (marketTotal != null) {
          tot += " vs market " + marketTotal.toFixed(1) +
            " (" + esc(totalLabel) + ")";
        }
        lines.push(tot + "</p>");
      }
      if (stateName === "in" && !voidGame) {
        var proj = liveProjection(margin, g.total, homeScore,
          awayScore, status.period, status.displayClock,
          type.name, stateName);
        if (proj && proj.projectedMargin != null) {
          var recalc = '<p class="live-recalc">' +
            '<span class="label">Live model:</span> ' +
            esc(plainSpread(homeShort, awayShort,
                            proj.projectedMargin));
          if (proj.projectedTotal != null) {
            recalc += ", total " + proj.projectedTotal.toFixed(1);
          }
          if (proj.projectedHome != null) {
            recalc += " · projected final " + esc(awayShort) +
              " " + Math.round(proj.projectedAway) + ", " +
              esc(homeShort) + " " +
              Math.round(proj.projectedHome);
          }
          lines.push(recalc + "</p>");
          pace = paceClass(projectedCoverCushion(
            proj.projectedMargin, margin, savedLine));
          var coverProj = projectedCoverText(
            proj.projectedMargin, margin, savedLine);
          var totalPace = paceClass(totalPaceCushion(
            proj.projectedTotal, g.total, g.market_total));
          var totalProj = projectedTotalText(
            proj.projectedTotal, g.total, g.market_total);
          if (coverProj) {
            lines.push("<p>" + (pace
              ? '<span class="' + pace + '-text">' +
                esc(coverProj) + "</span>"
              : esc(coverProj)) + "</p>");
          }
          if (totalProj) {
            lines.push("<p>" + (totalPace
              ? '<span class="' + totalPace + '-text">' +
                esc(totalProj) + "</span>"
              : esc(totalProj)) + "</p>");
          }
        }
      }
      if (stateName === "in" && !voidGame) {
        var cover = coverText(margin, line, homeScore, awayScore,
                              false);
        if (cover) {
          lines.push('<p class="live-cover">' + esc(cover) + "</p>");
        }
      }
      if (stateName === "post" && !voidGame) {
        var spreadCushion = projectedCoverCushion(
          homeScore - awayScore, margin, savedLine);
        var spreadPace = paceClass(spreadCushion);
        var spreadFinal = finalSpreadText(
          margin, savedLine, homeScore, awayScore);
        lines.push('<p class="live-cover">' + (spreadPace
          ? '<span class="' + spreadPace + '-text">' +
            esc(spreadFinal) + "</span>"
          : esc(spreadFinal)) + "</p>");
        var totalCushion = totalPaceCushion(
          homeScore + awayScore, g.total, g.market_total);
        var finalTotalPace = paceClass(totalCushion);
        var totalFinal = finalTotalText(
          g.total, g.market_total, homeScore, awayScore);
        lines.push('<p class="live-cover">' + (finalTotalPace
          ? '<span class="' + finalTotalPace + '-text">' +
            esc(totalFinal) + "</span>"
          : esc(totalFinal)) + "</p>");
      }
      var cardGame = {};
      Object.keys(g).forEach(function (k) { cardGame[k] = g[k]; });
      if (!cardGame.event_id && ev.id) {
        cardGame.event_id = String(ev.id);
      }
      state.cardGames[gameId] = cardGame;
      var expanded = !!state.expanded[gameId];
      var slot = "";
      if (expanded) {
        if (state.detailCache[gameId]) {
          slot = state.detailCache[gameId] +
            hideMatchupButton(gameId);
        } else if (state.detailStatus[gameId] === "error") {
          slot = '<div class="live-matchup-detail">' +
            '<p class="live-meta">Could not load the matchup ' +
            'detail here. <a href="predictions.html">Open ' +
            "Predictions</a></p></div>";
        } else {
          slot = '<div class="live-matchup-detail">' +
            '<p class="live-meta">Loading matchup detail...</p>' +
            "</div>";
        }
      }
      lines.push('<button type="button" class="matchup-toggle" ' +
        'data-matchup-toggle="' + esc(gameId) +
        '" aria-expanded="' + (expanded ? "true" : "false") +
        '">' + (expanded ? "Hide matchup details"
                         : "Matchup details") + "</button>" + slot);
      if (lines.length) {
        modelHtml = '<div class="live-model">' +
          lines.join("") + "</div>";
      }
    } else {
      modelHtml = '<div class="live-model"><p class="label">' +
        "No saved model prediction for this game yet.</p></div>";
    }
    var venue = (comp.venue || {}).fullName || "";
    var neutral = comp.neutralSite ? " · neutral site" : "";
    var awayWinner = stateName === "post" && !voidGame &&
      awayScore > homeScore;
    var homeWinner = stateName === "post" && !voidGame &&
      homeScore > awayScore;
    return '<article class="live-card' +
      (stateName === "in" ? " is-live" : "") +
      (pace ? " " + pace : "") + '">' +
      '<div class="live-status"><span class="' +
      (stateName === "in" ? "now" : "") + '">' +
      esc(statusText) + "</span><span>" +
      esc(networks.join(", ")) + "</span></div>" +
      teamRow(away, stateName, awayWinner, voidGame) +
      teamRow(home, stateName, homeWinner, voidGame) +
      (venue ? '<div class="live-venue">' + esc(venue) +
        esc(neutral) + "</div>" : "") +
      modelHtml + "</article>";
  }
  function stateOf(ev) {
    var comp = (ev.competitions || [])[0] || {};
    var type = (comp.status || {}).type || {};
    if (isVoid(type)) return "pre";
    return type.state || "pre";
  }
  function render() {
    var dateYmd = chicagoDate(0).ymd;
    var order = {in: 0, pre: 1, post: 2};
    var counts = {in: 0, pre: 0, post: 0};
    state.events.forEach(function (ev) { counts[stateOf(ev)]++; });
    var q = norm(state.search);
    var shown = state.events.filter(function (ev) {
      var st = stateOf(ev);
      if (state.filter === "live" && st !== "in") return false;
      if (state.filter === "upcoming" && st !== "pre") return false;
      if (state.filter === "final" && st !== "post") return false;
      if (q) {
        var parts = competitorsOf(ev);
        var hay = norm(ev.name || "");
        [parts.home, parts.away].forEach(function (c) {
          if (c && c.team) {
            hay += " " + norm(c.team.displayName) + " " +
              norm(c.team.shortDisplayName);
          }
        });
        (parts.comp.broadcasts || []).forEach(function (b) {
          hay += " " + norm((b.names || []).join(" "));
        });
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    }).sort(function (a, b) {
      var d = order[stateOf(a)] - order[stateOf(b)];
      if (d) return d;
      return String(a.date) < String(b.date) ? -1 : 1;
    });
    var record = dailyRecord(dateYmd);
    document.getElementById("live-record").innerHTML =
      recordBox("Spread today", record.spread) +
      recordBox("Over/under today", record.ou);
    document.getElementById("live-counts").textContent =
      counts.in + " live · " + counts.pre + " upcoming · " +
      counts.post + " final · " + state.events.length + " games";
    var stamp = document.getElementById("live-updated");
    if (state.updated) {
      stamp.textContent = "Scores updated " +
        fmtTimeCT(state.updated.toISOString()) +
        ". Checks every 30 seconds while this tab is visible.";
    }
    var err = document.getElementById("live-error");
    if (state.error) {
      err.textContent = state.error;
      err.style.display = "block";
    } else err.style.display = "none";
    document.getElementById("live-grid").innerHTML = shown.length
      ? shown.map(function (ev) { return card(ev, dateYmd); }).join("")
      : '<p class="live-meta">No games match.</p>';
  }
  function refresh() {
    if (typeof document !== "undefined" && document.hidden) return;
    state.cycles++;
    var jobs = [];
    if (state.cycles === 1 || state.cycles % 10 === 0) {
      jobs.push(fetchPredictions());
    }
    var url = ESPN + "?dates=" + chicagoDate(0).ymd +
      "&limit=50";
    jobs.push(fetch(url).then(function (r) {
      if (!r.ok) throw new Error("espn " + r.status);
      return r.json();
    }).then(function (d) {
      state.events = d.events || [];
      state.updated = new Date();
      state.error = "";
    }).catch(function () {
      state.error = state.events.length
        ? "Could not refresh scores from ESPN. Showing the last " +
          "scores that loaded."
        : "Could not load scores from ESPN right now. " +
          "This page will keep trying every 30 seconds.";
    }));
    Promise.all(jobs).then(render);
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = {state: state, card: card,
      matchGame: matchGame, mergeGames: mergeGames,
      parseCSV: parseCSV, rowToGame: rowToGame,
      isVoid: isVoid, voidText: voidText,
      liveProjection: liveProjection,
      fractionRemaining: fractionRemaining,
      parseClockSeconds: parseClockSeconds,
      plainSpread: plainSpread, plainLine: plainLine,
      coverText: coverText,
      projectedCoverText: projectedCoverText,
      projectedCoverCushion: projectedCoverCushion,
      paceClass: paceClass,
      scoreFinal: scoreFinal,
      scoreLive: scoreLive,
      dailyRecord: dailyRecord,
      recordBox: recordBox,
      projectedRecordText: projectedRecordText,
      projectedTotalText: projectedTotalText,
      totalPaceCushion: totalPaceCushion,
      finalSpreadText: finalSpreadText,
      finalTotalText: finalTotalText,
      findMatchupRow: findMatchupRow,
      hideMatchupButton: hideMatchupButton,
      toggleMatchup: toggleMatchup,
      extractMatchupDetail: extractMatchupDetail,
      fmtTipRow: fmtTipRow};
  }
  if (typeof document === "undefined") return;
  document.getElementById("live-grid").addEventListener(
    "click", function (e) {
      var btn = e.target.closest
        ? e.target.closest("[data-matchup-toggle]") : null;
      if (!btn) return;
      var gameId = btn.getAttribute("data-matchup-toggle");
      var fromBottom = btn.hasAttribute(
        "data-matchup-hide-bottom");
      var nowExpanded = toggleMatchup(gameId);
      render();
      if (fromBottom && !nowExpanded) {
        var tops = document.querySelectorAll(
          "[data-matchup-toggle]");
        for (var i = 0; i < tops.length; i++) {
          if (tops[i].getAttribute("data-matchup-toggle") ===
                gameId &&
              !tops[i].hasAttribute(
                "data-matchup-hide-bottom")) {
            var cardEl = tops[i].closest
              ? tops[i].closest(".live-card") : null;
            (cardEl || tops[i]).scrollIntoView(
              {behavior: "smooth", block: "start"});
            break;
          }
        }
      }
    });
  document.querySelectorAll("[data-live-filter]").forEach(
    function (btn) {
      btn.addEventListener("click", function () {
        state.filter = btn.getAttribute("data-live-filter");
        document.querySelectorAll("[data-live-filter]").forEach(
          function (b) {
            b.classList.toggle("active", b === btn);
          });
        render();
      });
    });
  document.getElementById("live-search").addEventListener(
    "input", function (e) {
      state.search = e.target.value;
      render();
    });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) refresh();
  });
  refresh();
  setInterval(refresh, REFRESH_MS);
})();
"""


def live_section_html(payload):
    """Body section for live.html, with the fallback payload."""
    embedded = json.dumps({"games": payload},
                          separators=(",", ":"))
    # A team name can never contain this, but keep the script
    # tag unbreakable on principle.
    embedded = embedded.replace("</", "<\\/")
    return f"""<section id="live">
<h2>Live scoreboard</h2>
<p class="lede">Today's NBA games from ESPN, checked every 30
seconds while this tab is visible, with our model spread and total
next to the market line where we have a prediction. During a game
the Live model line recalculates the spread and total from the
current score plus the pregame expectation for the time left. Tap
Matchup details on a card for the full pregame panel from
Predictions.</p>
<div class="live-record" id="live-record">
<div class="live-record-box">
<div class="live-record-label">Spread today</div>
<div class="live-record-big">0-0</div>
<div class="live-record-sub">no finals counted yet</div>
<div class="live-record-projected">Projected: 0-0 · no live games counted</div>
<div class="live-record-sub">both vs saved pregame line</div>
</div>
<div class="live-record-box">
<div class="live-record-label">Over/under today</div>
<div class="live-record-big">0-0</div>
<div class="live-record-sub">no finals counted yet</div>
<div class="live-record-projected">Projected: 0-0 · no live games counted</div>
<div class="live-record-sub">both vs saved pregame line</div>
</div>
</div>
<div class="live-controls">
<button type="button" data-live-filter="all" class="active">All</button>
<button type="button" data-live-filter="live">Live</button>
<button type="button" data-live-filter="upcoming">Upcoming</button>
<button type="button" data-live-filter="final">Final</button>
<input id="live-search" type="search" placeholder="Team or network"
 aria-label="Search team or network">
</div>
<p class="live-meta" id="live-counts">Loading games...</p>
<p class="live-meta" id="live-updated"></p>
<p class="live-meta">During a game, the card border follows
the spread pace: a
<span class="pace-cover-text">green border</span> means our
spread pick is projected to cover the saved pregame line, and a
<span class="pace-short-text">red border</span> means projected
short. The Spread and Total lines on each card are labeled
separately and each colored by its own pace, green on pace and
red off pace. On final cards those two lines show the result the
same way, green for a hit and red for a miss. The Projected line
in each record box adds the live games at their current pace to
the finals record.</p>
<div class="live-error" id="live-error" style="display:none"></div>
<div class="live-grid" id="live-grid"></div>
<p class="note">Scores, clock, network, venue, and the current
DraftKings line come from ESPN's public scoreboard. The market
line on a card is labeled "DraftKings now" when ESPN carries it;
if ESPN drops the line after tip, the card falls back to the line
saved in our latest predictions snapshot and labels it "Saved
line (ESPN pickcenter)". Pace lines and the record boxes always
grade against that saved pregame line, not the moving live line.
The Live model spread and total are simple clock pro-rate
arithmetic: current score plus the pregame expectation for the
fraction of the 48 minute game left (overtime pro-rated as 5
minutes against 48), with no pace blending and no fouling or
garbage-time adjustment, so late close games and blowouts will
move it. It is points only, carries no probability, and is not a
proven live betting edge. Postponed and canceled games show
their status and get no pace lines. Pregame model numbers refresh
from the predictions file on this site, so they move when a new
snapshot lands, not with every score check. Matchup details
loads the pregame panel from the current Predictions page when
tapped.</p>
</section>
<script>var LIVE_EMBEDDED = {embedded};</script>
<script>{LIVE_JS}</script>"""


def write_live_page(here, nav_html, css, datestamp, built, repo,
                    predictions_csv):
    """Write live.html next to the other split pages.

    datestamp may be the full header line ("Data through
    December 20, 2026 (415 games)") or just the date part; the
    header and footer are normalized either way so "Data
    through" never doubles. repo may be the full GitHub URL or
    the "owner/name" slug. predictions_csv is the path to
    data/predictions_2026_27.csv for the embedded fallback
    payload; a missing file embeds an empty payload and the
    browser fetch still fills the cards in.
    """
    here = Path(here)
    payload = payload_from_csv(predictions_csv)
    stamp = str(datestamp or "").strip()
    if stamp.lower().startswith("data through "):
        through = stamp[len("Data through "):].strip()
        header_stamp = stamp
    else:
        through = stamp
        header_stamp = f"Data through {stamp}" if stamp else ""
    repo_text = str(repo or "").strip()
    if repo_text.startswith("http://") or \
            repo_text.startswith("https://"):
        repo_url = repo_text
        repo_slug = repo_text.rstrip("/").split(
            "github.com/", 1)[-1]
    else:
        repo_slug = repo_text.strip("/")
        repo_url = f"https://github.com/{repo_slug}"
    body = (f"<h1>NBA Ratings</h1>\n"
            f'<p class="datestamp">{html.escape(header_stamp)}</p>\n'
            f"{nav_html}" + live_section_html(payload))
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="NBA team and player ratings for 2026-27, RonPom style: adjusted offense and defense, RPR player ratings, predictions, and live scores. No proven betting edge.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ccircle cx='50' cy='50' r='46' fill='%23e07b39'/%3E%3Cpath d='M4 50h92M50 4v92M18 18c14 14 14 50 0 64M82 18c-14 14-14 50 0 64' stroke='%230b0e13' stroke-width='5' fill='none'/%3E%3C/svg%3E">
<title>Live | NBA Ratings</title>
<style>{css}{LIVE_CSS}</style>
</head>
<body>
{body}
<footer>
<p>Data: ESPN public scoreboard and box scores. Code and full CSVs:
<a href="{html.escape(repo_url)}">{html.escape(repo_slug)} on GitHub</a>. Data through {html.escape(through)}. Built {html.escape(str(built))}. More:
<a href="best-mvp.html">Best MVP</a> &middot;
<a href="rpr-research.html">RPR research</a>.</p>
<p>Disclaimer: This site is for informational and entertainment purposes only. Nothing here is financial, investment, or betting advice, or a recommendation to place any wager. Predictions are statistical estimates, have no proven edge, and can be wrong. You are solely responsible for your own decisions. If you choose to bet, do so responsibly, only where legal, and never with money you cannot afford to lose.</p>
</footer>
</body>
</html>
"""
    out = here / "live.html"
    out.write_text(doc)
    print(f"Wrote {out}: {len(doc)} bytes, "
          f"{len(payload)} embedded predictions")
    return len(doc)
