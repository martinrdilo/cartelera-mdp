"""Punto Mar del Plata agenda collector (puntomardelplata.com).

Read-only. The site closed its JSON API: every `/api/*` path answers
403 text/plain "Los datos de puntomardelplata.com son para usar en el sitio."
because it expects a page-issued token in an `X-Punto` header, and robots.txt
declares `Disallow: /api/`. The collector neither reads that token nor calls
the API; it reads the public agenda instead:

    GET /actividades?categoria=1      -> server-rendered cards, one per event
    GET /actividades/<slug>-<id>      -> `<script id="schema-event">` JSON-LD Event

The site's edge answers a product-style User-Agent with a 403 challenge page,
so the requests default UA is left in place (robots.txt allows `/actividades`).

Discovery keeps the category the API used (`categoria=1`, Música). The public
listing exposes the same filter: `?categoria=1` renders only `cat-conciertos`
cards, 72 vigentes cards sorted by date, and no next page. The other
categories the unfiltered page prints are `cat-otras` ("Cursos y Talleres"),
`cat-teatro` ("Cine y Teatro") and `cat-deportes` ("Deportes"). The server
filter is trusted but verified: a card that declares a different `cat-*` class
is dropped, so a filter regression cannot leak theatre or sports into the
music agenda. Cards carry `<a href="/actividades/<slug>-<id>" class="card">`,
a `<div class="thumb cat-<category>">`, an `<img src="/recursos/actividades/
<year>/<file>.webp">`, a `<span class="date">` and an `<h3>` title; cards
without an activity href are site promos and are skipped.

Pagination: the unfiltered listing paginates with `?pagina=N` and prints a
`Siguiente` link; the category listing is a single page. The collector follows
the page's own `pagina=` link up to MAX_PAGES and stops when a page yields no
cards. Page 1 is requested without `pagina`: adding it makes the filtered
listing render an empty shell.

Dates: the detail page's JSON-LD `startDate`/`endDate` are authoritative and
fill `desde`/`hasta`/`horaInicio`. The card `<span class="date">` is human text
without a year ("24 oct", "jue 3 dic · 21:00", "del 5 dic al 6 dic · 18:00",
"2 sep - 30 nov"), used for discovery and as a fallback only when the detail
page failed or lacks a value; the year is inferred like lib.dates does.
`lugar` keeps the site's venue text (`location.name`, or the card `<p>` when
the detail failed); the JSON-LD postal address stays unused because the Event
schema has no address field. `foto`/`image_year` come from the card's image
path and `codigo` is the numeric id at the end of the slug.

A failing detail page only drops the ticket and JSON-LD fields, never the
event: the record keeps `detail=None` and the failure is logged to stderr. A
failure on the first listing page propagates (the pipeline records the source
as failed); a later page keeps what was already collected.
"""

import json
import re
import sys
import time
import unicodedata
from datetime import date, timedelta
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from lib.dates import extract_time
from lib.schema import Event
from lib.sellers import seller_from_url

BASE = "https://puntomardelplata.com"
LIST_URL = f"{BASE}/actividades"
DETAIL_URL = f"{BASE}/actividades/{{slug}}"
IMAGE_URL = f"{BASE}/recursos/actividades/{{year}}/{{foto}}"
# robots.txt asks crawlers for a 10s crawl-delay; the site answers 429 well
# before that, so two seconds between requests is the compromise that keeps the
# daily run practical. A 429 is retried once with a longer pause.
REQUEST_DELAY = 2.0
RETRY_DELAY = 5.0
MAX_ATTEMPTS = 2
MAX_PAGES = 20
CATEGORY_ID = "1"
# The `cat-<category>` slug of a music card (`<div class="thumb cat-conciertos">`).
MUSIC_CATEGORY = "conciertos"
SOURCE = "punto"

# Ticket host -> seller lives in lib/sellers.py so every collector shares it.
_YEAR_RE = re.compile(r"^\d{4}$")
_EVENT_PATH_RE = re.compile(r"^/actividades/([^/?#]+)/?$")
_IMAGE_PATH_RE = re.compile(r"^/recursos/actividades/(\d{4})/([^/?#]+)$")
_SLUG_ID_RE = re.compile(r"-(\d+)$")
_PAGE_LINK_RE = re.compile(r"[?&]pagina=\d+")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_ISO_TIME_RE = re.compile(r"T(\d{1,2}:\d{2}(?::\d{2})?)")
_CARD_DATE_RE = re.compile(r"(\d{1,2})\s+([a-z]{3,})")
_CARD_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")
# A weekday only disambiguates the year when it prefixes the date: "jue 3 dic".
# Searching it anywhere would read the month "mar" as a Tuesday.
_WEEKDAY_PREFIX_RE = re.compile(r"^(lun|mar|mie|jue|vie|sab|dom)\b")
_MONTHS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}
_WEEKDAYS = {"lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6}


def _today():
    """Today, as a seam: the card fallback infers its year from it."""
    return date.today()


def _clean_text(value):
    """Collapse the whitespace a server-rendered card carries into one line."""
    return " ".join(str(value or "").split()).strip()


def _text_or_none(value):
    text = _clean_text(value)
    return text or None


def _unaccent(value):
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _iso_date(value):
    """'2026-12-05T18:00:00-03:00' / '2026-10-24' -> '2026-12-05' / '2026-10-24'."""
    text = _clean_text(value)
    return text[:10] if _ISO_DATE_RE.match(text) else None


def _iso_time(value):
    """'2026-12-05T18:00:00-03:00' -> '18:00:00' (the raw HH:MM:SS horaInicio)."""
    match = _ISO_TIME_RE.search(_clean_text(value))
    return match.group(1) if match else None


def _pick_year(day, month, today, weekday=None):
    """Pick the year for a year-less day/month, like lib.dates.parse_spanish_date.

    A printed weekday wins (a stale card keeps its past year); without one the
    current year is used and rolled forward when the candidate is clearly past.
    """
    if weekday is not None:
        for year in (today.year, today.year + 1):
            try:
                candidate = date(year, month, day)
            except ValueError:
                return None
            if candidate.weekday() == weekday:
                return candidate
        return None
    try:
        candidate = date(today.year, month, day)
        if candidate < today - timedelta(days=1):
            candidate = date(today.year + 1, month, day)
    except ValueError:
        return None
    return candidate


def _card_dates(text, today=None):
    """Parse a card's human date text into (start, end, time) ISO strings.

    Handles every shape the listing prints: "29 nov", "jue 3 dic · 21:00",
    "2 sep - 30 nov" and "del 5 dic al 6 dic · 18:00". The first day/month is
    the start, the last one the end; the year is inferred per `_pick_year`.
    """
    cleaned = _unaccent(_clean_text(text)).lower()
    if not cleaned:
        return None, None, None
    pairs = [
        (int(day), _MONTHS[month[:3]])
        for day, month in _CARD_DATE_RE.findall(cleaned)
        if month[:3] in _MONTHS
    ]
    time_text = None
    match = _CARD_TIME_RE.search(cleaned)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            time_text = f"{hour:02d}:{minute:02d}"
    if not pairs:
        return None, None, None
    today = today or _today()
    weekday_match = _WEEKDAY_PREFIX_RE.match(cleaned)
    weekday = _WEEKDAYS.get(weekday_match.group(1)) if weekday_match else None
    if len(pairs) == 1:
        start = _pick_year(*pairs[0], today=today, weekday=weekday)
        end = start
    else:
        # A range must stay a range: the end anchors the year and the start
        # shares it, or the previous year when the range crosses New Year
        # ("28 dic - 3 ene"). Inferring both ends independently rolled an
        # ongoing range ("2 sep - 30 nov" on 2026-11-29) into the next year.
        end = _pick_year(*pairs[-1], today=today)
        start = None
        if end is not None:
            day, month = pairs[0]
            year = end.year if (month, day) <= (end.month, end.day) else end.year - 1
            try:
                start = date(year, month, day)
            except ValueError:
                start = None
            if start is None:
                end = None
    return (start.isoformat() if start else None, end.isoformat() if end else None, time_text)


def _image_path(src):
    """('2026', '2026-x.webp') from an image path or URL, else (None, None)."""
    path = urlparse(_clean_text(src)).path or _clean_text(src)
    match = _IMAGE_PATH_RE.match(path)
    return (match.group(1), match.group(2)) if match else (None, None)


def _card_category(card):
    """The `cat-<x>` slug of the card's thumb, or None when it declares none."""
    thumb = card.find("div", class_="thumb")
    for name in (thumb.get("class") if thumb is not None else None) or []:
        if name.startswith("cat-"):
            return name[4:]
    return None


def _card_record(card, slug, category):
    """One raw record from a listing card, before its detail page is read."""
    title = card.find("h3")
    date_node = card.find("span", class_="date")
    image = card.find("img")
    venue = card.find("p")
    image_year, foto = _image_path(image.get("src") if image is not None else "")
    id_match = _SLUG_ID_RE.search(slug)
    return {
        "source": SOURCE,
        "slug": slug,
        "codigo": int(id_match.group(1)) if id_match else None,
        "titulo": _clean_text(title.get_text()) if title is not None else "",
        "categoria": category,
        "fechaTexto": _clean_text(date_node.get_text()) if date_node is not None else "",
        "foto": foto,
        "image_year": image_year,
        # The filtered card prints the venue in <p>; the JSON-LD overrides it.
        "lugar": _text_or_none(venue.get_text()) if venue is not None else None,
        "locacionNombre": None,
        # Filled from the detail page; the card text is only the fallback.
        "desde": None,
        "hasta": None,
        "horaInicio": None,
        "detail": None,
    }


def _listing_page(html):
    """Parse one listing page into (records, has_next_page)."""
    soup = BeautifulSoup(html or "", "html.parser")
    records = []
    for card in soup.select("a.card"):
        match = _EVENT_PATH_RE.match(_clean_text(card.get("href")))
        if match is None:
            continue  # promo card without an activity link
        category = _card_category(card)
        if category is not None and category != MUSIC_CATEGORY:
            continue
        records.append(_card_record(card, match.group(1), category))
    has_next = any(_PAGE_LINK_RE.search(anchor.get("href") or "") for anchor in soup.find_all("a", href=True))
    return records, has_next


def parse_listing(html):
    """Return one raw record per music card on a listing page (pure)."""
    return _listing_page(html)[0]


def _fetch_page(page):
    params = {"categoria": CATEGORY_ID}
    if page > 1:
        params["pagina"] = page
    response = requests.get(LIST_URL, params=params, timeout=30)
    response.raise_for_status()
    return response.text


def _fetch_detail(slug):
    for attempt in range(MAX_ATTEMPTS):
        response = requests.get(
            DETAIL_URL.format(slug=slug),
            timeout=30,
        )
        if response.status_code == 429 and attempt + 1 < MAX_ATTEMPTS:
            time.sleep(RETRY_DELAY)
            continue
        response.raise_for_status()
        return parse_detail(response.text)
    raise RuntimeError("detail attempts exhausted without a response")


def _parse_price(raw):
    """'25000' / '25.000' / '$ 25.000,50' -> float (es-AR separators)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = re.sub(r"[^\d.,]", "", str(raw))
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _offer_fields(offers):
    """Return (ticket_url, seller, price_min, price_text, currency)."""
    if isinstance(offers, dict):
        offers = [offers]
    offers = [offer for offer in (offers or []) if isinstance(offer, dict)]
    ticket_url = None
    for offer in offers:
        url = str(offer.get("url") or "").strip()
        if url:
            ticket_url = url
            break
    priced = []
    currency = None
    for offer in offers:
        value = _parse_price(offer.get("price"))
        if value is not None:
            priced.append((value, str(offer["price"]).strip()))
        currency = currency or offer.get("priceCurrency")
    price_min = None
    price_text = None
    if priced:
        price_min, raw_text = min(priced, key=lambda item: item[0])
        price_text = raw_text if raw_text.startswith("$") else f"${raw_text}"
        currency = currency or "ARS"
    return ticket_url, seller_from_url(ticket_url), price_min, price_text, currency


def parse_detail(html):
    """Parse the schema-event JSON-LD block into detail fields (pure, testable).

    The dates and the venue come from the same block, so a detail page failure
    leaves the record with the card's discovery values only.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    node = soup.find("script", id="schema-event")
    if node is None:
        raise ValueError("schema-event JSON-LD block not found")
    payload = json.loads(node.get_text())
    if isinstance(payload, list):
        payload = next((entry for entry in payload if isinstance(entry, dict)), {})
    ticket_url, seller, price_min, price_text, currency = _offer_fields(payload.get("offers"))
    location = payload.get("location")
    location = location if isinstance(location, dict) else {}
    start = _clean_text(payload.get("startDate"))
    return {
        "ticket_url": ticket_url,
        "seller": seller,
        "price_min": price_min,
        "price_text": price_text,
        "currency": currency,
        "name": _text_or_none(payload.get("name")),
        "start_date": _iso_date(start),
        "end_date": _iso_date(payload.get("endDate")),
        "start_time": _iso_time(start),
        "venue_name": _text_or_none(location.get("name")),
    }


def _apply_detail(record, detail):
    """Overwrite the discovery values with the authoritative JSON-LD ones."""
    if not detail:
        return
    for key, source in (
        ("titulo", "name"),
        ("desde", "start_date"),
        ("hasta", "end_date"),
        ("horaInicio", "start_time"),
        ("lugar", "venue_name"),
    ):
        if detail.get(source):
            record[key] = detail[source]


def collect():
    """Fetch the music listing, then enrich each card with its detail page.

    A failure on the first listing page propagates (the pipeline records the
    source as failed); a later page keeps what was already collected. Detail
    failures only drop the JSON-LD and ticket fields, never the event.
    """
    records = []
    page = 1
    while page <= MAX_PAGES:
        try:
            html = _fetch_page(page)
        except Exception as exc:  # network, HTTP or decode errors
            if not records:
                raise
            print(f"[punto] page {page} failed: {exc!r}", file=sys.stderr)
            break
        found, has_next = _listing_page(html)
        records.extend(found)
        if not found or not has_next:
            break
        page += 1
        time.sleep(REQUEST_DELAY)

    for index, record in enumerate(records):
        if index:
            time.sleep(REQUEST_DELAY)
        slug = (record.get("slug") or "").strip()
        try:
            detail = _fetch_detail(slug)
        except Exception as exc:  # network, HTTP, decode or parse errors
            print(f"[punto] detail {slug} failed: {exc!r}", file=sys.stderr)
            detail = None
        record["detail"] = detail
        _apply_detail(record, detail)
    return records


def _venue(record):
    """Venue name from locacionNombre, else the first comma segment of `lugar`."""
    raw = (record.get("lugar") or "").strip()
    name = (record.get("locacionNombre") or "").strip()
    if not name:
        name = raw.split(",")[0].strip()
    return name, raw or name


def _image_url(record, date_start):
    """Image URL from the card's own path year, else the start date's year."""
    foto = (record.get("foto") or "").strip()
    if not foto:
        return None
    year = (record.get("image_year") or "").strip() or (date_start or "")[:4]
    if not _YEAR_RE.match(year):
        return None
    return IMAGE_URL.format(year=year, foto=foto)


def _record_schedule(record):
    """(desde, hasta, hora): JSON-LD/API values first, the card text as fallback."""
    start = _clean_text(record.get("desde"))
    end = _clean_text(record.get("hasta"))
    time_text = _clean_text(record.get("horaInicio"))
    if not start:
        start, end, card_time = _card_dates(record.get("fechaTexto"))
        time_text = time_text or card_time
    return start or None, end or start or None, time_text or None


def normalize(records):
    events = []
    for record in records:
        detail = record.get("detail") or {}
        ticket_url = detail.get("ticket_url")
        price_min = detail.get("price_min")
        date_start, date_end, time_text = _record_schedule(record)
        single_day = date_start is not None and date_start == date_end
        venue_name, venue_raw = _venue(record)
        codigo = record.get("codigo")
        events.append(
            Event(
                source=SOURCE,
                source_event_id=str(codigo) if codigo is not None else "",
                title=(record.get("titulo") or "").strip(),
                venue_name=venue_name,
                venue_raw=venue_raw,
                date_start=date_start,
                date_end=date_end,
                # A range carries no recurrence info: never invent daily dates.
                occurrences=[date_start] if single_day else [],
                recurrence_unknown=date_start is not None and date_start != date_end,
                time=extract_time(time_text),
                is_free=None if price_min is None else price_min == 0,
                price_text=detail.get("price_text"),
                price_min=price_min,
                currency=detail.get("currency"),
                ticket_url=ticket_url,
                seller=detail.get("seller") or seller_from_url(ticket_url),
                image_url=_image_url(record, date_start),
                city="Mar del Plata",
                raw_url=DETAIL_URL.format(slug=(record.get("slug") or "").strip()),
            )
        )
    return events
