"""Tell real removals apart from moves and renames in the register diffs.

Why this exists: the identity key is name | town | route (see lib.canonical).
So when a sponsor changes its registered town, or the Home Office re-types its
name ("Devenish Nutrition" -> "Devenish Nutrition Limited"), the diff records
one licence REMOVED and one ADDED on the same day. Counted naively, those look
like a sponsor losing its licence. They are not.

This module pairs each removed row with an added row from the same diff, on
the same route, and labels the pair:

    reworded   same town, same name once case, punctuation, legal suffixes
               and any "trading as" part are stripped
               (e.g. "Ltd" -> "Limited")                       confidence high
    moved      same name, different town                       high / medium
    renamed    same town, very similar name (typo fixes, "trading as" edits)
                                                               confidence medium

Whatever is left unpaired is reported as "removed from register" — still NOT a
revocation (surrender, expiry and mergers look identical in this data).

Limits, said plainly:
  * Pairs are only looked for inside one diff. A sponsor removed on Monday and
    re-added on Wednesday is counted as one removal and one addition.
  * Nothing here checks Companies House, so a common name ("AAZA LTD") moving
    town could in rare cases be two different companies. Short or generic names
    get confidence "medium" for that reason.

Usage:
    python snapshot/reconcile.py --days 30
    python snapshot/reconcile.py --days 90 --json reconciled.json
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, timedelta
from difflib import SequenceMatcher

try:
    from lib import DIFF_DIR
except ImportError:  # imported as snapshot.reconcile from tests
    from snapshot.lib import DIFF_DIR

# Words that change between publishes without the organisation changing.
_SUFFIXES = re.compile(
    r"\b(LIMITED|LTD|PLC|LLP|LLC|INC|CIC|CO|COMPANY|UK|THE)\b"
)
_TRADING_AS = re.compile(r"\b(T/A|TRADING AS|T/AS)\b.*$")
_NON_ALNUM = re.compile(r"[^A-Z0-9 ]")
_WS = re.compile(r"\s+")

RENAME_THRESHOLD = 0.88   # similarity needed to call a same-town pair a rename
GENERIC_LEN = 8           # core names shorter than this are "generic"


def core_name(name: str) -> str:
    """Name with case, punctuation, legal suffixes and 'trading as' removed."""
    s = str(name).upper().replace("&", " AND ")
    s = _TRADING_AS.sub(" ", s)
    s = _NON_ALNUM.sub(" ", s)
    s = _SUFFIXES.sub(" ", s)
    return _WS.sub(" ", s).strip()


def _town(row: dict) -> str:
    return _WS.sub(" ", str(row.get("town", ""))).strip().upper()


def reconcile(diff: dict) -> dict:
    """Pair one diff's removed rows with its added rows, one-to-one."""
    removed = list(diff.get("removed", []))
    added = list(diff.get("added", []))
    used_add: set[int] = set()
    used_rem: set[int] = set()
    pairs: list[dict] = []

    def take(i_rem: int, i_add: int, kind: str, confidence: str, score: float):
        used_rem.add(i_rem)
        used_add.add(i_add)
        pairs.append({
            "kind": kind,
            "confidence": confidence,
            "similarity": round(score, 3),
            "route": removed[i_rem]["route"],
            "before": {k: removed[i_rem].get(k) for k in ("name", "town", "rating")},
            "after": {k: added[i_add].get(k) for k in ("name", "town", "rating")},
            # A move can hide a rating change; surface it rather than lose it.
            "rating_changed": removed[i_rem].get("rating") != added[i_add].get("rating"),
        })

    # Pass 1: identical core name on the same route (reworded or moved).
    by_core: dict[tuple[str, str], list[int]] = {}
    for j, a in enumerate(added):
        by_core.setdefault((a["route"], core_name(a["name"])), []).append(j)

    for i, r in enumerate(removed):
        core = core_name(r["name"])
        if not core:
            continue
        candidates = [j for j in by_core.get((r["route"], core), []) if j not in used_add]
        if not candidates:
            continue
        # Prefer the same town if there is one, so a reword is not called a move.
        same_town = [j for j in candidates if _town(added[j]) == _town(r)]
        j = (same_town or candidates)[0]
        if same_town:
            take(i, j, "reworded", "high", 1.0)
        else:
            conf = "medium" if len(core) < GENERIC_LEN else "high"
            take(i, j, "moved", conf, 1.0)

    # Pass 2: same town and route, very similar core name -> rename.
    for i, r in enumerate(removed):
        if i in used_rem:
            continue
        rc = core_name(r["name"])
        best_j, best_s = None, 0.0
        for j, a in enumerate(added):
            if j in used_add or a["route"] != r["route"] or _town(a) != _town(r):
                continue
            s = SequenceMatcher(None, rc, core_name(a["name"])).ratio()
            if s > best_s:
                best_j, best_s = j, s
        if best_j is not None and best_s >= RENAME_THRESHOLD:
            take(i, best_j, "renamed", "medium", best_s)

    return {
        "date": diff.get("date"),
        "previous_date": diff.get("previous_date"),
        "pairs": pairs,
        "removed": [r for i, r in enumerate(removed) if i not in used_rem],
        "added": [a for j, a in enumerate(added) if j not in used_add],
        "raw_counts": {"removed": len(removed), "added": len(added)},
    }


def load_diffs(days: int | None = None) -> list[dict]:
    since = (date.today() - timedelta(days=days)).isoformat() if days else ""
    out = []
    for path in sorted(DIFF_DIR.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        if d["date"] >= since:
            out.append(d)
    return out


def rating_moves(diffs: list[dict]) -> list[dict]:
    """Every rating change, with whether the same licence later changed back."""
    events = []
    for d in diffs:
        for r in d.get("rating_changed", []):
            events.append({"date": d["date"], "key": r["key"], "name": r["name"],
                           "town": r["town"], "route": r["route"],
                           "before": r["rating_before"], "after": r["rating"]})
    for e in events:
        later = [x for x in events if x["key"] == e["key"] and x["date"] > e["date"]]
        e["reversed_later"] = any(x["after"] == e["before"] for x in later)
    return events


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="look back this many days (0 = all)")
    ap.add_argument("--json", help="write the full reconciliation to this path")
    args = ap.parse_args()

    diffs = load_diffs(args.days or None)
    if not diffs:
        print("no diffs in that window")
        return 0

    results = [reconcile(d) for d in diffs]
    raw_removed = sum(r["raw_counts"]["removed"] for r in results)
    kinds = Counter(p["kind"] for r in results for p in r["pairs"])
    net_removed = sum(len(r["removed"]) for r in results)
    net_added = sum(len(r["added"]) for r in results)

    span = f"{diffs[0]['previous_date']} -> {diffs[-1]['date']}"
    print(f"=== Removals reconciled, {len(diffs)} diffs ({span}) ===\n")
    print(f"  rows the diffs call 'removed'   {raw_removed:,}")
    print(f"    of which moved town           {kinds['moved']:,}")
    print(f"    of which reworded name        {kinds['reworded']:,}")
    print(f"    of which renamed (similar)    {kinds['renamed']:,}")
    pct = 100 * (raw_removed - net_removed) / raw_removed if raw_removed else 0
    print(f"  left as removed from register   {net_removed:,}  "
          f"({pct:.0f}% of 'removals' were not removals)")
    print(f"  genuinely new licences          {net_added:,}")

    examples = [p for r in results for p in r["pairs"]][:8]
    if examples:
        print("\nexamples:")
        for p in examples:
            b, a = p["before"], p["after"]
            print(f"  [{p['kind']:<8} {p['confidence']:<6}] {b['name'][:34]:<34} {b['town'][:14]:<14}"
                  f" -> {a['name'][:34]:<34} {a['town'][:14]}")

    moves = rating_moves(diffs)
    down = [m for m in moves if "A rating" in m["before"] and "B rating" in m["after"]]
    hidden = [p for r in results for p in r["pairs"] if p["rating_changed"]]
    if hidden:
        print(f"\n{len(hidden)} paired row(s) also changed rating while moving:")
        for p in hidden[:5]:
            print(f"  {p['before']['name'][:40]:<40} {p['before']['rating']} -> {p['after']['rating']}")

    if down:
        still = [m for m in down if not m["reversed_later"]]
        print(f"\n--- A -> B downgrades: {len(down)} ({len(still)} not yet restored) ---")
        for m in still[:12]:
            print(f"  {m['date']}  {m['name'][:44]:<44}  {m['town']}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"diffs": results, "rating_changes": moves}, fh, indent=1, ensure_ascii=False)
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
