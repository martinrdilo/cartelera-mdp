#!/usr/bin/env python3
"""Pipeline runner: collect -> normalize -> enrich -> dedupe -> write outputs.

Failure policy: every source is collected before anything is written. A
collector that raises is an outage, not a bug: its sources reuse their last
good raw records (data/raw/<source>.json) from the previous run, are reported
as stale, and their events keep flowing, so one dead source cannot freeze the
site. The previous run's data is not versioned: locally it is what the last
run left in data/, and CI restores it from its cache before the pipeline
starts. A source with no previous data (no raw dump and no events published
earlier) only gets data/raw/<source>.error.json and the run continues with
the others. A raising normalize() is a parser bug, and a run with no source
data at all is a total outage: both abort before writing outputs and exit
non-zero. On success the runner writes outputs atomically (tmp + rename) plus
data/last_run.json with the run summary and the stale sources.
"""

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from collectors import (
    arena,
    auditorium,
    bombo,
    clubtri,
    colon,
    cualpinta,
    dogma,
    elevenflow,
    fanz,
    flashpass,
    muchticket,
    municipal,
    passline,
    quehacemos,
    ticketek,
    tuentrada,
    venti,
)
from lib.dedupe import cluster_events
from lib.schema import Event
from lib.venues import resolve, resolve_event

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
MODULES = (
    ("municipal", municipal),
    ("arena", arena),
    ("muchticket", muchticket),
    ("clubtri", clubtri),
    ("venti", venti),
    ("ticketek", ticketek),
    ("bombo", bombo),
    ("auditorium", auditorium),
    ("colon", colon),
    ("tuentrada", tuentrada),
    ("cualpinta", cualpinta),
    ("elevenflow", elevenflow),
    ("passline", passline),
    ("quehacemos", quehacemos),
    ("fanz", fanz),
    ("dogma", dogma),
    ("flashpass", flashpass),
)


def _write_json_atomic(path, payload):
    """Write JSON to a sibling tmp file, then rename over the target.

    A source can emit a lone surrogate (a broken JSON-LD escape) that cannot
    be encoded as UTF-8; replace it instead of failing the whole run.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    text = text.encode("utf-8", "replace").decode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _collect_all(modules):
    """Run every collector concurrently; keep going so one failure does not hide others.

    Sources live on different domains and each collector keeps its own ~1 req/s
    pacing, so overlapping them cuts the wall time to the slowest source. The
    returned mapping preserves MODULES order for deterministic outputs.
    """
    modules = tuple(modules)
    raw_by_module = {}
    errors = {}
    if not modules:
        return raw_by_module, errors
    with ThreadPoolExecutor(max_workers=len(modules)) as pool:
        futures = {pool.submit(module.collect): name for name, module in modules}
        for future in as_completed(futures):
            name = futures[future]
            try:
                raw_by_module[name] = future.result()
            except Exception as exc:  # network, HTTP, decode or parse errors
                errors[name] = exc
    ordered = {name: raw_by_module[name] for name, _ in modules if name in raw_by_module}
    return ordered, errors


def _normalize_all(modules, raw_by_module):
    normalized_by_module = {}
    errors = {}
    for name, module in modules:
        try:
            normalized_by_module[name] = module.normalize(raw_by_module[name])
        except Exception as exc:
            errors[name] = exc
    return normalized_by_module, errors


def _write_errors(errors, raw_dir, failed_at):
    for name, exc in errors.items():
        _write_json_atomic(
            raw_dir / f"{name}.error.json",
            {
                "source": name,
                "error_type": type(exc).__name__,
                "error": str(exc),
                "failed_at": failed_at,
            },
        )


def _abort(errors, raw_dir, failed_at):
    """Record the failures and abort without overwriting any output."""
    _write_errors(errors, raw_dir, failed_at)
    for name, exc in errors.items():
        print(f"[fail] {name}: {exc!r}", file=sys.stderr)
    print("[fail] outputs not overwritten; evidence in data/raw/*.error.json", file=sys.stderr)
    return 1


def _source_names(name, module):
    """The sources a module declares: `SOURCES` (muchticket), `SOURCE`, or its name."""
    declared = getattr(module, "SOURCES", None)
    if declared:
        return tuple(
            entry["source"] if isinstance(entry, dict) else entry for entry in declared
        )
    return (getattr(module, "SOURCE", None) or name,)


def _previous_records(raw_dir, sources):
    """Load the last good raw records of `sources` and list the sources without any.

    Each source file is a JSON list. A missing or unreadable file means the
    source never published data, so there is nothing to fall back to.
    """
    records = []
    missing = []
    for source in sources:
        try:
            loaded = json.loads((raw_dir / f"{source}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            missing.append(source)
            continue
        if isinstance(loaded, list) and loaded:
            records.extend(loaded)
        else:
            missing.append(source)
    return records, missing


def _previous_events(data_dir, sources):
    """Load the events an earlier run published for `sources`.

    Snapshots are not versioned: the previous events are what the last run
    left in `data/` (locally) or what CI restored from its pipeline cache. A
    checkout with no cache carries none, so a source with no previous run has
    nothing to fall back to. Reading them back keeps a source that is
    unreachable from the runner (a blocked IP, a closed API) inside the
    published agenda.
    """
    try:
        payload = json.loads((data_dir / "events_normalized.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    known = set(sources)
    events = []
    for entry in payload:
        if not isinstance(entry, dict) or entry.get("source") not in known:
            continue
        try:
            events.append(Event(**entry))
        except TypeError:  # a snapshot from an older shape: skip that row
            continue
    return events


def _recover_sources(modules, raw_by_module, errors, raw_dir, data_dir):
    """Keep a failed source's last good data flowing instead of dropping it.

    A collection failure is an outage, not a parser bug. The previous raw dump
    is normalized again when it exists; when it does not (a fresh local
    checkout, or a CI run whose cache carried no raw data), the events the
    previous run published in `data/events_normalized.json` are reused
    instead. Both decisions are per source, because one module can publish
    several. Returns the recovered raw data, the events recovered straight
    from the previous snapshot, and `stale`/`failed`, both mapping a source to
    its collection error.
    """
    if not errors:
        return raw_by_module, {}, {}, {}

    modules_by_name = dict(modules)
    recovered = dict(raw_by_module)
    events_by_module = {}
    stale = {}
    failed = {}
    for name, exc in errors.items():
        sources = _source_names(name, modules_by_name[name])
        records, missing = _previous_records(raw_dir, sources)
        if records:
            recovered[name] = records
        for source in sources:
            if source not in missing:
                stale[source] = exc
                continue
            events = _previous_events(data_dir, (source,))
            if events:
                events_by_module.setdefault(name, []).extend(events)
                stale[source] = exc
            else:
                failed[source] = exc
    return recovered, events_by_module, stale, failed


def _materialise_venues(events):
    """Write the title-resolved venue into the event itself.

    `resolve_event` accepts the title as venue evidence (a registered alias
    after "en"/"at"/"@"), but the pipeline asked it only for the counter:
    a row resolved from its title was reported as known while the event still
    carried no venue, so the run report and the snapshot described different
    objects and the dedupe venue gate saw an empty key. Filling `venue_name`
    here makes both read the same field.

    The registry-only rule holds: a title that names no registered room adds
    nothing, and a source that already names a resolvable venue keeps its own
    string. `venue_raw` is never rewritten, so the source's own value stays
    recoverable.
    """
    for event in events:
        if resolve(event.venue_name) or resolve(event.venue_raw):
            continue
        resolved = resolve_event(title=event.title)
        if resolved:
            event.venue_name = resolved[1]


def _title_words(title):
    """Lowercase alphabetic words of a title, so "PACK" matches only a word."""
    return re.findall(r"[a-z]+", str(title or "").casefold())


# A pack is a seller's bundle of tickets for several dates, so it is one item of
# the title: "SUNSET NIGHT 2027 / SUNSET PACK". Only whole phrases proven to be a
# real bundle join this list, like bombo's "poker pass"; "The Pack" is a band.
_TICKET_PRODUCT_MARKERS = ("sunset pack",)


def _is_ticket_product(title):
    """True when one item of a multi-item title is a proven bundle phrase."""
    items = [" ".join(_title_words(part)) for part in str(title or "").split("/")]
    items = [item for item in items if item]
    return len(items) > 1 and any(item in _TICKET_PRODUCT_MARKERS for item in items)


def _drop_ticket_products(events):
    """Drop rows that are a bundle of tickets, not one dated event.

    A pack is one purchase for several dates ("SUNSET NIGHT 2027 / SUNSET
    PACK"), so it names no single night and must never reach the snapshot. It
    is excluded here, once, for every source: the normalizers keep publishing
    what the source published, and Bombo still drops its own "Poker Pass" at
    collection time.
    """
    return [event for event in events if not _is_ticket_product(event.title)]


def _venue_stats(events):
    """Count the venue each event carries, not a second inference from its title.

    `_materialise_venues` runs before this, so the count and the published
    events agree by construction: a row resolved from its title holds the
    registry name in `venue_name`.
    """
    resolved = sum(
        1 for event in events if resolve(event.venue_name) or resolve(event.venue_raw)
    )
    return {"resolved": resolved, "unknown": len(events) - resolved}


# A source is flagged when it publishes less than half of what it published in
# the previous run; one that had fewer than MIN events is too small to judge.
SHRINK_MIN_PREVIOUS = 5
SHRINK_RATIO = 0.5


def _previous_counts(data_dir):
    """Normalized events per source in the previous last_run.json, {} if unreadable."""
    try:
        previous = json.loads((data_dir / "last_run.json").read_text(encoding="utf-8"))
        return {
            source: int(entry["normalized"])
            for source, entry in previous["sources"].items()
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return {}


def _shrunk_sources(previous, current, known_sources):
    """Known sources that collapsed since the previous run: {source: {previous, current}}.

    A source that returned nothing at all is absent from `current` and counts as
    zero. Sources that are no longer modules are ignored: removing one on
    purpose is not a collapse.
    """
    shrunk = {}
    for source in sorted(known_sources):
        before = previous.get(source, 0)
        now = current.get(source, 0)
        if before >= SHRINK_MIN_PREVIOUS and now < before * SHRINK_RATIO:
            shrunk[source] = {"previous": before, "current": now}
    return shrunk


def run(modules=MODULES, data_dir=DATA_DIR):
    """Execute the pipeline end to end. Returns the process exit code."""
    started = time.monotonic()
    raw_dir = data_dir / "raw"

    raw_by_module, collect_errors = _collect_all(modules)
    fresh_modules = dict(raw_by_module)
    raw_by_module, events_by_module, stale, failed = _recover_sources(
        modules, raw_by_module, collect_errors, raw_dir, data_dir
    )
    # Keep the product rule in the raw dump too: `verify rebuild` re-derives
    # every stored record, so a pack left in data/raw/ would come back as an
    # event the snapshot deliberately omits.
    raw_by_module = {
        name: [
            record
            for record in records
            if not _is_ticket_product(record.get("title"))
        ]
        for name, records in raw_by_module.items()
    }
    normalized_by_module, normalize_errors = _normalize_all(
        [(name, module) for name, module in modules if name in raw_by_module],
        raw_by_module,
    )
    for name, recovered_events in events_by_module.items():
        # Extend, never replace: a module can publish several sources and one
        # of them may come from its previous raw dump while another only has
        # the events the snapshot already carried.
        normalized_by_module.setdefault(name, []).extend(recovered_events)
    failed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    raw_records = [record for records in raw_by_module.values() for record in records]
    events = [event for module_events in normalized_by_module.values() for event in module_events]
    events = _drop_ticket_products(events)

    if normalize_errors:
        # A raising normalize() is a parser bug, not an outage: abort.
        return _abort({**failed, **stale, **normalize_errors}, raw_dir, failed_at)
    if not events:
        # The guard reads the normalized events, not the raw records: a source
        # can return records that carry no usable date, and a silent breakage
        # (a selector that stopped matching) must never publish an empty city
        # over the snapshot that is already live.
        print("[fail] nothing to publish: no source produced an event", file=sys.stderr)
        return 1

    _write_errors({**failed, **stale}, raw_dir, failed_at)
    for source, exc in failed.items():
        print(f"[fail] {source}: {exc!r}", file=sys.stderr)
    for source, exc in stale.items():
        print(f"[stale] {source}: using previous data ({exc!r})", file=sys.stderr)

    enriched = muchticket.enrich_occurrences(events, raw_records)
    _materialise_venues(events)

    raw_by_source = {}
    for name, records in raw_by_module.items():
        for record in records:
            raw_by_source.setdefault(record.get("source", name), []).append(record)
    for source, records in raw_by_source.items():
        _write_json_atomic(raw_dir / f"{source}.json", records)

    clusters = cluster_events(events)
    clustered_events = sum(len(cluster["events"]) for cluster in clusters)
    unique_events = len(events) - sum(len(cluster["events"]) - 1 for cluster in clusters)
    duration = round(time.monotonic() - started, 1)

    occurrence_stats = {
        "multi_date_events": sum(1 for event in events if len(event.occurrences) > 1),
        "recurrence_unknown": sum(1 for event in events if event.recurrence_unknown),
        "multi_date_incomplete": sum(1 for event in events if event.multi_date_incomplete),
        "enriched_from_detail": enriched,
    }
    venue_stats = _venue_stats(events)

    source_stats = {}
    for source, records in sorted(raw_by_source.items()):
        entry = {
            "raw": len(records),
            "normalized": sum(1 for event in events if event.source == source),
        }
        if source in stale:
            entry["stale"] = True
        source_stats[source] = entry

    known_sources = {source for name, module in modules for source in _source_names(name, module)}
    shrunk = _shrunk_sources(
        _previous_counts(data_dir),
        {source: entry["normalized"] for source, entry in source_stats.items()},
        known_sources,
    )
    for source, counts in shrunk.items():
        print(
            f"[warn] {source}: {counts['current']} events, down from {counts['previous']}"
            " in the previous run; check the collector",
            file=sys.stderr,
        )

    _write_json_atomic(data_dir / "events_normalized.json", [event.to_dict() for event in events])
    _write_json_atomic(
        data_dir / "events_deduped.json",
        {
            "total_normalized": len(events),
            "unique_events": unique_events,
            "duplicate_clusters": len(clusters),
            "events_in_clusters": clustered_events,
            "clusters": clusters,
        },
    )
    _write_json_atomic(
        data_dir / "last_run.json",
        {
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "duration_seconds": duration,
            "sources": source_stats,
            "stale_sources": {source: str(exc) for source, exc in sorted(stale.items())},
            "shrunk_sources": shrunk,
            "totals": {"raw": len(raw_records), "normalized": len(events), "unique": unique_events},
            "duplicates": {"clusters": len(clusters), "events_in_clusters": clustered_events},
            "occurrences": occurrence_stats,
            "venues": venue_stats,
        },
    )

    print("== cartelera-mdp pipeline ==")
    for source in sorted(raw_by_source):
        raw_count = len(raw_by_source[source])
        normalized_count = sum(1 for event in events if event.source == source)
        print(f"{source:13} raw={raw_count:4} normalized={normalized_count:4}")
    print(f"{'TOTAL':13} normalized={len(events)} unique={unique_events}")
    print(f"duplicate clusters: {len(clusters)} (events involved: {clustered_events})")
    print(
        "multi-date events: {multi_date_events} (enriched from detail: {enriched_from_detail},"
        " incomplete: {multi_date_incomplete}, recurrence unknown: {recurrence_unknown})".format(**occurrence_stats)
    )
    print(f"venues resolved: {venue_stats['resolved']}/{len(events)}")
    print(f"duration: {duration}s")
    if not fresh_modules:
        # Every collector failed: this run published the last good data, a
        # degraded success rather than a failed run. The outage stays visible
        # in the log and in last_run.json's stale_sources.
        print("[stale] every source: published the last good data", file=sys.stderr)
    for cluster in clusters:
        title = cluster["events"][0]["title"]
        sources = sorted({event["source"] for event in cluster["events"]})
        kinds = sorted({pair["kind"] for pair in cluster["pairs"]})
        print(f"  - {title[:48]:50} sources={sources} evidence={kinds}")
    return 0


def main():
    return run()


if __name__ == "__main__":
    sys.exit(main())
