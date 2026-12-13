"""S1/S2: the pipeline snapshots leave the repo and the suite keeps its own copy.

The site tests build from `tests/fixtures/snapshot/`, a frozen corpus, at one
fixed `ANCHOR`; `data/` is pipeline output and is not versioned, so the suite
must never read the three files the pipeline rewrites.
"""

import json

from tests.snapshot_fixture import (
    ANCHOR,
    REAL_DATA_DIR,
    SNAPSHOT_DIR,
    SNAPSHOT_FILES,
    TRACKED_FILES,
    snapshot_data,
)

GITIGNORE = SNAPSHOT_DIR.parents[2] / ".gitignore"


def test_the_frozen_corpus_is_one_complete_run():
    normalized = json.loads(
        (SNAPSHOT_DIR / "events_normalized.json").read_text(encoding="utf-8")
    )
    deduped = json.loads(
        (SNAPSHOT_DIR / "events_deduped.json").read_text(encoding="utf-8")
    )
    last_run = json.loads((SNAPSHOT_DIR / "last_run.json").read_text(encoding="utf-8"))
    assert len(normalized) > 0
    assert deduped["clusters"]
    # The fixture documents its own run date and the assertions build at it.
    assert ANCHOR.isoformat() in last_run["finished_at"]
    # The anchor is a real night of the frozen corpus: the "Esta noche" rail
    # needs at least three rows, and a re-frozen corpus must keep that true or
    # fail here instead of silently emptying the rail assertions.
    rows_on_anchor = [
        event
        for event in normalized
        if ANCHOR.isoformat() in (event["occurrences"] or [event["date_start"]])
    ]
    assert len(rows_on_anchor) >= 3


def test_the_snapshot_data_dir_comes_from_the_fixture_not_data():
    data_dir = snapshot_data()
    assert data_dir != REAL_DATA_DIR
    for name in SNAPSHOT_FILES:
        assert (data_dir / name).read_bytes() == (SNAPSHOT_DIR / name).read_bytes()
    for name in TRACKED_FILES:
        assert (data_dir / name).read_bytes() == (REAL_DATA_DIR / name).read_bytes()


def test_the_pipeline_snapshots_are_ignored_one_by_one():
    lines = [line.strip() for line in GITIGNORE.read_text(encoding="utf-8").splitlines()]
    # S1: exactly the four pipeline outputs leave git, never a glob.
    ignored_json = {line for line in lines if line.startswith("data/") and line.endswith(".json")}
    assert ignored_json == {f"data/{name}" for name in SNAPSHOT_FILES} | {"data/dogma_index.json"}
    assert not {"data/", "data/*", "data/*.json", "data/**"} & set(lines)
    for name in TRACKED_FILES:
        assert f"data/{name}" not in lines
