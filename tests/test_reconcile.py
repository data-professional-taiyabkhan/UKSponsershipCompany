"""Tests for snapshot/reconcile.py and the monthly-baseline fix.

Run from the repo root:  python -m pytest tests -q
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

# pylint: disable=wrong-import-position,redefined-outer-name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "snapshot"))

import fetch_register  # noqa: E402
import lib  # noqa: E402
from reconcile import core_name, rating_moves, reconcile  # noqa: E402


def row(name, town, route="Skilled Worker", rating="Worker (A rating)"):
    return {"key": f"{name.upper()}|{town.upper()}|{route}", "name": name,
            "town": town, "county": "", "route": route, "rating": rating}


def test_core_name_strips_suffixes_case_and_trading_as():
    assert core_name("Devenish Nutrition") == core_name("DEVENISH NUTRITION LIMITED")
    assert core_name("Acme Ltd T/A Acme Care") == "ACME"
    assert core_name("A & B Ltd") == "A AND B"


def test_moved_town_is_paired_not_removed():
    d = {"date": "2026-12-01", "previous_date": "2026-11-30",
         "removed": [row("Garsington Opera Ltd", "Oxford")],
         "added": [row("Garsington Opera Ltd", "Stokenchurch")]}
    r = reconcile(d)
    assert [p["kind"] for p in r["pairs"]] == ["moved"]
    assert not r["removed"] and not r["added"]


def test_reworded_beats_moved_when_both_exist():
    d = {"removed": [row("Devenish Nutrition", "Belfast")],
         "added": [row("Devenish Nutrition Limited", "Dublin"),
                   row("Devenish Nutrition Limited", "Belfast")]}
    r = reconcile(d)
    assert r["pairs"][0]["kind"] == "reworded"
    assert r["pairs"][0]["after"]["town"] == "Belfast"
    assert len(r["added"]) == 1          # the Dublin row stays a new licence


def test_typo_fix_in_same_town_is_a_rename():
    d = {"removed": [row("Niippon Sanso UK Limited", "Immingham")],
         "added": [row("Nippon Sanso UK Limited", "Immingham")]}
    assert reconcile(d)["pairs"][0]["kind"] == "renamed"


def test_different_route_is_never_paired():
    d = {"removed": [row("Acme Ltd", "Leeds", route="Skilled Worker")],
         "added": [row("Acme Ltd", "Leeds", route="Scale-up")]}
    r = reconcile(d)
    assert not r["pairs"] and len(r["removed"]) == 1


def test_unrelated_names_stay_a_removal_and_an_addition():
    d = {"removed": [row("Shalimar Kebab Ltd", "Aberdeen")],
         "added": [row("Northern Lights Care Ltd", "Aberdeen")]}
    r = reconcile(d)
    assert not r["pairs"] and len(r["removed"]) == 1 and len(r["added"]) == 1


def test_one_added_row_is_used_only_once():
    d = {"removed": [row("Acme Ltd", "Leeds"), row("Acme Limited", "York")],
         "added": [row("Acme Ltd", "Hull")]}
    r = reconcile(d)
    assert len(r["pairs"]) == 1 and len(r["removed"]) == 1


def test_short_generic_names_get_medium_confidence():
    d = {"removed": [row("AAZA LTD", "Tipton")], "added": [row("AAZA LTD", "Birmingham")]}
    assert reconcile(d)["pairs"][0]["confidence"] == "medium"


def test_rating_change_hidden_in_a_move_is_flagged():
    d = {"removed": [row("Idemitsu Europe Ltd", "Bexley", rating="Worker (B rating)")],
         "added": [row("Idemitsu Europe Ltd", "London")]}
    assert reconcile(d)["pairs"][0]["rating_changed"] is True


def test_downgrade_reversal_is_detected():
    a, b = "Worker (A rating)", "Worker (B rating)"
    diffs = [
        {"date": "2026-10-01", "rating_changed": [{**row("X Ltd", "Leeds", rating=b), "rating_before": a}]},
        {"date": "2026-11-01", "rating_changed": [{**row("X Ltd", "Leeds", rating=a), "rating_before": b}]},
    ]
    moves = rating_moves(diffs)
    assert moves[0]["reversed_later"] is True
    assert moves[1]["reversed_later"] is False


# ------------------------------------------------- monthly baseline (fetch_register)

CSV_HEADER = "Organisation Name,Town/City,County,Type & Rating,Route\n"


def _csv(*rows):
    return (CSV_HEADER + "".join(f"{n},{t},,Worker (A rating),Skilled Worker\n" for n, t in rows)).encode()


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    snap = tmp_path / "snapshots"
    monkeypatch.setattr(lib, "SNAP_DIR", snap)
    monkeypatch.setattr(lib, "BASELINE_DIR", snap / "baselines")
    monkeypatch.setattr(lib, "DIFF_DIR", snap / "diffs")
    monkeypatch.setattr(lib, "MANIFEST", snap / "manifest.jsonl")
    monkeypatch.setattr(fetch_register, "resolve_csv_url", lambda: ("https://example/x.csv", ""))
    monkeypatch.setattr(sys, "argv", ["fetch_register.py"])
    return snap


def _run(monkeypatch, payload, day):
    class FakeDate(dt.date):
        @classmethod
        def today(cls):
            return dt.date.fromisoformat(day)

    monkeypatch.setattr(fetch_register, "date", FakeDate)
    monkeypatch.setattr(fetch_register, "_get", lambda url, timeout=180: payload)
    assert fetch_register.main() == 0


def test_new_month_writes_baseline_even_if_file_unchanged(sandbox, monkeypatch):
    v1 = _csv(("Acme Ltd", "Leeds"))
    _run(monkeypatch, v1, "2026-10-15")          # first ever run -> baseline
    _run(monkeypatch, v1, "2026-11-03")          # same bytes, new month
    baselines = sorted(p.name for p in (sandbox / "baselines").iterdir())
    assert baselines == ["2026-10-15.csv.gz", "2026-11-03.csv.gz"]


def test_baseline_day_still_records_that_days_diff(sandbox, monkeypatch):
    _run(monkeypatch, _csv(("Acme Ltd", "Leeds")), "2026-10-15")
    _run(monkeypatch, _csv(("Acme Ltd", "Leeds"), ("Beta Ltd", "York")), "2026-11-01")
    d = json.loads((sandbox / "diffs" / "2026-11-01.json").read_text())
    assert [r["name"] for r in d["added"]] == ["Beta Ltd"]
    # and replay from the new baseline does not double-count it
    _, state = lib.replay_state()
    assert sorted(state["name"]) == ["Acme Ltd", "Beta Ltd"]
