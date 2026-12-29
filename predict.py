"""Predict NBA spreads, totals, and win chances (Phase 2).

Ported from RonPom predict.py, adapted to the NBA ratings in
data/teams_2026_27.json. Expected possessions is the mean of the
two AdjT values. Home points per 100 is AdjO_home + AdjD_away
- league average + half the home court, away points per 100 is
AdjO_away + AdjD_home - league average - half the home court
(0 on a neutral floor), so home court moves points between the
teams, cancels out of the total, and the predicted score gap is
exactly the predicted margin.

Home court is re-estimated from this season's games each run:
half the mean home minus away efficiency gap, non-neutral and
non-overtime games only (397 games through Dec 20, 2026, giving
0.61 points per 100 possessions). Win probability is a logistic
on predicted margin, fit on walk-forward margins (below), so no
game's margin comes from ratings that saw that game.

Walk-forward backtest: for each date once at least 100 games are
in the books, refit the solver on games before that date only
(margin cap 20, home court re-estimated on the prior games),
then predict that date's games and score against the stored
ESPN pickcenter spread and total. Results are written to
data/predictions_backtest.json and printed on predictions.html
exactly as computed. There is no proven betting edge: the
sample is a few hundred games, far below the RonPom bar for an
edge claim (100-game hint, then 500 games at p below 0.01), and
an NBA season adds only about 15 games a day, so that bar is
months away even if the numbers hold.

Market convention: the stored ESPN spread is the home team's
line, negative when the home team is favored, so the market's
implied home margin is the negative of the line. Edge is the
model home margin minus the implied market margin, shown as a
plain difference. It is a disagreement measure, not a pick.
There is no betting grade and no confidence signal.

Snapshots: every run appends a timestamped snapshot of the
upcoming slate to data/predictions_2026_27.csv and never
rewrites prior rows. A rerun with identical substance to the
latest snapshot appends nothing. score_predictions.py scores
the first snapshot per game (first snapshot wins), with the
market line taken from the first pre-tipoff snapshot that had
one. First seen means first seen by our grabs, never the
opening line, which we do not observe.

Betting display (Phase 4, Dec 21, 2026): each matchup detail
also shows the four saved PropLine books (Pinnacle, DraftKings,
FanDuel, BetMGM), splits bars from the freshest source (Playbook
multi-book aggregate or DraftKings customers only, labeled with
source and grab time), and any locked signals that fired, from
betting.py reading data/betting-history/ grabs. Each source
grades on its own signal record, never blended.
Green means the signal agrees with the model at the last grab
before tip, nothing more. With no grabs on disk yet (keys arrive
in Phase 5 as GitHub secrets), the market line is the ESPN
pickcenter fallback and the page says so plainly.

Usage:
    python3 predict.py [--days 3] [--date YYYYMMDD]
    python3 predict.py --check   # validator gate, no network
"""

import argparse
import csv
import html
import json
import math
import statistics
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
DATA = HERE / "data"
sys.path.insert(0, str(HERE))
from team_ratings import cap_game_margins, estimate_home_court, solve  # noqa: E402
import betting  # noqa: E402

SEASON = "2026-27"
SB_BASE = ("https://site.api.espn.com/apis/site/v2/sports/basketball/"
           "nba/scoreboard")
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.espn.com/",
}
CHICAGO = ZoneInfo("America/Chicago")
MIN_PRIOR_GAMES = 100
SNAPSHOT_CSV = DATA / "predictions_2026_27.csv"
BACKTEST_JSON = DATA / "predictions_backtest.json"
FIELDS = ["event_id", "date", "tipoff", "home", "away", "home_short",
          "away_short", "neutral_site", "margin", "model_label",
          "home_win_prob", "expected_poss", "home_pts", "away_pts",
          "total", "market_spread", "market_total", "edge",
          "total_gap", "snapshot_at", "market_captured_at",
          "model_version"]


def load_games():
    games = json.loads((DATA / "games_2026_27.json").read_text())
    return [g for g in games if not g.get("stats_missing")
            and not (g["home_score"] == 0 and g["away_score"] == 0)]


def load_ratings():
    doc = json.loads((DATA / "teams_2026_27.json").read_text())
    return doc["teams"], doc["league_o"], doc["league_t"]


def home_court(games):
    usable = [g for g in games if not g.get("neutral_site")
              and not g.get("overtime")]
    return estimate_home_court(usable), len(usable)


def predict_score(ratings, league_o, league_t, home, away,
                  neutral, hc):
    def rating(team):
        t = ratings.get(team)
        if t is None:
            return league_o, league_o, league_t
        return t["adj_o"], t["adj_d"], t["adj_t"]
    oh, dh, th = rating(home)
    oa, da, ta = rating(away)
    poss = (th + ta) / 2.0
    half = 0.0 if neutral else hc / 2.0
    home_pts = (oh + da - league_o + half) * poss / 100.0
    away_pts = (oa + dh - league_o - half) * poss / 100.0
    return home_pts, away_pts, poss


def win_prob(margin, a, b):
    z = max(-30.0, min(30.0, a + b * margin))
    return 1.0 / (1.0 + math.exp(-z))


def model_label(margin, home_short, away_short):
    """Explicit team-by-points label, never a bare signed number."""
    if abs(margin) < 0.05:
        return "Pick'em"
    if margin > 0:
        return f"{home_short} by {margin:.1f}"
    return f"{away_short} by {abs(margin):.1f}"


def market_label(market_spread, home_short, away_short):
    """Market line in the same team-by-points form. The stored
    line is the home team's line, so implied home margin is
    its negative."""
    if market_spread is None:
        return None
    return model_label(-market_spread, home_short, away_short)


def short_name(full):
    return full.split()[-1] if full else full


# ---------------- walk-forward backtest ----------------

def walk_forward(games):
    rows = []
    for d in sorted({g["date"] for g in games}):
        prior = [g for g in games if g["date"] < d]
        if len(prior) < MIN_PRIOR_GAMES:
            continue
        hc, _ = home_court(prior)
        ratings, league_o, league_t, info = solve(
            cap_game_margins(prior, 20.0), home_court=hc,
            return_info=True)
        if len(ratings) < 30 or not info["converged"]:
            continue
        for g in [x for x in games if x["date"] == d]:
            hp, ap, poss = predict_score(
                ratings, league_o, league_t, g["home"], g["away"],
                bool(g.get("neutral_site")), hc)
            rows.append({"date": d, "game": g, "margin": hp - ap,
                         "total": hp + ap, "poss": poss})
    return rows


def fit_logistic(rows):
    a, b = 0.0, 0.1
    for _ in range(60):
        ga = gb = haa = hab = hbb = 0.0
        for r in rows:
            y = 1.0 if r["game"]["home_score"] > r["game"]["away_score"] else 0.0
            p = win_prob(r["margin"], a, b)
            w = p * (1 - p)
            ga += p - y
            gb += (p - y) * r["margin"]
            haa += w
            hab += w * r["margin"]
            hbb += w * r["margin"] ** 2
        det = haa * hbb - hab * hab
        if abs(det) < 1e-12:
            break
        da = (hbb * ga - hab * gb) / det
        db = (haa * gb - hab * ga) / det
        a -= da
        b -= db
        if abs(da) < 1e-10 and abs(db) < 1e-10:
            break
    return a, b


def _record(rows, pick_home_fn, result_fn):
    w = l = p = 0
    for r in rows:
        pick = pick_home_fn(r)
        if pick is None:
            continue
        res = result_fn(r)
        if res is None:
            continue
        signed = res if pick else -res
        if signed > 0:
            w += 1
        elif signed < 0:
            l += 1
        else:
            p += 1
    pct = (w / (w + l)) if (w + l) else None
    return {"w": w, "l": l, "push": p, "pct": pct}


def backtest(games):
    rows = walk_forward(games)
    a, b = fit_logistic(rows)

    def ats_result(r):
        g = r["game"]
        if g.get("spread") is None:
            return None
        return (g["home_score"] - g["away_score"]) - (-g["spread"])

    def ats_pick(thr):
        def pick(r):
            g = r["game"]
            if g.get("spread") is None:
                return None
            edge = r["margin"] - (-g["spread"])
            if abs(edge) < thr or edge == 0:
                return None
            return edge > 0
        return pick

    def ou_result(r):
        g = r["game"]
        if g.get("over_under") is None:
            return None
        return (g["home_score"] + g["away_score"]) - g["over_under"]

    def ou_pick(thr):
        def pick(r):
            g = r["game"]
            if g.get("over_under") is None:
                return None
            gap = r["total"] - g["over_under"]
            if abs(gap) < thr or gap == 0:
                return None
            return gap > 0
        return pick

    n = len(rows)
    out = {
        "method": (f"Walk-forward: refit before each date once "
                   f"{MIN_PRIOR_GAMES} games are in, predict that "
                   f"date, score vs stored ESPN pickcenter lines."),
        "n_games": n,
        "first_date": rows[0]["date"] if rows else None,
        "last_date": rows[-1]["date"] if rows else None,
        "straight_up_acc": (statistics.mean(
            1.0 if (r["margin"] > 0) == (r["game"]["home_score"]
                                         > r["game"]["away_score"])
            else 0.0 for r in rows) if rows else None),
        "margin_mae": statistics.mean(
            abs(r["margin"] - (r["game"]["home_score"]
                               - r["game"]["away_score"]))
            for r in rows),
        "market_margin_mae": statistics.mean(
            abs(-r["game"]["spread"] - (r["game"]["home_score"]
                                        - r["game"]["away_score"]))
            for r in rows),
        "margin_bias": statistics.mean(
            r["margin"] - (r["game"]["home_score"]
                           - r["game"]["away_score"]) for r in rows),
        "total_mae": statistics.mean(
            abs(r["total"] - (r["game"]["home_score"]
                              + r["game"]["away_score"]))
            for r in rows),
        "market_total_mae": statistics.mean(
            abs(r["game"]["over_under"]
                - (r["game"]["home_score"] + r["game"]["away_score"]))
            for r in rows),
        "total_bias": statistics.mean(
            r["total"] - (r["game"]["home_score"]
                          + r["game"]["away_score"]) for r in rows),
        "ats_all": _record(rows, ats_pick(0.0), ats_result),
        "ats_edge2": _record(rows, ats_pick(2.0), ats_result),
        "ats_edge4": _record(rows, ats_pick(4.0), ats_result),
        "ou_all": _record(rows, ou_pick(0.0), ou_result),
        "ou_gap3": _record(rows, ou_pick(3.0), ou_result),
        "ou_gap6": _record(rows, ou_pick(6.0), ou_result),
        "logistic_a": a,
        "logistic_b": b,
        "brier": statistics.mean(
            (win_prob(r["margin"], a, b)
             - (1.0 if r["game"]["home_score"]
                > r["game"]["away_score"] else 0.0)) ** 2
            for r in rows),
        "note": ("No proven betting edge. Sample is below the "
                 "RonPom bar (100-game hint, then 500 games at "
                 "p below 0.01) and the market margin MAE is "
                 "lower than the model margin MAE."),
    }
    return out


# ---------------- upcoming schedule ----------------

def get_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def parse_upcoming(payload, date_str):
    out = []
    for ev in payload.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        state = comp.get("status", {}).get("type", {}).get("state")
        if state != "pre":
            continue
        comps = comp.get("competitors", [])
        if len(comps) != 2:
            continue
        info = {}
        for c in comps:
            t = c.get("team", {})
            info[c.get("homeAway", "")] = {
                "name": t.get("displayName"),
                "short": t.get("shortDisplayName")
                         or short_name(t.get("displayName", "")),
            }
        if "home" not in info or "away" not in info:
            continue
        spread = total = None
        for odds in (ev.get("odds") or []) + (comp.get("odds") or []):
            if isinstance(odds.get("spread"), (int, float)):
                spread = float(odds["spread"])
            if isinstance(odds.get("overUnder"), (int, float)):
                total = float(odds["overUnder"])
        out.append({
            "event_id": str(ev.get("id")),
            "date": date_str,
            "tipoff": ev.get("date"),
            "home": info["home"]["name"],
            "away": info["away"]["name"],
            "home_short": info["home"]["short"],
            "away_short": info["away"]["short"],
            "neutral_site": bool(comp.get("neutralSite")),
            "market_spread": spread,
            "market_total": total,
        })
    return out


def fetch_upcoming(start, days):
    games, errors = [], []
    for i in range(days):
        d = start + timedelta(days=i)
        ds = d.strftime("%Y%m%d")
        try:
            payload = get_json(f"{SB_BASE}?dates={ds}&limit=100")
        except Exception as e:  # schedule fetch must not kill ratings
            errors.append(f"{ds}: {e}")
            continue
        captured = datetime.now(timezone.utc).isoformat()
        for g in parse_upcoming(payload, ds):
            g["market_captured_at"] = captured
            games.append(g)
        time.sleep(0.3)
    return games, errors


# ---------------- snapshots ----------------

def append_snapshot(rows):
    """Append rows unless identical in substance to the latest
    snapshot. Returns True when rows were appended."""
    ignore = {"snapshot_at", "market_captured_at"}
    if SNAPSHOT_CSV.exists():
        with open(SNAPSHOT_CSV, newline="") as f:
            existing = list(csv.DictReader(f))
        if existing:
            latest_at = max(r["snapshot_at"] for r in existing)
            latest = [r for r in existing
                      if r["snapshot_at"] == latest_at]
            def substance(rs):
                return sorted(tuple(str(r.get(k, "")) for k in FIELDS
                                    if k not in ignore) for r in rs)
            new_str = [{k: ("" if r.get(k) is None else str(r.get(k)))
                        for k in FIELDS} for r in rows]
            if substance(latest) == substance(new_str):
                return False
    write_header = not SNAPSHOT_CSV.exists()
    with open(SNAPSHOT_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k))
                        for k in FIELDS})
    return True


# ---------------- page ----------------

def _fmt_record(rec):
    if not rec or rec["pct"] is None:
        return "no games"
    push = f", {rec['push']} push" if rec["push"] else ""
    return (f"{rec['w']}-{rec['l']}{push} "
            f"({rec['pct'] * 100:.1f}%)")


def _points(row, ratings, league_o, rest_days):
    """Good, bad, neutral points for the model favorite, with
    numbers. No grade, no confidence signal: Ron judges."""
    home, away = row["home"], row["away"]
    fav_home = row["margin"] >= 0
    fav, dog = (home, away) if fav_home else (away, home)
    fav_s = row["home_short"] if fav_home else row["away_short"]
    dog_s = row["away_short"] if fav_home else row["home_short"]
    rf, rd = ratings[fav], ratings[dog]
    good, bad, neutral = [], [], []
    net_gap = rf["net"] - rd["net"]
    (good if net_gap > 0 else bad).append(
        f"Net rating: {fav_s} {rf['net']:+.1f} vs {dog_s} "
        f"{rd['net']:+.1f}, a gap of {abs(net_gap):.1f} per 100.")
    off_edge = rf["adj_o"] - rd["adj_d"]
    (good if off_edge > 0 else bad).append(
        f"{fav_s} offense vs {dog_s} defense: AdjO "
        f"{rf['adj_o']:.1f} against AdjD {rd['adj_d']:.1f}.")
    def_edge = rd["adj_o"] - rf["adj_d"]
    (bad if def_edge > 0 else good).append(
        f"{dog_s} offense vs {fav_s} defense: AdjO "
        f"{rd['adj_o']:.1f} against AdjD {rf['adj_d']:.1f}.")
    if row["neutral_site"]:
        neutral.append("Neutral floor: no home court in the model line.")
    elif fav_home:
        good.append(f"{fav_s} is at home, worth about "
                    f"{row['hc_pts']:.1f} points in the model.")
    else:
        bad.append(f"{fav_s} is on the road: home court gives "
                   f"{dog_s} about {row['hc_pts']:.1f} points.")
    rh, ra = rest_days.get(home), rest_days.get(away)
    if rh is not None and ra is not None:
        if rh == ra:
            neutral.append(f"Rest is even: both teams last played "
                           f"{rh} day(s) before this game.")
        else:
            fresher = row["home_short"] if rh > ra else row["away_short"]
            line = (f"Rest: {row['home_short']} {rh} day(s), "
                    f"{row['away_short']} {ra} day(s). {fresher} "
                    f"is fresher, and the model does not price rest.")
            (good if (rh > ra) == fav_home else bad).append(line)
    if row["market_spread"] is None:
        neutral.append("No market line from ESPN yet, so there is "
                       "no model vs market gap to read.")
    else:
        edge = row["edge"]
        mkt = market_label(row["market_spread"], row["home_short"],
                           row["away_short"])
        if abs(edge) < 1.0:
            neutral.append(f"Market agrees with the model: market "
                           f"{mkt}, gap {abs(edge):.1f} points.")
        elif (edge > 0) == fav_home:
            good.append(f"Model likes {fav_s} more than the market "
                        f"does: market {mkt}, gap {abs(edge):.1f} "
                        f"points. A gap is a disagreement, not a pick.")
        else:
            bad.append(f"Market likes {fav_s} more than the model "
                       f"does: market {mkt}, gap {abs(edge):.1f} "
                       f"points.")
    if row["market_total"] is not None:
        gap = row["total_gap"]
        direction = "over" if gap > 0 else "under"
        neutral.append(f"Total: model {row['total']:.1f} vs market "
                       f"{row['market_total']:.1f}, model leans "
                       f"{direction} by {abs(gap):.1f}. The total "
                       f"has no proven edge in the backtest.")
    return good, bad, neutral


def _signal_tracking_html():
    """Locked signals and their forward record, honest empty state.

    Thresholds locked Dec 21, 2026 before any forward NBA results
    (betting.SIGNAL_DEFS). There is no NBA discovery sample; the
    walk-forward backtest below is a separate sample and is
    labeled as such. Judge each signal on its own at a few
    hundred forward games, with model agreement stated."""
    items = "".join(
        f"<li><strong>{html.escape(d['label'])}:</strong> "
        f"{html.escape(d['rule'])}</li>"
        for d in betting.SIGNAL_DEFS)
    record = ("<p>No forward signal results yet. Signals grade "
              "only once betting grabs exist and those games are "
              "final. Track first, bet only if a signal proves "
              "profitable forward.</p>")
    path = DATA / "signal_scores.csv"
    dk_record = ("<p>DraftKings splits (DraftKings customers "
                 "only) track separately from Dec 28, 2026, "
                 "their first collection date. No graded "
                 "DraftKings signal games yet. The two sources "
                 "are never blended into one record.</p>")
    if path.exists():
        with open(path, newline="") as f:
            all_rows = [r for r in csv.DictReader(f)
                        if r.get("phase") == "forward"]
        def lines_for(source):
            rows = [r for r in all_rows
                    if (r.get("source") or "playbook") == source]
            lines = []
            for d in betting.SIGNAL_DEFS:
                key = d["key"]
                vals = [int(r[key]) for r in rows
                        if r.get(key) not in (None, "")]
                if not vals:
                    continue
                green = [int(r[key]) for r in rows
                         if r.get(key) not in (None, "")
                         and r.get(key + "_agree") == "1"]
                plain = [int(r[key]) for r in rows
                         if r.get(key) not in (None, "")
                         and r.get(key + "_agree") == "0"]
                def rec(v):
                    return (f"{sum(v)}-{len(v) - sum(v)} "
                            f"({sum(v) / len(v) * 100:.1f}%)"
                            if v else "no games")
                lines.append(
                    f"<li>{html.escape(d['label'])}: {rec(vals)} "
                    f"forward; green (agrees with model) "
                    f"{rec(green)}; plain {rec(plain)}.</li>")
            return lines
        lines = lines_for("playbook")
        if lines:
            record = ("<p>Playbook forward record by signal "
                      "(multi-book aggregate), small sample, "
                      "no proven edge:</p><ul>"
                      + "".join(lines) + "</ul>")
        dk_lines = lines_for("draftkings")
        if dk_lines:
            dk_record = ("<p>DraftKings forward record by signal "
                         "(DraftKings customers only, tracking "
                         "from Dec 28, 2026, kept separate from "
                         "Playbook), small sample, no proven "
                         "edge:</p><ul>"
                         + "".join(dk_lines) + "</ul>")
    return (f"<h2>Betting lines and locked signals</h2>"
            f"{betting.status_html()}"
            f"<p>Six signals, thresholds locked "
            f"{betting.LOCKED_DATE} before any forward NBA "
            f"results, borrowed from the RonPom rules. There is "
            f"no NBA discovery sample. A signal highlighted "
            f"green agrees with the model at the last grab "
            f"before tip; green means look here first, not bet "
            f"this. No betting grade, no confidence signal.</p>"
            f"<ul>{items}</ul>{record}{dk_record}")


def build_page(rows, bt, hc, hc_n, fetch_errors, through, n_games):
    import build_page as bp
    ratings, league_o, league_t = load_ratings()
    games = load_games()
    last_played = {}
    for g in games:
        for team in (g["home"], g["away"]):
            if g["date"] > last_played.get(team, ""):
                last_played[team] = g["date"]
    rest_by_event = {}
    for r in rows:
        game_day = datetime.strptime(r["date"], "%Y%m%d").date()
        rest = {}
        for team in (r["home"], r["away"]):
            lp = last_played.get(team)
            rest[team] = ((game_day - datetime.strptime(
                lp, "%Y%m%d").date()).days if lp else None)
        rest_by_event[r["event_id"]] = rest

    scored_path = DATA / "predictions_scored_2026_27.json"
    forward_html = ("<p>Forward tracking starts at launch: every "
                    "prediction is snapshotted before tip, first "
                    "snapshot wins, and scored after the game. "
                    "No scored forward games yet.</p>")
    if scored_path.exists():
        doc = json.loads(scored_path.read_text())
        s = doc.get("summary", {})
        if s.get("n_scored"):
            forward_html = (
                f"<p>Forward record since launch: "
                f"{s['n_scored']} scored games. Spread (model pick "
                f"vs market): {_fmt_record(s.get('ats'))}. "
                f"Over/under lean: {_fmt_record(s.get('ou'))}. "
                f"Straight up: {s.get('straight_up_acc', 0) * 100:.1f}%. "
                f"Small sample, no proven edge.</p>")

    by_date = {}
    for r in rows:
        by_date.setdefault(r["date"], []).append(r)
    sections = []
    for d in sorted(by_date):
        disp = datetime.strptime(d, "%Y%m%d").strftime("%A, %B %-d")
        trs = []
        for r in sorted(by_date[d], key=lambda x: x["tipoff"] or ""):
            tip = ""
            if r["tipoff"]:
                try:
                    tip_dt = datetime.fromisoformat(
                        r["tipoff"].replace("Z", "+00:00"))
                    tip = tip_dt.astimezone(CHICAGO).strftime(
                        "%-I:%M %p CT")
                except ValueError:
                    tip = ""
            fav_prob = (r["home_win_prob"] if r["margin"] >= 0
                        else 1 - r["home_win_prob"])
            fav_s = (r["home_short"] if r["margin"] >= 0
                     else r["away_short"])
            mkt = market_label(r["market_spread"], r["home_short"],
                               r["away_short"])
            mkt_html = (f"{html.escape(mkt)}" if mkt
                        else "<span class=\"note\">no line yet</span>")
            if r["market_total"] is not None:
                mkt_html += (f"<br><span class=\"line-sub\">total "
                             f"{r['market_total']:.1f}</span>")
            edge_html = ("-" if r["edge"] is None else
                         f"{abs(r['edge']):.1f} pts toward "
                         f"{r['home_short'] if r['edge'] > 0 else r['away_short']}"
                         if r["edge"] != 0 else "0.0 pts")
            good, bad, neutral = _points(
                r, ratings, league_o, rest_by_event[r["event_id"]])
            bet = betting.betting_for(r)
            bet_html = (betting.books_grid_html(r, bet)
                        + betting.splits_html(r, bet)
                        + betting.signals_html(r, bet))
            if not bet.get("has_any"):
                bet_html += (
                    "<p class=\"note\">No PropLine, Playbook, "
                    "or DraftKings splits grab for this game "
                    "yet, so the market line "
                    "above is the ESPN pickcenter fallback, "
                    "labeled as such. Book lines, splits, and "
                    "signals appear after the next scheduled "
                    "betting grab lands.</p>")
            def bullets(items, cls, label):
                if not items:
                    return ""
                lis = "".join(f"<li>{html.escape(x)}</li>"
                              for x in items)
                return (f"<p><strong class=\"{cls}\">{label} for "
                        f"{html.escape(fav_s)}</strong></p>"
                        f"<ul>{lis}</ul>")
            detail = (
                f"<div class=\"matchup-detail\">"
                f"<p class=\"matchup-head\">{html.escape(r['away'])} "
                f"at {html.escape(r['home'])}</p>"
                f"<div class=\"matchup-summary\"><div class=\"line-grid\">"
                f"<div class=\"line-cell\"><div class=\"line-label\">Model</div>"
                f"<div class=\"line-value\">{html.escape(r['model_label'])}</div>"
                f"<div class=\"line-sub\">{fav_s} win chance "
                f"{fav_prob * 100:.0f}%</div></div>"
                f"<div class=\"line-cell\"><div class=\"line-label\">Model score</div>"
                f"<div class=\"line-value\">{r['away_short']} "
                f"{r['away_pts']:.0f}, {r['home_short']} "
                f"{r['home_pts']:.0f}</div>"
                f"<div class=\"line-sub\">total {r['total']:.1f}, "
                f"{r['expected_poss']:.0f} poss</div></div>"
                f"<div class=\"line-cell\"><div class=\"line-label\">Market (ESPN pickcenter)</div>"
                f"<div class=\"line-value\">{mkt_html}</div></div>"
                f"<div class=\"line-cell\"><div class=\"line-label\">Gap</div>"
                f"<div class=\"line-value\">{html.escape(edge_html)}</div>"
                f"<div class=\"line-sub\">model minus market</div></div>"
                f"</div></div>"
                + bullets(good, "pts-good", "Good")
                + bullets(bad, "pts-bad", "Bad")
                + bullets(neutral, "pts-neutral", "Neutral")
                + bet_html + "</div>")
            trs.append(
                f"<tr class=\"pred-row\" "
                f"data-event-id=\"{html.escape(str(r['event_id']))}\" "
                f"data-search=\"{html.escape(r['away'])} at "
                f"{html.escape(r['home'])} {r['date']}\">"
                f"<td>{html.escape(tip)}</td>"
                f"<td>{html.escape(r['away'])} at "
                f"{html.escape(r['home'])}</td>"
                f"<td><strong>{html.escape(r['model_label'])}</strong>"
                f"<br><span class=\"line-sub\">{fav_s} "
                f"{fav_prob * 100:.0f}% to win</span></td>"
                f"<td>{r['total']:.1f}</td>"
                f"<td>{mkt_html}</td>"
                f"<td>{html.escape(edge_html)}</td></tr>"
                f"<tr class=\"pred-detail\"><td colspan=\"6\">"
                f"<details><summary>Matchup detail: good, bad, "
                f"neutral</summary>{detail}</details></td></tr>")
        sections.append(
            f"<h2>{disp}</h2><div class=\"table-scroll\">"
            f"<table class=\"preds\"><thead><tr><th>Tip</th>"
            f"<th>Game</th><th>Model spread</th><th>Model total</th>"
            f"<th>Market (ESPN pickcenter)</th><th>Gap</th></tr></thead><tbody>"
            + "".join(trs) + "</tbody></table></div>")
    if not sections:
        sections.append("<p class=\"warn\">No upcoming games were "
                        "fetched for this window. "
                        + ("Schedule fetch errors: "
                           + html.escape("; ".join(fetch_errors))
                           if fetch_errors else
                           "The schedule may be empty these days.")
                        + "</p>")

    bt_html = (
        f"<h2>Walk-forward backtest, honest numbers</h2>"
        f"<p>{html.escape(bt['method'])} {bt['n_games']} games, "
        f"{bt['first_date']} to {bt['last_date']}. Straight up "
        f"{bt['straight_up_acc'] * 100:.1f}%. Margin MAE model "
        f"{bt['margin_mae']:.2f} vs market "
        f"{bt['market_margin_mae']:.2f}. Total MAE model "
        f"{bt['total_mae']:.2f} vs market "
        f"{bt['market_total_mae']:.2f}. Model total bias "
        f"{bt['total_bias']:+.2f} points.</p>"
        f"<p>Spread, model pick vs market: all gaps "
        f"{_fmt_record(bt['ats_all'])}; gap 2+ "
        f"{_fmt_record(bt['ats_edge2'])}; gap 4+ "
        f"{_fmt_record(bt['ats_edge4'])}. Over/under lean: all "
        f"{_fmt_record(bt['ou_all'])}; gap 3+ "
        f"{_fmt_record(bt['ou_gap3'])}; gap 6+ "
        f"{_fmt_record(bt['ou_gap6'])}. Breakeven at standard "
        f"odds is 52.4%.</p>"
        f"<p class=\"warn\"><strong>No proven betting edge.</strong> "
        f"The spread record sits above breakeven on a few hundred "
        f"games while the market still beats the model on margin "
        f"MAE, and the over/under lean is below breakeven. That is "
        f"exactly what noise looks like. The RonPom bar is a "
        f"100-game hint, then 500 games at p below 0.01, and at "
        f"about 15 NBA games a day the forward sample needs "
        f"months to get there. Track first, bet only if a signal "
        f"proves profitable forward.</p>")

    body = (
        f"<h1>NBA Ratings</h1>\n"
        f"<p class=\"datestamp\">Data through {through} "
        f"({n_games} games)</p>\n{bp._nav_html()}"
        f"<h2>Predictions</h2>"
        f"<p class=\"lede\">Model spread, total, and win chance "
        f"for upcoming games, same style as RonPom. Labels name "
        f"the team and the points. No betting grade, no "
        f"confidence signal: open a matchup for the good, bad, "
        f"and neutral points and judge yourself.</p>"
        f"<p class=\"note\">Home court {hc:.2f} points per 100 "
        f"possessions, re-estimated on {hc_n} non-neutral, "
        f"non-overtime games this season. Win chance is a "
        f"logistic on predicted margin fit on walk-forward "
        f"margins. The market line in the table is ESPN "
        f"pickcenter, the fallback when no PropLine grab exists "
        f"yet; a missing line means not posted yet, not a bug. "
        f"Open a matchup for the four saved books, splits, and "
        f"locked signals once grabs exist.</p>"
        + "".join(sections)
        + f"<h2>Forward tracking</h2>{forward_html}"
        + _signal_tracking_html()
        + bt_html)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="NBA team and player ratings for 2026-27, RonPom style: adjusted offense and defense, RPR player ratings, predictions, and live scores. No proven betting edge.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ccircle cx='50' cy='50' r='46' fill='%23e07b39'/%3E%3Cpath d='M4 50h92M50 4v92M18 18c14 14 14 50 0 64M82 18c-14 14-14 50 0 64' stroke='%230b0e13' stroke-width='5' fill='none'/%3E%3C/svg%3E">
<title>Predictions | NBA Ratings</title>
<style>{bp.CSS}{betting.BETTING_CSS}</style>
</head>
<body>
{body}
<footer>
<p>Data: ESPN public scoreboard and box scores. Code and full CSVs:
<a href="{bp.REPO}">RD3-LIL/nba-ratings on GitHub</a>. Data through
{through} ({n_games} games). Built {bp.BUILT}. More:
<a href="best-mvp.html">Best MVP</a> &middot;
<a href="rpr-research.html">RPR research</a>.</p>
<p>Disclaimer: This site is for informational and entertainment purposes only. Nothing here is financial, investment, or betting advice, or a recommendation to place any wager. Predictions are statistical estimates, have no proven edge, and can be wrong. You are solely responsible for your own decisions. If you choose to bet, do so responsibly, only where legal, and never with money you cannot afford to lose.</p>
</footer>
</body>
</html>
"""
    (HERE / "predictions.html").write_text(doc)
    print(f"Wrote {HERE / 'predictions.html'}: {len(doc)} bytes, "
          f"{len(rows)} games")


def check():
    """Validator gate: page and data files exist and parse, the
    backtest has a real sample, labels are team-by-points."""
    problems = []
    page = HERE / "predictions.html"
    if not page.exists() or page.stat().st_size < 1000:
        problems.append("predictions.html missing or tiny")
    else:
        text = page.read_text()
        if "No proven betting edge" not in text:
            problems.append("predictions.html missing no-edge note")
        if "predictions.html" not in text:
            problems.append("predictions.html missing nav self link")
        if "ESPN pickcenter" not in text:
            problems.append("predictions.html missing ESPN fallback label")
        if "locked" not in text or "signals" not in text:
            problems.append("predictions.html missing locked signals section")
        if "DraftKings" not in text:
            problems.append("predictions.html missing DraftKings splits source label")
    if not BACKTEST_JSON.exists():
        problems.append("predictions_backtest.json missing")
    else:
        bt = json.loads(BACKTEST_JSON.read_text())
        if bt.get("n_games", 0) < 100:
            problems.append(f"backtest n too small: {bt.get('n_games')}")
    if SNAPSHOT_CSV.exists():
        with open(SNAPSHOT_CSV, newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            if r["model_label"] != "Pick'em" and " by " not in r["model_label"]:
                problems.append(f"bad model label: {r['model_label']}")
                break
    if problems:
        for p in problems:
            print(f"PREDICTIONS CHECK FAIL: {p}")
        return 1
    print("predictions check passed")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--date", help="YYYYMMDD start date, Chicago")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.check:
        return check()

    games = load_games()
    ratings, league_o, league_t = load_ratings()
    hc, hc_n = home_court(games)
    bt = backtest(games)
    BACKTEST_JSON.write_text(json.dumps(bt, indent=2))
    a, b = bt["logistic_a"], bt["logistic_b"]
    print(f"Backtest: {bt['n_games']} games, ATS "
          f"{_fmt_record(bt['ats_all'])}, OU "
          f"{_fmt_record(bt['ou_all'])}, logistic a={a:.4f} "
          f"b={b:.4f}, home court {hc:.2f}/100 on {hc_n} games")

    if args.date:
        start = datetime.strptime(args.date, "%Y%m%d").date()
    else:
        start = datetime.now(CHICAGO).date()
    upcoming, errors = fetch_upcoming(start, args.days)
    for e in errors:
        print(f"WARNING schedule fetch: {e}")
    snapshot_at = datetime.now(timezone.utc).isoformat()
    version = (f"nba-v1-hc{hc:.2f}-a{a:.4f}-b{b:.4f}"
               f"-totalmeanadjT")
    rows = []
    for g in upcoming:
        if g["home"] not in ratings or g["away"] not in ratings:
            print(f"WARNING unknown team, skipping: "
                  f"{g['away']} at {g['home']}")
            continue
        hp, ap_, poss = predict_score(
            ratings, league_o, league_t, g["home"], g["away"],
            g["neutral_site"], hc)
        margin = hp - ap_
        market = g["market_spread"]
        rows.append({
            **g,
            "margin": round(margin, 3),
            "model_label": model_label(margin, g["home_short"],
                                       g["away_short"]),
            "home_win_prob": round(win_prob(margin, a, b), 4),
            "expected_poss": round(poss, 2),
            "home_pts": round(hp, 2),
            "away_pts": round(ap_, 2),
            "total": round(hp + ap_, 2),
            "edge": (round(margin - (-market), 3)
                     if market is not None else None),
            "total_gap": (round(hp + ap_ - g["market_total"], 2)
                          if g["market_total"] is not None else None),
            "snapshot_at": snapshot_at,
            "model_version": version,
            "hc_pts": 0.0 if g["neutral_site"] else hc * poss / 100.0,
        })
    if rows:
        appended = append_snapshot(rows)
        print(f"Snapshot {'appended' if appended else 'unchanged, not appended'}: "
              f"{len(rows)} games")
    import build_page as bp
    through, n_games = bp.data_through()
    build_page(rows, bt, hc, hc_n, errors, through, n_games)
    for r in rows:
        print(f"{r['date']} {r['away']} at {r['home']}: "
              f"{r['model_label']}, total {r['total']:.1f}, "
              f"market {market_label(r['market_spread'], r['home_short'], r['away_short']) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
