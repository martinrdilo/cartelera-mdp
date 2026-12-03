"""Normalized event schema shared by every collector."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def _collected_at():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Event:
    """One normalized event, source-agnostic.

    Dates are ISO-8601 strings (YYYY-MM-DD) so they sort and compare as
    plain strings; `time` is HH:MM when the source exposes a start time.
    `occurrences` lists every known session date (the web layer renders one
    row per date); it stays empty when the source only exposes a range with
    no recurrence info (`recurrence_unknown`) or when a detail-page parse
    failed (`multi_date_incomplete`).
    """

    source: str
    source_event_id: str
    title: str
    venue_name: str = ""
    venue_raw: str = ""
    date_start: str | None = None
    date_end: str | None = None
    occurrences: list[str] = field(default_factory=list)
    recurrence_unknown: bool = False
    multi_date_incomplete: bool = False
    time: str | None = None
    is_free: bool | None = None
    price_text: str | None = None
    price_min: float | None = None
    currency: str | None = None
    ticket_url: str | None = None
    seller: str | None = None
    image_url: str | None = None
    # The venue's own site, when the source carries it (municipal panels). It
    # is not the event page: the site renders it as a separate detail line.
    venue_url: str | None = None
    city: str = "Mar del Plata"
    raw_url: str | None = None
    collected_at: str = field(default_factory=_collected_at)
    # Raw category text the source published (the Cual Pinta chip, the
    # Ticketek node's parent, the municipal agenda section). Free text on
    # purpose: build_site maps it to the five site types, so a collector never
    # guesses one. Appended last so the existing field order stays untouched.
    category: str | None = None

    def to_dict(self):
        return asdict(self)
