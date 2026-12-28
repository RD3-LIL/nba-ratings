#!/usr/bin/env python3
"""Fixture tests for NBA betting Phase 4. Run: python3 test_betting.py

All payloads are invented NBA-shaped fixtures in temp dirs only.
Nothing is written to data/betting-history/.

Hand checks baked into the fixture (Spurs home vs Lakers):
  - Model margin 2.0, market_spread -1.5 (Spurs favored by 1.5),
    so edge = 2.0 + (-1.5) = +0.5, model pick is Spurs.
  - Model total 228 vs Playbook total 224.5, lean is Over.
  - Spread splits bets 58% Spurs, money 78% Spurs: gap 78-58=20
    toward Spurs, sharp_spread fires and agrees (green).
  - Total splits bets 74% Over, money 52% Over: gap 52-74=-22
    toward Under, sharp_total fires, disagrees with Over lean
    (plain). 74% of bets on Over also fires fade_public_total
    on Under (plain).
  - Moneyline splits bets 30% Spurs, money 55% Spurs: gap 25
    toward Spurs, ml_sharp fires and agrees (green).
  - Playbook spread moved Lakers by 1.5 (home line +1.5) in the
    first grab to Spurs by 1.5 (home line -1.5) in the last
    pre-tip grab: moved toward Spurs, and 58% of spread bets are
    on Spurs, so move_with_public fires and agrees (green).
  - Flipped provider orientation: provider lists Lakers as home
    with home line +1.5, which normalizes to Spurs home line
    -1.5, and provider bets 42% on Lakers normalizes to 58% on
    Spurs.
  - Grading fixture final Spurs 118, Lakers 110: home margin 8
    covers Spurs by 1.5, total 228 goes Over 224.5, so spread
    signals win and the Under total signals lose.
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import betting as bt
import collect_betting as cb
import track_signals as ts_mod

CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg
    print(f"ok {CHECKS}: {msg}")


ROW = {"home": "San Antonio Spurs", "away": "Los Angeles Lakers",
       "home_short": "Spurs", "away_short": "Lakers",
       "date": "20261222", "tipoff": "2026-12-23T01:00:00Z",
       "margin": 2.0, "market_spread": -1.5, "edge": 0.5,
       "total": 228.0, "market_total": 224.5}


def playbook_game(date="2026-12-22", spread_home=-1.5, flipped=False):
    game = {
        "date": date, "startTime": "2026-12-23T01:00:00Z",
        "homeTeamName": "San Antonio Spurs",
        "awayTeamName": "Los Angeles Lakers",
        "lines": {"spread": {"home": spread_home,
                             "away": -spread_home},
                  "total": 224.5,
                  "moneyline": {"home": -125, "away": 105}},
        "splits": {
            "spread": {"bets": {"homePercent": 58, "awayPercent": 42},
                       "money": {"homePercent": 78,
                                 "awayPercent": 22}},
            "total": {"bets": {"overPercent": 74,
                               "underPercent": 26},
                      "money": {"overPercent": 52,
                                "underPercent": 48}},
            "moneyline": {"bets": {"homePercent": 30,
                                   "awayPercent": 70},
                          "money": {"homePercent": 55,
                                    "awayPercent": 45}},
        },
    }
    if flipped:
        game = bt._flip_playbook(game)
    return game


def propline_event(flipped=False):
    books = {
        "pinnacle": {"spread_home": -1.5, "spread_home_price": -110,
                     "total": 224.5, "ml_home": -125},
        "draftkings": {"spread_home": -1.5, "spread_home_price": -112,
                       "total": 225.0, "ml_home": -130},
        "fanduel": {"spread_home": -2.0, "spread_home_price": -108,
                    "total": 224.0, "ml_home": -132},
        # betmgm missing on purpose: grid must show no line.
    }
    ev = {"home_team": "San Antonio Spurs",
          "away_team": "Los Angeles Lakers",
          "commence_time": "2026-12-23T01:00:00Z", "books": books}
    if flipped:
        ev = {"home_team": "Los Angeles Lakers",
              "away_team": "San Antonio Spurs",
              "commence_time": "2026-12-23T01:00:00Z",
              "books": {"pinnacle": {"spread_home": 1.5,
                                     "spread_home_price": -115,
                                     "spread_away_price": -105,
                                     "total": 224.5,
                                     "total_over_price": -110,
                                     "total_under_price": -110,
                                     "ml_home": 105,
                                     "ml_away": -125}}}
    return ev


def write_grab(base, subdir, ts, payload):
    d = Path(base) / subdir
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{ts}.json").write_text(json.dumps(payload))


def make_history(base, date="2026-12-22", first_ts="2026-12-21T1500Z",
                 last_ts="2026-12-22T2300Z", flipped=False):
    write_grab(base, "playbook_splits", first_ts,
               {"data": [playbook_game(date, spread_home=1.5,
                                       flipped=flipped)]})
    write_grab(base, "playbook_splits", last_ts,
               {"data": [playbook_game(date, spread_home=-1.5,
                                       flipped=flipped)]})
    write_grab(base, "propline", last_ts, [propline_event(flipped)])


def test_slim():
    raw = [{
        "home_team": "San Antonio Spurs",
        "away_team": "Los Angeles Lakers",
        "commence_time": "2026-12-23T01:00:00Z",
        "bookmakers": [
            {"key": "pinnacle", "markets": [
                {"key": "totals", "line_type": "main", "outcomes": [
                    {"name": "Over", "point": 112.5, "price": -110},
                    {"name": "Under", "point": 112.5, "price": -110}]},
                {"key": "totals", "line_type": "main", "outcomes": [
                    {"name": "Over", "point": 224.5, "price": -110},
                    {"name": "Under", "point": 224.5, "price": -110}]},
                {"key": "totals", "line_type": "alternate", "outcomes": [
                    {"name": "Over", "point": 230.5, "price": 150}]},
                {"key": "spreads", "line_type": "main", "outcomes": [
                    {"name": "San Antonio Spurs", "side": "home",
                     "point": -1.5, "price": -110},
                    {"name": "Los Angeles Lakers", "side": "away",
                     "point": 1.5, "price": -110}]},
                {"key": "spreads", "line_type": "alternate", "outcomes": [
                    {"name": "San Antonio Spurs", "side": "home",
                     "point": -5.5, "price": 180}]},
                {"key": "h2h", "line_type": "main", "outcomes": [
                    {"name": "San Antonio Spurs", "side": "home",
                     "price": -125},
                    {"name": "Los Angeles Lakers", "side": "away",
                     "price": 105}]},
            ]},
            {"key": "draftkings", "markets": []},
            {"key": "fanduel", "markets": []},
            {"key": "betmgm", "markets": []},
            {"key": "caesars", "markets": [
                {"key": "spreads", "line_type": "main", "outcomes": [
                    {"side": "home", "point": -9.5, "price": -110}]}]},
        ],
    }]
    slim = cb.slim_propline(raw)
    check(len(slim) == 1, "slim keeps one event")
    books = slim[0]["books"]
    check(set(books) == {"pinnacle", "draftkings", "fanduel",
                         "betmgm"}, "slim drops the 5th book")
    pin = books["pinnacle"]
    check(pin["spread_home"] == -1.5 and pin["spread_home_price"] == -110,
          "slim keeps main spread, drops alternate")
    check(pin["total"] == 224.5,
          "slim picks game total over team total and alternate")
    check(pin["ml_home"] == -125, "slim keeps home moneyline")
    check(set(pin) == {"spread_home", "spread_home_price",
                       "spread_away_price", "total",
                       "total_over_price", "total_under_price",
                       "ml_home", "ml_away"},
          "slim book shape is exact, both sides kept")
    check(pin["spread_away_price"] == -110
          and pin["ml_away"] == 105
          and pin["total_over_price"] == -110
          and pin["total_under_price"] == -110,
          "slim keeps away and under prices for history")
    check(slim[0]["event_id"] is None,
          "slim event_id is null when payload has no id")


def test_aliases_and_empty():
    check(bt.names_match("LA Lakers", "Los Angeles Lakers"),
          "alias LA Lakers")
    check(bt.names_match("NY Knicks", "New York Knicks"),
          "alias NY Knicks")
    check(bt.names_match("Philadelphia Sixers", "Philadelphia 76ers"),
          "alias Sixers")
    check(bt.names_match("Portland Trailblazers",
                         "Portland Trail Blazers"),
          "alias Trailblazers")
    check(bt.names_match("Golden State", "Golden State Warriors"),
          "alias Golden State")
    check(not bt.names_match("Los Angeles Lakers",
                             "Los Angeles Clippers"),
          "Lakers do not match Clippers")
    with tempfile.TemporaryDirectory() as td:
        bet = bt.betting_for(ROW, Path(td) / "missing")
        check(bet["has_any"] is False and bet["playbook"] is None,
              "missing history dir is graceful")
        check("next scheduled betting grab" in
              bt.status_html(Path(td) / "missing"),
              "status names next grab when empty, no phase jargon")


def test_betting_and_signals():
    with tempfile.TemporaryDirectory() as td:
        make_history(td)
        # Post-tip grab must be ignored by the pre-tip rule.
        late = playbook_game()
        late["splits"]["spread"]["bets"]["homePercent"] = 10
        late["splits"]["spread"]["money"]["homePercent"] = 10
        write_grab(td, "playbook_splits", "2026-12-23T0300Z",
                   {"data": [late]})
        # Bad JSON file must be skipped, never crash.
        (Path(td) / "playbook_splits" / "2026-12-22T1200Z.json"
         ).write_text("{not json")
        bet = bt.betting_for(ROW, td)
        check(bet["has_any"], "betting_for finds grabs")
        check(bet["playbook_ts"] == "2026-12-22T2300Z",
              "last grab before tip wins, post-tip grab ignored")
        check(bet["playbook_first"]["lines"]["spread"]["home"] == 1.5,
              "first pre-tip grab kept for move signal")
        sigs = {s["key"]: s for s in bt.signals_for(ROW, bet)}
        check(set(sigs) == set(bt.SIGNAL_KEYS),
              "all six signals fire on fixture")
        check(sigs["sharp_spread"]["agrees"] is True
              and "Spurs" in sigs["sharp_spread"]["side_text"],
              "sharp spread gap 20 toward Spurs, green")
        check(sigs["sharp_total"]["agrees"] is False
              and "Under" in sigs["sharp_total"]["side_text"],
              "sharp total gap toward Under, plain")
        check(sigs["fade_public_total"]["agrees"] is False
              and sigs["fade_public_total"]["side_text"].startswith(
                  "Fade public total: Under"),
              "fade side is Under at 74% Over bets, plain")
        check(sigs["sharp_model_agree"]["agrees"] is True,
              "sharp plus model agree fires green")
        check(sigs["move_with_public"]["agrees"] is True
              and "Lakers by 1.5 to Spurs by 1.5"
              in sigs["move_with_public"]["side_text"],
              "move direction toward public Spurs, green")
        check(sigs["ml_sharp"]["agrees"] is True,
              "ml sharp gap 25 toward Spurs, green")

        grid = bt.books_grid_html(ROW, bet)
        check("Spurs by 1.5" in grid and "Pinnacle" in grid,
              "books grid uses team-by-points labels")
        check("-1.5" not in grid and not re.search(r"[+-]\d+\.\d", grid),
              "books grid has no bare signed spread")
        check("no line" in grid, "missing book shows no line")
        check("Over/Under 224.5" in bt.totals_grid_html(ROW, bet),
              "totals grid shows book total")
        splits = bt.splits_html(ROW, bet)
        check("Spurs" in splits and "Lakers" in splits
              and "Over" in splits and "58%" in splits,
              "splits bars carry team labels and percents")
        chips = bt.signals_html(ROW, bet)
        check(chips.count("bet-chip-green") == 4,
              "green only on the four agreeing signals")
        check("not" in chips and "bet recommendation" in chips,
              "signals note says green is not a recommendation")
        status = bt.status_html(td)
        check("PropLine books: 1 grab" in status
              and "Playbook splits: 3 grabs" in status,
              "status counts grabs on disk")


def test_flipped():
    with tempfile.TemporaryDirectory() as td:
        make_history(td, flipped=True)
        bet = bt.betting_for(ROW, td)
        check(bet["playbook"]["homeTeamName"] == "San Antonio Spurs",
              "flipped playbook normalized to row home")
        sp = bt._splits(bet, "spread")
        check(bt._pct(sp, "bets", "homePercent") == 58
              and bt._pct(sp, "money", "homePercent") == 78,
              "flipped splits percents swap to Spurs 58/78")
        check(bt._playbook_spread_home(bet) == -1.5,
              "flipped playbook spread sign becomes Spurs -1.5")
        pin = bet["propline"]["books"]["pinnacle"]
        check(pin["spread_home"] == -1.5,
              "flipped propline spread sign flips")
        check(pin["spread_home_price"] == -105
              and pin["ml_home"] == -125,
              "flipped propline prices swap from stored away side")
        sigs = {s["key"]: s for s in bt.signals_for(ROW, bet)}
        check(sigs["sharp_spread"]["agrees"] is True,
              "signals still fire after flip normalization")


def test_collector():
    payload = {"data": [playbook_game()]}
    body = json.dumps(payload).encode()
    env = {"PLAYBOOK_API_KEY": "fixture-key",
           "PROPLINE_API_KEY": "fixture-key"}
    with tempfile.TemporaryDirectory() as td:
        calls = []

        def fake_fetch(url):
            calls.append(url)
            if "playbook" in url:
                return 200, body
            if "/splits" in url:
                return 200, json.dumps({
                    "sport": "basketball_nba",
                    "source": "draftkings", "count": 1,
                    "games": [{"event_id": 1,
                               "home_team": "San Antonio Spurs",
                               "away_team": "Los Angeles Lakers",
                               "markets": {"spread": [{
                                   "side": "home",
                                   "handle_pct": 78,
                                   "bets_pct": 58}]}}]}).encode()
            return 200, json.dumps([{
                "home_team": "San Antonio Spurs",
                "away_team": "Los Angeles Lakers",
                "commence_time": "2026-12-23T01:00:00Z",
                "bookmakers": []}]).encode()

        # Pin the ration slot open: the fixture grab is the
        # 5:30 PM Chicago slot, the only Playbook slot here.
        orig_allowed = cb.playbook_allowed
        cb.playbook_allowed = lambda now=None: True
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc1 = cb.main([], history=Path(td), environ=env,
                              fetch_fn=fake_fetch)
                rc2 = cb.main([], history=Path(td), environ=env,
                              fetch_fn=fake_fetch)
        finally:
            cb.playbook_allowed = orig_allowed
        text = out.getvalue()
        check(rc1 == 0 and rc2 == 0, "collector fixture runs exit 0")
        check("unchanged" in text, "identical rerun prints unchanged")
        play_files = list((Path(td) / "playbook_splits").glob("*.json"))
        prop_files = list((Path(td) / "propline").glob("*.json"))
        dk_files = list((Path(td) / "propline" / "dk_splits")
                        .glob("*.json"))
        check(len(play_files) == 1 and len(prop_files) == 1
              and len(dk_files) == 1,
              "identical rerun writes no second file, DK splits "
              "saved raw in propline/dk_splits subdir")
        check(any("basketball_nba/splits" in u for u in calls),
              "collector hits PropLine DraftKings splits endpoint")

        # Ration guard: outside the 5:30 PM Chicago slot, no
        # Playbook request is spent, DK splits still run.
        import datetime as _dt
        from zoneinfo import ZoneInfo as _ZI
        ct = _ZI("America/Chicago")
        for hour, minute, want in [(6, 0, False), (12, 0, False),
                                   (15, 0, False), (17, 30, True),
                                   (19, 30, False)]:
            moment = _dt.datetime(2026, 12, 28, hour, minute,
                                  tzinfo=ct)
            check(cb.playbook_allowed(moment) is want,
                  f"ration slot {hour}:{minute:02d} CT is {want}")
        calls.clear()
        cb.playbook_allowed = lambda now=None: False
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cb.main([], history=Path(td), environ=env,
                             fetch_fn=fake_fetch)
        finally:
            cb.playbook_allowed = orig_allowed
        check(rc == 0 and not any("playbook" in u for u in calls)
              and any("/splits" in u for u in calls)
              and "ration guard" in out.getvalue(),
              "outside slot: Playbook skipped, DK splits still run")
        check("fixture-key" not in text,
              "key never printed by collector")
        check(any("basketball_nba" in u for u in calls),
              "collector hits NBA endpoints")

        def fetch_429(url):
            return 429, b"rate limited fixture-key"

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cb.main(["--strict"], history=Path(td), environ=env,
                         fetch_fn=fetch_429)
        check(rc == 1, "strict exits 1 when no provider succeeds")
        check("429" in out.getvalue()
              and "fixture-key" not in out.getvalue(),
              "429 logged without leaking key or body")

    # No-key behavior in a real subprocess, keys removed from env.
    clean_env = {k: v for k, v in os.environ.items()
                 if k not in ("PLAYBOOK_API_KEY", "PROPLINE_API_KEY")}
    here = Path(__file__).resolve().parent
    proc = subprocess.run(
        [sys.executable, "collect_betting.py"], cwd=here,
        env=clean_env, capture_output=True, text=True)
    check(proc.returncode == 0, "no-key collector exits 0")
    check(("no PLAYBOOK_API_KEY" in proc.stdout
           or "ration guard" in proc.stdout)
          and "no PROPLINE_API_KEY" in proc.stdout
          and "dk_splits: no PROPLINE_API_KEY" in proc.stdout
          and "skipped" in proc.stdout,
          "no-key collector prints skipped per provider")
    proc = subprocess.run(
        [sys.executable, "collect_betting.py", "--strict"], cwd=here,
        env=clean_env, capture_output=True, text=True)
    check(proc.returncode == 1, "no-key strict collector exits 1")


def test_track():
    scored = [{"event_id": 1, "date": "20261222",
               "home": "San Antonio Spurs",
               "away": "Los Angeles Lakers",
               "home_short": "Spurs", "away_short": "Lakers",
               "margin": 2.0, "total": 228.0, "market_spread": -1.5,
               "market_total": 224.5, "home_score": 118,
               "away_score": 110, "actual_margin": 8,
               "actual_total": 228}]
    with tempfile.TemporaryDirectory() as td:
        make_history(td)
        rows = ts_mod.grade(scored, { "1": "2026-12-23T01:00:00Z"},
                            {}, td)
        check(len(rows) == 1, "track grades one fixture game")
        r = rows[0]
        check(r["phase"] == "forward", "Dec 22 game is forward phase")
        check(r["sharp_spread"] == 1 and r["sharp_spread_agree"] == 1,
              "sharp spread wins green on Spurs cover")
        check(r["sharp_total"] == 0 and r["sharp_total_agree"] == 0,
              "sharp total Under loses plain, total went Over")
        check(r["fade_public_total"] == 0
              and r["fade_public_total_agree"] == 0,
              "fade Under loses plain")
        check(r["sharp_model_agree"] == 1
              and r["move_with_public"] == 1
              and r["ml_sharp"] == 1,
              "agree, move, and ml signals win on cover")
        lines = ts_mod.summarize(rows)
        check(any("sharp_spread forward: 1/1" in x for x in lines)
              and any("green" in x for x in lines)
              and any("plain" in x for x in lines),
              "summary prints forward record and green/plain split")

    pre = [dict(scored[0], event_id=2, date="20261220")]
    with tempfile.TemporaryDirectory() as td:
        make_history(td, date="2026-12-20",
                     first_ts="2026-12-19T1500Z",
                     last_ts="2026-12-20T2300Z")
        rows = ts_mod.grade(pre, {"2": "2026-12-21T01:00:00Z"}, {}, td)
        check(rows and rows[0]["phase"] == "pre-launch",
              "pre Dec 21 game is pre-launch, never discovery")

    with tempfile.TemporaryDirectory() as td:
        out_csv = Path(td) / "signal_scores.csv"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ts_mod.main(["--scored", str(Path(td) / "none.json"),
                              "--history", str(Path(td) / "nohist"),
                              "--out", str(out_csv)])
        lines = out_csv.read_text().strip().splitlines()
        check(rc == 0 and len(lines) == 1
              and lines[0].startswith("game_date,event_id"),
              "no grabs or scored games writes header-only CSV, exit 0")


def main():
    test_slim()
    test_aliases_and_empty()
    test_betting_and_signals()
    test_flipped()
    test_collector()
    test_track()
    print(f"PASS: {CHECKS} checks")


if __name__ == "__main__":
    main()
