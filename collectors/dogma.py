"""Dogma (getdogma.app) direct collector — a discovery pointer to the real seller.

Dogma is an agenda: it lists events and, for most of them, links out to the
ticketera that really sells them (Passline, Venti, Bombo, the venue's own
page). The user decided (2026-12-05) to use it exactly that way. A Mar del
Plata ficha is kept when its `ticketsUrl` points outside getdogma.app and the
event is still upcoming; the published event takes that link as `ticket_url`
and `seller_from_url`'s name as `seller`. A ficha only Dogma sells in the app
(`inAppTicketing` true, `ticketsUrl: null`) carries no pointer to a real seller
and is dropped; `in_app` stays in the raw record as information. The canonical
`/web/event/<id>` URL stays in `raw_url` so the lineage remains traceable, but
the site never shows Dogma as Fuente: the seller does.

Read-only. `robots.txt` allows `/` and only forbids account, payment and
`/api/` routes (never used here). The web listing (`/web/events`) renders ten
cards and paginates through `/api/`, so the sitemaps are the only enumeration
path that stays inside the rules:

    GET /sitemap/events.xml -> every `/web/event/<id>` ficha with its <lastmod>
    (fallback: read the /sitemap.xml index and follow its events sitemap)

Each ficha is server-rendered twice over. The `ld+json` Event block carries the
title, canonical URL, ISO-UTC `startDate`/`endDate`, `eventStatus`, the venue
(`location.name`), its `addressLocality` and `location.geo`. The RSC payload
(`self.__next_f.push` chunks) carries the seller fields in the page's
`initialData`: `inAppTicketing`, `ticketsUrl`, `free`, `city.name`, `lat`/`lng`
and `occurrences[]` (`startDate`, `status`, `soldOut`); the page-level `past`
flag sits next to `initialData`.

So the filters are: Mar del Plata (locality or city name, else coordinates
inside the Venti bbox), a usable outbound `ticketsUrl` whose host is not
getdogma.app, the page not `past` and at least one occurrence still upcoming; a
cancelled event is dropped even when its dates have not passed. There is no
price in the HTML, so `price_min` stays None and `is_free` comes from `free`.

## Cost per run (S8)

The events sitemap lists ~718 fichas. At one request per second a full sweep
costs ~12 minutes, and the pipeline already spends ~6 running the other
sources in parallel, so this collector never sweeps everything. `collect()`
keeps an index (`INDEX_PATH`, written atomically) recording what it learned
about each ficha — `lastmod`, whether it is Mar del Plata, whether it carries a
pointer to another seller (`in_app` is kept for information only), the page
`past` flag and the last date it knows — and each run fetches, in this order,
at most `MAX_DETAILS` fichas:

1. the ones the index already knows as upcoming Mar del Plata events with a
   pointer (always refreshed: they are the events we publish),
2. upcoming getdogma.app event URLs from the previous snapshot that the index
   does not know yet (the ones the agendas pointed at us; a URL the index
   already knows is left alone), and
3. the fichas that are new or whose `<lastmod>` changed, newest first.

A ficha the index knows is not Mar del Plata, or has no pointer, is never
fetched again while its `<lastmod>` stays the same, so after the first run the
sweep only pays for new and changed fichas plus the events we publish. Entries
are pruned when their ficha leaves the sitemap, except the ones learned from a
snapshot seed (they have no sitemap entry to be re-listed). A missing or
corrupt index degrades to an empty one, i.e. a cold capped run.

A failing ficha is logged to stderr and skipped, never dropping the rest. A
sitemap failure propagates so the pipeline can record the source as failed.
"""

import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from lib.schema import Event
from lib.sellers import seller_from_url

SOURCE = "dogma"
# lib/sellers' name for getdogma.app: the one host that is not a pointer.
DOGMA_SELLER = "Dogma"
USER_AGENT = "cartelera-mdp-pipeline/0.2 (local research)"
REQUEST_DELAY = 1.0

BASE = "https://getdogma.app"
SITEMAP_URL = f"{BASE}/sitemap/events.xml"
SITEMAP_INDEX_URL = f"{BASE}/sitemap.xml"
EVENT_URL = BASE + "/web/event/{event_id}"

# Where each run remembers what it already saw; see the module docstring.
INDEX_PATH = Path(__file__).resolve().parent.parent / "data" / "dogma_index.json"
# The previous normalized snapshot: its upcoming getdogma.app links seed a run.
SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "data" / "events_normalized.json"
# ~150 fichas keep the added per-run cost at ~2,5 minutes at one request per second.
MAX_DETAILS = 150

LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")

# Mar del Plata bounding box (the same one the Venti collector uses).
LAT_MIN, LAT_MAX = -38.3, -37.8
LON_MIN, LON_MAX = -57.8, -57.2
# The city name as Dogma writes it, plus the two spellings the agenda uses.
MDP_NAMES = frozenset({"mar del plata", "mardelplata", "mdp"})

_EVENT_PATH_RE = re.compile(r"^/web/event/([^/]+)/?$")
_URL_BLOCK_RE = re.compile(r"<url>(.*?)</url>", re.S)
_LOC_RE = re.compile(r"<loc>\s*([^<]+?)\s*</loc>")
_LASTMOD_RE = re.compile(r"<lastmod>\s*([^<]+?)\s*</lastmod>")
# One `self.__next_f.push([1, "..."])` chunk of the React Server Components stream.
_CHUNK_RE = re.compile(r'self\.__next_f\.push\(\[\s*1\s*,\s*"((?:[^"\\]|\\.)*)"\s*\]\)', re.S)
_ESCAPE_RE = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.S)
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}
_CANCEL_MARKER = "cancel"


def _today():
    return date.today().isoformat()


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value):
    """Stripped string value, or None when empty/not a string."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _fold(text):
    """Lowercase text without accents, for city-name comparisons."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _is_cancelled(status):
    return _CANCEL_MARKER in (status or "").lower()


def _host(url):
    host = (urlparse(url or "").netloc or "").lower()
    return host[4:] if host.startswith("www.") else host


def _event_url(url):
    """Canonical /web/event/<id> URL of a getdogma.app link, else None."""
    if _host(url) != "getdogma.app":
        return None
    match = _EVENT_PATH_RE.match(urlparse(url or "").path)
    return EVENT_URL.format(event_id=match.group(1)) if match else None


def _event_id(url):
    match = _EVENT_PATH_RE.match(urlparse(url or "").path)
    return match.group(1) if match else None


def _local(iso):
    """An ISO timestamp (usually UTC) as a datetime in Buenos Aires time."""
    try:
        parsed = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(LOCAL_TZ)


def local_date(iso):
    parsed = _local(iso)
    return parsed.date().isoformat() if parsed else None


def local_time(iso):
    parsed = _local(iso)
    return parsed.strftime("%H:%M") if parsed else None


def occurrence_dates(record):
    """Local dates of the record's occurrences, deduplicated and sorted.

    Falls back to the JSON-LD `startDate` when the payload lists no occurrence,
    and skips cancelled occurrences.
    """
    dates = set()
    for occurrence in record.get("occurrences") or []:
        if _is_cancelled(occurrence.get("status")):
            continue
        dates.add(local_date(occurrence.get("start_date")))
    dates.discard(None)
    if not dates:
        dates.add(local_date(record.get("start_date")))
        dates.discard(None)
    return sorted(dates)


def _record_dates(record):
    """Every local date the record mentions, sorted (start, end, occurrences)."""
    dates = {local_date(record.get("start_date")), local_date(record.get("end_date"))}
    for occurrence in record.get("occurrences") or []:
        dates.add(local_date(occurrence.get("start_date")))
        dates.add(local_date(occurrence.get("end_date")))
    dates.discard(None)
    return sorted(dates)


def in_mdp(record):
    """Mar del Plata by locality/city name, else by coordinates inside the bbox."""
    for value in (record.get("locality"), record.get("city_name")):
        if value and _fold(value) in MDP_NAMES:
            return True
    latitude = _as_float(record.get("lat"))
    longitude = _as_float(record.get("lng"))
    if latitude is None or longitude is None:
        return False
    return LAT_MIN <= latitude <= LAT_MAX and LON_MIN <= longitude <= LON_MAX


def has_pointer(record):
    """Whether the ficha links out to the page that really sells the event.

    A getdogma.app link (the in-app checkout) sends the buyer back to the
    agenda, so it is not a pointer. Any other usable http(s) host is: the link
    may point at a ticketera `lib/sellers` names, or at a venue page it does
    not, in which case `seller` simply stays empty.
    """
    url = _text(record.get("tickets_url"))
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    return seller_from_url(url) != DOGMA_SELLER


def keeps(record, today=None):
    """The discovery rule: a Mar del Plata event pointing at the real seller."""
    today = today or _today()
    if _is_cancelled(record.get("event_status")):
        return False
    if not in_mdp(record):
        return False
    if not has_pointer(record):
        return False
    if record.get("past"):
        return False
    return any(day >= today for day in occurrence_dates(record))


def _upcoming_occurrences(record, today):
    """The occurrences that have not passed, in page order."""
    return [
        occurrence
        for occurrence in record.get("occurrences") or []
        if not _is_cancelled(occurrence.get("status"))
        and (local_date(occurrence.get("start_date")) or "") >= today
    ]


def parse_sitemap_index(xml):
    """Every `<loc>` of a sitemap index, in document order."""
    return _LOC_RE.findall(xml or "")


def parse_sitemap(xml):
    """Return `{"url", "lastmod"}` for every event ficha in the sitemap."""
    entries = []
    for block in _URL_BLOCK_RE.findall(xml or ""):
        loc = _LOC_RE.search(block)
        if loc is None:
            continue
        url = loc.group(1).strip()
        if _event_url(url) is None:
            continue
        lastmod = _LASTMOD_RE.search(block)
        entries.append({"url": url, "lastmod": lastmod.group(1).strip() if lastmod else None})
    return entries


def _unescape(body):
    """Decode the JS string literal body of an RSC chunk."""

    def replace(match):
        sequence = match.group(1)
        if len(sequence) == 5 and sequence.startswith("u"):
            return chr(int(sequence[1:], 16))
        return _ESCAPES.get(sequence, sequence)

    return _ESCAPE_RE.sub(replace, body)


def _rsc_payload(html):
    """The decoded React Server Components stream of a ficha."""
    return "\n".join(_unescape(match.group(1)) for match in _CHUNK_RE.finditer(html or ""))


def _enclosing_object_start(text, index):
    """Start index of the innermost JSON object still open at `index`."""
    stack = []
    in_string = False
    escaped = False
    for position, char in enumerate(text[:index]):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            stack.append(position)
        elif char == "}" and stack:
            stack.pop()
    return stack[-1] if stack else None


def _balanced_object(text, start):
    """The JSON object that starts at `start`, or None when it never closes."""
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(text)):
        char = text[position]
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
                return text[start : position + 1]
    return None


def _page_props(html):
    """The page props object holding `initialData` and `past`, or {}."""
    payload = _rsc_payload(html)
    key = payload.find('"initialData"')
    if key < 0:
        return {}
    start = _enclosing_object_start(payload, key)
    if start is None:
        return {}
    blob = _balanced_object(payload, start)
    if blob is None:
        return {}
    try:
        props = json.loads(blob)
    except ValueError:
        return {}
    return props if isinstance(props, dict) else {}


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


def _first_image(image):
    """First URL of a schema.org image value (string, list or ImageObject)."""
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url")
    return _text(image)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _occurrences(initial):
    """The payload's occurrences, reduced to what the collector needs."""
    occurrences = []
    for entry in initial.get("occurrences") or []:
        if not isinstance(entry, dict):
            continue
        occurrences.append(
            {
                "start_date": _text(entry.get("startDate")),
                "end_date": _text(entry.get("endDate")),
                "status": _text(entry.get("status")),
                "sold_out": entry.get("soldOut") is True,
            }
        )
    return occurrences


def parse_detail(html, url=None):
    """Parse one ficha into a JSON-serializable raw record (pure).

    The JSON-LD Event block is required; a page without one raises. A page
    whose RSC payload cannot be read carries no ticket pointer, so `keeps`
    drops it.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    event = _json_ld_event(soup)
    if event is None:
        raise ValueError("Event JSON-LD block not found")

    location = _dict(event.get("location"))
    address = _dict(location.get("address"))
    geo = _dict(location.get("geo"))
    props = _page_props(html)
    initial = _dict(props.get("initialData"))
    city = _dict(initial.get("city"))

    canonical = _text(event.get("url")) or url
    latitude = _as_float(geo.get("latitude"))
    longitude = _as_float(geo.get("longitude"))
    free = initial.get("free")

    return {
        "source": SOURCE,
        "source_event_id": _event_id(canonical) or _text(initial.get("slug")) or "",
        "title": _text(event.get("name")) or "",
        "start_date": _text(event.get("startDate")),
        "end_date": _text(event.get("endDate")),
        "event_status": _text(event.get("eventStatus")),
        "venue_name": _text(location.get("name")),
        "locality": _text(address.get("addressLocality")),
        "city_name": _text(city.get("name")),
        "lat": latitude if latitude is not None else _as_float(initial.get("lat")),
        "lng": longitude if longitude is not None else _as_float(initial.get("lng")),
        "image_url": _first_image(event.get("image")),
        "url": canonical,
        "in_app": initial.get("inAppTicketing") is True,
        "tickets_url": _text(initial.get("ticketsUrl")),
        "free": free if isinstance(free, bool) else None,
        "past": props.get("past") is True,
        "occurrences": _occurrences(initial),
        "raw_url": canonical,
    }


def _fetch(url):
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    return response.text


def _fetch_sitemap():
    """The events sitemap; a direct failure falls back to the sitemap index."""
    try:
        return _fetch(SITEMAP_URL)
    except Exception:
        for url in parse_sitemap_index(_fetch(SITEMAP_INDEX_URL)):
            if urlparse(url).path.endswith("/events.xml"):
                return _fetch(url)
        raise


def _fetch_detail(url):
    return parse_detail(_fetch(url), url)


def _load_index():
    """The persisted index, or {} when it is missing or corrupt."""
    try:
        index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return index if isinstance(index, dict) else {}


def _save_index(index):
    """Write the index atomically; a failing write never fails the run."""
    temporary = INDEX_PATH.with_name(INDEX_PATH.name + ".tmp")
    try:
        INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, INDEX_PATH)
    except OSError as exc:
        print(f"[dogma] index {INDEX_PATH} not saved: {exc!r}", file=sys.stderr)


def _index_entry(record, lastmod, today):
    """What the index remembers about one ficha."""
    dates = _record_dates(record)
    upcoming = [day for day in occurrence_dates(record) if day >= today]
    return {
        "lastmod": lastmod,
        "mdp": in_mdp(record),
        # Informational: the rule no longer depends on it.
        "in_app": record.get("in_app") is True,
        "pointer": has_pointer(record),
        "past": record.get("past") is True or not upcoming,
        "last_date": dates[-1] if dates else None,
    }


def _wanted(state, today):
    """Whether the index says this ficha is an upcoming pointer we publish."""
    if not state:
        return False
    if not (state.get("mdp") and state.get("pointer")) or state.get("past"):
        return False
    last_date = state.get("last_date")
    return last_date is None or last_date >= today


def _snapshot_seeds(today=None):
    """Upcoming getdogma.app event URLs from the previous snapshot, sorted.

    The published `ticket_url` is the seller page, so the Dogma ficha is
    normally in `raw_url`; `_event_url` accepts either field.
    """
    try:
        events = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    today = today or _today()
    seeds = set()
    for event in events if isinstance(events, list) else []:
        start = event.get("date_start")
        if start and start < today:
            continue
        for field in ("ticket_url", "raw_url"):
            url = _event_url(event.get(field))
            if url:
                seeds.add(url)
    return sorted(seeds)


def select_targets(entries, index=None, seeds=(), today=None, cap=None):
    """The fichas to fetch this run, in priority order (module docstring).

    `entries` are the sitemap entries, `index` the previous run's knowledge and
    `seeds` the snapshot's getdogma.app URLs. At most `cap` are returned.
    """
    today = today or _today()
    cap = MAX_DETAILS if cap is None else cap
    index = index or {}

    always = []
    changed = []
    listed = set()
    for entry in entries:
        url = entry.get("url")
        if not url:
            continue
        listed.add(url)
        state = index.get(url)
        if _wanted(state, today):
            always.append(entry)
        elif state is None or state.get("lastmod") != entry.get("lastmod"):
            changed.append(entry)

    seeded = []
    for url in seeds:
        state = index.get(url)
        if url in listed or _wanted(state, today):
            # Listed: the sitemap groups already decide. Wanted: already fetched.
            continue
        if state is not None:
            # The index already knows what this ficha is.
            continue
        seeded.append({"url": url, "lastmod": None})

    def newest(entry):
        return (entry.get("lastmod") or "", entry.get("url") or "")

    targets = []
    seen = set()
    for group in (always, seeded, changed):
        group.sort(key=newest, reverse=True)
        for entry in group:
            if entry["url"] in seen:
                continue
            seen.add(entry["url"])
            targets.append(entry)
            if cap is not None and len(targets) >= cap:
                return targets
    return targets


def collect():
    """Fetch the fichas that matter this run, then persist what was learned.

    A sitemap failure propagates (the pipeline records the source as failed).
    A failing ficha is logged to stderr and skipped. The index is written even
    when some fichas failed, so the next run resumes instead of restarting.
    """
    entries = parse_sitemap(_fetch_sitemap())
    today = _today()
    index = _load_index()
    targets = select_targets(entries, index, _snapshot_seeds(today), today, MAX_DETAILS)

    records = []
    refreshed = {}
    for position, target in enumerate(targets):
        if position:
            time.sleep(REQUEST_DELAY)
        url = target["url"]
        try:
            record = _fetch_detail(url)
        except Exception as exc:  # network, HTTP, decode or parse errors
            print(f"[dogma] detail {url} failed: {exc!r}", file=sys.stderr)
            continue
        refreshed[url] = _index_entry(record, target.get("lastmod"), today)
        if not keeps(record, today):
            continue
        record["occurrences"] = _upcoming_occurrences(record, today)
        records.append(record)

    merged = {}
    for entry in entries:
        url = entry["url"]
        state = refreshed.get(url) or index.get(url)
        if state is not None:
            merged[url] = state
    for url, state in index.items():
        # A seed has no sitemap entry to be re-listed, so its knowledge stays.
        if state.get("lastmod") is None and url not in merged:
            merged[url] = state
    merged.update(refreshed)
    _save_index(merged)
    return records


def normalize(records):
    events = []
    for record in records:
        dates = occurrence_dates(record)
        date_start = dates[0] if dates else None
        venue_name = _text(record.get("venue_name")) or ""
        locality = _text(record.get("locality")) or _text(record.get("city_name")) or ""
        if venue_name and locality:
            venue_raw = f"{venue_name}, {locality}"
        else:
            venue_raw = venue_name or locality
        ticket_url = _text(record.get("tickets_url"))
        events.append(
            Event(
                source=SOURCE,
                source_event_id=record.get("source_event_id") or "",
                title=(record.get("title") or "").strip(),
                venue_name=venue_name,
                venue_raw=venue_raw,
                date_start=date_start,
                # Dogma's `endDate` is the same night's closing time, so a range
                # only exists when the event has occurrences on several dates.
                date_end=dates[-1] if dates else None,
                occurrences=list(dates),
                time=local_time(record.get("start_date")),
                is_free=record.get("free"),
                price_text=None,
                price_min=None,
                currency=None,
                # The real seller page Dogma points at; None when it sells alone.
                ticket_url=ticket_url,
                seller=seller_from_url(ticket_url),
                image_url=_text(record.get("image_url")),
                city="Mar del Plata",
                # Dogma's own ficha: lineage only, never a buy link nor a source.
                raw_url=_text(record.get("raw_url")) or _text(record.get("url")),
            )
        )
    return events
