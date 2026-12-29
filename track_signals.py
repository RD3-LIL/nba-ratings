"""Track the six locked NBA betting signals forward.

Thresholds were locked Dec 21, 2026, before any forward NBA
results, borrowed from the RonPom college rules (see SIGNAL_DEFS
in betting.py). There is no NBA discovery sample, so nothing here
is ever called discovery: games on or after 20261221 are
phase=forward, earlier games are phase=pre-launch. The separate
walk-forward backtest in predict.py is not signal evidence and is
labeled as a backtest there.

Inputs:
  - data/predictions_scored_2026_27.json rows: event_id, date,
    home, away, margin, total, market_spread, market_total,
    home_score, away_score, actual_margin, actual_total.
  - Tipoff from data/predictions_2026_27.csv, first snapshot per
    event_id wins.
  - Playbook grabs under data/betting-history/playbook_splits/.
  - DraftKings splits grabs under
    data/betting-history/propline/dk_splits/, collected from
    Dec 28, 2026.

Two sources, never blended: each game gets one row per source
that has a pre-tip grab, with a source column (playbook or
draftkings). Playbook rows are unchanged from before. DraftKings
rows start at its first collection date, 20261228; earlier games
never get a DraftKings row, so nothing is backfilled or
fabricated. Each source is graded with its own last grab at or
before tipoff (its first pre-tip grab for the move signal),
normalized to the prediction home orientation by
betting.betting_for. Spread signals grade against market_spread
(ESPN pickcenter home line), falling back to that source spread
when ESPN had no line. Total signals grade against that source
total, falling back to market_total. Pushes grade blank. The *_agree columns are the
green flags: 1 when the signal agreed with the model at that
same last pre-tip grab, 0 when plain, blank when ungraded or no
model lean. sharp_model_agree_agree is 1 whenever graded, by
construction.

Writes data/signal_scores.csv rebuilt from scratch each run, so
it is safe to re-run and self-heals. With no grabs or no scored
games it writes a header-only CSV, prints why, and exits 0.
Judge each signal on its own at a few hundred forward games, and
state model agreement (green vs plain) with every record. No
proven edge is claimed.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import betting as bt

HERE = Path(__file__).resolve().parent
SCORED_JSON = HERE / "data" / "predictions_scored_2026_27.json"
PREDICTIONS_CSV = HERE / "data" / "predictions_2026_27.csv"
HISTORY_DIR = HERE / "data" / "betting-history"
OUT_CSV = HERE / "data" / "signal_scores.csv"
FORWARD_START = "20261221"
DK_FORWARD_START = "20261228"
SOURCES = ("playbook", "draftkings")

FIELDS = ["game_date", "event_id", "home", "away", "phase",
          "source", "grab_at", "spread_bets_home",
          "spread_money_home", "total_bets_over",
          "total_money_over", "playbook_total", "source_total",
          "market_spread",
          "sharp_spread", "sharp_total", "fade_public_total",
          "sharp_model_agree", "move_with_public", "ml_sharp",
          "sharp_spread_agree", "sharp_total_agree",
          "fade_public_total_agree", "sharp_model_agree_agree",
          "move_with_public_agree", "ml_sharp_agree"]


def load_scored(path):
    """Scored rows list, or [] when missing or unreadable."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    if isinstance(doc, dict):
        rows = doc.get("rows")
        return rows if isinstance(rows, list) else []
    return doc if isinstance(doc, list) else []


def tipoffs_from_csv(path):
    """First snapshot tipoff per event_id, plus a team/date key."""
    by_event, by_game = {}, {}
    try:
        fh = open(path, newline="")
    except OSError:
        return by_event, by_game
    with fh:
        for r in csv.DictReader(fh):
            tip = r.get("tipoff") or ""
            if not tip:
                continue
            eid = str(r.get("event_id") or "")
            if eid and eid not in by_event:
                by_event[eid] = tip
            key = (str(r.get("date") or ""), r.get("home"),
                   r.get("away"))
            if key not in by_game:
                by_game[key] = tip
    return by_event, by_game


def _cover_home(actual_margin, line):
    """1 home covers, 0 away covers, None push or unknown."""
    if actual_margin is None or line is None:
        return None
    v = actual_margin + line
    if v == 0:
        return None
    return 1 if v > 0 else 0


def _over(actual_total, total):
    if actual_total is None or total is None:
        return None
    if actual_total == total:
        return None
    return 1 if actual_total > total else 0


def grade(scored_rows, tipoff_by_event, tipoff_by_game, history_dir):
    """Graded signal rows, one per game per splits source.

    Playbook rows are exactly as before plus source=playbook.
    DraftKings rows carry source=draftkings and only exist for
    games on or after DK_FORWARD_START with a pre-tip DK grab.
    """
    out = []
    for r in scored_rows:
        if not isinstance(r, dict):
            continue
        home_score, away_score = bt._f(r.get("home_score")), \
            bt._f(r.get("away_score"))
        if home_score is None or away_score is None:
            continue
        date = str(r.get("date") or "").replace("-", "")
        row = {"home": r.get("home"), "away": r.get("away"),
               "home_short": r.get("home_short"),
               "away_short": r.get("away_short"),
               "date": date, "margin": r.get("margin"),
               "total": r.get("total"),
               "market_spread": r.get("market_spread"),
               "market_total": r.get("market_total"),
               "edge": r.get("edge")}
        row["tipoff"] = (
            r.get("tipoff")
            or tipoff_by_event.get(str(r.get("event_id") or ""))
            or tipoff_by_game.get((date, r.get("home"),
                                   r.get("away"))))
        bet_all = bt.betting_for(row, history_dir)
        actual_margin = bt._f(r.get("actual_margin"))
        if actual_margin is None:
            actual_margin = home_score - away_score
        actual_total = bt._f(r.get("actual_total"))
        if actual_total is None:
            actual_total = home_score + away_score

        for source in SOURCES:
            if source == "draftkings" and date < DK_FORWARD_START:
                continue
            bet = bt.source_view(bet_all, source)
            if bet["splits"] is None:
                continue
            sp = bt._splits(bet, "spread")
            tp = bt._splits(bet, "total")
            ml = bt._splits(bet, "moneyline")
            bets_h = bt._pct(sp, "bets", "homePercent")
            money_h = bt._pct(sp, "money", "homePercent")
            bets_o = bt._pct(tp, "bets", "overPercent")
            money_o = bt._pct(tp, "money", "overPercent")
            ml_bets = bt._pct(ml, "bets", "homePercent")
            ml_money = bt._pct(ml, "money", "homePercent")
            src_total = bt._playbook_total(bet)
            line = bt.market_spread_ref(row, bet)
            total_ref = src_total if src_total is not None \
                else bt._f(r.get("market_total"))
            home_cover = _cover_home(actual_margin, line)
            over = _over(actual_total, total_ref)
            edge = bt.model_edge(row, bet)
            forward_start = (DK_FORWARD_START
                             if source == "draftkings"
                             else FORWARD_START)

            rec = {f: "" for f in FIELDS}
            rec.update({
                "game_date": date,
                "event_id": r.get("event_id", ""),
                "home": r.get("home"), "away": r.get("away"),
                "phase": "forward" if date >= forward_start
                         else "pre-launch",
                "source": source,
                "grab_at": bet["splits_ts"] or "",
                "spread_bets_home":
                    bets_h if bets_h is not None else "",
                "spread_money_home":
                    money_h if money_h is not None else "",
                "total_bets_over":
                    bets_o if bets_o is not None else "",
                "total_money_over":
                    money_o if money_o is not None else "",
                # Legacy column: Playbook rows keep their value,
                # DraftKings rows leave it blank and use
                # source_total, so old consumers filtering to
                # Playbook see no change.
                "playbook_total":
                    src_total if (source == "playbook"
                                  and src_total is not None) else "",
                "source_total":
                    src_total if src_total is not None else "",
                "market_spread": line if line is not None else "",
            })

            def agree_spread(home_side, bet=bet):
                a = bt._agrees_spread(row, bet, home_side)
                return "" if a is None else (1 if a else 0)

            def agree_total(over_side, bet=bet):
                a = bt._agrees_total(row, bet, over_side)
                return "" if a is None else (1 if a else 0)

            sharp_home = None
            if (bets_h is not None and money_h is not None
                    and abs(money_h - bets_h) >= 10
                    and home_cover is not None):
                sharp_home = money_h > bets_h
                rec["sharp_spread"] = home_cover if sharp_home \
                    else 1 - home_cover
                rec["sharp_spread_agree"] = agree_spread(sharp_home)
                if edge not in (None, 0) and sharp_home == (edge > 0):
                    rec["sharp_model_agree"] = rec["sharp_spread"]
                    rec["sharp_model_agree_agree"] = 1
            if over is not None:
                if (bets_o is not None and money_o is not None
                        and abs(money_o - bets_o) >= 10):
                    over_side = money_o > bets_o
                    rec["sharp_total"] = over if over_side else 1 - over
                    rec["sharp_total_agree"] = agree_total(over_side)
                if bets_o is not None and (bets_o >= 70
                                           or bets_o <= 30):
                    fade_over = bets_o <= 30
                    rec["fade_public_total"] = over if fade_over \
                        else 1 - over
                    rec["fade_public_total_agree"] = \
                        agree_total(fade_over)
            first = bet["splits_first"] or {}
            first_line = bt._f((((first.get("lines") or {})
                                 .get("spread") or {}).get("home")))
            last_line = bt._playbook_spread_home(bet)
            if (first_line is not None and last_line is not None
                    and last_line != first_line
                    and bets_h is not None and bets_h != 50
                    and home_cover is not None):
                moved_home = last_line < first_line
                if moved_home == (bets_h > 50):
                    rec["move_with_public"] = home_cover \
                        if moved_home else 1 - home_cover
                    rec["move_with_public_agree"] = \
                        agree_spread(moved_home)
            if (ml_bets is not None and ml_money is not None
                    and abs(ml_money - ml_bets) >= 10
                    and home_cover is not None):
                home_side = ml_money > ml_bets
                rec["ml_sharp"] = home_cover if home_side \
                    else 1 - home_cover
                rec["ml_sharp_agree"] = agree_spread(home_side)
            out.append(rec)
    return out


def write_csv(rows, out_path):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def _record(rows, key, phase, agree=None, source="playbook"):
    vals = []
    for r in rows:
        if (r.get("source") or "playbook") != source:
            continue
        if r["phase"] != phase or r[key] in (None, ""):
            continue
        if agree is not None and r[key + "_agree"] != agree:
            continue
        vals.append(int(r[key]))
    return vals


def summarize(rows):
    lines = []
    for source in SOURCES:
        start = (DK_FORWARD_START if source == "draftkings"
                 else FORWARD_START)
        pre = sum(1 for r in rows
                  if (r.get("source") or "playbook") == source
                  and r["phase"] == "pre-launch")
        if pre:
            lines.append(
                f"{source} pre-launch rows (before {start}, "
                f"not forward evidence): {pre}")
        for key in bt.SIGNAL_KEYS:
            vals = _record(rows, key, "forward", source=source)
            if vals:
                lines.append(
                    f"{source} {key} forward: "
                    f"{sum(vals)}/{len(vals)} = "
                    f"{sum(vals) / len(vals):.1%}")
            for agree, label in ((1, "green (agrees with model)"),
                                 (0, "plain (disagrees with model)")):
                vals = _record(rows, key, "forward", agree,
                               source=source)
                if vals:
                    lines.append(
                        f"{source} {key} forward {label}: "
                        f"{sum(vals)}/{len(vals)} = "
                        f"{sum(vals) / len(vals):.1%}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Grade locked NBA betting signals forward.")
    parser.add_argument("--scored", default=str(SCORED_JSON))
    parser.add_argument("--predictions", default=str(PREDICTIONS_CSV))
    parser.add_argument("--history", default=str(HISTORY_DIR))
    parser.add_argument("--out", default=str(OUT_CSV))
    args = parser.parse_args(argv)

    scored = load_scored(args.scored)
    grabs = bt.load_grabs(args.history, "playbook_splits")
    dk_grabs = bt.load_grabs(args.history, "propline/dk_splits")
    if not scored or (not grabs and not dk_grabs):
        write_csv([], args.out)
        if not scored:
            print("no scored prediction rows yet, wrote "
                  "header-only signal_scores.csv")
        if not grabs and not dk_grabs:
            print("no Playbook or DraftKings grabs on disk yet, "
                  "wrote header-only signal_scores.csv")
        return 0
    by_event, by_game = tipoffs_from_csv(args.predictions)
    rows = grade(scored, by_event, by_game, args.history)
    write_csv(rows, args.out)
    if not rows:
        print("scored games exist but none matched a pre-tip "
              "splits grab, wrote header-only signal_scores.csv")
        return 0
    for line in summarize(rows):
        print(line)
    print(f"signal rows: {len(rows)} "
          f"(Playbook forward from {FORWARD_START}, DraftKings "
          f"forward from {DK_FORWARD_START}, sources never "
          "blended, judge each signal at a few hundred forward "
          "games)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
