"""Flashpass (events.flashpass.com.ar) Mar del Plata event collector.

Read-only. `robots.txt` allows `/` (it only disallows account, checkout and
payment routes) and points at the sitemap, so enumeration goes through it:

    GET /sitemap.xml -> ~325 `/eventos/<slug>` URLs

There is no server-rendered listing and no public event API, so the sitemap is
the only way to discover pages. A full sweep is expensive (one request per
second, ~5.5 minutes), so `MAX_DETAILS` caps the number of detail fetches per
run and `order_urls` fetches the slugs that name Mar del Plata first: a cap
never drops the obvious events.

Each detail page is a Next.js SSR document. The data lives in two places, both
read here:

  * a JSON-LD `Event` block inside `<div hidden id="S:2">` (name, image,
    `location.name`/`address.streetAddress`/`geo`, `offers` as an
    `AggregateOffer` with `lowPrice`/`priceCurrency`). Its `startDate` is
    localized text ("SÁB 26 DE DIC 2026 | 23:55 - 06:05"), never a date, so it
    is never parsed as one.
  * the RSC flight payload `eventData.event` (`id`, `starts_at` ISO UTC,
    `ends_at`, `timezone`, `venue`, `venue_latitude`/`venue_longitude`,
    `venue_google_formatted_address`, `estado`).

Dates and times come from `starts_at`, converted to
America/Argentina/Buenos_Aires before they reach the schema. The city filter
uses the venue coordinates (the Venti bbox) and only falls back to "mar del
plata" in the address when the coordinates are missing.

`estado` observed live on 2026-12-05: `"Activo"` for every page sampled
(including one whose start date had already passed). Cancelled or inactive
listings are skipped when `estado` or the JSON-LD `eventStatus` names a
cancellation or an inactive listing; postponed/rescheduled events are kept.

A failing detail is logged to stderr and skipped; a sitemap failure propagates
so the pipeline records the source as failed.
"""

import json
import re
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from lib.schema import Event

BASE = "https://events.flashpass.com.ar"
SITEMAP_URL = f"{BASE}/sitemap.xml"
EVENT_PATH = "/eventos/"
EVENT_URL = BASE + EVENT_PATH + "{slug}"
SOURCE = "flashpass"
SELLER = "Flashpass"
USER_AGENT = "cartelera-mdp-pipeline/0.2 (local research)"
REQUEST_DELAY = 1.0
LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")

# One full sweep of the sitemap (~325 pages) must fit, while a partial or
# broken sitemap still cannot turn a run into an endless crawl.
MAX_DETAILS = 400
# Slugs that name the city are fetched before the rest so the cap can never
# drop them.
MDP_SLUG_MARKER = "mar-del-plata"

# Mar del Plata bounding box (the city spreads along the coast).
LAT_MIN, LAT_MAX = -38.3, -37.8
LON_MIN, LON_MAX = -57.8, -57.2

_LOC_RE = re.compile(r"<loc>\s*([^<]+?)\s*</loc>")
# Every RSC chunk the page streams: self.__next_f.push([1,"<escaped text>"]).
_FLIGHT_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S)
_EVENT_DATA_KEY = '"eventData":'
_JSON = json.JSONDecoder()
# `estado`/`eventStatus` values that mean the listing is not for sale.
_SKIP_STATUS_MARKERS = ("cancel", "inactiv")


def _text(value):
    """Stripped string value, or None when empty/not a string."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_image(image):
    """First URL of a schema.org image value (string, list or ImageObject)."""
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url")
    return _text(image)


def _offer(offers):
    if isinstance(offers, list):
        return next((entry for entry in offers if isinstance(entry, dict)), {})
    return offers if isinstance(offers, dict) else {}


def parse_sitemap(xml):
    """Return every Flashpass event URL listed in the sitemap, in document order.

    Entries from another origin are ignored: a sitemap can only ever name
    pages this collector is allowed to fetch.
    """
    urls = []
    for match in _LOC_RE.finditer(xml or ""):
        url = match.group(1).strip()
        if url.startswith(EVENT_URL.format(slug="")) and EVENT_PATH in url:
            urls.append(url)
    return urls


def order_urls(urls):
    """Mar del Plata slugs first, then the rest, keeping sitemap order."""
    return sorted(urls, key=lambda url: MDP_SLUG_MARKER not in url.lower())


def _skip_space(text, start):
    while start < len(text) and text[start].isspace():
        start += 1
    return start


def _object_at(text, start):
    """Decode the JSON object at `start`; None when it is not strict JSON."""
    start = _skip_space(text, start)
    try:
        payload, _ = _JSON.raw_decode(text, start)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _object_text(text, start):
    """The balanced `{...}` slice of `text` starting at `start`, or None."""
    start = _skip_space(text, start)
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _flight_text(html):
    """Concatenate the RSC flight chunks the page streams into `script` tags."""
    chunks = []
    for match in _FLIGHT_PUSH_RE.finditer(html or ""):
        try:
            chunks.append(json.loads(match.group(1)))
        except ValueError:
            continue
    return "".join(chunks)


def _event_data(html):
    """The `eventData.event` object of the RSC payload, or None.

    A flight chunk can carry references the plain JSON decoder rejects, so the
    event object is also decoded on its own when the whole payload fails.
    """
    text = _flight_text(html)
    index = text.find(_EVENT_DATA_KEY)
    while index != -1:
        start = index + len(_EVENT_DATA_KEY)
        payload = _object_at(text, start)
        if payload is None:
            payload = _object_at(_object_text(text, start) or "", 0)
        event = payload.get("event") if isinstance(payload, dict) else None
        if isinstance(event, dict) and event.get("id") is not None:
            return event
        index = text.find(_EVENT_DATA_KEY, index + 1)
    return None


def _json_ld_event(soup):
    """Return the first `ld+json` block whose type is Event."""
    for node in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            payload = json.loads(node.get_text())
        except (TypeError, ValueError):
            continue
        entries = payload if isinstance(payload, list) else [payload]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            kind = entry.get("@type")
            if kind == "Event" or (isinstance(kind, list) and "Event" in kind):
                return entry
    return None


def _canonical_url(slug, offer):
    """The event's canonical Flashpass URL, from the slug or the offer URL."""
    if slug:
        return EVENT_URL.format(slug=slug)
    return _text(offer.get("url"))


def _venue(record):
    """Return (venue_name, venue_raw), dropping a name repeated by the address."""
    name = _text(record.get("venue_name")) or ""
    address = _text(record.get("street_address")) or ""
    if not address:
        return name, name
    if not name or address.lower().startswith(name.lower()):
        return name, address
    return name, f"{name}, {address}"


def parse_detail(html):
    """Parse one event detail page into a JSON-serializable raw record."""
    soup = BeautifulSoup(html or "", "html.parser")
    event = _json_ld_event(soup)
    data = _event_data(html)
    if event is None and data is None:
        raise ValueError("Event data not found")
    event = event if isinstance(event, dict) else {}
    data = data if isinstance(data, dict) else {}

    location = event.get("location") if isinstance(event.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    geo = location.get("geo") if isinstance(location.get("geo"), dict) else {}
    offer = _offer(event.get("offers"))

    rsc_latitude = _as_float(data.get("venue_latitude"))
    rsc_longitude = _as_float(data.get("venue_longitude"))
    latitude = rsc_latitude if rsc_latitude is not None else _as_float(geo.get("latitude"))
    longitude = (
        rsc_longitude if rsc_longitude is not None else _as_float(geo.get("longitude"))
    )
    slug = _text(data.get("event_url"))
    event_id = data.get("id")

    return {
        "source": SOURCE,
        "event_id": None if event_id is None else str(event_id),
        "slug": slug,
        "name": _text(data.get("name")) or _text(event.get("name")) or "",
        "starts_at": _text(data.get("starts_at")),
        "ends_at": _text(data.get("ends_at")),
        "timezone": _text(data.get("timezone")),
        "estado": _text(data.get("estado")),
        "event_status": _text(event.get("eventStatus")),
        "venue_name": _text(data.get("venue")) or _text(location.get("name")) or "",
        "street_address": (
            _text(data.get("venue_google_formatted_address"))
            or _text(address.get("streetAddress"))
            or ""
        ),
        "latitude": latitude,
        "longitude": longitude,
        "price": offer.get("lowPrice"),
        "currency": _text(offer.get("priceCurrency")),
        "image_url": _first_image(event.get("image")) or _text(data.get("portada")),
        "url": _canonical_url(slug, offer),
    }


def _is_mdp(record):
    """Filter by venue coordinates; use the address only when they are absent."""
    latitude = _as_float(record.get("latitude"))
    longitude = _as_float(record.get("longitude"))
    if latitude is not None and longitude is not None:
        return LAT_MIN <= latitude <= LAT_MAX and LON_MIN <= longitude <= LON_MAX
    return "mar del plata" in (_text(record.get("street_address")) or "").lower()


def _is_skipped(record):
    """True when `estado` or `eventStatus` says the event is cancelled/inactive."""
    for value in (record.get("estado"), record.get("event_status")):
        lowered = (value or "").lower()
        if any(marker in lowered for marker in _SKIP_STATUS_MARKERS):
            return True
    return False


def _fetch_sitemap():
    response = requests.get(
        SITEMAP_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )
    response.raise_for_status()
    return response.text


def _fetch_detail(url):
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )
    response.raise_for_status()
    return parse_detail(response.text)


def collect():
    """Fetch the sitemap, then up to `MAX_DETAILS` detail pages politely.

    A sitemap failure propagates, and so does a run that could not read a
    single detail page: an empty result then means the source is down, not
    that Mar del Plata has no events. A failing detail is logged to stderr and
    skipped; cancelled events and events outside Mar del Plata are dropped
    without a warning.
    """
    urls = order_urls(parse_sitemap(_fetch_sitemap()))[:MAX_DETAILS]
    if not urls:
        raise ValueError("flashpass: the sitemap lists no event URL")
    records = []
    read = 0
    last_error = None
    for index, url in enumerate(urls):
        if index:
            time.sleep(REQUEST_DELAY)
        try:
            record = _fetch_detail(url)
        except Exception as exc:  # network, HTTP, decode or parse errors
            last_error = exc
            print(f"[flashpass] detail {url} failed: {exc!r}", file=sys.stderr)
            continue
        read += 1
        if _is_skipped(record) or not _is_mdp(record):
            continue
        record["detail_url"] = url
        records.append(record)
    if not read and last_error is not None:
        raise last_error
    return records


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


def _price_value(price):
    if price is None or isinstance(price, bool):
        return None
    if isinstance(price, (int, float)):
        return float(price)
    try:
        return float(str(price).strip())
    except ValueError:
        return None


def _source_event_id(record):
    event_id = record.get("event_id")
    if event_id is not None and event_id != "":
        return str(event_id)
    return _text(record.get("slug")) or ""


def normalize(records):
    events = []
    for record in records:
        local_date, local_time = _local_parts(record.get("starts_at"))
        if not local_date:
            # A page read without a usable start date is not calendar data.
            print(
                f"[flashpass] record without a date skipped: {record.get('url') or record.get('name')!r}",
                file=sys.stderr,
            )
            continue
        price_min = _price_value(record.get("price"))
        venue_name, venue_raw = _venue(record)
        url = _text(record.get("url"))
        currency = _text(record.get("currency"))
        if currency is None and price_min is not None:
            currency = "ARS"
        events.append(
            Event(
                source=SOURCE,
                source_event_id=_source_event_id(record),
                title=_text(record.get("name")) or "",
                venue_name=venue_name,
                venue_raw=venue_raw,
                date_start=local_date,
                date_end=local_date,
                occurrences=[local_date] if local_date else [],
                time=local_time,
                is_free=None if price_min is None else price_min == 0,
                price_text=None,
                price_min=price_min,
                currency=currency,
                ticket_url=url,
                seller=SELLER,
                image_url=_text(record.get("image_url")),
                city="Mar del Plata",
                raw_url=url,
            )
        )
    return events
