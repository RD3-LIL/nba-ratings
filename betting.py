"""Shared betting display and signal logic for NBA RonPom.

Pure and testable: no network, no writes. Reads grab files written
by collect_betting.py under data/betting-history/ and matches them
to prediction rows from predict.py (home, away, date YYYYMMDD,
tipoff ISO, margin = model home margin, market_spread = ESPN
pickcenter home line, negative when home is favored, total = model
total, market_total = ESPN total).

Matching rule: latest grab at or before tipoff when tipoff is
known (last grab before tip), else the latest grab on disk.
Provider home/away orientation is normalized to the prediction
row: spread sign flips, moneyline and splits percents swap sides.

Two splits sources, never blended: Playbook (bet and money
percents aggregated across about 8 to 13 books, rationed to the
5:30 PM Chicago grab) and DraftKings via PropLine (handle and
bets percents for DraftKings customers only, every grab, saved
raw under propline/dk_splits/ since Dec 28, 2026). Display uses
the freshest source and labels it; tracking grades each source
on its own record. DraftKings games are adapted to the Playbook
shape by dk_game_to_playbook so one signal code path serves both,
with the source carried alongside, never merged.

Signals: six locked rules, thresholds locked Dec 21, 2026 BEFORE
any forward NBA results, borrowed from the RonPom college rules.
There is no NBA discovery sample. Track forward only, judge each
signal on its own at a few hundred forward games, and always state
whether the model agrees. Green means the signal agrees with the
model at the last grab before tip. Green is not a bet
recommendation. No betting grade or confidence signal anywhere.
"""
import copy
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HISTORY_DIR = HERE / "data" / "betting-history"

BOOKS = (
    ("pinnacle", "Pinnacle"),
    ("draftkings", "DraftKings"),
    ("fanduel", "FanDuel"),
    ("betmgm", "BetMGM"),
)

SIGNAL_DEFS = (
    {"key": "sharp_spread", "label": "Sharp spread",
     "rule": "Splits spread money percent minus bets percent "
             "gap of 10+ points toward one side; that side is "
             "graded on covering the market spread.",
     "threshold": "gap >= 10"},
    {"key": "sharp_total", "label": "Sharp total",
     "rule": "Same 10+ money minus bets gap on the total; money "
             "side graded against the splits source total.",
     "threshold": "gap >= 10"},
    {"key": "fade_public_total", "label": "Fade public total",
     "rule": "70% or more of total bets on one side; fade that "
             "side against the splits source total.",
     "threshold": "bets >= 70% one side"},
    {"key": "sharp_model_agree", "label": "Sharp + model agree",
     "rule": "Sharp spread side equals the model pick side "
             "(edge sign: model margin vs market implied margin).",
     "threshold": "sharp_spread fires and agrees"},
    {"key": "move_with_public", "label": "Line moved with public",
     "rule": "Splits source spread moved toward the public side "
             "(bets percent over 50) from the first grab to the "
             "last grab before tip; moved side graded on cover.",
     "threshold": "any move toward public side"},
    {"key": "ml_sharp", "label": "Moneyline sharp",
     "rule": "Moneyline money percent minus bets percent gap of "
             "10+ toward one side; that side is graded on "
             "covering the spread, not on winning outright.",
     "threshold": "gap >= 10"},
)
SIGNAL_KEYS = tuple(d["key"] for d in SIGNAL_DEFS)
LOCKED_DATE = "2026-12-21"

BETTING_CSS = """
.bet-panel{background:#11161d;border:1px solid #232b36;border-radius:8px;
 padding:10px 12px;margin:8px 0}
.bet-muted{color:#8b98a5;font-size:13px}
.bet-books{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));
 gap:8px}
.bet-book{background:#11161d;border:1px solid #232b36;border-radius:8px;
 padding:8px 10px}
.bet-book-name{font-weight:700;font-size:13px}
.bet-book-line{font-size:14px;margin-top:2px}
.bet-book-total{color:#8b98a5;font-size:13px;margin-top:2px}
.bet-price{color:#8b98a5;font-size:12px}
.bet-splits{margin:6px 0}
.bet-split-row{display:grid;grid-template-columns:86px 1fr;gap:8px;
 align-items:center;margin:3px 0;font-size:12px}
.bet-split-label{color:#8b98a5}
.bet-bar{display:flex;height:14px;border-radius:4px;overflow:hidden;
 border:1px solid #232b36;background:#1a222d}
.bet-bar-home{background:#3d6ea5;color:#fff;font-size:11px;line-height:14px;
 padding-left:5px;white-space:nowrap;overflow:hidden}
.bet-bar-away{color:#c9d4e0;font-size:11px;line-height:14px;
 padding-right:5px;text-align:right;white-space:nowrap;overflow:hidden;
 flex:1}
.bet-split-teams{display:flex;justify-content:space-between;font-size:12px;
 color:#8b98a5;margin:2px 0 6px 94px}
.bet-signals{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.bet-chip{border:1px solid #232b36;background:#11161d;color:#c9d4e0;
 border-radius:999px;padding:3px 10px;font-size:12px}
.bet-chip-green{border-color:#7ee787;background:#0f2a1a;color:#7ee787}
.bet-note{color:#8b98a5;font-size:12px;margin-top:4px}
"""

# Provider name variants mapped to the canonical full name used in
# predictions. Keys and values are normalized (see _norm).
_ALIASES = {
    "la clippers": "los angeles clippers",
    "los angeles clippers": "los angeles clippers",
    "la lakers": "los angeles lakers",
    "los angeles lakers": "los angeles lakers",
    "ny knicks": "new york knicks",
    "new york knicks": "new york knicks",
    "golden state": "golden state warriors",
    "golden state warriors": "golden state warriors",
    "oklahoma city": "oklahoma city thunder",
    "okc thunder": "oklahoma city thunder",
    "oklahoma city thunder": "oklahoma city thunder",
    "san antonio": "san antonio spurs",
    "san antonio spurs": "san antonio spurs",
    "new orleans": "new orleans pelicans",
    "new orleans pelicans": "new orleans pelicans",
    "portland trailblazers": "portland trail blazers",
    "portland trail blazers": "portland trail blazers",
    "trailblazers": "portland trail blazers",
    "trail blazers": "portland trail blazers",
    "philadelphia sixers": "philadelphia 76ers",
    "philadelphia 76ers": "philadelphia 76ers",
    "sixers": "philadelphia 76ers",
}


def _norm(name):
    s = re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    if s.startswith("the "):
        s = s[4:]
    return _ALIASES.get(s, s)


def names_match(a, b):
    """True when two team names refer to the same NBA team."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    # Nickname-only provider names, e.g. "Lakers" for
    # "Los Angeles Lakers". NBA nicknames are unique, so a token
    # suffix match is safe here.
    ta, tb = na.split(), nb.split()
    if len(ta) < len(tb):
        return tb[-len(ta):] == ta
    if len(tb) < len(ta):
        return ta[-len(tb):] == tb
    return False


def _f(v):
    try:
        if v in (None, ""):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _parse_ts(s):
    """Parse ISO timestamps and grab filenames to aware UTC."""
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2})(\d{2})Z", s)
    if m:
        s = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:00Z"
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _row_date(row):
    d = str(row.get("date") or "").replace("-", "")
    if len(d) == 8 and d.isdigit():
        try:
            return datetime.strptime(d, "%Y%m%d").date()
        except ValueError:
            return None
    return None


def _event_date(ev, kind):
    raw = ev.get("date") if kind in ("playbook", "draftkings") else None
    if raw:
        try:
            return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    for key in ("commence_time", "startTime"):
        dt = _parse_ts(ev.get(key))
        if dt:
            return dt.date()
    return None


# ---------------- DraftKings adapter ----------------

SOURCE_LABELS = {"playbook": "Playbook (multi-book aggregate)",
                 "draftkings": "DraftKings customers only"}


def _dk_selection(markets, market, side):
    rows = (markets or {}).get(market) or []
    for r in rows:
        if isinstance(r, dict) and r.get("side") == side:
            return r
    return {}


def dk_game_to_playbook(game):
    """Adapt one PropLine DraftKings splits game to Playbook shape.

    handle_pct becomes money percent, bets_pct becomes bets
    percent. Missing markets, sides, or percents become None,
    which every consumer already treats as unknown, never zero.
    The returned dict carries source="draftkings" so the two
    publics can never be silently blended downstream.
    """
    if not isinstance(game, dict):
        return None
    markets = game.get("markets") or {}
    sp_h = _dk_selection(markets, "spread", "home")
    sp_a = _dk_selection(markets, "spread", "away")
    ml_h = _dk_selection(markets, "moneyline", "home")
    ml_a = _dk_selection(markets, "moneyline", "away")
    tot_o = _dk_selection(markets, "total", "over")
    tot_u = _dk_selection(markets, "total", "under")
    total_point = _f(tot_o.get("point"))
    if total_point is None:
        total_point = _f(tot_u.get("point"))
    commence = game.get("commence_time")
    start = _parse_ts(commence)
    return {
        "source": "draftkings",
        "homeTeamName": game.get("home_team"),
        "awayTeamName": game.get("away_team"),
        "date": start.strftime("%Y-%m-%d") if start else None,
        "startTime": commence,
        "commence_time": commence,
        "event_id": game.get("event_id"),
        "lines": {
            "spread": {"home": _f(sp_h.get("point")),
                       "away": _f(sp_a.get("point"))},
            "total": total_point,
            "moneyline": {"home": _f(ml_h.get("price")),
                          "away": _f(ml_a.get("price"))},
        },
        "splits": {
            "spread": {
                "bets": {"homePercent": _f(sp_h.get("bets_pct")),
                         "awayPercent": _f(sp_a.get("bets_pct"))},
                "money": {"homePercent": _f(sp_h.get("handle_pct")),
                          "awayPercent": _f(sp_a.get("handle_pct"))}},
            "total": {
                "bets": {"overPercent": _f(tot_o.get("bets_pct")),
                         "underPercent": _f(tot_u.get("bets_pct"))},
                "money": {"overPercent": _f(tot_o.get("handle_pct")),
                          "underPercent": _f(tot_u.get("handle_pct"))}},
            "moneyline": {
                "bets": {"homePercent": _f(ml_h.get("bets_pct")),
                         "awayPercent": _f(ml_a.get("bets_pct"))},
                "money": {"homePercent": _f(ml_h.get("handle_pct")),
                          "awayPercent": _f(ml_a.get("handle_pct"))}},
        },
    }


# ---------------- grab loading ----------------

_cache = {}


def load_grabs(history_dir, subdir):
    """Sorted [(grab_dt, grab_ts_str, payload)] for one provider.

    Missing dirs and bad JSON files are skipped, never raised, so a
    page build cannot crash on betting history.
    """
    d = Path(history_dir) / subdir
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        return []
    stamp = tuple((f.name, f.stat().st_mtime_ns) for f in files
                  if f.is_file())
    key = (str(d), stamp)
    if key in _cache:
        return _cache[key]
    grabs = []
    for f in files:
        dt = _parse_ts(f.name)
        if dt is None:
            continue
        try:
            payload = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        grabs.append((dt, f.stem, payload))
    grabs.sort(key=lambda g: g[0])
    _cache.clear()
    _cache[key] = grabs
    return grabs


def _events(payload, kind):
    if kind == "playbook":
        if isinstance(payload, dict):
            data = payload.get("data")
            return data if isinstance(data, list) else []
        return []
    if kind == "draftkings":
        if isinstance(payload, dict):
            games = payload.get("games")
            if isinstance(games, list):
                return [g for g in
                        (dk_game_to_playbook(x) for x in games)
                        if g is not None]
        return []
    return payload if isinstance(payload, list) else []


def _event_teams(ev, kind):
    if kind in ("playbook", "draftkings"):
        return ev.get("homeTeamName"), ev.get("awayTeamName")
    return ev.get("home_team"), ev.get("away_team")


def _find_in_grab(payload, kind, row):
    """Best matching event in one grab, normalized to row home.

    Returns the normalized event dict or None. Date must be within
    one day of the row date when both are known, which absorbs the
    UTC versus local date shift for late tips.
    """
    home, away = row.get("home"), row.get("away")
    rdate = _row_date(row)
    tip = _parse_ts(row.get("tipoff"))
    best = None
    for ev in _events(payload, kind):
        if not isinstance(ev, dict):
            continue
        eh, ea = _event_teams(ev, kind)
        flipped = False
        if names_match(eh, home) and names_match(ea, away):
            flipped = False
        elif names_match(eh, away) and names_match(ea, home):
            flipped = True
        else:
            continue
        edate = _event_date(ev, kind)
        if rdate and edate and abs((edate - rdate).days) > 1:
            continue
        # Commence time against tipoff is the real match key when
        # both are known; the date window above only absorbs UTC
        # versus local rollover for late tips. Same teams can play
        # again the next day, so a commence time far from tipoff
        # is a different game, not this one.
        start = _parse_ts(ev.get("commence_time")
                          or ev.get("startTime"))
        if tip is not None and start is not None:
            gap_h = abs((start - tip).total_seconds()) / 3600
            if gap_h > 18:
                continue
            dist = gap_h
        else:
            dist = abs((edate - rdate).days) \
                if (rdate and edate) else 0
        cand = (dist, _normalize_event(ev, kind, row, flipped))
        if best is None or cand[0] < best[0]:
            best = cand
    return best[1] if best else None


def _normalize_event(ev, kind, row, flipped):
    ev = copy.deepcopy(ev)
    if kind in ("playbook", "draftkings"):
        if flipped:
            ev = _flip_playbook(ev)
        ev["homeTeamName"] = row.get("home")
        ev["awayTeamName"] = row.get("away")
        return ev
    books = {}
    for key, book in (ev.get("books") or {}).items():
        if not isinstance(book, dict):
            continue
        b = dict(book)
        if flipped:
            if _f(b.get("spread_home")) is not None:
                b["spread_home"] = -float(b["spread_home"])
            # Both sides' prices are stored (Dec 21, 2026), so a
            # flipped orientation swaps them. Grabs saved before
            # that have no away prices; .get keeps those honestly
            # unknown (None) instead of inventing a price.
            b["spread_home_price"], b["spread_away_price"] = (
                b.get("spread_away_price"),
                b.get("spread_home_price"))
            b["ml_home"], b["ml_away"] = (
                b.get("ml_away"), b.get("ml_home"))
        books[key] = b
    return {"home_team": row.get("home"), "away_team": row.get("away"),
            "commence_time": ev.get("commence_time"), "books": books}


def _swap_pct(block):
    if not isinstance(block, dict):
        return block
    out = dict(block)
    for sub in ("bets", "money"):
        s = out.get(sub)
        if isinstance(s, dict):
            s = dict(s)
            s["homePercent"], s["awayPercent"] = (
                s.get("awayPercent"), s.get("homePercent"))
            out[sub] = s
    return out


def _flip_playbook(g):
    g = copy.deepcopy(g)
    g["homeTeamName"], g["awayTeamName"] = (
        g.get("awayTeamName"), g.get("homeTeamName"))
    lines = g.get("lines") or {}
    for market in ("spread", "moneyline"):
        m = lines.get(market)
        if isinstance(m, dict):
            m = dict(m)
            m["home"], m["away"] = m.get("away"), m.get("home")
            lines[market] = m
    g["lines"] = lines
    splits = g.get("splits") or {}
    for market in ("spread", "moneyline"):
        if market in splits:
            splits[market] = _swap_pct(splits[market])
    # Total over/under percents do not change with orientation.
    g["splits"] = splits
    return g


def _pick_grabs(grabs, kind, row):
    """(last_event, last_ts, first_event) under the pre-tip rule."""
    tip = _parse_ts(row.get("tipoff"))
    last, last_ts, first = None, None, None
    for dt, ts, payload in grabs:
        if tip is not None and dt > tip:
            continue
        ev = _find_in_grab(payload, kind, row)
        if ev is None:
            continue
        if first is None:
            first = ev
        last, last_ts = ev, ts
    return last, last_ts, first


def betting_for(row, history_dir=None):
    """Betting data for one prediction row, normalized to its home.

    Keys: propline, propline_ts, playbook, playbook_ts,
    playbook_first, draftkings, draftkings_ts, draftkings_first,
    splits_source (freshest splits source for display, ties go to
    the Playbook multi-book aggregate), splits, splits_ts,
    splits_first (the chosen source event and its earliest
    pre-tip grab), has_any. The two sources stay in separate
    keys; only the display choice is merged, and it is labeled.
    """
    base = Path(history_dir) if history_dir else HISTORY_DIR
    prop, prop_ts, _ = _pick_grabs(
        load_grabs(base, "propline"), "propline", row)
    play, play_ts, play_first = _pick_grabs(
        load_grabs(base, "playbook_splits"), "playbook", row)
    dk, dk_ts, dk_first = _pick_grabs(
        load_grabs(base, "propline/dk_splits"), "draftkings", row)
    source, event, ts, first = None, None, None, None
    if play is not None or dk is not None:
        play_dt = _parse_ts(play_ts) if play is not None else None
        dk_dt = _parse_ts(dk_ts) if dk is not None else None
        if dk is not None and (play is None or dk_dt > play_dt):
            source, event, ts, first = \
                "draftkings", dk, dk_ts, dk_first
        else:
            source, event, ts, first = \
                "playbook", play, play_ts, play_first
    return {"propline": prop, "propline_ts": prop_ts,
            "playbook": play, "playbook_ts": play_ts,
            "playbook_first": play_first,
            "draftkings": dk, "draftkings_ts": dk_ts,
            "draftkings_first": dk_first,
            "splits_source": source, "splits": event,
            "splits_ts": ts, "splits_first": first,
            "has_any": bool(prop or play or dk)}


def source_view(bet, source):
    """A bet dict pinned to one splits source, for grading.

    The chosen-source keys and the legacy playbook keys both
    point at that source event, so signal and grading code runs
    unchanged per source and records never blend.
    """
    bet = bet or {}
    if source == "draftkings":
        event, ts, first = (bet.get("draftkings"),
                            bet.get("draftkings_ts"),
                            bet.get("draftkings_first"))
    else:
        source = "playbook"
        event, ts, first = (bet.get("playbook"),
                            bet.get("playbook_ts"),
                            bet.get("playbook_first"))
    view = dict(bet)
    view.update({"splits_source": source, "splits": event,
                 "splits_ts": ts, "splits_first": first,
                 "playbook": event, "playbook_ts": ts,
                 "playbook_first": first})
    return view


# ---------------- model agreement ----------------

def _splits_event(bet):
    bet = bet or {}
    return bet.get("splits") or bet.get("playbook") or {}


def _playbook_spread_home(bet):
    """Chosen splits source home spread line."""
    pb = _splits_event(bet)
    return _f(((pb.get("lines") or {}).get("spread") or {}).get("home"))


def _playbook_total(bet):
    """Chosen splits source total."""
    pb = _splits_event(bet)
    return _f((pb.get("lines") or {}).get("total"))


def _pinnacle(bet):
    prop = (bet or {}).get("propline") or {}
    return (prop.get("books") or {}).get("pinnacle") or {}


def market_spread_ref(row, bet):
    """Home line (negative home favored): ESPN, else the chosen
    splits source, else Pinnacle."""
    for v in (row.get("market_spread"), _playbook_spread_home(bet),
              _pinnacle(bet).get("spread_home")):
        if _f(v) is not None:
            return _f(v)
    return None


def market_total_ref(row, bet):
    """Market total: chosen splits source, else ESPN, else
    Pinnacle."""
    for v in (_playbook_total(bet), row.get("market_total"),
              _pinnacle(bet).get("total")):
        if _f(v) is not None:
            return _f(v)
    return None


def model_edge(row, bet=None):
    """Model margin minus market implied home margin.

    Positive means the model pick is the home side. Uses the row
    edge when present, else margin plus the home line.
    """
    if _f(row.get("edge")) is not None:
        return _f(row.get("edge"))
    margin = _f(row.get("margin"))
    line = market_spread_ref(row, bet)
    if margin is None or line is None:
        return None
    return margin + line


def model_total_lean(row, bet=None):
    """Model total minus market total. Positive leans Over."""
    total = _f(row.get("total"))
    ref = market_total_ref(row, bet)
    if total is None or ref is None:
        return None
    return total - ref


def _agrees_spread(row, bet, home_side):
    edge = model_edge(row, bet)
    if edge is None or edge == 0:
        return None
    return bool(home_side) == (edge > 0)


def _agrees_total(row, bet, over_side):
    lean = model_total_lean(row, bet)
    if lean is None or lean == 0:
        return None
    return bool(over_side) == (lean > 0)


def short_names(row):
    home = row.get("home_short") or _short(row.get("home"))
    away = row.get("away_short") or _short(row.get("away"))
    return home, away


def _short(full):
    if not full:
        return ""
    if str(full).endswith("Trail Blazers"):
        return "Trail Blazers"
    return str(full).split()[-1]


def _splits(bet, market):
    pb = _splits_event(bet)
    return ((pb.get("splits") or {}).get(market) or {})


def _pct(block, kind, side):
    return _f(((block or {}).get(kind) or {}).get(side))


def signals_for(row, bet, source=None):
    """Fired signals as [{key, label, side_text, agrees}].

    agrees is True, False, or None (no model lean) versus the
    model. Green display only when agrees is True.
    """
    if source is not None:
        bet = source_view(bet, source)
    home_s, away_s = short_names(row)
    out = []
    labels = {d["key"]: d["label"] for d in SIGNAL_DEFS}

    def add(key, side_text, agrees):
        out.append({"key": key, "label": labels[key],
                    "side_text": side_text, "agrees": agrees})

    sp = _splits(bet, "spread")
    bets_h = _pct(sp, "bets", "homePercent")
    money_h = _pct(sp, "money", "homePercent")
    sharp_home = None
    if bets_h is not None and money_h is not None:
        gap = money_h - bets_h
        if abs(gap) >= 10:
            sharp_home = gap > 0
            side = home_s if sharp_home else away_s
            add("sharp_spread",
                f"Sharp spread: money gap toward {side} "
                f"(money {money_h:.0f}% vs bets {bets_h:.0f}% "
                f"on {home_s})",
                _agrees_spread(row, bet, sharp_home))

    tp = _splits(bet, "total")
    bets_o = _pct(tp, "bets", "overPercent")
    money_o = _pct(tp, "money", "overPercent")
    if bets_o is not None and money_o is not None:
        gap = money_o - bets_o
        if abs(gap) >= 10:
            over_side = gap > 0
            add("sharp_total",
                f"Sharp total: money gap toward "
                f"{'Over' if over_side else 'Under'} "
                f"(money {money_o:.0f}% vs bets {bets_o:.0f}% "
                f"on Over)",
                _agrees_total(row, bet, over_side))
    if bets_o is not None and (bets_o >= 70 or bets_o <= 30):
        fade_over = bets_o <= 30
        public_pct = bets_o if bets_o >= 70 else 100 - bets_o
        public_side = "Over" if bets_o >= 70 else "Under"
        add("fade_public_total",
            f"Fade public total: {'Over' if fade_over else 'Under'} "
            f"({public_pct:.0f}% of bets on {public_side})",
            _agrees_total(row, bet, fade_over))

    if sharp_home is not None:
        edge = model_edge(row, bet)
        if edge not in (None, 0) and sharp_home == (edge > 0):
            side = home_s if sharp_home else away_s
            add("sharp_model_agree",
                f"Sharp + model agree: {side}", True)

    first = (bet or {}).get("splits_first") \
        or (bet or {}).get("playbook_first") or {}
    first_line = _f((((first.get("lines") or {}).get("spread")
                      or {}).get("home")))
    last_line = _playbook_spread_home(bet)
    if (first_line is not None and last_line is not None
            and last_line != first_line
            and bets_h is not None and bets_h != 50):
        moved_home = last_line < first_line
        if moved_home == (bets_h > 50):
            side = home_s if moved_home else away_s
            add("move_with_public",
                f"Line moved with public toward {side} "
                f"({spread_label(first_line, home_s, away_s)} to "
                f"{spread_label(last_line, home_s, away_s)}, "
                f"{max(bets_h, 100 - bets_h):.0f}% of bets on {side})",
                _agrees_spread(row, bet, moved_home))

    ml = _splits(bet, "moneyline")
    ml_bets = _pct(ml, "bets", "homePercent")
    ml_money = _pct(ml, "money", "homePercent")
    if ml_bets is not None and ml_money is not None:
        gap = ml_money - ml_bets
        if abs(gap) >= 10:
            home_side = gap > 0
            side = home_s if home_side else away_s
            add("ml_sharp",
                f"Moneyline sharp: money gap toward {side} "
                f"(money {ml_money:.0f}% vs bets {ml_bets:.0f}% "
                f"on {home_s}, graded on spread cover)",
                _agrees_spread(row, bet, home_side))
    return out


# ---------------- HTML helpers ----------------

def spread_label(spread_home, home_s, away_s):
    """Team-by-points label, never a bare signed number."""
    v = _f(spread_home)
    if v is None:
        return "no line"
    if v == 0:
        return "Pick'em"
    if v < 0:
        return f"{home_s} by {abs(v):g}"
    return f"{away_s} by {v:g}"


def _price_label(price):
    v = _f(price)
    if v is None:
        return ""
    if abs(v) >= 10:
        return f"{v:+.0f}"
    return f"{v:g}"


def _esc(s):
    return html.escape(str(s), quote=True)


def books_grid_html(row, bet):
    """Four-book grid: spread label and total per book."""
    home_s, away_s = short_names(row)
    prop = (bet or {}).get("propline") or {}
    books = prop.get("books") or {}
    if not books:
        return ('<div class="bet-muted">No book lines yet for '
                'this game.</div>')
    cells = []
    for key, name in BOOKS:
        book = books.get(key)
        if not book or _f(book.get("spread_home")) is None:
            cells.append(
                f'<div class="bet-book"><div class="bet-book-name">'
                f'{_esc(name)}</div><div class="bet-book-line '
                f'bet-muted">no line</div></div>')
            continue
        price = _price_label(book.get("spread_home_price"))
        price_html = (f' <span class="bet-price">({price})</span>'
                      if price else "")
        total = _f(book.get("total"))
        total_html = (f'<div class="bet-book-total">Total '
                      f'{total:g}</div>' if total is not None else
                      '<div class="bet-book-total">Total no line'
                      '</div>')
        cells.append(
            f'<div class="bet-book"><div class="bet-book-name">'
            f'{_esc(name)}</div><div class="bet-book-line">'
            f'{_esc(spread_label(book.get("spread_home"), home_s, away_s))}'
            f'{price_html}</div>{total_html}</div>')
    return f'<div class="bet-books">{"".join(cells)}</div>'


def totals_grid_html(row, bet):
    """Totals-only alternative to the total inside books_grid_html.

    Use one or the other in a matchup, not both.
    """
    prop = (bet or {}).get("propline") or {}
    books = prop.get("books") or {}
    if not books:
        return ('<div class="bet-muted">No book totals yet for '
                'this game.</div>')
    cells = []
    for key, name in BOOKS:
        book = books.get(key) or {}
        total = _f(book.get("total"))
        label = f"Over/Under {total:g}" if total is not None else "no line"
        cells.append(
            f'<div class="bet-book"><div class="bet-book-name">'
            f'{_esc(name)}</div><div class="bet-book-line">'
            f'{_esc(label)}</div></div>')
    model_total = _f(row.get("total"))
    note = ""
    if model_total is not None:
        note = (f'<div class="bet-note">Model total '
                f'{model_total:.1f}.</div>')
    return f'<div class="bet-books">{"".join(cells)}</div>{note}'


def _split_bars(title, block, home_label, away_label, home_key,
                away_key):
    rows = []
    for kind, kind_label in (("bets", "Bets"), ("money", "Money")):
        home_pct = _pct(block, kind, home_key)
        away_pct = _pct(block, kind, away_key)
        if home_pct is None and away_pct is None:
            continue
        if home_pct is None:
            home_pct = 100 - away_pct
        if away_pct is None:
            away_pct = 100 - home_pct
        rows.append(
            f'<div class="bet-split-row"><div class="bet-split-label">'
            f'{_esc(title)} {kind_label.lower()}</div>'
            f'<div class="bet-bar">'
            f'<div class="bet-bar-home" style="width:{home_pct:.0f}%">'
            f'{home_pct:.0f}%</div>'
            f'<div class="bet-bar-away">{away_pct:.0f}%</div>'
            f'</div></div>')
    if not rows:
        return ""
    return (f'<div class="bet-splits">{"".join(rows)}'
            f'<div class="bet-split-teams"><span>{_esc(home_label)}'
            f'</span><span>{_esc(away_label)}</span></div></div>')


def splits_source_note(bet):
    """Visible source and grab time label for splits display."""
    bet = bet or {}
    source = bet.get("splits_source")
    if not source:
        return ""
    label = SOURCE_LABELS.get(source, source)
    ts = bet.get("splits_ts") or ""
    when = f", grab {ts} UTC" if ts else ""
    other = ("Playbook multi-book splits are tracked separately."
             if source == "draftkings" else
             "DraftKings splits are tracked separately.")
    return (f'<div class="bet-note">Splits source: '
            f'{_esc(label)}{_esc(when)}. {_esc(other)}</div>')


def splits_html(row, bet):
    """Bets vs money bars for spread, total, and moneyline, from
    the freshest splits source, labeled with source and grab."""
    if not _splits_event(bet):
        return ('<div class="bet-muted">No betting splits yet for '
                'this game.</div>')
    home_s, away_s = short_names(row)
    parts = [
        _split_bars("Spread", _splits(bet, "spread"), home_s, away_s,
                    "homePercent", "awayPercent"),
        _split_bars("Total", _splits(bet, "total"), "Over", "Under",
                    "overPercent", "underPercent"),
        _split_bars("Moneyline", _splits(bet, "moneyline"), home_s,
                    away_s, "homePercent", "awayPercent"),
    ]
    body = "".join(p for p in parts if p)
    if not body:
        return ('<div class="bet-muted">No betting splits yet for '
                'this game.</div>')
    return splits_source_note(bet) + body


def signals_html(row, bet):
    """Signal chips. Green only when the signal agrees with the
    model; plain otherwise. Empty string when nothing fired."""
    sigs = signals_for(row, bet)
    if not sigs:
        return ""
    chips = []
    for s in sigs:
        cls = "bet-chip bet-chip-green" if s["agrees"] is True \
            else "bet-chip"
        chips.append(f'<span class="{cls}">{_esc(s["side_text"])}'
                     f'</span>')
    source = (bet or {}).get("splits_source")
    label = SOURCE_LABELS.get(source, "splits")
    return (f'<div class="bet-signals">{"".join(chips)}</div>'
            f'<div class="bet-note">Signals from {_esc(label)} '
            'splits. Green means the signal agrees '
            'with the model at the last grab before tip. It is not '
            'a bet recommendation, and no signal has a proven edge.'
            '</div>')


def status_html(history_dir=None):
    """Summary of grabs on disk, or an honest no-grabs message."""
    base = Path(history_dir) if history_dir else HISTORY_DIR
    prop = load_grabs(base, "propline")
    play = load_grabs(base, "playbook_splits")
    dk = load_grabs(base, "propline/dk_splits")
    if not prop and not play and not dk:
        return ('<div class="bet-panel bet-muted">No betting grabs '
                'on disk yet. Book lines, splits, and signals appear '
                'after the next scheduled betting grab lands. '
                'Until then the market line above is ESPN only.'
                '</div>')
    def part(label, grabs):
        if not grabs:
            return f"{label}: no grabs yet"
        return (f"{label}: {len(grabs)} grab"
                f"{'s' if len(grabs) != 1 else ''}, latest "
                f"{grabs[-1][1]} UTC")
    return (f'<div class="bet-panel bet-muted">Betting data. '
            f'{_esc(part("PropLine books", prop))}. '
            f'{_esc(part("Playbook splits", play))}. '
            f'{_esc(part("DraftKings splits", dk))}. Split bars '
            f'show the freshest source, labeled; each source '
            f'grades on its own record, never blended. Signals '
            f'are tracked forward only from {LOCKED_DATE} '
            f'(DraftKings from Dec 28, 2026), with no proven '
            f'edge.</div>')
