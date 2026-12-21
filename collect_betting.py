#!/usr/bin/env python3
"""Collect NBA betting data for the NBA RonPom clone.

Providers (free only, no card):
  - PropLine: GET basketball_nba odds, h2h/spreads/totals. The raw
    response is large, so it is NEVER saved raw. Only the slim
    extract is written: a list of {event_id, home_team, away_team,
    commence_time, books: {pinnacle|draftkings|fanduel|betmgm:
    {spread_home, spread_home_price, spread_away_price, total,
    total_over_price, total_under_price, ml_home, ml_away}}}, main
    markets only, game total only. Both sides' prices are kept
    (Dec 21, 2026 storage audit): the away price cannot be rebuilt
    from the home price later, and a flipped provider orientation
    needs it to normalize honestly. event_id is the provider id
    when the payload carries one, else null; the join to our games
    is still team names plus commence_time.
  - Playbook splits: GET splits for league NBA, bet percent and
    money percent for spread/moneyline/total plus the line. The
    raw response is small, so it is saved as received.

Keys come only from environment variables PLAYBOOK_API_KEY and
PROPLINE_API_KEY (GitHub secrets since Dec 21, 2026). Keys are never
hardcoded, never printed, and never appear in logs or errors:
request URLs are not logged and error bodies are not echoed.

Budget:
  - Playbook 500 requests/month is the binding limit. Recommended
    NBA splits cadence is 3 grabs/day, which is 90/month. RonPom
    college already uses about 150/month, so combined use stays
    around 300/500 at most, with headroom. Do not raise the NBA
    cadence without rechecking the combined total.
  - PropLine 1000 requests/day. NBA at about 5 grabs/day is fine.

Limits, hard stop: no retry loop. A 401 or 429 is logged, that
provider is skipped for this grab, the other provider still runs,
and nothing is upgraded. Limits reset on their own.

Output, timestamped UTC, never overwritten:
  - data/betting-history/propline/YYYY-MM-DDTHHMMZ.json (slim)
  - data/betting-history/playbook_splits/YYYY-MM-DDTHHMMZ.json
If the new content is identical to the latest existing grab for
that provider, nothing is written and "unchanged" is printed, so
identical reruns do not pile up files. If a different grab lands
in the same minute as an existing file, a -2, -3 suffix is used
instead of overwriting.

No-key behavior: with neither key set, each provider prints a
clear skipped message and the script exits 0 cleanly, so local
runs and page builds never break. With --strict (the betting
workflow always passes it), it exits 1 when no attempted
provider succeeded, so a missing secret or a hard limit shows
up as a red run instead of a silent no-op. An unchanged grab
counts as a success: the provider answered. One provider
failing while the other succeeds still exits 0 under --strict:
the grab that landed is real, and the log names the failure.

Budget guard: --propline-only skips Playbook entirely (no
request spent). The betting workflow runs 5 grabs a
day but passes --propline-only on 2 of them, so NBA splits
stay at 3 grabs/day, 90/month, inside the combined budget
above. Which grabs include splits is decided by the workflow
input, documented in prepared/CRON_SETUP.md.
"""
import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
HISTORY = HERE / "data" / "betting-history"
WANT_BOOKS = ("pinnacle", "draftkings", "fanduel", "betmgm")


def ts_now():
    return datetime.datetime.now(
        datetime.timezone.utc).strftime("%Y-%m-%dT%H%MZ")


def fetch(url, timeout=30):
    """GET returning (status, body_bytes). Never raises, and the
    URL (which carries the key) is never put in an error."""
    req = urllib.request.Request(
        url, headers={"User-Agent": "NBA-RonPom-betting-collector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        try:
            e.read()
        except Exception:
            pass
        return e.code, b""
    except Exception:
        return 0, b""


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def write_grab(dirpath, ts, content, parsed):
    """Write one grab file. Returns "written" or "unchanged".

    content is bytes to write; parsed is the JSON object used for
    the identical-to-latest comparison, so key order or spacing
    differences from the provider do not count as a change.
    """
    dirpath = Path(dirpath)
    existing = sorted(dirpath.glob("*.json")) if dirpath.is_dir() else []
    if existing:
        try:
            latest = json.loads(existing[-1].read_text())
        except (OSError, ValueError):
            latest = None
        if latest is not None and _canonical(latest) == _canonical(parsed):
            return "unchanged"
    dirpath.mkdir(parents=True, exist_ok=True)
    target = dirpath / f"{ts}.json"
    n = 2
    while target.exists():
        target = dirpath / f"{ts}-{n}.json"
        n += 1
    target.write_bytes(content)
    return "written"


def _is_home_outcome(outcome, home_team):
    if outcome.get("side") == "home":
        return True
    if outcome.get("side") == "away":
        return False
    name = str(outcome.get("name") or "").strip().lower()
    return bool(name) and name == str(home_team or "").strip().lower()


def slim_propline(data):
    """Slim a raw PropLine payload to the four saved books.

    Main markets only: alternates and team-total markets are
    dropped. For totals, markets at or below 100 points are
    skipped, and because NBA team totals can exceed 100, the game
    total is the largest remaining main total for the book.
    """
    out = []
    for ev in data if isinstance(data, list) else []:
        if not isinstance(ev, dict):
            continue
        row = {"event_id": ev.get("id"),
               "home_team": ev.get("home_team"),
               "away_team": ev.get("away_team"),
               "commence_time": ev.get("commence_time"),
               "books": {}}
        for b in ev.get("bookmakers", []) or []:
            if not isinstance(b, dict) or b.get("key") not in WANT_BOOKS:
                continue
            book = {"spread_home": None, "spread_home_price": None,
                    "spread_away_price": None, "total": None,
                    "total_over_price": None,
                    "total_under_price": None,
                    "ml_home": None, "ml_away": None}
            seen = set()
            best_total = None
            best_over_price = None
            best_under_price = None
            for m in b.get("markets", []) or []:
                if not isinstance(m, dict):
                    continue
                if m.get("line_type") != "main":
                    continue
                key = m.get("key")
                if key == "spreads" and key not in seen:
                    seen.add(key)
                    for o in m.get("outcomes", []) or []:
                        if _is_home_outcome(o, ev.get("home_team")):
                            book["spread_home"] = o.get("point")
                            book["spread_home_price"] = o.get("price")
                        else:
                            book["spread_away_price"] = o.get("price")
                elif key == "h2h" and key not in seen:
                    seen.add(key)
                    for o in m.get("outcomes", []) or []:
                        if _is_home_outcome(o, ev.get("home_team")):
                            book["ml_home"] = o.get("price")
                        else:
                            book["ml_away"] = o.get("price")
                elif key == "totals":
                    over = under = None
                    for o in m.get("outcomes", []) or []:
                        if o.get("name") == "Over":
                            over = o
                        elif o.get("name") == "Under":
                            under = o
                    point = over.get("point") if over else None
                    if point is None or point <= 100:
                        continue
                    if best_total is None or point > best_total:
                        best_total = point
                        best_over_price = over.get("price")
                        best_under_price = (under.get("price")
                                            if under else None)
            book["total"] = best_total
            book["total_over_price"] = best_over_price
            book["total_under_price"] = best_under_price
            row["books"][b["key"]] = book
        out.append(row)
    return out


def collect_playbook(ts, history=HISTORY, environ=None, fetch_fn=fetch):
    env = os.environ if environ is None else environ
    key = env.get("PLAYBOOK_API_KEY")
    if not key:
        print("playbook: no PLAYBOOK_API_KEY set, skipped")
        return False
    status, body = fetch_fn(
        "https://api.playbook-api.com/v1/splits"
        f"?league=NBA&api_key={key}")
    if status in (401, 429):
        print(f"playbook: HTTP {status}, limit/auth hit, "
              "skipped this grab, no retry")
        return False
    if status != 200:
        print(f"playbook: HTTP {status}, skipped this grab, no retry")
        return False
    try:
        data = json.loads(body)
    except ValueError:
        print("playbook: bad JSON, skipped this grab")
        return False
    result = write_grab(Path(history) / "playbook_splits", ts,
                        body, data)
    n = len(data.get("data", [])) if isinstance(data, dict) else 0
    if result == "unchanged":
        print(f"playbook: unchanged, {n} games, no new file")
    else:
        print(f"playbook: saved {n} games")
    return True


def collect_propline(ts, history=HISTORY, environ=None, fetch_fn=fetch):
    env = os.environ if environ is None else environ
    key = env.get("PROPLINE_API_KEY")
    if not key:
        print("propline: no PROPLINE_API_KEY set, skipped")
        return False
    status, body = fetch_fn(
        "https://api.prop-line.com/v1/sports/basketball_nba/odds"
        f"?markets=h2h,spreads,totals&apiKey={key}")
    if status in (401, 429):
        print(f"propline: HTTP {status}, limit/auth hit, "
              "skipped this grab, no retry")
        return False
    if status != 200:
        print(f"propline: HTTP {status}, skipped this grab, no retry")
        return False
    try:
        data = json.loads(body)
    except ValueError:
        print("propline: bad JSON, skipped this grab")
        return False
    slim = slim_propline(data)
    content = json.dumps(slim, indent=2).encode()
    result = write_grab(Path(history) / "propline", ts, content, slim)
    n_pin = sum(1 for r in slim if "pinnacle" in r["books"])
    if result == "unchanged":
        print(f"propline: unchanged, {len(slim)} events, "
              "no new file")
    else:
        print(f"propline: saved slim {len(slim)} events, "
              f"{n_pin} with Pinnacle")
    return True


def main(argv=None, history=HISTORY, environ=None, fetch_fn=fetch):
    parser = argparse.ArgumentParser(
        description="Collect NBA betting grabs (PropLine books, "
                    "Playbook splits).")
    parser.add_argument(
        "--strict", action="store_true",
        help="exit 1 if no attempted provider succeeded "
             "(betting workflow always passes this)")
    parser.add_argument(
        "--propline-only", action="store_true",
        help="skip Playbook splits entirely, spend no Playbook "
             "request (budget guard: NBA splits 3 grabs/day max)")
    args = parser.parse_args(argv)
    ts = ts_now()
    print(f"betting collect {ts}")
    if args.propline_only:
        print("playbook: skipped by --propline-only "
              "(budget guard, no request spent)")
        ok_play = False
    else:
        ok_play = collect_playbook(ts, history, environ, fetch_fn)
    ok_prop = collect_propline(ts, history, environ, fetch_fn)
    if not ok_play and not ok_prop:
        if args.strict:
            print("ERROR: no provider succeeded (--strict)")
            return 1
        print("no provider succeeded, nothing saved "
              "(use --strict to fail on this)")
        return 0
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
