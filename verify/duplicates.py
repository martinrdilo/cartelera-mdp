"""Duplicates the dedupe pass left behind.

`lib.dedupe` clusters what it can prove; this layer searches for pairs that
stayed apart while sharing a strong identity signal (same ticket slug on a
shared session, or same venue and session with near-identical titles).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

# Module handle for the rule lib.dedupe owns: the verifier looks it up by name
# at call time instead of binding a copy, so a change there reaches both paths.
from lib import dedupe
from lib.dedupe import (
    canonical_seller_id,
    extract_slug,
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
    by_slug: dict[str, dict[str, dict]] = defaultdict(dict)
    for event in events:
        row = event_dict(event)
        slug = extract_slug(row.get("ticket_url"))
        if slug:
            by_slug[slug][event_ref(event)] = row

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

# A function that starts between 00:00 and 05:59 belongs to the previous
# night's party (S2 class A): the calendar date the seller writes is not the
# night the visitor plans for.
NIGHT_CUTOFF_MINUTES = 6 * 60


def _site_start_minutes(row):
    """Minutes since midnight for a site row's start time, None when absent."""
    value = row.get("time")
    if not value or ":" not in value:
        return None
    hour, minute = value.split(":", 1)
    try:
        return int(hour) * 60 + int(minute)
    except ValueError:
        return None


def _site_night(day, row) -> date:
    """The night a function belongs to, from its date and start time."""
    parsed = date.fromisoformat(day)
    minutes = _site_start_minutes(row)
    if minutes is not None and minutes < NIGHT_CUTOFF_MINUTES:
        return parsed - timedelta(days=1)
    return parsed


def _site_nights(row) -> set[date]:
    return {_site_night(day, row) for day in row.get("dates") or []}


def _site_date_gap(first_row, second_row):
    """Smallest distance in days between the two rows' sessions, else None."""
    gaps = [
        abs((date.fromisoformat(left) - date.fromisoformat(right)).days)
        for left in first_row.get("dates") or []
        for right in second_row.get("dates") or []
    ]
    return min(gaps) if gaps else None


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


def _separate_functions(first_row, second_row) -> bool:
    """Two published functions of one seller page, not a duplicate.

    Sellers reuse one page for every function of a show. Known times on
    nights that never meet prove two cards; a night crossing (01:00 belongs
    to the night before) or an unknown time leaves the pair suspect.
    """
    if _site_start_minutes(first_row) is None or _site_start_minutes(second_row) is None:
        return False
    first, second = _site_nights(first_row), _site_nights(second_row)
    return bool(first) and bool(second) and not (first & second)


def _site_pair_reasons(first_row, second_row, resolved_ids: set[str]) -> list[dict]:
    """Every S4(a) signal that makes two published rows one show."""
    reasons = []
    first_id = canonical_seller_id(first_row.get("ticket_url"))
    second_id = canonical_seller_id(second_row.get("ticket_url"))
    if first_id and first_id == second_id and not _separate_functions(first_row, second_row):
        reasons.append({"rule": "canonical_seller_id", "id": first_id})

    if _same_room(first_row, second_row, resolved_ids):
        gap = _site_date_gap(first_row, second_row)
        starts_at_night = any(
            minutes is not None and minutes < NIGHT_CUTOFF_MINUTES
            for minutes in (
                _site_start_minutes(first_row),
                _site_start_minutes(second_row),
            )
        )
        if gap is not None and gap <= 1 and starts_at_night:
            shared = _visible_tokens(first_row) & _visible_tokens(second_row)
            if shared:
                reasons.append(
                    {"rule": "night_crossing", "tokens": sorted(shared), "gap_days": gap}
                )

    first_title = _visible_title_key(first_row)
    second_title = _visible_title_key(second_row)
    if first_title and first_title == second_title:
        shared_nights = _site_nights(first_row) & _site_nights(second_row)
        if shared_nights:
            reasons.append(
                {"rule": "same_night_title", "night": min(shared_nights).isoformat()}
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
