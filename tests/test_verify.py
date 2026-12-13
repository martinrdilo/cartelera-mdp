"""Tests for the offline data verifier (verify/)."""

from __future__ import annotations

import json
from datetime import date

import pytest

import build_site
from lib import dedupe
from lib.schema import Event
from verify import cli, core, duplicates, rebuild, snapshot

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
# data/ is pipeline output and is not versioned: the real-data smoke needs a
# local (or CI-cached) run to have written it.
REAL_SNAPSHOT = ROOT / "data" / "events_deduped.json"
EVENT_FIELDS = tuple(Event.__dataclass_fields__)


def make_event(**overrides):
    base = {
        "source": "ticketek",
        "source_event_id": "show-1",
        "title": "Hairspray",
        "venue_name": "Teatro Tronador",
        "venue_raw": "Teatro Tronador, Santiago del Estero 1746",
        "date_start": "2026-11-20",
        "date_end": None,
        "occurrences": ["2026-11-20"],
        "recurrence_unknown": False,
        "multi_date_incomplete": False,
        "time": "21:00",
        "is_free": False,
        "price_text": "Desde $20000",
        "price_min": 20000.0,
        "currency": "ARS",
        "ticket_url": "https://www.ticketek.com.ar/hairspray/teatro-tronador",
        "seller": "Ticketek",
        "image_url": None,
        "city": "Mar del Plata",
        "raw_url": "https://www.ticketek.com.ar/hairspray",
        "collected_at": "2026-11-18T10:00:00+00:00",
    }
    base.update(overrides)
    return base


def make_deduped(events, clusters=None):
    clusters = clusters or []
    in_clusters = sum(len(cluster["events"]) for cluster in clusters)
    unique = len(events) - sum(len(cluster["events"]) - 1 for cluster in clusters)
    return {
        "total_normalized": len(events),
        "unique_events": unique,
        "duplicate_clusters": len(clusters),
        "events_in_clusters": in_clusters,
        "clusters": clusters,
    }


def make_cluster(*events, pairs=None):
    return {
        "venue": "teatro-tronador",
        "venue_name": "Teatro Tronador",
        "dates": sorted({day for event in events for day in event["occurrences"]}),
        "events": list(events),
        "pairs": pairs or [],
    }


def refs(findings, severity=None):
    return [finding.check for finding in findings if severity in (None, finding.severity)]


def test_clean_snapshot_has_no_errors():
    event = make_event()
    findings = snapshot.run_snapshot([event], make_deduped([event]))
    assert refs(findings, "error") == []


def test_row_without_the_optional_venue_url_is_still_clean():
    # Rows written before the field existed must keep passing the schema check.
    old_row = make_event()
    assert "venue_url" not in old_row
    findings = snapshot.check_schema([old_row], known_sources={"ticketek"})
    assert "schema.missing_field" not in refs(findings, "error")
    assert refs(findings, "error") == []


def test_present_venue_url_is_still_type_checked():
    broken = make_event(source_event_id="show-2", venue_url=42)
    findings = snapshot.check_schema([broken], known_sources={"ticketek"})
    assert "schema.bad_type" in refs(findings, "error")
    assert "schema.missing_field" not in refs(findings, "error")


def test_row_without_the_optional_category_is_still_clean():
    # T3: rows written before the field existed keep passing the schema check.
    old_row = make_event()
    assert "category" not in old_row
    findings = snapshot.check_schema([old_row], known_sources={"ticketek"})
    assert "schema.missing_field" not in refs(findings, "error")
    assert refs(findings, "error") == []


@pytest.mark.parametrize("value", ["musica", "Recital", None])
def test_a_present_category_is_a_nullable_string(value):
    findings = snapshot.check_schema(
        [make_event(category=value)], known_sources={"ticketek"}
    )
    assert "schema.bad_type" not in refs(findings, "error")
    assert refs(findings, "error") == []


def test_a_non_string_category_is_flagged():
    findings = snapshot.check_schema(
        [make_event(category=7)], known_sources={"ticketek"}
    )
    assert "schema.bad_type" in refs(findings, "error")


def test_schema_missing_field_and_bad_types_are_errors():
    missing = make_event()
    del missing["price_min"]
    broken = make_event(source_event_id="show-2", time="9 PM", date_start="20/11/2026")
    findings = snapshot.check_schema([missing, broken], known_sources={"ticketek"})
    assert "schema.missing_field" in refs(findings, "error")
    assert "schema.bad_time" in refs(findings, "error")
    assert "schema.bad_date" in refs(findings, "error")


def test_empty_required_title_is_its_own_finding():
    untitled = make_event(source_event_id="show-empty", title="")
    findings = snapshot.check_schema([untitled], known_sources={"ticketek"})
    assert "schema.empty_required" in refs(findings, "error")
    assert "schema.bad_type" not in refs(findings, "error")


def test_empty_venue_is_flagged():
    homeless = make_event(source_event_id="show-nowhere", venue_name="", venue_raw="")
    findings = snapshot.check_schema([homeless], known_sources={"ticketek"})
    assert "schema.empty_venue" in refs(findings, "warning")


def test_unknown_source_is_an_error():
    findings = snapshot.check_schema([make_event(source="mystery")], known_sources={"ticketek"})
    assert "schema.unknown_source" in refs(findings, "error")


def test_duplicate_source_event_id_is_an_error():
    events = [make_event(), make_event(title="Hairspray 2")]
    findings = snapshot.check_schema(events, known_sources={"ticketek"})
    assert "id.duplicate_source_event_id" in refs(findings, "error")


def test_occurrence_outside_range_and_start_missing():
    outside = make_event(occurrences=["2026-11-20", "2027-01-05"], date_end="2026-12-01")
    missing_start = make_event(source_event_id="s2", occurrences=["2026-11-21"])
    findings = snapshot.check_occurrences([outside, missing_start])
    assert "occurrence.out_of_range" in refs(findings, "error")
    assert "occurrence.start_not_in_occurrences" in refs(findings, "error")


def test_empty_occurrences_requires_a_reason():
    unexplained = make_event(occurrences=[], date_start=None)
    explained = make_event(
        source_event_id="s2", occurrences=[], date_start=None, recurrence_unknown=True
    )
    findings = snapshot.check_occurrences([unexplained, explained])
    assert len([f for f in findings if f.check == "occurrence.empty_unexplained"]) == 1


def test_price_contradictions_are_errors():
    free_with_price = make_event(is_free=True, price_min=15000.0)
    paid_zero = make_event(source_event_id="s2", is_free=False, price_min=0.0)
    no_currency = make_event(source_event_id="s3", currency=None)
    findings = snapshot.check_price([free_with_price, paid_zero, no_currency])
    assert "price.free_with_positive_price" in refs(findings, "error")
    assert "price.paid_zero" in refs(findings, "error")
    assert "price.currency_missing" in refs(findings, "error")


def test_link_scheme_and_seller_mismatch():
    bad_scheme = make_event(ticket_url="ticketek.com.ar/hairspray")
    mismatch = make_event(source_event_id="s2", seller="Articket")
    unknown_host = make_event(source_event_id="s3", ticket_url="https://example.com/entradas")
    findings = snapshot.check_links([bad_scheme, mismatch, unknown_host])
    assert "link.bad_scheme" in refs(findings, "error")
    assert "link.seller_host_mismatch" in refs(findings, "error")
    assert "link.unknown_host" in refs(findings, "warning")


def test_dedupe_counters_must_match_recomputation():
    event = make_event()
    deduped = make_deduped([event])
    deduped["unique_events"] = 99
    findings = snapshot.check_dedupe([event], deduped)
    assert "dedupe.unique_mismatch" in refs(findings, "error")


def test_dedupe_membership_violations():
    a = make_event(source="articket", source_event_id="a1")
    b = make_event(source="ticketek", source_event_id="t1")
    ghost = make_event(source="ticketek", source_event_id="ghost")
    cluster_one = make_cluster(a, b, pairs=[{"a": "articket:a1", "b": "ticketek:t1", "kind": "slug"}])
    cluster_two = make_cluster(a, ghost)
    events = [a, b, ghost]
    findings = snapshot.check_dedupe(events, make_deduped(events, [cluster_one, cluster_two]))
    assert "dedupe.event_in_multiple_clusters" in refs(findings, "error")


def test_cluster_with_single_member_is_an_error():
    a = make_event()
    cluster = make_cluster(a)
    findings = snapshot.check_dedupe([a], make_deduped([a], [cluster]))
    assert "dedupe.cluster_too_small" in refs(findings, "error")


def test_merge_coherence_flags_price_from_another_seller():
    priced = make_event(
        source="articket",
        source_event_id="a1",
        seller="Articket",
        ticket_url=None,
        price_min=18000.0,
    )
    linked = make_event(
        source="ticketek",
        source_event_id="t1",
        seller="Ticketek",
        price_min=30000.0,
        price_text="Desde $30000",
    )
    findings = snapshot.check_merge_coherence(
        [priced, linked], make_deduped([priced, linked], [make_cluster(priced, linked)])
    )
    assert "merge.price_link_mismatch" in refs(findings, "warning")


def test_merge_coherence_flags_free_paid_conflict():
    free = make_event(source="municipal", source_event_id="m1", is_free=True, price_min=None)
    paid = make_event(is_free=False)
    findings = snapshot.check_merge_coherence(
        [free, paid], make_deduped([free, paid], [make_cluster(free, paid)])
    )
    assert "merge.free_paid_conflict" in refs(findings, "warning")


def test_merge_coherence_accepts_the_same_seller_named_two_ways():
    guessed = make_event(
        source="municipal",
        source_event_id="m1",
        seller="Venti.live",
        ticket_url=None,
        price_min=18000.0,
    )
    linked = make_event(
        source="venti",
        source_event_id="v1",
        seller="Venti",
        price_min=None,
        price_text=None,
        is_free=None,
        ticket_url="https://venti.live/evento/x",
    )
    findings = snapshot.check_merge_coherence(
        [guessed, linked], make_deduped([guessed, linked], [make_cluster(guessed, linked)])
    )
    assert "merge.price_link_mismatch" not in refs(findings)


def test_duplicate_slug_across_clusters_is_an_error():
    first = make_event(source="ticketek", source_event_id="t1")
    second = make_event(
        source="articket",
        source_event_id="a1",
        ticket_url=first["ticket_url"],
        seller="Articket",
    )
    cluster_one = make_cluster(first, make_event(source="municipal", source_event_id="m1"))
    cluster_two = make_cluster(second, make_event(source="colon", source_event_id="c1"))
    events = cluster_one["events"] + cluster_two["events"]
    findings = duplicates.find_candidates(events, make_deduped(events, [cluster_one, cluster_two]))
    assert "duplicates.slug_across_clusters" in refs(findings, "error")


def test_a_ticket_page_that_is_another_rows_own_page_is_an_error():
    # S2-A identity edge: Dogma publishes the ficha at `/web/event/<id>` and
    # Qué Hacemos links that page as its ticket, so the two rows name one
    # event record even though their `ticket_url`s differ.
    agenda = make_event(
        source="quehacemos",
        source_event_id="74223",
        ticket_url="https://getdogma.app/web/event/jhKVM8zbwhnK",
        raw_url="https://getdogma.app/web/event/jhKVM8zbwhnK",
    )
    dogma = make_event(
        source="dogma",
        source_event_id="jhKVM8zbwhnK",
        ticket_url="https://wearebombo.app.link/YS7BN01TD7b",
        raw_url="https://getdogma.app/web/event/jhKVM8zbwhnK",
    )
    cluster_one = make_cluster(agenda)
    cluster_two = make_cluster(dogma)
    events = cluster_one["events"] + cluster_two["events"]
    findings = duplicates.find_candidates(
        events, make_deduped(events, [cluster_one, cluster_two])
    )
    assert "duplicates.slug_across_clusters" in refs(findings, "error")


def test_a_venti_page_is_the_event_not_the_organiser_segment():
    # The same identity on a Venti page: Dogma links `/evento/<event>/umano`
    # and Venti publishes `/evento/<event>`, one event.
    venti_row = make_event(
        source="venti",
        source_event_id="12462",
        ticket_url=(
            "https://venti.live/evento/umano-x-nomade-summer-opening-s-bado-26-12"
        ),
    )
    dogma = make_event(
        source="dogma",
        source_event_id="WbITULctflup",
        ticket_url=(
            "https://venti.live/evento/"
            "umano-x-nomade-summer-opening-s-bado-26-12/umano"
        ),
        raw_url="https://getdogma.app/web/event/WbITULctflup",
    )
    cluster_one = make_cluster(venti_row)
    cluster_two = make_cluster(dogma)
    events = cluster_one["events"] + cluster_two["events"]
    findings = duplicates.find_candidates(
        events, make_deduped(events, [cluster_one, cluster_two])
    )
    assert "duplicates.slug_across_clusters" in refs(findings, "error")


def test_slug_across_clusters_on_disjoint_dates_is_not_an_error():
    # Sellers reuse one ticket page for every function of a show: Club TRI's
    # Cumbia Grande page served the 19/12 and the 22/11 night. Dedupe splits
    # them on purpose, so the verifier must not call that a missed join.
    first = make_event(
        source="articket",
        source_event_id="a1",
        date_start="2026-12-19",
        occurrences=["2026-12-19"],
    )
    second = make_event(
        source="elevenflow",
        source_event_id="e1",
        ticket_url=first["ticket_url"],
        date_start="2026-11-22",
        occurrences=["2026-11-22"],
    )
    cluster_one = make_cluster(
        first,
        make_event(
            source="clubtri",
            source_event_id="c1",
            ticket_url=None,
            seller=None,
            date_start="2026-12-19",
            occurrences=["2026-12-19"],
        ),
    )
    cluster_two = make_cluster(
        second,
        make_event(
            source="punto",
            source_event_id="p1",
            ticket_url=None,
            seller=None,
            date_start="2026-11-22",
            occurrences=["2026-11-22"],
        ),
    )
    events = cluster_one["events"] + cluster_two["events"]
    findings = duplicates.find_candidates(events, make_deduped(events, [cluster_one, cluster_two]))
    assert "duplicates.slug_across_clusters" not in refs(findings, "error")


def test_slug_across_clusters_on_a_shared_night_is_still_an_error():
    # The same page, the same night, two clusters: a real missed join that the
    # date excuse must not hide.
    first = make_event(source="articket", source_event_id="a1")
    second = make_event(
        source="elevenflow",
        source_event_id="e1",
        ticket_url=first["ticket_url"],
    )
    other_night = make_event(
        source="punto",
        source_event_id="p2",
        ticket_url=first["ticket_url"],
        date_start="2026-11-21",
        occurrences=["2026-11-21"],
    )
    cluster_one = make_cluster(first)
    cluster_two = make_cluster(second, other_night)
    events = cluster_one["events"] + cluster_two["events"]
    findings = duplicates.find_candidates(events, make_deduped(events, [cluster_one, cluster_two]))
    assert "duplicates.slug_across_clusters" in refs(findings, "error")
    evidence = [f for f in findings if f.check == "duplicates.slug_across_clusters"][0].evidence
    assert evidence["refs"] == ["articket:a1", "elevenflow:e1"]


# The slug-date verdict belongs to lib.dedupe; the verifier may only add the
# `date_start` fallback around it. Each case carries the verdict lib.dedupe
# reaches on the rows as the pipeline sees them plus the verdict the verifier
# must reach on the same rows, so the two cannot drift apart silently.
DATE_RULE_CASES = [
    # label, first (occurrences, date_start), second, verifier verdict, lib verdict
    ("same_night", (["2026-11-20"], "2026-11-20"), (["2026-11-20"], "2026-11-20"), True, True),
    (
        "disjoint_nights",
        (["2026-12-19"], "2026-12-19"),
        (["2026-11-22"], "2026-11-22"),
        False,
        False,
    ),
    (
        "shared_second_night",
        (["2026-11-20", "2026-11-21"], "2026-11-20"),
        (["2026-11-21"], "2026-11-21"),
        True,
        True,
    ),
    ("both_rows_without_sessions", ([], None), ([], None), True, True),
    (
        "one_row_without_sessions_or_start",
        ([], None),
        (["2026-11-21"], "2026-11-21"),
        True,
        True,
    ),
    (
        "start_only_row_agrees_with_the_known_night",
        ([], "2026-11-20"),
        (["2026-11-20"], "2026-11-20"),
        True,
        True,
    ),
    # The fallback's own cases: a start-date-only row still rules out, or
    # confirms, a night the pipeline can only call unknown.
    (
        "start_only_row_contradicts_the_known_night",
        ([], "2026-11-20"),
        (["2026-11-21"], "2026-11-21"),
        False,
        True,
    ),
    ("start_only_rows_agree", ([], "2026-11-20"), ([], "2026-11-20"), True, True),
    ("start_only_rows_disagree", ([], "2026-11-20"), ([], "2026-11-21"), False, True),
    (
        "start_only_row_against_an_unknown_row",
        ([], "2026-11-20"),
        ([], None),
        True,
        True,
    ),
]


def as_pipeline_event(row):
    """The row as lib.dedupe's rule sees it: sessions exactly as published."""
    return Event(**{field: row.get(field) for field in EVENT_FIELDS})


def slug_split_findings(first, second):
    """The verifier's verdict on two clusters that share one ticket slug."""
    events = [first, second]
    clusters = [make_cluster(first), make_cluster(second)]
    return refs(duplicates.find_candidates(events, make_deduped(events, clusters)))


@pytest.mark.parametrize(
    "first_dates,second_dates,verifier_verdict,lib_verdict",
    [case[1:] for case in DATE_RULE_CASES],
    ids=[case[0] for case in DATE_RULE_CASES],
)
def test_verifier_and_lib_dedupe_agree_on_the_slug_date_rule(
    monkeypatch, first_dates, second_dates, verifier_verdict, lib_verdict
):
    first = make_event(
        source="articket",
        source_event_id="a1",
        occurrences=list(first_dates[0]),
        date_start=first_dates[1],
    )
    second = make_event(
        source="elevenflow",
        source_event_id="e1",
        ticket_url=first["ticket_url"],
        occurrences=list(second_dates[0]),
        date_start=second_dates[1],
        venue_name="Teatro Roxy",
        venue_raw="Teatro Roxy, Buenos Aires 1200",
    )
    # lib.dedupe's own rule, on the rows as the pipeline publishes them.
    assert (
        dedupe._slug_dates_compatible(as_pipeline_event(first), as_pipeline_event(second))
        is lib_verdict
    )
    # The verifier's path reaches the verdict documented for it.
    found = "duplicates.slug_across_clusters" in slug_split_findings(first, second)
    assert found is verifier_verdict
    # One code path: flip lib.dedupe's rule and the verifier has to follow.
    monkeypatch.setattr(dedupe, "_slug_dates_compatible", lambda *_: not verifier_verdict)
    flipped = "duplicates.slug_across_clusters" in slug_split_findings(first, second)
    assert flipped is (not verifier_verdict)


def test_start_date_only_rows_keep_the_fallback_verdict():
    # A row that publishes only its start date still carries one known
    # session, so the verifier can tell two nights apart where the pipeline
    # can only see an unknown side -- and can also confirm a shared night.
    start_only = make_event(
        source="articket",
        source_event_id="a1",
        occurrences=[],
        date_start="2026-11-20",
    )
    other_night = make_event(
        source="elevenflow",
        source_event_id="e1",
        ticket_url=start_only["ticket_url"],
        occurrences=["2026-11-21"],
        date_start="2026-11-21",
        venue_name="Teatro Roxy",
        venue_raw="Teatro Roxy, Buenos Aires 1200",
    )
    assert "duplicates.slug_across_clusters" not in slug_split_findings(start_only, other_night)
    same_night = make_event(
        source="elevenflow",
        source_event_id="e1",
        ticket_url=start_only["ticket_url"],
        occurrences=["2026-11-20"],
        date_start="2026-11-20",
        venue_name="Teatro Roxy",
        venue_raw="Teatro Roxy, Buenos Aires 1200",
    )
    assert "duplicates.slug_across_clusters" in slug_split_findings(start_only, same_night)


def test_similar_titles_same_venue_and_date_are_candidates():
    first = make_event(source="municipal", source_event_id="m1", title="Abel Pintos - Tour 2026")
    second = make_event(
        source="articket",
        source_event_id="a1",
        title="Abel Pintos Tour 2026",
        ticket_url=None,
        seller=None,
    )
    findings = duplicates.find_candidates([first, second], make_deduped([first, second]))
    assert "duplicates.title_candidate" in refs(findings, "warning")


def test_same_source_candidates_are_left_to_dedupe():
    first = make_event(source="municipal", source_event_id="m1", title="Festival de Cine - Film A")
    second = make_event(
        source="municipal",
        source_event_id="m2",
        title="Festival de Cine - Film B",
        ticket_url=None,
        seller=None,
    )
    findings = duplicates.find_candidates([first, second], make_deduped([first, second]))
    assert "duplicates.title_candidate" not in refs(findings)


def test_clean_cross_source_pair_at_eighty_is_not_a_candidate():
    first = make_event(source="municipal", source_event_id="m1", title="Noche de Rock en el Puerto")
    second = make_event(
        source="articket",
        source_event_id="a1",
        title="Noche de Rock del Puerto",
        ticket_url=None,
        seller=None,
    )
    findings = duplicates.find_candidates([first, second], make_deduped([first, second]))
    scores = [finding.evidence["score"] for finding in findings if finding.check == "duplicates.title_candidate"]
    assert all(score >= duplicates.DEFAULT_THRESHOLD for score in scores)


def test_series_entries_are_not_candidates():
    first = make_event(
        source="auditorium",
        source_event_id="a1",
        title="41 Festival Internacional de Cine - Halima",
    )
    second = make_event(
        source="elevenflow",
        source_event_id="e1",
        title="41 Festival Internacional de Cine - Otra Pelicula",
        ticket_url=None,
        seller=None,
    )
    findings = duplicates.find_candidates([first, second], make_deduped([first, second]))
    assert "duplicates.title_candidate" not in refs(findings)


# --- duplicates.site_rows (S4a): the rows the site would publish ----------------

SITE_TODAY = date(2026, 12, 13)
SITE_VENUES = {
    "venues": [
        {"id": "mute-club-de-mar", "name": "Mute Club de Mar", "aliases": ["Mute", "Mute Club de Mar"]},
        {"id": "club-tri", "name": "Club TRI", "aliases": ["Club TRI"]},
        {"id": "arena-mar-del-plata", "name": "Arena Mar del Plata", "aliases": ["Arena Mar del Plata"]},
        {"id": "el-calamar-loco", "name": "El Calamar Loco", "aliases": ["El Calamar Loco - Casa Pampa Playa"]},
        {"id": "teatro-auditorium", "name": "Teatro Auditorium", "aliases": ["Teatro Auditorium"]},
        {"id": "teatro-municipal-colon", "name": "Teatro Municipal Colón", "aliases": ["Teatro Municipal Colón"]},
        {"id": "mr-jones", "name": "Mr. Jones", "aliases": ["Mr. Jones"]},
        {"id": "la-carpa", "name": "La Carpa", "aliases": ["La Carpa"]},
        {"id": "ciudad-cultural-brew-house", "name": "Ciudad Cultural Brew House", "aliases": ["Ciudad Cultural Brew House"]},
        {"id": "radio-city", "name": "Centro de Arte Radio City", "aliases": ["Centro de Arte Radio City - Roxy - Melany"]},
        {"id": "teatro-roxy", "name": "Teatro Roxy", "aliases": ["Teatro Roxy – Centro de Arte"]},
    ]
}


def site_row(source, event_id, title, venue, day, time, ticket_url=None, **overrides):
    """One normalized event shaped like the pipeline's own snapshot rows."""
    fields = dict(
        source=source,
        source_event_id=event_id,
        title=title,
        venue_name=venue,
        venue_raw=venue,
        date_start=day,
        occurrences=[day],
        time=time,
        ticket_url=ticket_url,
    )
    fields.update(overrides)
    return make_event(**fields)


def write_site_snapshot(directory, rows, venues=None):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "venues.json").write_text(
        json.dumps(venues or SITE_VENUES), encoding="utf-8"
    )
    (directory / "events_normalized.json").write_text(json.dumps(rows), encoding="utf-8")
    (directory / "events_deduped.json").write_text(
        json.dumps(make_deduped(rows)), encoding="utf-8"
    )
    return directory


def site_findings(directory, rows, venues=None):
    data_dir = write_site_snapshot(directory, rows, venues)
    events, _, _ = build_site.collect_site_events(data_dir, SITE_TODAY)
    # No vacuous pass: every fixture row has to reach the catalog.
    assert len(events) == len(rows), [event["title"] for event in events]
    return duplicates.site_row_findings(data_dir, SITE_TODAY)


def site_rule_names(findings):
    return sorted({reason["rule"] for finding in findings for reason in finding.evidence["reasons"]})


MISS_MONIQUE = [
    site_row(
        "quehacemos",
        "72174",
        "MISS MONIQUE at MUTE",
        "Mute Club de Mar",
        "2026-12-31",
        "20:00",
        "https://wearebombo.com/evento/6ac79220821e4edecab2305a?utm_source=app&utm_medium=sharing",
        price_min=92000.0,
        price_text="$92.000",
    ),
    site_row(
        "bombo",
        "6ac79220821e4edecab2305a",
        "AÑO NUEVO EN MUTE MISS MONIQUE",
        "Mute Club de Mar",
        "2027-01-01",
        "01:00",
        "https://wearebombo.com/evento/ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a",
        price_min=102000.0,
        price_text="Desde $102.000",
    ),
]


def test_site_rows_flags_the_miss_monique_pair(tmp_path):
    findings = site_findings(tmp_path, MISS_MONIQUE)
    assert [finding.check for finding in findings] == ["duplicates.site_rows"]
    assert all(finding.severity == "error" for finding in findings)
    evidence = findings[0].evidence
    assert evidence["a"]["title"] == "MISS MONIQUE at MUTE"
    # The card shows the readable form build_site derives from the source title.
    assert evidence["b"]["title"] == "Año Nuevo en Mute Miss Monique"
    assert evidence["b"]["time"] == "01:00"
    # Both S4(a) signals are named for the same pair: one finding, not two.
    assert site_rule_names(findings) == ["canonical_seller_id", "night_crossing"]


def test_site_rows_night_crossing_cutoff_is_0600(tmp_path):
    early = [
        site_row(
            "quehacemos", "q1", "MISS MONIQUE at MUTE", "Mute Club de Mar",
            "2026-12-31", "20:00",
        ),
        site_row(
            "bombo", "b1", "AÑO NUEVO EN MUTE MISS MONIQUE", "Mute Club de Mar",
            "2027-01-01", "05:59",
        ),
    ]
    findings = site_findings(tmp_path / "at-0559", early)
    assert site_rule_names(findings) == ["night_crossing"]

    six = [early[0], dict(early[1], time="06:00")]
    assert site_findings(tmp_path / "at-0600", six) == []


def test_site_rows_one_day_gap_is_in_scope_and_two_days_is_not(tmp_path):
    late = site_row(
        "quehacemos", "q1", "MISS MONIQUE at MUTE", "Mute Club de Mar",
        "2026-12-31", "20:00",
    )
    next_day = site_row(
        "bombo", "b1", "AÑO NUEVO EN MUTE MISS MONIQUE", "Mute Club de Mar",
        "2027-01-01", "01:00",
    )
    assert site_rule_names(site_findings(tmp_path / "one-day", [late, next_day])) == [
        "night_crossing"
    ]

    two_days = dict(next_day, date_start="2027-01-02", occurrences=["2027-01-02"])
    assert site_findings(tmp_path / "two-days", [late, two_days]) == []


def test_site_rows_reads_midnight_as_a_placeholder_between_two_nights(tmp_path):
    # R1-002: two 00:00 rows on consecutive dates share the calendar date
    # between them but never one night; the same placeholder does name the
    # night of a timed row of its own date (the guard asks the dedupe rule).
    def pair(second_source, second_day, second_time, second_title="Cachengue Fest"):
        return [
            site_row(
                "passline", "p1", "Cachengue Fest", "La Carpa", "2027-01-02",
                "00:00",
            ),
            site_row(
                second_source, "p2", second_title, "La Carpa", second_day,
                second_time,
            ),
        ]

    assert site_findings(
        tmp_path / "two-midnights", pair("venti", "2027-01-03", "00:00")
    ) == []
    assert site_findings(
        tmp_path / "same-source", pair("passline", "2027-01-03", "00:00")
    ) == []
    assert site_rule_names(
        site_findings(
            tmp_path / "evening",
            pair("venti", "2027-01-02", "23:30", "Cachengue Fiesta"),
        )
    ) == ["night_crossing"]


def test_site_rows_reads_a_venti_page_as_its_event_not_the_organiser(tmp_path):
    # S2-A: Dogma links Venti's event with the organiser appended; the event
    # is the segment after `/evento/`, so both rows publish one Venti event.
    venti_row = site_row(
        "venti", "12462", "UMANO X NOMADE | summer opening sábado 26/12",
        "Horizonte Club de Playa", "2026-12-26", "23:00",
        ticket_url=(
            "https://venti.live/evento/umano-x-nomade-summer-opening-s-bado-26-12"
        ),
    )
    dogma_row = site_row(
        "dogma", "WbITULctflup", "Nómade 26/12",
        "Balneario Horizonte Del Sol", "2026-12-26", "23:00",
        ticket_url=(
            "https://venti.live/evento/"
            "umano-x-nomade-summer-opening-s-bado-26-12/umano"
        ),
    )
    findings = site_findings(tmp_path, [venti_row, dogma_row])
    assert site_rule_names(findings) == ["canonical_seller_id"]


def test_site_rows_flags_an_identical_title_on_the_same_night_across_venues(tmp_path):
    # S2 class B: the municipal agenda spells the room "radio-city" and
    # Eleven Flow "teatro roxy centro de arte"; the title is identical.
    rows = [
        site_row(
            "municipal", "50001", "DM Experience",
            "Centro de Arte Radio City - Roxy - Melany", "2027-01-05", "21:30",
        ),
        site_row(
            "elevenflow", "e1", "DM Experience",
            "Teatro Roxy – Centro de Arte", "2027-01-05", "21:30",
        ),
    ]
    findings = site_findings(tmp_path, rows)
    assert site_rule_names(findings) == ["same_night_title"]


def test_site_rows_keeps_two_functions_of_one_seller_page_apart(tmp_path):
    # Sellers reuse one page for every function; different known nights that
    # are not a night crossing are two cards, not a duplicate.
    rows = [
        site_row(
            "bombo", "6ac79220821e4edecab2305a", "MISS MONIQUE at MUTE",
            "Mute Club de Mar", "2027-01-10", "21:00",
            "https://wearebombo.com/evento/6ac79220821e4edecab2305a",
        ),
        site_row(
            "bombo", "6ac79220821e4edecab2305a", "AÑO NUEVO EN MUTE MISS MONIQUE",
            "Mute Club de Mar", "2027-01-17", "22:00",
            "https://wearebombo.com/evento/ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a",
        ),
    ]
    assert site_findings(tmp_path, rows) == []


S3_COUNTER_EXAMPLES = {
    "boom_boom_kid_two_functions_same_night": [
        site_row(
            "clubtri", "c1", "BOOM BOOM KID - 1er FUNCIÓN ATP - 19hs", "Club TRI",
            "2027-01-09", "19:00",
            "https://www.passline.com/eventos/0901-boom-boom-kid-en-el-club-tri-mar-del-plata-1er-funcion-19hs-atp",
        ),
        site_row(
            "elevenflow", "e1", "BOOM BOOM KID - 2da FUNCIÓN / +18 - 23hs", "Club TRI",
            "2027-01-09", "23:00",
            "https://www.passline.com/eventos/0901-boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-23hs",
        ),
    ],
    "seven_auras_five_dates": [
        site_row(
            "venti", f"v{day}", "7 Auras - Flavio Mendoza", "Arena Mar del Plata",
            f"2026-12-{day}", "21:30",
            f"https://venti.live/evento/s7-auras-{day}-12-arena-mardel-plata",
        )
        for day in (25, 26, 27, 29, 30)
    ],
    "sunset_cachengue_distinct_ids_and_nights": [
        site_row(
            "flashpass", f"id{n}", "SUNSET CACHENGUE", "El Calamar Loco",
            f"2027-01-0{n}", "18:00",
            f"https://events.flashpass.com.ar/eventos/sunset-cachengue-{number}",
        )
        for n, number in ((1, 1881), (2, 3932), (3, 963))
    ],
    "la_llamada_and_ellas_son_tango_are_different_works": [
        site_row(
            "quehacemos", "35860", "LA LLAMADA", "Mar Del Plata", "2027-01-02",
            None, "https://www.plateanet.com/obra/35860?obra=LA-LLAMADA",
        ),
        site_row(
            "quehacemos", "36029", "ELLAS SON TANGO.", "Teatro Auditorium",
            "2027-01-03", None,
            "https://www.plateanet.com/obra/36029?obra=ELLAS-SON-TANGO_",
        ),
    ],
    "candlelight_two_functions_and_prices": [
        site_row(
            "municipal", "m1", "Candlelight : Especial San Valentín",
            "Teatro Municipal Colón", "2027-02-13", "19:00",
            price_min=17000.0, price_text="$17.000",
        ),
        site_row(
            "elevenflow", "e1", "Candlelight: Coldplay & Ed Sheeran",
            "Teatro Municipal Colón", "2027-02-13", "21:30",
            "https://feverup.com/m/384932", price_min=21000.0, price_text="$21.000",
        ),
    ],
    "jones_mdq_baila_and_rooster": [
        site_row(
            "passline", "miercoles-61-jones-rooster", "MIÉRCOLES 6/1 JONES | MDQ BAILA",
            "Mr. Jones", "2027-01-06", "23:55",
            "https://www.passline.com/eventos/miercoles-61-jones-rooster",
        ),
        site_row(
            "elevenflow", "e1", "ROOSTER", "Mr. Jones", "2027-01-06", "23:30",
            "https://www.passline.com/eventos/miercoles-61-jones-rooster",
        ),
    ],
    "xmas_sinergia_and_christmas_party": [
        site_row(
            "dogma", "d1", "JUE 24.12 - XMAS Sinergia x big family (+18)", "La Carpa",
            "2026-12-24", "23:30",
            "https://www.passline.com/eventos/jue-2412-xmas-sinergia-x-big-family",
        ),
        site_row(
            "passline", "jue-2412-christmas-party", "JUE 24.12 - Christmas Party (+18)",
            "La Carpa", "2026-12-24", "23:30",
            "https://www.passline.com/eventos/jue-2412-christmas-party",
        ),
    ],
    "perro_negro_and_x_pulem": [
        site_row(
            "passline", "martes-051-jones-perro-negro", "MARTES 05/1 JONES | PERRO NEGRO",
            "Mr. Jones", "2027-01-05", "23:55",
            "https://www.passline.com/eventos/martes-051-jones-perro-negro",
        ),
        site_row(
            "quehacemos", "84749", "MARTES 05/1 JONES X PULEM", "Mr. Jones",
            "2027-01-05", None,
            "https://www.passline.com/eventos/martes-051-jones-x-pulem",
        ),
    ],
    "franky_rizardo_and_el_at_mute": [
        site_row(
            "bombo", "6ae0ab406ce969ac202aa251",
            "FRANKY RIZARDO, JUAAN, MARICHE, LATENTE - MUTE", "Mute Club de Mar",
            "2027-01-03", "18:00",
            "https://wearebombo.com/evento/franky-rizardo-juaan-mariche-latente-mute-6ae0ab406ce969ac202aa251",
        ),
        site_row(
            "dogma", "V52KVWGuKKEc", "EL @ Mute Mar Del Plata", "Mute Club de Mar",
            "2027-01-03", "18:00", "https://wearebombo.app.link/dIFLqDn5A8b",
        ),
    ],
    "wild_nothing_and_mardelpop": [
        site_row(
            "municipal", "m1", "Wild Nothing", "Ciudad Cultural Brew House",
            "2027-02-12", "18:00",
            occurrences=["2027-02-12", "2027-02-13"],
        ),
        site_row(
            "cultutickets", "MARDELPOP-2027-EARLY-BIRD", "MARDELPOP 2027 EARLY BIRD",
            "Ciudad Cultural Brew House", "2027-02-12", "18:00",
            "https://cultutickets.com/MARDELPOP-2027-EARLY-BIRD/",
        ),
    ],
}


@pytest.mark.parametrize(
    "rows", list(S3_COUNTER_EXAMPLES.values()), ids=list(S3_COUNTER_EXAMPLES)
)
def test_site_rows_does_not_flag_the_s3_counter_examples(tmp_path, rows):
    assert site_findings(tmp_path, rows) == []


def test_cli_duplicates_exits_one_on_a_site_row_error(tmp_path, capsys):
    data_dir = write_site_snapshot(tmp_path, MISS_MONIQUE)
    assert cli.main(["duplicates", "--json", "--data-dir", str(data_dir)]) == 1
    payload = json.loads(capsys.readouterr().out)
    # Both layers see the pair: one Bombo event in two groups (the page
    # identity, `duplicates.slug_across_clusters`) and two published rows.
    assert payload["summary"]["errors"] == 2
    finding = [
        item for item in payload["findings"] if item["check"] == "duplicates.site_rows"
    ][0]
    assert finding["severity"] == "error"


def test_cli_duplicates_is_clean_without_duplicate_rows(tmp_path, capsys):
    # The command's previous behaviour: distinct events, no findings, exit 0.
    rows = [
        site_row("ticketek", "t1", "Hairspray", "Club TRI", "2026-12-20", "21:00"),
        site_row("venti", "v1", "Solomun", "Mute Club de Mar", "2027-01-15", "22:00"),
    ]
    data_dir = write_site_snapshot(tmp_path, rows)
    assert cli.main(["duplicates", "--json", "--data-dir", str(data_dir)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["findings"] == 0


# `duplicates` on a data dir the pipeline never wrote (no venues.json) is an
# input error, not a traceback.
def test_cli_duplicates_reports_a_missing_site_registry(tmp_path, capsys):
    rows = MISS_MONIQUE
    (tmp_path / "events_normalized.json").write_text(json.dumps(rows), encoding="utf-8")
    (tmp_path / "events_deduped.json").write_text(
        json.dumps(make_deduped(rows)), encoding="utf-8"
    )
    assert cli.main(["duplicates", "--json", "--data-dir", str(tmp_path)]) == 2
    assert "venues.json" in capsys.readouterr().err



def test_rebuild_compare_reports_missing_extra_and_changed():
    stored = [make_event(), make_event(source_event_id="gone")]
    rebuilt = [make_event(price_min=25000.0, price_text="Desde $25000"), make_event(source_event_id="new")]
    findings = rebuild.compare_events(stored, rebuilt)
    assert "rebuild.missing" in refs(findings, "error")
    assert "rebuild.extra" in refs(findings, "error")
    changed = [f for f in findings if f.check == "rebuild.changed"]
    assert changed and "price_min" in changed[0].evidence["fields"]


def test_rebuild_one_year_shift_is_time_dependent_not_an_error():
    stored = [make_event(date_start="2026-11-14", occurrences=["2026-11-14"])]
    rebuilt = [make_event(date_start="2027-11-14", occurrences=["2027-11-14"])]
    findings = rebuild.compare_events(stored, rebuilt)
    assert "rebuild.time_dependent" in refs(findings, "warning")
    assert "rebuild.changed" not in refs(findings)


def test_rebuild_exempts_network_derived_fields_per_event():
    stored = [make_event(source="articket", source_event_id="a1", date_end="2027-02-18")]
    rebuilt = [make_event(source="articket", source_event_id="a1", date_end="2026-11-05")]
    findings = rebuild.compare_events(
        stored, rebuilt, exempt={"articket:a1": {"date_end", "occurrences", "multi_date_incomplete"}}
    )
    assert findings == []


def test_module_source_map_covers_every_pipeline_module():
    from run_pipeline import MODULES

    assert set(rebuild.MODULE_SOURCES) == {name for name, _ in MODULES}


def test_module_source_map_matches_collector_constants():
    from run_pipeline import MODULES

    for name, module in MODULES:
        if hasattr(module, "SOURCE"):
            declared = {module.SOURCE}
        elif hasattr(module, "SOURCES"):
            declared = {
                entry["source"] if isinstance(entry, dict) else entry for entry in module.SOURCES
            }
        elif hasattr(module, "TENANTS"):
            declared = {tenant.source for tenant in module.TENANTS}
        else:  # pragma: no cover - guards the mapping contract
            raise AssertionError(f"{name} exposes no source declaration")
        assert rebuild.MODULE_SOURCES[name] == declared, name


def test_report_exit_codes_and_json_shape():
    clean = core.Report()
    warn = core.Report([core.Finding("c", "warning", "careful")])
    error = core.Report([core.Finding("c", "error", "broken", {"ref": "x:1"})])
    assert clean.exit_code() == 0
    assert warn.exit_code() == 0
    assert warn.exit_code(strict=True) == 1
    assert error.exit_code() == 1
    payload = error.to_dict()
    assert payload["summary"] == {"errors": 1, "warnings": 0, "findings": 1}
    assert payload["findings"][0]["evidence"] == {"ref": "x:1"}


def test_cli_snapshot_clean_and_broken(tmp_path, capsys):
    event = make_event()
    (tmp_path / "events_normalized.json").write_text(json.dumps([event]), encoding="utf-8")
    (tmp_path / "events_deduped.json").write_text(
        json.dumps(make_deduped([event])), encoding="utf-8"
    )
    assert cli.main(["snapshot", "--json", "--data-dir", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["errors"] == 0

    (tmp_path / "events_normalized.json").write_text(
        json.dumps([event, make_event(title="Otro")]), encoding="utf-8"
    )
    assert cli.main(["snapshot", "--json", "--data-dir", str(tmp_path)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["errors"] >= 1


def test_cli_rejects_unknown_command(tmp_path):
    assert cli.main(["nope", "--data-dir", str(tmp_path)]) == 2


@pytest.mark.skipif(
    not REAL_SNAPSHOT.exists(),
    reason="data/ is pipeline output, not versioned: the real-snapshot smoke needs a local run",
)
def test_real_snapshot_smoke(capsys):
    code = cli.main(["snapshot", "--json", "--root", str(ROOT)])
    assert code in (0, 1)
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == 1
    assert payload["summary"]["findings"] >= 1
    assert all({"check", "severity", "message", "evidence"} <= set(item) for item in payload["findings"])
