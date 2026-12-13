"""Duplicates the dedupe pass left behind.

`lib.dedupe` clusters what it can prove; this layer searches for pairs that
stayed apart while sharing a strong identity signal (same ticket slug on a
shared session, or same venue and session with near-identical titles).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path

# Module handle for the rule lib.dedupe owns: the verifier looks it up by name
# at call time instead of binding a copy, so a change there reaches both paths.
from lib import dedupe
from lib.dedupe import (
    event_record_identity,
    normalize_text,
    occurrences_of,
    series_prefix_conflict,
    strip_title_noise,
    title_similarity,
)
from lib.schema import Event
from lib.venues import venue_key

from .core import Finding, VerifyInputError, event_dict, event_ref

DEFAULT_THRESHOLD = 85


def _as_event(row) -> Event:
    return Event(**{field: row.get(field) for field in Event.__dataclass_fields__})


def _dates(row) -> set[str]:
    """Known sessions for the row, with the verifier's `date_start` fallback.

    A snapshot row may publish no session list at all, and its start date is
    then the one session the verifier can reason about. The fallback itself is
    `lib.dedupe.occurrences_of`, so it is not restated here.
    """
    return {value for value in occurrences_of(_as_event(row)) if isinstance(value, str)}


def _with_known_dates(row) -> Event:
    """The row as an Event whose session list carries `_dates`."""
    event = _as_event(row)
    if event.occurrences:
        return event
    return replace(event, occurrences=sorted(_dates(row)))


def _cluster_index(deduped) -> dict[str, int]:
    mapping = {}
    for index, cluster in enumerate(deduped.get("clusters") or []):
        for member in cluster.get("events") or []:
            mapping[event_ref(member)] = index
    return mapping


def _same_cluster(first: str, second: str, cluster_of: dict[str, int]) -> bool:
    index = cluster_of.get(first)
    return index is not None and index == cluster_of.get(second)


def _rows_compatible_by_known_dates(first_row, second_row) -> bool:
    """Whether two snapshot rows on one ticket slug can be the same event.

    It takes the two rows as the verifier loads them, applies
    `_with_known_dates` to each one — filling a missing session list from
    `date_start`, because a row can lag the detail page that populates
    `occurrences` — and only then asks `lib.dedupe._slug_dates_compatible`,
    the single decision: known sessions must intersect, and a side without any
    joins. That input step lets the verifier rule out a night the pipeline
    still sees as unknown, and confirm one it cannot; it is not a second copy
    of the rule.
    """
    return dedupe._slug_dates_compatible(
        _with_known_dates(first_row), _with_known_dates(second_row)
    )


def _slug_findings(events, cluster_of) -> list[Finding]:
    """One event page in two clusters, on nights the date cannot explain.

    The page identity is `lib.dedupe`'s (`_event_pages`): the seller's own
    event id when it has one, else the readable slug, plus the record a source
    names in the page it publishes. So a row whose ticket page is another
    row's own page is judged here too: Dogma keeps the ficha at
    `/web/event/<id>`, Qué Hacemos links it as its ticket, and Venti's
    `/evento/<urlName>` is the event whatever organiser segment follows it
    (S2-A).
    """
    by_slug: dict[str, dict[str, dict]] = defaultdict(dict)
    for event in events:
        row = event_dict(event)
        for page, _kind in dedupe._event_pages(_as_event(row)):
            by_slug[page][event_ref(event)] = row

    findings = []
    for slug, rows in sorted(by_slug.items()):
        if len(rows) < 2:
            continue
        groups: dict[object, list[str]] = defaultdict(list)
        for reference in rows:
            groups[cluster_of.get(reference, f"unclustered:{reference}")].append(reference)
        if len(groups) > 1:
            # Sellers reuse one page for every function of a show, so two rows
            # that stayed apart because their known sessions do not intersect
            # are the split dedupe makes on purpose, not a missed join. Only
            # pairs the date cannot explain are suspects.
            suspects = sorted(
                reference
                for reference, row in rows.items()
                if any(
                    cluster_of.get(reference, f"unclustered:{reference}")
                    != cluster_of.get(other, f"unclustered:{other}")
                    and _rows_compatible_by_known_dates(row, other_row)
                    for other, other_row in rows.items()
                    if other != reference
                )
            )
            if suspects:
                findings.append(
                    Finding(
                        "duplicates.slug_across_clusters",
                        "error",
                        f"{slug} belongs to {len(groups)} separate groups",
                        {
                            "slug": slug,
                            "refs": suspects,
                            "groups": [sorted(group) for group in groups.values()],
                        },
                    )
                )
    return findings


def _title_findings(events, cluster_of, threshold) -> list[Finding]:
    buckets: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)
    for event in events:
        row = event_dict(event)
        key = venue_key(row.get("venue_raw") or row.get("venue_name") or "")
        if not key:
            continue
        for day in _dates(row):
            buckets[(key, day)].append((event_ref(event), row))

    findings = []
    seen: set[frozenset] = set()
    for (key, day), items in sorted(buckets.items()):
        if len(items) < 2:
            continue
        for index, (first_ref, first_row) in enumerate(items):
            for second_ref, second_row in items[index + 1 :]:
                if first_ref == second_ref:
                    continue
                # Same-source pairs are already governed by lib.dedupe's strict
                # rules; flagging them again only adds noise (a festival runs
                # several different films in the same venue on the same day).
                if first_row.get("source") == second_row.get("source"):
                    continue
                pair = frozenset((first_ref, second_ref))
                if pair in seen:
                    continue
                seen.add(pair)
                if _same_cluster(first_ref, second_ref, cluster_of):
                    continue
                if series_prefix_conflict(_as_event(first_row), _as_event(second_row)):
                    continue
                score = title_similarity(first_row.get("title"), second_row.get("title"))
                if score < threshold:
                    continue
                findings.append(
                    Finding(
                        "duplicates.title_candidate",
                        "warning",
                        f"{first_ref} and {second_ref} look like the same event (score {score:.0f})",
                        {
                            "venue": key,
                            "date": day,
                            "score": round(float(score), 1),
                            "a": {"ref": first_ref, "title": first_row.get("title"), "source": first_row.get("source")},
                            "b": {"ref": second_ref, "title": second_row.get("title"), "source": second_row.get("source")},
                        },
                    )
                )
    return findings


def find_candidates(normalized, deduped, threshold: float = DEFAULT_THRESHOLD) -> list[Finding]:
    """Same slug across clusters, plus same venue/date with similar titles."""
    cluster_of = _cluster_index(deduped)
    findings = _slug_findings(normalized, cluster_of)
    findings.extend(_title_findings(normalized, cluster_of, threshold))
    return findings


# ---------------------------------------------------------------------------
# S4(a): the rows the site publishes, judged as the visitor sees them.
# ---------------------------------------------------------------------------

# The night rule belongs to `lib.dedupe` (`night_date`, `_nights_match`): the
# guard hands it the published row as an `Event` instead of restating the
# cut-off, so a change there reaches both paths at once.
def _site_event(row) -> Event:
    """The published row as an `Event`, so the night rule has one owner.

    The row's sources are its publisher for the rule's own-calendar clause: a
    published row is a merge of sources, so two rows with the same source set
    are one publisher's calendar, and any other pair is cross-source.
    """
    days = [day for day in row.get("dates") or []]
    publishers = "|".join(sorted(row.get("sources") or []))
    return Event(
        source=publishers or row.get("source_name") or "",
        source_event_id=row.get("slug") or "",
        title=_visible_title(row),
        venue_name=row.get("venue_name") or "",
        date_start=days[0] if days else None,
        occurrences=days,
        time=row.get("time"),
    )


def _visible_title(row) -> str:
    """The title the visitor reads on the card."""
    return row.get("display_title") or row.get("title") or ""


def _visible_tokens(row) -> set[str]:
    """Significant title tokens of the visible title (venue and connectors out)."""
    event = _as_event({**row, "title": _visible_title(row)})
    return set(dedupe._significant_tokens(event))


def _visible_title_key(row) -> str:
    return normalize_text(strip_title_noise(_visible_title(row)))


def _venue_tokens(row) -> set[str]:
    """Venue-name words that can plausibly spell the same room."""
    return {
        token
        for token in normalize_text(row.get("venue_name")).split()
        if token not in dedupe._TITLE_STOPWORDS
    }


def _same_room(first_row, second_row, resolved_ids: set[str]) -> bool:
    """Whether the two rows can still be the same venue.

    Same canonical id always. A row whose venue did not resolve to the
    registry carries a bare string (class B): only a second spelling that
    shares a word with it can be that room. Without that word, "one side
    unresolved" would pair every city-level row with every venue on the same
    night and the guard would cry wolf on unrelated parties.
    """
    if first_row.get("venue_id") == second_row.get("venue_id"):
        return True
    if first_row.get("venue_id") in resolved_ids and second_row.get("venue_id") in resolved_ids:
        return False
    return bool(_venue_tokens(first_row) & _venue_tokens(second_row))


def _separate_functions(first_event, second_event) -> bool:
    """Two published functions of one seller page, not a duplicate.

    Sellers reuse one page for every function of a show. Known times on
    nights that never meet prove two cards (`lib.dedupe._nights_match`, the
    one night rule); an unknown time leaves the pair suspect.
    """
    if (
        dedupe._minutes_of_day(first_event.time) is None
        or dedupe._minutes_of_day(second_event.time) is None
    ):
        return False
    return not dedupe._nights_match(first_event, second_event)


def _row_event_records(row) -> set[str]:
    """The event records the row's own pages name.

    The ticket page ("Comprar") and the page the row publishes as its source
    ("Fuente"): Dogma publishes the ficha and Qué Hacemos links that page as
    its ticket, so a row whose ticket page is another row's own page is that
    row's event.
    """
    return {
        record
        for record in (
            event_record_identity(row.get("ticket_url")),
            event_record_identity(row.get("source_url")),
        )
        if record
    }


def _site_pair_reasons(first_row, second_row, resolved_ids: set[str]) -> list[dict]:
    """Every S4(a) signal that makes two published rows one show."""
    reasons = []
    first_event = _site_event(first_row)
    second_event = _site_event(second_row)
    shared_records = _row_event_records(first_row) & _row_event_records(second_row)
    if shared_records and not _separate_functions(first_event, second_event):
        reasons.append(
            {"rule": "canonical_seller_id", "ids": sorted(shared_records)}
        )

    if _same_room(first_row, second_row, resolved_ids):
        crosses = dedupe._crosses_midnight(first_event) or dedupe._crosses_midnight(
            second_event
        )
        if crosses and dedupe._nights_match(first_event, second_event):
            shared = _visible_tokens(first_row) & _visible_tokens(second_row)
            if shared:
                reasons.append(
                    {"rule": "night_crossing", "tokens": sorted(shared)}
                )

    first_title = _visible_title_key(first_row)
    second_title = _visible_title_key(second_row)
    if first_title and first_title == second_title:
        nights = dedupe._exact_nights(first_event) | dedupe._exact_nights(second_event)
        if nights and dedupe._nights_match(first_event, second_event):
            reasons.append(
                {"rule": "same_night_title", "night": min(nights).isoformat()}
            )
    return reasons


def _site_row_evidence(row) -> dict:
    return {
        "ref": row.get("slug"),
        "title": _visible_title(row),
        "venue": row.get("venue_name"),
        "venue_id": row.get("venue_id"),
        "dates": list(row.get("dates") or []),
        "time": row.get("time"),
        "sources": list(row.get("sources") or []),
        "ticket_url": row.get("ticket_url"),
    }


def site_row_findings(data_dir, today=None) -> list[Finding]:
    """S4(a): one finding per duplicate pair among the rows the site publishes.

    Builds the real catalog with `build_site.collect_site_events`, so the
    check judges what a visitor sees: merged clusters, one row per remaining
    event, past rows already dropped. A shared seller event id, a function
    crossing midnight next to its same show, or an identical visible title on
    the same night is an error. `today` is injectable for tests and snapshots.
    """
    from build_site import collect_site_events

    try:
        events, registry, _last_run = collect_site_events(
            Path(data_dir), today or date.today()
        )
    except (OSError, ValueError) as exc:
        raise VerifyInputError(f"cannot build the site rows from {data_dir}: {exc}") from exc

    resolved_ids = {venue.get("id") for venue in registry}
    findings = []
    for index, first_row in enumerate(events):
        for second_row in events[index + 1 :]:
            reasons = _site_pair_reasons(first_row, second_row, resolved_ids)
            if not reasons:
                continue
            rules = ", ".join(reason["rule"] for reason in reasons)
            findings.append(
                Finding(
                    "duplicates.site_rows",
                    "error",
                    f"{_visible_title(first_row)} ({first_row['dates'][0]}) and "
                    f"{_visible_title(second_row)} ({second_row['dates'][0]}) "
                    f"are the same show ({rules})",
                    {
                        "a": _site_row_evidence(first_row),
                        "b": _site_row_evidence(second_row),
                        "reasons": reasons,
                    },
                )
            )
    return findings
