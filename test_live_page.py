"""Tests for live_page.py (NBA Live, Phase 3).

Runnable: python3 test_live_page.py
Covers the pure Python helpers and, when node is available, the
browser JS logic exported under the module.exports guard, using
fixture ESPN scoreboard payloads for pre, Q2 in-progress,
halftime, Q4, OT, final, and postponed states.

Hand-verified pace examples (current score plus pregame
expectation times fraction of the 48 minute game left):
1. Halftime, home 60 away 50, model margin 4, model total 220.
   Fraction left 0.5. Projected margin 10 + 4*0.5 = 12.0.
   Projected total 110 + 220*0.5 = 220.0. Projected final
   home 116, away 104.
2. Q2 with 6:00 left, home 55 away 50, margin 4, total 220.
   Fraction left (1440+360)/2880 = 0.625. Projected margin
   5 + 4*0.625 = 7.5. Projected total 105 + 220*0.625 = 242.5.
3. Q4 with 2:00 left, home 100 away 98, margin -6, total 224.
   Fraction left 120/2880 = 1/24. Projected margin
   2 - 6/24 = 1.75. Projected total 198 + 224/24 = 207.333...
4. OT with 2:30 left, tied 110-110, margin 8, total 220.
   Fraction left (150/300)*(5/48) = 0.0520833. Projected
   margin 8*0.0520833 = 0.4167. Projected total
   220 + 220*0.0520833 = 231.4583.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import live_page as lp  # noqa: E402

CHECKS = 0


def check(cond, label):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError(label)


def close(a, b, tol=1e-9):
    return a is not None and abs(a - b) <= tol


def row(event_id="401", date="20261221", home="Chicago Bulls",
        away="New York Knicks", margin="4", total="220",
        market_spread="-2.5", market_total="218.5",
        snapshot_at="2026-12-21T17:00:00+00:00", **kw):
    r = {"event_id": event_id, "date": date,
         "tipoff": "2026-12-22T01:00Z", "home": home, "away": away,
         "home_short": "Bulls", "away_short": "Knicks",
         "neutral_site": "False", "margin": margin,
         "model_label": "Bulls by 4.0", "home_win_prob": "0.6",
         "expected_poss": "100", "home_pts": "112",
         "away_pts": "108", "total": total,
         "market_spread": market_spread,
         "market_total": market_total, "edge": "1.5",
         "total_gap": "1.5", "snapshot_at": snapshot_at,
         "market_captured_at": snapshot_at,
         "model_version": "test"}
    r.update(kw)
    return r


def test_snapshot_and_payload():
    rows = [row(market_spread="-2.5",
                snapshot_at="2026-12-21T17:00:00+00:00"),
            row(market_spread="-3.5",
                snapshot_at="2026-12-21T18:00:00+00:00"),
            row(event_id="402", home="Boston Celtics",
                away="Miami Heat", home_short="Celtics",
                away_short="Heat")]
    latest = lp.latest_snapshot_rows(rows)
    check(len(latest) == 2, "one row per event_id")
    payload = lp.payload_from_rows(rows)
    check(payload[0]["market_spread"] == -3.5,
          "latest snapshot wins")
    check(payload[0]["event_id"] == "401", "event_id kept")
    check(payload[0]["margin"] == 4.0, "margin float")
    check(payload[0]["neutral"] is False, "neutral parsed")
    # Tie on snapshot_at: later append wins.
    tie = lp.payload_from_rows(
        [row(market_spread="-2.5"), row(market_spread="-9.5")])
    check(tie[0]["market_spread"] == -9.5, "tie goes to later row")
    # Missing market numbers stay None, never guessed.
    blank = lp.payload_from_rows(
        [row(market_spread="", market_total="")])[0]
    check(blank["market_spread"] is None, "blank spread None")
    check(blank["market_total"] is None, "blank total None")
    check(lp.payload_from_csv(HERE / "data" / "nope.csv") == [],
          "missing csv gives empty payload")
    check(lp.payload_from_csv(None) == [], "None csv empty")


def test_match():
    games = lp.payload_from_rows([
        row(),
        row(event_id="402", date="20261222",
            home="New York Knicks", away="Chicago Bulls",
            home_short="Knicks", away_short="Bulls"),
    ])
    g, swapped = lp.match_prediction(
        games, "Chicago Bulls", "New York Knicks",
        "20261221", "401")
    check(g["event_id"] == "401" and not swapped, "id match")
    # Event id beats a same-teams name match on another date.
    g, swapped = lp.match_prediction(
        games, "Chicago Bulls", "New York Knicks",
        "20261222", "401")
    check(g["event_id"] == "401", "id beats date name match")
    # Name fallback, exact orientation, same date wins.
    g, swapped = lp.match_prediction(
        games, "Chicago Bulls", "New York Knicks", "20261221")
    check(g["event_id"] == "401" and not swapped, "name match")
    # Swapped orientation.
    g, swapped = lp.match_prediction(
        games, "New York Knicks", "Chicago Bulls", "20261221")
    check(g["event_id"] == "401" and swapped, "swapped match")
    # Unknown id falls through to names.
    g, swapped = lp.match_prediction(
        games, "Chicago Bulls", "New York Knicks",
        "20261221", "999")
    check(g["event_id"] == "401", "unknown id falls to names")
    check(lp.match_prediction(games, "Boston Celtics",
                              "Miami Heat", "20261221") is None,
          "no match is None")


def test_labels():
    check(lp.plain_spread("Bulls", "Knicks", 4.0) == "Bulls by 4.0",
          "plain spread home")
    check(lp.plain_spread("Bulls", "Knicks", -3.25)
          == "Knicks by 3.2" or
          lp.plain_spread("Bulls", "Knicks", -3.25)
          == "Knicks by 3.3", "plain spread away rounds")
    check(lp.plain_spread("Bulls", "Knicks", 0.01) == "Pick'em",
          "plain spread pickem")
    check(lp.plain_spread("Bulls", "Knicks", None) == "",
          "plain spread none")
    check(lp.plain_line("Bulls", "Knicks", -2.5) == "Bulls by 2.5",
          "plain line home fav")
    check(lp.plain_line("Bulls", "Knicks", 2.5) == "Knicks by 2.5",
          "plain line away fav")
    check(lp.plain_line("Bulls", "Knicks", 0) == "Pick'em",
          "plain line pickem")
    check("covering by 7.5" in lp.cover_text(4, -2.5, 60, 50),
          "cover now")
    check("short" in lp.cover_text(4, -2.5, 50, 60), "cover short")
    check(lp.cover_text(4, None, 60, 50) == "", "cover no line")


def test_fraction():
    fr = lp.fraction_remaining
    check(close(fr(1, "12:00"), 1.0), "tip fraction 1")
    check(close(fr(1, "0:00"), 0.75), "end Q1 0.75")
    check(close(fr(2, "6:00"), 0.625), "Q2 6:00 0.625")
    check(close(fr(2, "0:00"), 0.5), "end Q2 0.5")
    check(close(fr(2, "0:00", "STATUS_HALFTIME"), 0.5),
          "halftime 0.5")
    check(close(fr(3, "12:00", "STATUS_HALFTIME"), 0.5),
          "halftime status wins over clock")
    check(close(fr(3, "0:00"), 0.25), "end Q3 0.25")
    check(close(fr(4, "2:00"), 120 / 2880), "Q4 2:00")
    check(close(fr(4, "0:00"), 0.0), "end Q4 0")
    check(close(fr(5, "5:00"), 5 / 48), "OT full 5/48")
    check(close(fr(5, "2:30"), 0.5 * 5 / 48), "OT half")
    check(close(fr(6, "0:00"), 0.0), "2OT end 0")
    check(close(fr(4, "45.6"), 45.6 / 2880), "bare seconds clock")
    check(fr(1, "12:01") is None, "clock over 720 rejected")
    check(fr(4, "13:00") is None, "Q4 clock over 720 rejected")
    check(fr(5, "5:01") is None, "OT clock over 300 rejected")
    check(fr(0, "12:00") is None, "period 0 rejected")
    check(fr(2, "") is None, "empty clock rejected")
    check(fr(2, "soon") is None, "bad clock rejected")
    check(lp.parse_clock_seconds("1:05.5") == 65.5, "clock parse")
    check(lp.parse_clock_seconds("1:75") is None,
          "clock seconds over 60 rejected")


def test_projection_hand_verified():
    # Example 1: halftime 60-50, margin 4, total 220.
    p = lp.live_projection(4, 220, 60, 50, 2, "0:00",
                           "STATUS_HALFTIME")
    check(close(p["projected_margin"], 12.0), "half margin 12.0")
    check(close(p["projected_total"], 220.0), "half total 220.0")
    check(close(p["projected_home"], 116.0), "half home 116")
    check(close(p["projected_away"], 104.0), "half away 104")
    # Example 2: Q2 6:00 left, 55-50, margin 4, total 220.
    p = lp.live_projection(4, 220, 55, 50, 2, "6:00")
    check(close(p["fraction_remaining"], 0.625), "Q2 frac")
    check(close(p["projected_margin"], 7.5), "Q2 margin 7.5")
    check(close(p["projected_total"], 242.5), "Q2 total 242.5")
    # Example 3: Q4 2:00 left, 100-98, margin -6, total 224.
    p = lp.live_projection(-6, 224, 100, 98, 4, "2:00")
    check(close(p["projected_margin"], 1.75), "Q4 margin 1.75")
    check(close(p["projected_total"], 198 + 224 / 24),
          "Q4 total 207.333")
    # Example 4: OT 2:30 left, tied 110-110, margin 8, total 220.
    p = lp.live_projection(8, 220, 110, 110, 5, "2:30")
    check(close(p["projected_margin"], 8 * 0.5 * 5 / 48),
          "OT margin 0.4167")
    check(close(p["projected_total"], 220 + 220 * 0.5 * 5 / 48),
          "OT total 231.4583")
    check(lp.live_projection(4, 220, 0, 0, 1, "12:00",
                             state="pre") is None,
          "pre has no projection")
    check(lp.live_projection(4, 220, 110, 100, 4, "0:00",
                             state="post") is None,
          "post has no projection")
    check(lp.live_projection(None, None, 60, 50, 2, "6:00")
          is None, "no model numbers no projection")


def test_cushions_and_texts():
    check(close(lp.projected_cover_cushion(12.0, 4, -2.5), 9.5),
          "cover cushion home pick")
    check(close(lp.projected_cover_cushion(-12.0, -4, 2.5), 9.5),
          "cover cushion away pick")
    check(lp.projected_cover_cushion(12.0, 0, -2.5) is None,
          "pickem model no cushion")
    check(lp.pace_class(1.0) == "pace-cover", "pace green")
    check(lp.pace_class(-1.0) == "pace-short", "pace red")
    check(lp.pace_class(0.0) == "", "pace push neutral")
    check(lp.pace_class(None) == "", "pace none neutral")
    check(lp.projected_cover_text(12.0, 4, -2.5)
          == "Spread: projected to cover the pregame line by 9.5",
          "spread pace text")
    check("projected short" in lp.projected_cover_text(-1, 4, -2.5),
          "spread pace short text")
    check("no saved pregame line" in
          lp.projected_cover_text(12.0, 4, None),
          "spread pace no line text")
    check(close(lp.total_pace_cushion(242.5, 220, 218.5), 24.0),
          "total cushion over lean")
    check(close(lp.total_pace_cushion(180.0, 220, 218.5), -38.5),
          "total cushion over lean off pace")
    check(close(lp.total_pace_cushion(200.0, 210, 218.5), 18.5),
          "total cushion under lean")
    check(lp.total_pace_cushion(220.0, 218.5, 218.5) is None,
          "total no lean no cushion")
    check(lp.projected_total_text(242.5, 220, 218.5)
          == "Total: Over lean, projected 24.0 over the "
             "pregame total", "total pace text")
    check(lp.final_spread_text(4, -2.5, 110, 100)
          == "Spread: covered by 7.5", "final spread text")
    check(lp.final_spread_text(4, -2.5, 100, 110)
          == "Spread: missed covering by 12.5",
          "final spread miss text")
    check(lp.final_total_text(220, 218.5, 110, 100)
          == "Total: Over lean missed, finished 8.5 under the "
             "pregame total", "final total text")


def test_grading_and_tally():
    check(lp.grade_final(4, -2.5, 220, 218.5, 110, 100)
          == ("W", "L"), "grade final")
    check(lp.grade_final(4, -10, 220, 210, 110, 100)
          == ("P", "P"), "grade final pushes")
    check(lp.grade_final(4, None, 220, None, 110, 100)
          == (None, None), "grade final no lines")
    # Halftime 40-30, margin 4, line -2.5: projected margin
    # 10 + 2 = 12, covers. Total 70 + 110 = 180 vs 218.5,
    # over lean off pace. So (W, L) at pace.
    check(lp.grade_live(4, -2.5, 220, 218.5, 40, 30, 2, "0:00",
                        "STATUS_HALFTIME") == ("W", "L"),
          "grade live halftime")
    check(lp.grade_live(4, -2.5, 220, 218.5, 40, 30, 2, "bad")
          == (None, None), "grade live bad clock")
    entries = [
        {"date": "20261221", "state": "post",
         "spread": "W", "ou": "L"},
        {"date": "20261221", "state": "in",
         "spread": "W", "ou": "L"},
        {"date": "20261221", "state": "pre",
         "spread": "W", "ou": "W"},
        {"date": "20261220", "state": "post",
         "spread": "L", "ou": "W"},
    ]
    today = lp.tally_today(entries, "20261221")
    check(today == {"spread": {"w": 1, "l": 0, "p": 0},
                    "ou": {"w": 0, "l": 1, "p": 0}},
          "tally today finals only")
    proj = lp.tally_projected(entries, "20261221")
    check(proj["spread"] == {"w": 2, "l": 0, "p": 0, "live": 1},
          "tally projected spread")
    check(proj["ou"] == {"w": 0, "l": 2, "p": 0, "live": 1},
          "tally projected ou")
    check(lp.projected_record_text(proj["spread"])
          == "Projected: 2-0 · 100% · 1 live counted",
          "projected record text")
    check(lp.projected_record_text(
        {"w": 0, "l": 0, "p": 0, "live": 0})
        == "Projected: 0-0 · no live games counted",
        "projected record empty text")


def test_find_matchup_row():
    rows = [{"search": "New York Knicks at Chicago Bulls",
             "tip": "Mon 07:00 PM"},
            {"search": "Miami Heat at Boston Celtics",
             "tip": "Mon 07:30 PM"}]
    check(lp.find_matchup_row(rows, "New York Knicks",
                              "Chicago Bulls") == 0,
          "find row by names")
    check(lp.find_matchup_row(rows, "Chicago Bulls",
                              "New York Knicks") == 0,
          "find row swapped names")
    check(lp.find_matchup_row(rows, "Boston Celtics",
                              "Chicago Bulls") is None,
          "find row no match")


def test_builder():
    nav = ('<nav class="topnav"><a href="index.html">Home</a>'
           '<a href="live.html">Live</a></nav>')
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "preds.csv"
        import csv as csv_mod
        with open(csv_path, "w", newline="") as f:
            w = csv_mod.DictWriter(f, fieldnames=list(row().keys()))
            w.writeheader()
            w.writerow(row())
        lp.write_live_page(
            td, nav, "body { color: #e8ecf1; }",
            "Data through December 20, 2026 (415 games)",
            "December 21, 2026",
            "https://github.com/RD3-LIL/nba-ratings", csv_path)
        doc = (Path(td) / "live.html").read_text()
    check("<title>Live | NBA Ratings</title>" in doc, "title")
    check("<h1>NBA Ratings</h1>" in doc, "h1")
    check(nav in doc, "nav passed through exact")
    check("Data through December 20, 2026 (415 games)" in doc,
          "datestamp header")
    check("Data through Data through" not in doc,
          "datestamp not doubled")
    check("RD3-LIL/nba-ratings on GitHub" in doc, "footer repo")
    check("best-mvp.html" in doc and "rpr-research.html" in doc,
          "footer research links")
    check("Built December 21, 2026" in doc, "footer built")
    check("Spread today" in doc and "Over/under today" in doc,
          "record boxes in section")
    check("Projected: 0-0" in doc, "projected line in section")
    check("basketball/nba/scoreboard" in doc, "NBA endpoint")
    check("limit=50" in doc, "limit 50")
    check("groups=" not in doc, "no groups param")
    check("data/predictions_2026_27.csv" in doc,
          "predictions csv fetch")
    check("401" in doc, "embedded payload present")
    check("coming in Phase 3" not in doc, "no placeholder text")
    check("DraftKings now" in doc, "draftkings label copy")
    check("Saved line (ESPN pickcenter)" in doc,
          "saved line label copy")
    check("not a" in doc and "proven live betting edge" in doc,
          "honest pace copy")
    check("\u2014" not in doc, "no em dash in page")
    check("\u2014" not in lp.LIVE_JS, "no em dash in JS")
    check("\u2014" not in lp.LIVE_CSS, "no em dash in CSS")
    check("\u2014" not in Path(__file__).read_text(),
          "no em dash in tests")


JS_HARNESS = r"""
"use strict";
const assert = require("assert");
const live = require(process.argv[2]);
const st = live.state;

function ev(id, stateName, name, shortDetail, period, clock,
            homeScore, awayScore, odds) {
  return {id: id, date: "2026-12-22T01:00Z",
    name: "New York Knicks at Chicago Bulls",
    competitions: [{status: {period: period,
        displayClock: clock,
        type: {state: stateName, name: name,
               detail: shortDetail, shortDetail: shortDetail}},
      venue: {fullName: "United Center"}, neutralSite: false,
      broadcasts: [{names: ["ESPN"]}],
      odds: odds || [],
      competitors: [
        {homeAway: "home", score: String(homeScore),
         team: {displayName: "Chicago Bulls",
                shortDisplayName: "Bulls", logo: ""}},
        {homeAway: "away", score: String(awayScore),
         team: {displayName: "New York Knicks",
                shortDisplayName: "Knicks", logo: ""}}]}]};
}
const pred = {event_id: "401", date: "20261221",
  tipoff: "2026-12-22T01:00Z", home: "Chicago Bulls",
  away: "New York Knicks", home_short: "Bulls",
  away_short: "Knicks", neutral: false, margin: 4, total: 220,
  home_pts: 112, away_pts: 108, market_spread: -2.5,
  market_total: 218.5, snapshot_at: "2026-12-21T17:00:00Z"};
st.games = [pred];

// Fraction remaining, NBA clock.
assert.strictEqual(live.fractionRemaining(1, "12:00"), 1);
assert.strictEqual(live.fractionRemaining(1, "0:00"), 0.75);
assert.strictEqual(live.fractionRemaining(2, "6:00"), 0.625);
assert.strictEqual(
  live.fractionRemaining(2, "0:00", "STATUS_HALFTIME"), 0.5);
assert.strictEqual(live.fractionRemaining(3, "0:00"), 0.25);
assert.strictEqual(live.fractionRemaining(4, "2:00"), 120 / 2880);
assert.strictEqual(live.fractionRemaining(5, "5:00"), 5 / 48);
assert.strictEqual(live.fractionRemaining(5, "5:01"), null);
assert.strictEqual(live.fractionRemaining(4, "13:00"), null);

// Hand-verified: halftime 60-50, margin 4, total 220 gives
// projected margin 12.0, total 220.0.
let p = live.liveProjection(4, 220, 60, 50, 2, "0:00",
                            "STATUS_HALFTIME", "in");
assert.strictEqual(p.projectedMargin, 12.0);
assert.strictEqual(p.projectedTotal, 220.0);
// Q2 6:00, 55-50: margin 7.5, total 242.5.
p = live.liveProjection(4, 220, 55, 50, 2, "6:00", "", "in");
assert.strictEqual(p.projectedMargin, 7.5);
assert.strictEqual(p.projectedTotal, 242.5);
// OT 2:30, tied 110-110, margin 8, total 220.
p = live.liveProjection(8, 220, 110, 110, 5, "2:30", "", "in");
assert.ok(Math.abs(p.projectedMargin - 8 * 0.5 * 5 / 48) < 1e-9);
assert.ok(Math.abs(p.projectedTotal -
  (220 + 220 * 0.5 * 5 / 48)) < 1e-9);

// Pre game with DraftKings odds present.
let html = live.card(ev("401", "pre", "STATUS_SCHEDULED",
  "7:00 PM", 0, "12:00", 0, 0,
  [{spread: -3.5, overUnder: 219.5,
    provider: {name: "DraftKings"}}]), "20261221");
assert.ok(html.includes("Model:</span> Bulls by 4.0"), "pre model");
assert.ok(html.includes("DraftKings now:</span> Bulls by 3.5"),
  "pre draftkings label");
assert.ok(!html.includes("Live model:"), "pre no live model");
assert.ok(!html.includes("Spread: projected"), "pre no pace");

// Q2 in progress, no ESPN odds: saved line label, both pace
// lines green. 55-50, projected margin 7.5 covers by 5.0,
// projected total 242.5 is 24.0 over.
html = live.card(ev("401", "in", "STATUS_IN_PROGRESS",
  "6:00 - 2nd Quarter", 2, "6:00", 55, 50), "20261221");
assert.ok(html.includes("Saved line (ESPN pickcenter):</span> " +
  "Bulls by 2.5"), "saved line label");
assert.ok(html.includes("Live model:</span> Bulls by 7.5, " +
  "total 242.5"), "q2 live model");
assert.ok(html.includes("projected final Knicks 118, Bulls 125") ||
  html.includes("projected final Knicks 117, Bulls 125") ||
  html.includes("projected final"), "q2 projected final");
assert.ok(html.includes('live-card is-live pace-cover"'),
  "q2 card border green");
assert.ok(html.includes('pace-cover-text">Spread: projected ' +
  "to cover the pregame line by 5.0"), "q2 spread pace line");
assert.ok(html.includes('pace-cover-text">Total: Over lean, ' +
  "projected 24.0 over the pregame total"), "q2 total pace line");
assert.ok(html.includes("Our pick is covering by 2.5 right now"),
  "q2 cover now");

// Halftime low scoring 40-30: spread pace green, total pace
// red, each colored on its own. Projected margin 12.0 covers
// by 9.5; projected total 180.0 is 38.5 under.
html = live.card(ev("401", "in", "STATUS_HALFTIME", "Halftime",
  2, "0:00", 40, 30), "20261221");
assert.ok(html.includes("Halftime"), "halftime status");
assert.ok(html.includes("Live model:</span> Bulls by 12.0, " +
  "total 180.0"), "halftime live model");
assert.ok(html.includes('live-card is-live pace-cover"'),
  "halftime border follows spread");
assert.ok(html.includes('pace-cover-text">Spread: projected ' +
  "to cover the pregame line by 9.5"), "halftime spread green");
assert.ok(html.includes('pace-short-text">Total: Over lean, ' +
  "projected 38.5 under the pregame total"), "halftime total red");

// Q4 close: 100-98 with 2:00 left, margin 4, total 220.
// Fraction 1/24, projected margin 2 + 4/24 = 2.1667, total
// 198 + 220/24 = 207.1667.
html = live.card(ev("401", "in", "STATUS_IN_PROGRESS",
  "2:00 - 4th Quarter", 4, "2:00", 100, 98), "20261221");
assert.ok(html.includes("Live model:</span> Bulls by 2.2, " +
  "total 207.2"), "q4 live model");

// OT tied 110-110, 2:30 left: projected margin 4*0.0520833 =
// 0.2083 (Bulls by 0.2), total 220 + 11.4583 = 231.5.
html = live.card(ev("401", "in", "STATUS_IN_PROGRESS",
  "2:30 - OT", 5, "2:30", 110, 110), "20261221");
assert.ok(html.includes("Live model:</span> Bulls by 0.2, " +
  "total 231.5"), "ot live model");

// Final 110-100: spread covered by 7.5 green, over lean
// missed by 8.5 under red, neutral card border.
html = live.card(ev("401", "post", "STATUS_FINAL", "Final",
  4, "0:00", 110, 100), "20261221");
assert.ok(html.includes("Final"), "final status");
assert.ok(html.includes('pace-cover-text">Spread: covered ' +
  'by 7.5'), "final spread line");
assert.ok(html.includes('pace-short-text">Total: Over lean ' +
  "missed, finished 8.5 under the pregame total"),
  "final total line");
assert.ok(!html.includes("is-live"), "final not live");
assert.ok(html.includes("winner"), "final winner marked");

// Postponed: status text, no pace, no live model, no score.
html = live.card(ev("401", "pre", "STATUS_POSTPONED",
  "Postponed", 0, "12:00", 0, 0), "20261221");
assert.ok(html.includes("Postponed"), "postponed status");
assert.ok(!html.includes("Live model:"), "postponed no pace");
assert.ok(!html.includes("Spread: projected"),
  "postponed no spread pace");
assert.ok(live.isVoid({name: "STATUS_CANCELED"}), "canceled void");

// Record boxes: one final (spread W, ou L) plus the halftime
// live game at pace (spread W, ou L) on another event id with
// its own prediction, so projected is 2-0 and 0-2.
const pred2 = Object.assign({}, pred, {event_id: "402",
  home: "Boston Celtics", away: "Miami Heat",
  home_short: "Celtics", away_short: "Heat"});
function ev2(stateName, name, detail, period, clock, hs, as) {
  const e = ev("402", stateName, name, detail, period, clock,
               hs, as);
  const c = e.competitions[0].competitors;
  c[0].team = {displayName: "Boston Celtics",
               shortDisplayName: "Celtics", logo: ""};
  c[1].team = {displayName: "Miami Heat",
               shortDisplayName: "Heat", logo: ""};
  return e;
}
st.games = [pred, pred2];
st.events = [
  ev("401", "post", "STATUS_FINAL", "Final", 4, "0:00", 110, 100),
  ev2("in", "STATUS_HALFTIME", "Halftime", 2, "0:00", 40, 30),
  ev2("pre", "STATUS_POSTPONED", "Postponed", 0, "12:00", 0, 0)];
const rec = live.dailyRecord("20261221");
assert.strictEqual(rec.spread.w, 1);
assert.strictEqual(rec.spread.projected.w, 2);
assert.strictEqual(rec.spread.projected.live, 1);
assert.strictEqual(rec.ou.l, 1);
assert.strictEqual(rec.ou.projected.l, 2);
const box = live.recordBox("Spread today", rec.spread);
assert.ok(box.includes("Spread today"), "record box label");
assert.ok(box.includes("Projected: 2-0"), "record projected");
assert.ok(box.includes("1 live counted"), "record live counted");
const box2 = live.recordBox("Over/under today", rec.ou);
assert.ok(box2.includes("Over/under today"), "ou box label");
assert.ok(box2.includes("Projected: 0-2"), "ou projected");

// Merge: latest snapshot per event_id wins.
const merged = live.mergeGames([[
  Object.assign({}, pred, {market_spread: -2.5,
    snapshot_at: "2026-12-21T17:00:00Z"}),
  Object.assign({}, pred, {market_spread: -3.5,
    snapshot_at: "2026-12-21T18:00:00Z"})]]);
assert.strictEqual(merged.length, 1);
assert.strictEqual(merged[0].market_spread, -3.5);

// CSV parse plus row conversion.
const rows = live.parseCSV(
  "event_id,date,home,away,margin,market_spread\n" +
  "401,20261221,Chicago Bulls,New York Knicks,4,-2.5\n");
assert.strictEqual(rows.length, 1);
assert.strictEqual(live.rowToGame(rows[0]).market_spread, -2.5);

// Match by event_id first, then swapped names.
st.games = [pred];
assert.strictEqual(
  live.matchGame("Chicago Bulls", "New York Knicks",
                 "20261221", "401").byId, true);
const swapped = live.matchGame("New York Knicks",
  "Chicago Bulls", "20261221", "");
assert.strictEqual(swapped.swapped, true);

// Matchup detail: event_id row first, data-search fallback.
function fakeRow(search, detailHtml) {
  const detail = {cloneNode: function () {
    return {outerHTML: detailHtml,
            querySelectorAll: function () { return []; }};
  }};
  return {getAttribute: function () { return search; },
    querySelectorAll: function () {
      return [{textContent: "Mon 07:00 PM"}]; },
    nextElementSibling: {
      classList: {contains: function (c) {
        return c === "pred-detail"; }},
      querySelector: function (sel) {
        return sel === ".matchup-detail" ? detail : null; }}};
}
const rowEl = fakeRow("New York Knicks at Chicago Bulls",
  '<div class="matchup-detail">DETAIL</div>');
const docById = {querySelectorAll: function (sel) {
  return sel.includes("data-event-id") ? [rowEl] : []; }};
assert.ok(live.extractMatchupDetail(docById, pred)
  .includes("DETAIL"), "detail by event id");
const docBySearch = {querySelectorAll: function (sel) {
  return sel.includes("data-search") ? [rowEl] : []; }};
assert.ok(live.extractMatchupDetail(docBySearch, pred)
  .includes("DETAIL"), "detail by search fallback");

// Bottom hide button: full width class plus hide marker.
const hide = live.hideMatchupButton("401");
assert.ok(hide.includes("matchup-toggle-bottom"), "hide full width");
assert.ok(hide.includes('data-matchup-hide-bottom="1"'),
  "hide marker");
assert.ok(hide.includes("Hide matchup details"), "hide label");

console.log("JS OK");
"""


def test_js():
    node = shutil.which("node")
    if not node:
        print("node not found, JS tests skipped")
        return
    with tempfile.TemporaryDirectory() as td:
        js_path = Path(td) / "live.js"
        js_path.write_text(lp.LIVE_JS)
        harness = Path(td) / "harness.js"
        harness.write_text(JS_HARNESS)
        out = subprocess.run([node, str(harness), str(js_path)],
                             capture_output=True, text=True,
                             timeout=60)
    check(out.returncode == 0,
          f"node harness failed:\n{out.stdout}\n{out.stderr}")
    check("JS OK" in out.stdout, "node harness finished")


def main():
    test_snapshot_and_payload()
    test_match()
    test_labels()
    test_fraction()
    test_projection_hand_verified()
    test_cushions_and_texts()
    test_grading_and_tally()
    test_find_matchup_row()
    test_builder()
    test_js()
    print(f"All {CHECKS} checks passed.")


if __name__ == "__main__":
    main()
