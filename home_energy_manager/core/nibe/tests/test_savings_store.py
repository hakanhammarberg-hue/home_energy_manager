"""Unit tests for core.nibe.savings_store — uses tmp_path instead of the real
/data mount, same convention as test_dhw_draw_pattern_store.py-style tests
for persistence modules in this package.
"""

from pathlib import Path

from core.nibe.savings_store import DailyNibeSavingsRecord, NibeSavingsStore


def _record(date: str, savings_kr: float = 1.0) -> DailyNibeSavingsRecord:
    return DailyNibeSavingsRecord(
        date=date,
        total_savings_kr=savings_kr,
        total_avoided_kwh=0.5,
        active_hours=3,
        total_shifted_value_kr=0.2,
        total_shifted_kwh=0.1,
        boost_active_hours=2,
        heat_loss_coefficient_kw_per_c=0.35,
        assumed_cop=3.0,
    )


def test_load_day_missing_file_returns_none(tmp_path: Path):
    store = NibeSavingsStore(persist_dir=tmp_path / "nibe_savings")
    assert store.load_day("2026-12-01") is None


def test_save_and_load_round_trip(tmp_path: Path):
    store = NibeSavingsStore(persist_dir=tmp_path / "nibe_savings")
    record = _record("2026-12-07", savings_kr=12.5)
    store.save_day(record)

    loaded = store.load_day("2026-12-07")
    assert loaded == record


def test_save_day_overwrites_existing_file(tmp_path: Path):
    store = NibeSavingsStore(persist_dir=tmp_path / "nibe_savings")
    store.save_day(_record("2026-12-07", savings_kr=5.0))
    store.save_day(_record("2026-12-07", savings_kr=9.0))

    loaded = store.load_day("2026-12-07")
    assert loaded is not None
    assert loaded.total_savings_kr == 9.0


def test_load_day_corrupt_file_returns_none_and_does_not_raise(tmp_path: Path):
    persist_dir = tmp_path / "nibe_savings"
    persist_dir.mkdir(parents=True)
    (persist_dir / "2026-12-07.json").write_text("not valid json{{{")

    store = NibeSavingsStore(persist_dir=persist_dir)
    assert store.load_day("2026-12-07") is None


def test_load_day_file_missing_fields_returns_none(tmp_path: Path):
    persist_dir = tmp_path / "nibe_savings"
    persist_dir.mkdir(parents=True)
    (persist_dir / "2026-12-07.json").write_text('{"date": "2026-12-07"}')

    store = NibeSavingsStore(persist_dir=persist_dir)
    assert store.load_day("2026-12-07") is None


def test_load_recent_returns_empty_list_when_dir_missing(tmp_path: Path):
    store = NibeSavingsStore(persist_dir=tmp_path / "does-not-exist")
    assert store.load_recent(30) == []


def test_load_recent_sorts_ascending_and_respects_limit(tmp_path: Path):
    store = NibeSavingsStore(persist_dir=tmp_path / "nibe_savings")
    for day in ["2026-12-01", "2026-12-03", "2026-12-02"]:
        store.save_day(_record(day))

    recent = store.load_recent(2)
    assert [r.date for r in recent] == ["2026-12-02", "2026-12-03"]


def test_load_recent_skips_corrupt_files(tmp_path: Path):
    persist_dir = tmp_path / "nibe_savings"
    persist_dir.mkdir(parents=True)
    (persist_dir / "2026-12-01.json").write_text("garbage")

    store = NibeSavingsStore(persist_dir=persist_dir)
    store.save_day(_record("2026-12-02"))

    recent = store.load_recent(30)
    assert [r.date for r in recent] == ["2026-12-02"]
