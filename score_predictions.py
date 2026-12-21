"""Score forward NBA predictions (Phase 2 tracking).

Reads data/predictions_2026_27.csv snapshots written by
predict.py. For each game the model row is the FIRST snapshot
(first snapshot wins, never overwritten); the market spread and
total come from the first pre-tipoff snapshot that had one,
since ESPN often posts lines after our first grab. Final scores
come from data/games_2026_27.json by event_id.

Scored rows are merged into
data/predictions_scored_2026_27.json and never overwritten: a
game already scored keeps its first scored row. Summary counts
spread ATS (model pick vs market line), over/under lean vs
market total, straight-up accuracy, and margin/total MAE.
Games with no market line are excluded from ATS/OU and counted
as excluded, never guessed.

Usage:
    python3 score_predictions.py
"""

import csv
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
SNAPSHOT_CSV = DATA / "predictions_2026_27.csv"
SCORED_JSON = DATA / "predictions_scored_2026_27.json"


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def first_rows():
    if not SNAPSHOT_CSV.exists():
        return {}
    with open(SNAPSHOT_CSV, newline="") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: r["snapshot_at"])
    by_event = {}
    for r in rows:
        eid = r["event_id"]
        if eid not in by_event:
            by_event[eid] = dict(r)
            by_event[eid]["market_first_seen_at"] = (
                r["snapshot_at"] if r.get("market_spread") else "")
            continue
        cur = by_event[eid]
        # Market: first pre-tipoff snapshot that had a line.
        if not cur.get("market_spread") and r.get("market_spread"):
            if not r.get("tipoff") or r["snapshot_at"] < r["tipoff"]:
                cur["market_spread"] = r["market_spread"]
                cur["market_total"] = r.get("market_total", "")
                cur["market_first_seen_at"] = r["snapshot_at"]
    return by_event


def score_row(pred, game):
    margin = _f(pred["margin"])
    total = _f(pred["total"])
    market_spread = _f(pred.get("market_spread"))
    market_total = _f(pred.get("market_total"))
    home_score = game["home_score"]
    away_score = game["away_score"]
    actual_margin = home_score - away_score
    actual_total = home_score + away_score
    ats = ou = None
    if market_spread is not None and margin is not None:
        edge = margin - (-market_spread)
        result = actual_margin - (-market_spread)
        signed = result if edge > 0 else -result if edge < 0 else 0
        ats = ("W" if signed > 0 else "L" if signed < 0
               else "P" if edge != 0 else None)
    if market_total is not None and total is not None:
        gap = total - market_total
        result = actual_total - market_total
        signed = result if gap > 0 else -result if gap < 0 else 0
        ou = ("W" if signed > 0 else "L" if signed < 0
              else "P" if gap != 0 else None)
    return {
        "event_id": pred["event_id"],
        "date": pred["date"],
        "home": pred["home"],
        "away": pred["away"],
        "model_label": pred["model_label"],
        "margin": margin,
        "total": total,
        "market_spread": market_spread,
        "market_total": market_total,
        "snapshot_at": pred["snapshot_at"],
        "market_first_seen_at": pred.get("market_first_seen_at", ""),
        "model_version": pred.get("model_version", ""),
        "home_score": home_score,
        "away_score": away_score,
        "actual_margin": actual_margin,
        "actual_total": actual_total,
        "ats": ats,
        "ou": ou,
        "straight_up": bool((margin or 0) > 0) == (actual_margin > 0),
        "scored_at": datetime.now(timezone.utc).isoformat(),
    }


def _record(rows, key):
    w = sum(1 for r in rows if r[key] == "W")
    l = sum(1 for r in rows if r[key] == "L")
    p = sum(1 for r in rows if r[key] == "P")
    return {"w": w, "l": l, "push": p,
            "pct": (w / (w + l)) if (w + l) else None}


def main():
    preds = first_rows()
    games = {str(g["event_id"]): g for g in json.loads(
        (DATA / "games_2026_27.json").read_text())}
    existing = {}
    if SCORED_JSON.exists():
        doc = json.loads(SCORED_JSON.read_text())
        existing = {r["event_id"]: r for r in doc.get("rows", [])}
    scored = dict(existing)
    newly = 0
    for eid, pred in preds.items():
        if eid in scored:
            continue
        game = games.get(eid)
        if not game or (game["home_score"] == 0
                        and game["away_score"] == 0):
            continue
        scored[eid] = score_row(pred, game)
        newly += 1
    rows = sorted(scored.values(), key=lambda r: r["date"])
    summary = {
        "n_scored": len(rows),
        "n_predicted": len(preds),
        "ats": _record(rows, "ats"),
        "ou": _record(rows, "ou"),
        "ats_excluded_no_market": sum(1 for r in rows
                                      if r["ats"] is None),
        "ou_excluded_no_market": sum(1 for r in rows
                                     if r["ou"] is None),
        "straight_up_acc": (statistics.mean(
            1.0 if r["straight_up"] else 0.0 for r in rows)
            if rows else None),
        "margin_mae": (statistics.mean(
            abs(r["margin"] - r["actual_margin"]) for r in rows)
            if rows else None),
        "total_mae": (statistics.mean(
            abs(r["total"] - r["actual_total"]) for r in rows)
            if rows else None),
        "note": ("Forward tracking from launch, first snapshot "
                 "wins. No proven betting edge; judge only on a "
                 "few hundred scored games."),
    }
    SCORED_JSON.write_text(json.dumps(
        {"summary": summary, "rows": rows}, indent=2))
    print(f"Scored {len(rows)} games ({newly} new) of "
          f"{len(preds)} predicted. ATS {summary['ats']}, "
          f"OU {summary['ou']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
