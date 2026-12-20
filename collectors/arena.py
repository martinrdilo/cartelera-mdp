"""Arena Mar del Plata collector (the producer's Venti public API).

https://www.arenamardel.com.ar/organizadores/arena-mardel-plata is a Venti
white-label storefront. The public API exposes the producer and its paginated
organizer events, while price, category and artists live only on each event's
detail endpoint.

`startDate` is ISO-8601 UTC; dates and times are converted to
America/Argentina/Buenos_Aires before they reach the schema. Events whose
category is explicitly non-music (`arts`, e.g. 7 Auras) are skipped.
"""

import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

from lib.schema import Event

SOURCE = "arena"
SELLER = "Venti"
USER_AGENT = "cartelera-mdp-pipeline/0.2 (local research)"
PRODUCER_URL = "https://api.venti.live/api/producer/home/arena-mardel-plata"
ORGANIZER_URL = "https://api.venti.live/api/home/organizer/{producer_id}"
EVENT_URL = "https://api.venti.live/api/event/urlName/{url_name}"
TICKET_URL = "https://venti.live/evento/{url_name}"
RAW_URL = "https://www.arenamardel.com.ar/evento/{url_name}"
LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
PAGE_SIZE = 100
REQUEST_DELAY = 1.0
MAX_PAGES = 20
SKIP_CATEGORIES = frozenset({"arts"})
DEFAULT_VENUE = "Arena Mar del Plata"


def _as_int(value, fallback):
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _fetch_json(url):
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    return response.json()


def _fetch_producer():
    payload = _fetch_json(PRODUCER_URL)
    producer = payload.get("producer") if isinstance(payload, dict) else None
    producer_id = producer.get("id") if isinstance(producer, dict) else None
    if producer_id is None:
        raise ValueError("Arena producer id missing")
    return producer_id


def _page_url(producer_id, page):
    return f"{ORGANIZER_URL.format(producer_id=producer_id)}?page={page}&limit={PAGE_SIZE}"


def _fetch_page(producer_id, page):
    return _fetch_json(_page_url(producer_id, page))


def _fetch_detail(url_name):
    payload = _fetch_json(EVENT_URL.format(url_name=url_name))
    event = payload.get("event") if isinstance(payload, dict) else None
    if not isinstance(event, dict) or not event:
        raise ValueError(f"missing event detail for {url_name}")
    return event


def _place_name(event):
    venue = event.get("venue")
    if isinstance(venue, dict) and venue.get("placeName"):
        return venue["placeName"]
    return event.get("placeName")


def _local_parts(start_date):
    """Convert an ISO UTC timestamp to (date, HH:MM) in Buenos Aires time."""
    if not start_date:
        return None, None
    try:
        parsed = datetime.fromisoformat(str(start_date).replace("Z", "+00:00"))
    except ValueError:
        return None, None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    local = parsed.astimezone(LOCAL_TZ)
    return local.date().isoformat(), local.strftime("%H:%M")


def _min_price(ticket_types):
    """Cheapest active, sellable ticket in ARS; cents in the API become pesos."""
    prices = []
    currency = None
    for ticket in ticket_types or []:
        if not isinstance(ticket, dict):
            continue
        if str(ticket.get("activityStatus") or "").casefold() != "active":
            continue
        if ticket.get("canBeSelled") is False:
            continue
        cents = ticket.get("priceInCents")
        if isinstance(cents, bool):
            continue
        try:
            cents = float(cents)
        except (TypeError, ValueError):
            continue
        if cents <= 0:
            continue
        prices.append(cents / 100.0)
        if currency is None:
            currency = str(ticket.get("currency") or "").strip() or None
    if not prices:
        return None, None
    return min(prices), currency or "ARS"


def _record(list_event, detail):
    category = str(detail.get("category") or "").strip()
    if category.casefold() in SKIP_CATEGORIES:
        return None
    local_date, local_time = _local_parts(
        detail.get("startDate") or list_event.get("startDate")
    )
    venue_name = _place_name(detail) or _place_name(list_event) or DEFAULT_VENUE
    venue = detail.get("venue")
    if not isinstance(venue, dict):
        venue = list_event.get("venue") if isinstance(list_event.get("venue"), dict) else {}
    address = (venue.get("readableAddress") or "").strip()
    venue_raw = f"{venue_name}, {address}" if address else venue_name
    price_min, currency = _min_price(detail.get("TicketTypes"))
    url_name = (detail.get("urlName") or list_event.get("urlName") or "").strip()
    return {
        "source": SOURCE,
        "source_event_id": str(detail.get("id") or list_event.get("id")),
        "title": (detail.get("name") or list_event.get("name") or "").strip(),
        "startDate": detail.get("startDate") or list_event.get("startDate"),
        "local_date": local_date,
        "local_time": local_time,
        "venue_name": venue_name,
        "venue_raw": venue_raw,
        "venue": venue,
        "urlName": url_name,
        "bannerImg": detail.get("bannerImg") or list_event.get("bannerImg"),
        "promoImg": detail.get("promoImg") or list_event.get("promoImg"),
        "category": category or None,
        "price_min": price_min,
        "currency": currency,
        "raw_url": RAW_URL.format(url_name=url_name) if url_name else None,
    }


def collect():
    """Fetch the Arena producer's organizer pages and enrich each event detail.

    Listing failures propagate so the pipeline can mark the source stale.
    A failing detail is logged and skipped without dropping the other events.
    """
    producer_id = _fetch_producer()
    records = []
    seen = set()
    page = 1
    total_pages = 1
    while page <= min(total_pages, MAX_PAGES):
        if page > 1:
            time.sleep(REQUEST_DELAY)
        payload = _fetch_page(producer_id, page)
        events = payload.get("events") or []
        if payload.get("totalPages") is None:
            total_pages = page + 1 if events else page
        else:
            total_pages = _as_int(payload.get("totalPages"), page)
        for item in events:
            if not isinstance(item, dict):
                continue
            event_id = item.get("id")
            if event_id is None or event_id in seen:
                continue
            seen.add(event_id)
            url_name = (item.get("urlName") or "").strip()
            if not url_name:
                print(f"[arena] event {event_id} missing urlName; skipped", file=sys.stderr)
                continue
            time.sleep(REQUEST_DELAY)
            try:
                detail = _fetch_detail(url_name)
            except Exception as exc:  # requests errors, JSON errors, empty detail
                print(f"[arena] detail {url_name} failed: {exc!r}", file=sys.stderr)
                continue
            record = _record(item, detail)
            if record is not None:
                record["page_url"] = _page_url(producer_id, page)
                records.append(record)
        page += 1
    return records


def normalize(records):
    events = []
    for record in records:
        category = str(record.get("category") or "").strip()
        if category.casefold() in SKIP_CATEGORIES:
            continue
        local_date = record.get("local_date")
        url_name = (record.get("urlName") or "").strip()
        price_min = record.get("price_min")
        events.append(
            Event(
                source=SOURCE,
                source_event_id=record["source_event_id"],
                title=record["title"],
                venue_name=record.get("venue_name") or DEFAULT_VENUE,
                venue_raw=record.get("venue_raw") or record.get("venue_name") or DEFAULT_VENUE,
                date_start=local_date,
                date_end=local_date,
                occurrences=[local_date] if local_date else [],
                time=record.get("local_time"),
                is_free=None if price_min is None else price_min == 0,
                price_text=f"Desde ${int(price_min)}" if price_min is not None else None,
                price_min=price_min,
                currency=record.get("currency") if price_min is not None else None,
                ticket_url=TICKET_URL.format(url_name=url_name) if url_name else None,
                seller=SELLER,
                image_url=record.get("bannerImg") or record.get("promoImg"),
                city="Mar del Plata",
                raw_url=record.get("raw_url"),
                category=category or None,
            )
        )
    return events
