"""Tests for the robust pipeline runner (partial-failure policy, outputs)."""

import json
import threading

import run_pipeline
from lib.schema import Event


def _event(source, event_id, title, day):
    return Event(
        source=source,
        source_event_id=event_id,
        title=title,
        venue_name="Club TRI",
        date_start=day,
        occurrences=[day],
    )


def _write_previous(data_dir, source, records):
    """Leave the last good raw file of `source`, as a previous run would."""
    raw_dir = data_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{source}.json").write_text(json.dumps(records), encoding="utf-8")


class GoodCollector:
    """Minimal collector: one raw record, one normalized event."""

    SOURCE = "good"

    @staticmethod
    def collect():
        return [{"source": "good", "title": "Dante Spinetta", "venue": "Club TRI", "date": "14/11/2026"}]

    @staticmethod
    def normalize(records):
        return [
            Event(
                source="good",
                source_event_id="dante",
                title="Dante Spinetta",
                venue_name="Club TRI",
                date_start="2026-11-14",
                occurrences=["2026-11-14"],
            )
        ]


class FailingCollector:
    """Collector that always fails (network, HTTP, parse, anything)."""

    SOURCE = "bad"

    @staticmethod
    def collect():
        raise RuntimeError("source down")


class StaleCollector:
    """Two sources that are down; each one keeps its last good raw data."""

    SOURCES = ({"source": "stale_a"}, {"source": "stale_b"})

    @staticmethod
    def collect():
        raise RuntimeError("source down")

    @staticmethod
    def normalize(records):
        return [
            _event(record["source"], record["id"], record["title"], record["date"])
            for record in records
        ]


class ParserBugCollector:
    """Collector whose normalize() raises: a parser bug, not an outage."""

    SOURCE = "bug"

    @staticmethod
    def collect():
        return [{"source": "bug", "id": "broken"}]

    @staticmethod
    def normalize(records):
        raise ValueError("parser bug")


def _write_previous_stale_sources(data_dir):
    _write_previous(
        data_dir,
        "stale_a",
        [{"source": "stale_a", "id": "a1", "title": "Old A", "date": "2026-11-20"}],
    )
    _write_previous(
        data_dir,
        "stale_b",
        [{"source": "stale_b", "id": "b1", "title": "Old B", "date": "2026-11-21"}],
    )


def test_failed_source_without_previous_data_does_not_block_the_run(tmp_path, capsys):
    data_dir = tmp_path / "data"

    exit_code = run_pipeline.run(
        modules=(("good", GoodCollector), ("bad", FailingCollector)), data_dir=data_dir
    )

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert [event["title"] for event in events] == ["Dante Spinetta"]
    error = json.loads((data_dir / "raw" / "bad.error.json").read_text(encoding="utf-8"))
    assert error["source"] == "bad"
    assert error["error_type"] == "RuntimeError"
    assert "source down" in error["error"]
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["stale_sources"] == {}
    assert list(last_run["sources"]) == ["good"]
    assert "stale" not in last_run["sources"]["good"]
    assert "[fail] bad: RuntimeError('source down')" in capsys.readouterr().err


def test_collect_failure_reuses_previous_data_and_exits_zero(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _write_previous_stale_sources(data_dir)

    exit_code = run_pipeline.run(
        modules=(("stale", StaleCollector), ("good", GoodCollector)), data_dir=data_dir
    )

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert sorted(event["title"] for event in events) == ["Dante Spinetta", "Old A", "Old B"]
    deduped = json.loads((data_dir / "events_deduped.json").read_text(encoding="utf-8"))
    assert deduped["total_normalized"] == 3
    stderr = capsys.readouterr().err
    for source in ("stale_a", "stale_b"):
        error = json.loads((data_dir / "raw" / f"{source}.error.json").read_text(encoding="utf-8"))
        assert error["source"] == source
        assert error["error_type"] == "RuntimeError"
        assert "source down" in error["error"]
        assert f"[stale] {source}: using previous data (RuntimeError('source down'))" in stderr
    # The stale raw file keeps the previous records instead of being emptied.
    kept = json.loads((data_dir / "raw" / "stale_a.json").read_text(encoding="utf-8"))
    assert [record["id"] for record in kept] == ["a1"]


def test_last_run_reports_stale_sources(tmp_path):
    data_dir = tmp_path / "data"
    _write_previous_stale_sources(data_dir)

    exit_code = run_pipeline.run(
        modules=(("stale", StaleCollector), ("good", GoodCollector)), data_dir=data_dir
    )

    assert exit_code == 0
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["stale_sources"] == {"stale_a": "source down", "stale_b": "source down"}
    assert last_run["sources"]["stale_a"] == {"raw": 1, "normalized": 1, "stale": True}
    assert last_run["sources"]["stale_b"] == {"raw": 1, "normalized": 1, "stale": True}
    assert last_run["sources"]["good"] == {"raw": 1, "normalized": 1}
    assert last_run["totals"] == {"raw": 3, "normalized": 3, "unique": 3}


def test_normalize_failure_aborts_without_touching_outputs(tmp_path, capsys):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    normalized = data_dir / "events_normalized.json"
    deduped = data_dir / "events_deduped.json"
    normalized.write_text('{"sentinel": "normalized"}', encoding="utf-8")
    deduped.write_text('{"sentinel": "deduped"}', encoding="utf-8")

    exit_code = run_pipeline.run(
        modules=(("good", GoodCollector), ("bug", ParserBugCollector)), data_dir=data_dir
    )

    assert exit_code == 1
    assert json.loads(normalized.read_text(encoding="utf-8")) == {"sentinel": "normalized"}
    assert json.loads(deduped.read_text(encoding="utf-8")) == {"sentinel": "deduped"}
    error = json.loads((data_dir / "raw" / "bug.error.json").read_text(encoding="utf-8"))
    assert error["error_type"] == "ValueError"
    assert "parser bug" in error["error"]
    assert not (data_dir / "last_run.json").exists()
    assert not (data_dir / "raw" / "good.json").exists()
    assert "[fail] bug: ValueError('parser bug')" in capsys.readouterr().err


def test_a_total_outage_publishes_the_recovered_data_as_a_degraded_success(tmp_path, capsys):
    # Every collector down, but their previous raw dumps exist: the run
    # publishes last good data and exits 0, because a degraded publication is
    # a success. The outage stays visible in the log and in stale_sources.
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_previous(
        data_dir, "stale_a", [{"source": "stale_a", "id": "a1", "title": "Kept A", "date": "2026-11-14"}]
    )
    _write_previous(
        data_dir, "stale_b", [{"source": "stale_b", "id": "b1", "title": "Kept B", "date": "2026-11-15"}]
    )

    exit_code = run_pipeline.run(
        modules=(("stale", StaleCollector), ("bad", FailingCollector)), data_dir=data_dir
    )

    assert exit_code == 0
    titles = sorted(
        event["title"]
        for event in json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    )
    assert titles == ["Kept A", "Kept B"]
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert sorted(last_run["stale_sources"]) == ["stale_a", "stale_b"]
    for name in ("stale_a", "stale_b", "bad"):
        assert json.loads(
            (data_dir / "raw" / f"{name}.error.json").read_text(encoding="utf-8")
        )["source"] == name
    stderr = capsys.readouterr().err
    assert "[fail] bad: RuntimeError('source down')" in stderr
    assert "[stale] every source: published the last good data" in stderr


def test_records_that_normalize_to_nothing_never_overwrite_the_snapshot(tmp_path, capsys):
    # raw_records being non-empty is not proof of anything publishable: one
    # collector can fail while another returns records without usable dates.
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    previous = data_dir / "events_normalized.json"
    previous.write_text('[{"title": "still here"}]', encoding="utf-8")

    class UndatedCollector:
        SOURCE = "undated"

        @staticmethod
        def collect():
            return [{"title": "no date at all"}]

        @staticmethod
        def normalize(records):
            return []

    exit_code = run_pipeline.run(modules=(("undated", UndatedCollector),), data_dir=data_dir)

    assert exit_code == 1
    assert previous.read_text(encoding="utf-8") == '[{"title": "still here"}]'
    assert "nothing to publish" in capsys.readouterr().err


def test_an_empty_collection_never_overwrites_a_publishable_snapshot(tmp_path, capsys):
    # Every collector succeeding with zero records is a silent breakage (a
    # selector that stopped matching), not a publishable empty city.
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    previous = data_dir / "events_normalized.json"
    previous.write_text('[{"title": "still here"}]', encoding="utf-8")

    class EmptyCollector:
        SOURCE = "empty"

        @staticmethod
        def collect():
            return []

        @staticmethod
        def normalize(records):
            return []

    exit_code = run_pipeline.run(modules=(("empty", EmptyCollector),), data_dir=data_dir)

    assert exit_code == 1
    assert previous.read_text(encoding="utf-8") == '[{"title": "still here"}]'
    assert "nothing to publish" in capsys.readouterr().err


class PackCollector:
    """One real show and one ticket pack from the same agenda."""

    SOURCE = "quehacemos"

    @staticmethod
    def collect():
        return [
            {"title": "Sunset Night 2027"},
            {"title": "SUNSET NIGHT 2027 / SUNSET PACK"},
        ]

    @staticmethod
    def normalize(records):
        return [
            Event(
                source="quehacemos",
                source_event_id=record["title"],
                title=record["title"],
                venue_name="Stadium Complejo La Normandina",
                venue_raw="Stadium Complejo La Normandina",
                date_start="2027-01-23",
                occurrences=["2027-01-23"],
            )
            for record in records
        ]


def test_a_ticket_pack_is_not_an_event(tmp_path):
    # A pack is one purchase for several dates, not one night: it must never
    # reach the snapshot, or the site publishes it as a show.
    data_dir = tmp_path / "data"

    exit_code = run_pipeline.run(modules=(("quehacemos", PackCollector),), data_dir=data_dir)

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert [event["title"] for event in events] == ["Sunset Night 2027"]
    deduped = json.loads((data_dir / "events_deduped.json").read_text(encoding="utf-8"))
    assert deduped["total_normalized"] == 1
    assert "PACK" not in json.dumps(deduped)
    # `verify rebuild` re-derives the snapshot from this dump: a pack left here
    # would come back as an event the snapshot deliberately omits.
    raw = json.loads((data_dir / "raw" / "quehacemos.json").read_text(encoding="utf-8"))
    assert [record["title"] for record in raw] == ["Sunset Night 2027"]


class BandNamedPackCollector(PackCollector):
    """A one-date show named after the word, beside another real show."""

    @staticmethod
    def collect():
        return [{"title": "Sunset Night 2027"}, {"title": "The Pack"}]


def test_a_band_called_pack_is_still_an_event(tmp_path):
    # The word as a name is no bundle: dropping it deletes a real show from both
    # outputs and from the dump, and the run still exits zero.
    data_dir = tmp_path / "data"

    assert run_pipeline.run(modules=(("quehacemos", BandNamedPackCollector),), data_dir=data_dir) == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert [event["title"] for event in events] == ["Sunset Night 2027", "The Pack"]
    deduped = json.loads((data_dir / "events_deduped.json").read_text(encoding="utf-8"))
    assert (deduped["total_normalized"], deduped["unique_events"]) == (2, 2)
    raw = json.loads((data_dir / "raw" / "quehacemos.json").read_text(encoding="utf-8"))
    assert [record["title"] for record in raw] == ["Sunset Night 2027", "The Pack"]


def test_the_product_rule_needs_a_whole_bundle_phrase():
    # Whole phrase, as one item of a multi-item title; the bare word is a name.
    assert run_pipeline._is_ticket_product("SUNSET NIGHT 2027 / Sunset Packers") is False
    assert run_pipeline._is_ticket_product("SUNSET PACK") is False


def test_success_writes_outputs_and_last_run(tmp_path):
    data_dir = tmp_path / "data"

    exit_code = run_pipeline.run(modules=(("good", GoodCollector),), data_dir=data_dir)

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert len(events) == 1
    assert events[0]["occurrences"] == ["2026-11-14"]
    deduped = json.loads((data_dir / "events_deduped.json").read_text(encoding="utf-8"))
    assert deduped["total_normalized"] == 1
    assert deduped["unique_events"] == 1
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["sources"]["good"] == {"raw": 1, "normalized": 1}
    assert last_run["stale_sources"] == {}
    assert last_run["totals"]["normalized"] == 1
    assert last_run["totals"]["unique"] == 1
    assert not list(data_dir.glob("*.tmp"))


class TestWriteJsonAtomic:
    def test_replaces_a_lone_surrogate(self, tmp_path):
        # A source can emit a broken JSON-LD escape ("\ud835") that is not
        # valid UTF-8; the runner must not fail the whole run on it.
        path = tmp_path / "out.json"

        run_pipeline._write_json_atomic(path, {"title": "bad \ud835 char"})

        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["title"].startswith("bad ")
        assert not list(tmp_path.glob("*.tmp"))


class TestCollectConcurrency:
    def test_modules_collect_concurrently(self):
        barrier = threading.Barrier(2, timeout=3)

        class Slow:
            def __init__(self, name):
                self.name = name

            def collect(self):
                barrier.wait()
                return [{"source": self.name}]

        raw, errors = run_pipeline._collect_all((("a", Slow("a")), ("b", Slow("b"))))

        assert errors == {}
        assert list(raw) == ["a", "b"]

    def test_one_failure_does_not_hide_the_others(self):
        class Good:
            def collect(self):
                return [{"source": "good"}]

        class Bad:
            def collect(self):
                raise RuntimeError("boom")

        raw, errors = run_pipeline._collect_all((("good", Good()), ("bad", Bad())))

        assert list(raw) == ["good"]
        assert set(errors) == {"bad"}


def test_a_snapshot_only_outage_publishes_the_snapshot_events(tmp_path, capsys):
    # No raw dumps exist (a CI checkout), so the snapshot events are the only
    # previous data. They are republished as a degraded success.
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "events_normalized.json").write_text(
        json.dumps(
            [
                _event(
                    source="bad",
                    event_id="kept-1",
                    title="Kept from the snapshot",
                    day="2026-11-14",
                ).to_dict()
            ]
        ),
        encoding="utf-8",
    )

    exit_code = run_pipeline.run(modules=(("bad", FailingCollector),), data_dir=data_dir)

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    assert [event["title"] for event in events] == ["Kept from the snapshot"]
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert "bad" in last_run["stale_sources"]
    assert "[stale] every source: published the last good data" in capsys.readouterr().err


def test_a_failed_source_keeps_its_events_from_the_committed_snapshot(tmp_path, capsys):
    # In CI the raw dumps are gitignored, so the previous records never exist:
    # the fallback has to read the events the snapshot already published.
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "events_normalized.json").write_text(
        json.dumps(
            [
                _event(
                    source="bad",
                    event_id="kept-1",
                    title="Kept from the snapshot",
                    day="2026-11-14",
                ).to_dict()
            ]
        ),
        encoding="utf-8",
    )

    exit_code = run_pipeline.run(
        modules=(("good", GoodCollector), ("down", FailingCollector)),
        data_dir=data_dir,
    )

    assert exit_code == 0
    events = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    titles = sorted(event["title"] for event in events)
    assert titles == ["Dante Spinetta", "Kept from the snapshot"]
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert "bad" in last_run["stale_sources"]
    assert "using previous data" in capsys.readouterr().err


def test_punto_is_no_longer_a_pipeline_source():
    # puntomardelplata.com went offline: nothing may collect, recover or
    # republish its events, so it must not be a module the runner knows.
    assert "punto" not in {name for name, _ in run_pipeline.MODULES}
    assert not any(
        "punto" in run_pipeline._source_names(name, module) for name, module in run_pipeline.MODULES
    )


def _write_previous_last_run(data_dir, sources):
    """Leave the last_run.json of a previous run with these normalized counts."""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "last_run.json").write_text(
        json.dumps({"sources": {name: {"raw": n, "normalized": n} for name, n in sources.items()}}),
        encoding="utf-8",
    )


def test_a_source_that_shrinks_to_under_half_is_flagged_without_failing_the_run(tmp_path, capsys):
    # Colón went from 11 events to 0 with a green run: nobody noticed. A big
    # drop is recorded and warned about, but never fails or blocks the run.
    data_dir = tmp_path / "data"
    _write_previous_last_run(data_dir, {"good": 10})

    exit_code = run_pipeline.run(modules=(("good", GoodCollector),), data_dir=data_dir)

    assert exit_code == 0
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["shrunk_sources"] == {"good": {"previous": 10, "current": 1}}
    assert "[warn] good: 1 events, down from 10" in capsys.readouterr().err


def test_an_unreadable_previous_last_run_never_aborts_the_run(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # json.loads turns 1e999 into inf, and int(inf) overflows.
    (data_dir / "last_run.json").write_text(
        '{"sources": {"good": {"normalized": 1e999}}}', encoding="utf-8"
    )

    assert run_pipeline.run(modules=(("good", GoodCollector),), data_dir=data_dir) == 0
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["shrunk_sources"] == {}


def test_a_known_source_that_disappears_counts_as_shrunk_to_zero(tmp_path):
    class EmptyCollector:
        SOURCE = "quiet"

        @staticmethod
        def collect():
            return []

        @staticmethod
        def normalize(records):
            return []

    data_dir = tmp_path / "data"
    _write_previous_last_run(data_dir, {"quiet": 8, "good": 1})

    exit_code = run_pipeline.run(
        modules=(("quiet", EmptyCollector), ("good", GoodCollector)), data_dir=data_dir
    )

    assert exit_code == 0
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["shrunk_sources"] == {"quiet": {"previous": 8, "current": 0}}


def test_ordinary_variation_small_sources_and_removed_sources_are_not_flagged(tmp_path, capsys):
    data_dir = tmp_path / "data"
    # good: 1 of 1 is steady; gone: no longer a module (removed on purpose).
    _write_previous_last_run(data_dir, {"good": 1, "gone": 30})
    assert run_pipeline.run(modules=(("good", GoodCollector),), data_dir=data_dir) == 0
    last_run = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["shrunk_sources"] == {}

    # A previous count under the minimum is noise, not a collapse.
    _write_previous_last_run(data_dir, {"good": 4})
    assert run_pipeline.run(modules=(("good", GoodCollector),), data_dir=data_dir) == 0
    assert json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))["shrunk_sources"] == {}
    assert "[warn]" not in capsys.readouterr().err
