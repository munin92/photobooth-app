from pathlib import Path

from photobooth.utils.printjob_tracker import MAX_RECORDS, PrintJobTracker, parse_job_id


def test_parse_job_id():
    assert parse_job_id("request id is SELPHY_CP1500-164 (1 file(s))\n") == "SELPHY_CP1500-164"
    assert parse_job_id("done") is None
    assert parse_job_id("") is None


def test_record_roundtrip_survives_restart(tmp_path: Path):
    path = tmp_path / "jobs.json"
    PrintJobTracker(path).record("P-1", "item-a", "P")

    records = PrintJobTracker(path).records()

    assert [(r.job_id, r.mediaitem_id, r.printer_name) for r in records] == [("P-1", "item-a", "P")]
    assert records[0].created_at > 0
    assert not (tmp_path / "jobs.json.tmp").exists()


def test_missing_file_is_empty(tmp_path: Path):
    assert PrintJobTracker(tmp_path / "nope" / "jobs.json").records() == []


def test_corrupt_file_is_replaced(tmp_path: Path):
    path = tmp_path / "jobs.json"
    path.write_text("{not json", encoding="utf-8")
    tracker = PrintJobTracker(path)

    assert tracker.records() == []
    tracker.record("P-2", "item-b", "P")

    assert [r.job_id for r in tracker.records()] == ["P-2"]


def test_wrong_schema_is_tolerated(tmp_path: Path):
    path = tmp_path / "jobs.json"
    path.write_text('[{"unexpected": 1}]', encoding="utf-8")

    assert PrintJobTracker(path).records() == []


def test_keeps_last_records(tmp_path: Path):
    tracker = PrintJobTracker(tmp_path / "jobs.json")
    for i in range(MAX_RECORDS + 5):
        tracker.record(f"P-{i}", "item", "P")

    records = tracker.records()

    assert len(records) == MAX_RECORDS
    assert records[0].job_id == "P-5"
    assert records[-1].job_id == f"P-{MAX_RECORDS + 4}"
