#!/usr/bin/env python3
"""Static site generator for Cartelera MDP (Fase 2).

Reads the pipeline outputs and writes a single-page static site:

    data/events_normalized.json   every normalized event (source of singles)
    data/events_deduped.json      duplicate clusters (2+ members each)
    data/venues.json              venue registry (display names, addresses)
    data/last_run.json            footer "updated at" timestamp

Merge rule (one card per dedupe cluster): seller-sourced members (articket,
cultutickets, clubtri) win for title, price, ticket_url and image_url;
municipal members win for the venue address (the agenda carries street
addresses); dates are the member occurrences of every night of the show, one
date per operating night, so sources that disagree across midnight do not make
one function look like two; an event is free when any member is free.
Unclustered normalized events are single-member site events and go through the
same precedence, so the fallback is uniform.
Seller values that are only placeholders (Club TRI's "Comprar", empty
strings) fall through to the next source instead of shadowing a real value.

Dedupe only exports clusters, so the full catalog is the cluster merges plus
the normalized events no cluster consumed.

No network, standard library only (Python 3.12).
"""

from __future__ import annotations

import argparse
import calendar
import html
import json
import re
import shutil
import unicodedata
from datetime import date, datetime, timedelta

from lib.social_posts import (
    is_social_account,
    is_social_host,
    is_social_story,
    publishable_social,
    verdict_map,
)
from pathlib import Path
from urllib.parse import urlparse, quote
from zoneinfo import ZoneInfo

from lib.sellers import seller_from_url
from lib.site_urls import venue_site_url
from lib.sources import (
    AGGREGATOR_HOSTS,
    AGGREGATOR_SOURCES,
    NO_RELEVANCE_SOURCES,
    POINTER_SELLER_NAMES,
    POINTER_SOURCES,
    POINTER_TICKET_HOSTS,
    PRIMARY_SOURCE_LABELS,
    SELLER_SOURCES,
    SOURCE_LABELS,
    SOURCE_ORDER,
)

# ---------------------------------------------------------------------------
# Site identity and constants
# ---------------------------------------------------------------------------

SITE_NAME = "Cartelera MDP"  # placeholder name, single source of truth
SITE_URL = "https://martinrdilo.github.io/cartelera-mdp/"
SITE_TAGLINE = "Qué hay este finde en Mar del Plata"
SITE_DESCRIPTION = (
    "Cartelera de música en Mar del Plata: qué hay este finde (jueves a domingo), "
    "todos los shows y entradas con link directo a la ticketera oficial."
)

ART_TZ = ZoneInfo("America/Argentina/Buenos_Aires")

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_OUT_DIR = ROOT / "site"
ASSETS_SRC = ROOT / "site_assets"

# Source precedence and display tables live in lib/sources.py so that adding a
# source does not touch this module; they are re-exported by the import above.

# The site only publishes what a visitor can still plan around. A date more
# than a year out is not a season announcement but bad data (a 2029 typo, a
# far-future import), so it never reaches the agenda; data/ stays untouched.
HORIZON_MONTHS = 12

WEEKDAY_ABBR = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")

# Values that carry no price information; they must not shadow a real price.
PRICE_PLACEHOLDERS = {
    "comprar",
    "comprar entradas",
    "ver",
    "ver entradas",
    "entradas",
    "más info",
    "mas info",
}

WINDOWS = ("weekend", "7days", "all")
MAX_CARD_DATES = 3

# Featured board: a small, deterministic editorial selection. Candidates must
# start within this horizon and clear the strict Destacados gate; at most two
# cards per venue keep the strip varied.
FEATURED_LIMIT = 12
FEATURED_HORIZON_DAYS = 10

# The agenda's "Mes ▾" menu lists only the first months with events: past a
# handful the picker stops being faster than scrolling the agenda.
MONTH_NAV_LIMIT = 6

# Intent rails: a taste of the agenda under the hero. A rail is capped so it
# never turns into a second agenda, and a rail thinner than a row of cards is
# not worth the space.
RAIL_LIMIT = 12
# The season's big shows are a ranking worth browsing: four screens of cards.
GRANDES_LIMIT = 24
RAIL_MIN_EVENTS = 3

# "Grandes shows": a big venue, or a show relevant enough to stand with them.
BIG_RELEVANCE = 40


# ---------------------------------------------------------------------------
# Dates and windows
# ---------------------------------------------------------------------------


def today_in_art(now: datetime | None = None) -> date:
    """Current date in Mar del Plata (America/Argentina/Buenos_Aires)."""
    return (now or datetime.now(ART_TZ)).astimezone(ART_TZ).date()


def weekend_window(today: date) -> tuple[date, date]:
    """Thu..Sun window for "Este finde".

    Monday to Wednesday: next Thursday..Sunday. Thursday onwards: today..Sunday.
    Always clipped to >= today by construction.
    """
    weekday = today.weekday()  # Monday == 0
    if weekday >= 3:  # Thu, Fri, Sat, Sun: today through this week's Sunday
        start = today
        end = today + timedelta(days=6 - weekday)
    else:  # Mon, Tue, Wed: next Thursday through Sunday
        start = today + timedelta(days=3 - weekday)
        end = start + timedelta(days=3)
    return start, end


def next_weekend_window(today: date) -> tuple[date, date]:
    """The weekend after the one returned by weekend_window.

    `weekend_window` clips Sunday to that single day (the rest of the weekend
    is already past), so adding seven days would leave Saturday out. The next
    weekend from a Sunday is the following Saturday and Sunday.
    """
    if today.weekday() == 6:  # Sunday
        start = today + timedelta(days=6)
        return start, start + timedelta(days=1)
    start, end = weekend_window(today)
    return start + timedelta(days=7), end + timedelta(days=7)


def window_bounds(window: str, today: date) -> tuple[date | None, date | None]:
    """Bounds for a filter window; None means unbounded."""
    if window == "weekend":
        return weekend_window(today)
    if window == "7days":
        return today, today + timedelta(days=6)
    if window == "all":
        return None, None
    raise ValueError(f"unknown window: {window!r}")


def event_dates(event: dict) -> list[str]:
    """Known session dates; falls back to the start date when none are known."""
    dates = event.get("occurrences") or ([event["date_start"]] if event.get("date_start") else [])
    return sorted(d for d in dates if d)


def upcoming_dates(event: dict, today: date) -> list[str]:
    """Session dates on or after today (ISO strings sort lexicographically)."""
    return [d for d in event_dates(event) if d >= today.isoformat()]


def add_months(day: date, months: int) -> date:
    """Shift a date by whole months, clamping to the last day of the target month."""
    index = day.month - 1 + months
    year = day.year + index // 12
    month = index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def horizon_bounds(today: date) -> tuple[date, date]:
    """±12 months around the build date, both ends inclusive."""
    return add_months(today, -HORIZON_MONTHS), add_months(today, HORIZON_MONTHS)


def in_build_horizon(dates: list[str], today: date) -> bool:
    """True when at least one occurrence falls inside the build horizon.

    Multi-date events are judged by their occurrences: one date in range keeps
    the event. An event with no known date has nothing to place on the agenda
    and never qualifies.
    """
    start, end = horizon_bounds(today)
    return any(start.isoformat() <= value <= end.isoformat() for value in dates)


def matches_window(dates: list[str], window: str, today: date) -> bool:
    """True when any of the (upcoming) ISO dates falls inside the window."""
    start, end = window_bounds(window, today)
    for raw in dates:
        current = date.fromisoformat(raw)
        if start is not None and current < start:
            continue
        if end is not None and current > end:
            continue
        return True
    return False


def format_date_short(iso: str) -> str:
    """'2026-10-15' -> 'Jue 15/10'."""
    parsed = date.fromisoformat(iso)
    return f"{WEEKDAY_ABBR[parsed.weekday()]} {parsed.day:02d}/{parsed.month:02d}"


def format_when(dates: list[str], time: str | None) -> str:
    """'Jue 15/10 · 21:00' or 'Jue 15/10, Vie 16/10 · 21:00 · +2 fechas'."""
    label = ", ".join(format_date_short(d) for d in dates[:MAX_CARD_DATES])
    extra = len(dates) - MAX_CARD_DATES
    if time:
        label += f" · {time}"
    if extra > 0:
        label += f" · +{extra} fechas"
    return label




def format_updated(last_run: dict) -> str | None:
    """Footer timestamp in Mar del Plata local time."""
    raw = (last_run or {}).get("finished_at")
    if not raw:
        return None
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    local = parsed.astimezone(ART_TZ)
    return local.strftime("%d/%m/%Y %H:%M")


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


def is_usable(value) -> bool:
    """False for empty values and for price placeholders with no information."""
    if value is None or value == "" or value == []:
        return False
    if isinstance(value, str) and value.strip().casefold() in PRICE_PLACEHOLDERS:
        return False
    return True


# The venue's own site comes from the municipal panel and is republished from
# the snapshot, so a stale value is re-validated here before it becomes a
# "Sala" link. The rule is shared with the collector (lib/site_urls.py), so
# both ends accept and reject exactly the same values.


# Pages that list many events, or expose raw data, instead of one ficha. The
# municipal agenda is paginated by date, so a recorded page keeps moving as
# events pass: linking it as "Fuente" sends the reader to a page that no
# longer carries the event. Ticketeras publish a JSON endpoint, not a page.
LISTING_URL_PATTERNS = (
    "resultados-eventos.asp",
    "/obtener_eventos",
    "api.venti.live",
    "/colonprogramacion",
)

# Each marker is a substring of the URL without its query string or fragment:
# a host ("api.venti.live") or a path ("resultados-eventos.asp"). A marker that
# ends on a path boundary is recorded with the trailing slash or without it, and
# the path may put a query string or a fragment right after it, so the slash is
# not part of the comparison: trimming it here makes every entry -- including
# one added later and written with the slash -- reject all of those spellings.
_LISTING_MARKERS = tuple(marker.rstrip("/") for marker in LISTING_URL_PATTERNS)

# The one listing that still opens the events it sources: Colón publishes the
# whole temporada on a single page, not paginated by date. The exception is
# exact host+path, so every other /colonprogramacion URL stays a listing.
COLON_PROGRAM_HOST = "mardelplata.gob.ar"
COLON_PROGRAM_PATH = "/colonprogramacion"

# A story is not a ficha: it lives 24 hours and then reads "story unavailable",
# whatever the club meant to publish. A post permalink does open the event -- the
# club announces each show there -- and what keeps a restricted post out of the
# "Fuente" link is the verdict `verify/social.py` records, not the URL shape.

def _listing_target(parsed) -> str:
    """The URL without its query string or fragment, as host+path.

    The markers name a host or a path, never a query parameter, so a ficha that
    merely carries the marker in its query -- a redirect or ref parameter, for
    example -- stays an event page instead of losing its "Fuente" link.
    """
    return parsed.netloc + parsed.path


def _is_colon_program_page(parsed) -> bool:
    """True only for https://www.mardelplata.gob.ar/colonprogramacion."""
    host = parsed.netloc.lower().removeprefix("www.")
    if host != COLON_PROGRAM_HOST or parsed.query:
        return False
    return parsed.path.rstrip("/") == COLON_PROGRAM_PATH


def is_event_page(url) -> bool:
    """True when the URL opens one event, not a listing, an API or a site root."""
    if not isinstance(url, str) or not is_usable(url):
        return False
    parsed = urlparse(url)
    # A clickable source is a web page; ftp:// never opens the event.
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc:
        return False
    # A root with a query string ("https://host/?p=1") is still a site root.
    if not parsed.path.strip("/"):
        return False
    if is_social_story(parsed.geturl()):
        return False
    if _is_colon_program_page(parsed):
        return True
    target = _listing_target(parsed)
    return not any(marker in target for marker in _LISTING_MARKERS)


def is_event_url(url: str | None) -> bool:
    """True when a ticket URL points at an event page, not a seller root.

    A bare host ("https://alpogo.com") is the ticketera homepage: showing it
    as "Sacar entrada" sends the visitor to a generic page, not to the show.
    """
    if not url:
        return False
    parsed = urlparse(url)
    if is_social_host(url):
        # A post is never the place where tickets are sold.
        return False
    return bool(parsed.netloc) and bool(parsed.path.strip("/"))


def linkable_source(url, verdicts: dict) -> bool:
    """True when `url` may be published as a row's "Fuente" link.

    On a social host only the account page is a page by itself; every other
    shape needs a verdict that a check opened it, so nothing unverified lands.
    """
    if not is_event_page(url):
        return False
    if is_social_host(url) and not is_social_account(url):
        return publishable_social(url or "", verdicts)
    return True


def _parse_amount(raw: str) -> float | None:
    """'12.000' / '12000' / '12.000,50' -> float (es-AR separators)."""
    cleaned = re.sub(r"[^\d.,]", "", raw or "")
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


def format_price(value) -> str | None:
    """12000 -> '$12.000'; 12500.5 -> '$12.500,50'; None -> None."""
    if value is None:
        return None
    number = round(float(value), 2)
    if number == int(number):
        return "$" + f"{int(number):,}".replace(",", ".")
    return "$" + f"{number:,.2f}".replace(",", "@").replace(".", ",").replace("@", ".")


def clean_price_text(text: str | None) -> str | None:
    """Reduce a raw price note to a short label, or None when it says nothing.

    '$12000, en venta en articket.com.ar' -> '$12.000'
    'Desde $14000; en venta en www.articket.com.ar' -> 'Desde $14.000'
    'Libre y gratuita' -> 'Gratis'
    'Comprar' -> None
    """
    if not text:
        return None
    stripped = text.strip()
    if stripped.casefold() in PRICE_PLACEHOLDERS:
        return None
    if re.search(r"\b(gratis|gratuit|libre)\b", stripped, re.IGNORECASE) and not re.search(r"\d", stripped):
        return "Gratis"
    match = re.search(r"(desde\s*)?\$\s*([\d.,]+)", stripped, re.IGNORECASE)
    if match:
        amount = _parse_amount(match.group(2))
        if amount is not None:
            qualifier = "Desde " if match.group(1) else ""
            return f"{qualifier}{format_price(amount)}"
    # No price found: keep the note but drop ticketer URLs.
    without_urls = re.sub(
        r"\s*(?:en\s+)?(?:venta\s+en\s+)?(?:https?://)?(?:www\.)?[a-z0-9.-]+\.(?:com|ar|live|com\.ar)\S*",
        "",
        stripped,
        flags=re.IGNORECASE,
    ).strip(" .,;")
    return without_urls or None


def price_label(event: dict) -> str | None:
    """'Gratis' | '$12.000' | 'Desde $14.000' | None.

    Only real prices live here. A note that names the sale channel
    ("en venta desde App. Bombo") is not a price; it belongs to `sale_name`.
    """
    if event["is_free"] or event["price_min"] == 0:
        return "Gratis"
    if event["price_min"] is not None:
        label = format_price(event["price_min"])
        cleaned = clean_price_text(event["price_text"])
        if cleaned and cleaned.casefold().startswith("desde"):
            label = f"Desde {label}"
        return label
    cleaned = clean_price_text(event["price_text"])
    if cleaned:
        low = cleaned.casefold()
        if low == "gratis" or low.startswith("$") or low.startswith("desde $"):
            return cleaned
    return None


# ---------------------------------------------------------------------------
# Venue registry and cluster merge
# ---------------------------------------------------------------------------


def normalize_key(value: str | None) -> str:
    """Case/accent/punctuation-insensitive key for venue matching."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def venue_index(registry: list[dict]) -> dict[str, dict]:
    """Normalized alias -> registry entry (name plus every alias)."""
    index: dict[str, dict] = {}
    for venue in registry:
        for alias in [venue.get("name", "")] + list(venue.get("aliases") or []):
            index[normalize_key(alias)] = venue
    return index


def resolve_venue(name: str | None, raw: str | None, index: dict[str, dict]) -> dict | None:
    """Registry entry for a display name or a 'Venue, Street 123' raw string."""
    candidates = [name or ""]
    if raw and "," in raw:
        candidates.append(raw.split(",", 1)[0])
    for candidate in candidates:
        venue = index.get(normalize_key(candidate))
        if venue:
            return venue
    return None


def venue_address(venue: dict | None, members: list[dict]) -> str | None:
    """Registry address first; municipal venue_raw carries one too."""
    if venue and venue.get("address"):
        return venue["address"]
    for member in members:
        if member.get("source") != "municipal":
            continue
        parts = (member.get("venue_raw") or "").split(",")
        if len(parts) >= 2:
            candidate = parts[1].strip()
            if candidate and candidate.casefold() not in {"mar del plata", "buenos aires"}:
                return candidate
    return None


def event_ref(event: dict) -> str:
    """Stable source reference, same shape dedupe uses ('municipal:49411')."""
    return f"{event.get('source')}:{event.get('source_event_id')}"


def pick_field(members: list[dict], field: str):
    """First usable value in source priority order (sellers before municipal)."""
    for source in SOURCE_ORDER:
        for member in members:
            if member.get("source") == source and is_usable(member.get(field)):
                return member[field]
    return None


def _host_matches(host: str, domains) -> bool:
    """True when `host` is one of `domains` or a subdomain of one."""
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _is_pointer_host(url: str) -> bool:
    host = ticket_host(url) or ""
    return _host_matches(host, POINTER_TICKET_HOSTS)


def _page_rank(page: str | None) -> int:
    """Position of a publisher in source priority; unknown pages come last."""
    return SOURCE_ORDER.index(page) if page in SOURCE_ORDER else len(SOURCE_ORDER)


def _source_rank(member: dict) -> int:
    return _page_rank(member.get("source"))


def pick_source_member(
    members: list[dict], ticket_member: dict | None = None, verdicts: dict | None = None
) -> dict | None:
    """Best member that can be linked as an event page.

    The member behind the chosen ticket goes first, so that "Fuente" and
    "Comprar" agree. Then priority order. A listing page, an API endpoint or a
    site root never qualifies: better an unlinked source name than a link that
    opens nothing. A competitor agenda never qualifies, whatever it links.
    """
    ordered = [
        member
        for member in [ticket_member, *sorted(members, key=_source_rank)]
        if member and member.get("source") not in AGGREGATOR_SOURCES
    ]
    for member in ordered:
        if member and linkable_source(member.get("raw_url"), verdicts or {}):
            return member
    for member in ordered:
        if member and linkable_source(member.get("ticket_url"), verdicts or {}):
            return member
    return None


def pick_ticket_info(members: list[dict]) -> tuple[str | None, str | None, dict | None]:
    """Best buy link, its seller and the member it came from.

    An event deep link always beats a seller homepage, even when the homepage
    comes from a higher-priority source. A homepage is never used as the CTA:
    it is only a hint of where the tickets are sold.
    """
    ranked = sorted(members, key=_source_rank)
    homepage = None
    for member in ranked:
        url = member.get("ticket_url")
        if not is_usable(url) or _is_pointer_host(url):
            continue
        if is_event_url(url):
            host_seller = seller_from_url(url)
            member_seller = member.get("seller") if is_usable(member.get("seller")) else None
            return url, host_seller or member_seller, member
        if homepage is None:
            homepage = member
    if homepage is not None:
        seller = homepage.get("seller") or seller_from_url(homepage.get("ticket_url"))
        if is_usable(seller):
            return None, seller, homepage
    for member in ranked:
        if member.get("source") in POINTER_SOURCES:
            continue
        seller = member.get("seller")
        if is_usable(seller) and seller.strip().casefold() not in POINTER_SELLER_NAMES:
            return None, seller, member
    return None, None, None


def primary_source_label(host: str) -> str:
    """The primary listing's name; a host outside the map prints as its host."""
    for domain, label in PRIMARY_SOURCE_LABELS.items():
        if _host_matches(host, (domain,)):
            return label
    return host


def primary_source(members: list[dict], verdicts: dict) -> tuple[str | None, str | None]:
    """(url, label) of the upstream listing a competitor's ficha points at.

    Qué Hacemos stores the primary page in `raw_url`; the other competitors
    store their own ficha, which is not a primary source. The page is only
    linked for an event with no other route to it, never read, and the
    competitor that revealed it is never named (S3b).
    """
    for member in sorted(members, key=_source_rank):
        if member.get("source") not in AGGREGATOR_SOURCES:
            continue
        url = member.get("raw_url")
        if not linkable_source(url, verdicts):
            continue
        host = ticket_host(url) or ""
        if _is_pointer_host(url) or _host_matches(host, AGGREGATOR_HOSTS):
            continue
        return url, primary_source_label(host)
    return None, None


def slugify(value: str) -> str:
    slug = normalize_key(value).replace(" ", "-")
    return slug[:70] or "evento"


def _merged_is_free(members: list[dict]) -> bool | None:
    """Paid wins over a stray free flag.

    One source mislabeling a show as free must not hide the price every other
    source publishes. A positive `price_min` anywhere means the event is on
    sale; only when nobody has a price does the free/paid flags decide.
    """
    for member in members:
        price = member.get("price_min")
        if is_usable(price) and price > 0:
            return False
    flags = [member.get("is_free") for member in members if member.get("is_free") is not None]
    if True in flags:
        return True
    if flags:
        return False
    return None


def _duplicate_title_key(event: dict) -> str:
    """Space-insensitive key of the title the visitor actually sees.

    'An Espil' and 'AnEspil' are one row; the internal title of a merged
    cluster can be longer ("AN ESPIL EN CLUB TRI"), so the display title is
    the only fair comparison.
    """
    title = event.get("display_title") or event["title"]
    return normalize_key(title).replace(" ", "")


# ---------------------------------------------------------------------------
# Show type (S4/L6): one of five site types, or none when the data can't say.
# ---------------------------------------------------------------------------

TYPE_LABELS = (
    ("musica", "Música"),
    ("teatro", "Teatro"),
    ("humor", "Humor"),
    ("danza", "Danza"),
    ("infantil", "Infantil"),
)
NON_MUSIC_TYPES = {"teatro", "humor", "danza", "infantil"}
# Title keywords, checked in this order: the most specific family wins
# ("obra para niños" is infantil, not teatro). Whole words over normalize_key,
# so "Improvisación" is not humor and "Familiaridad" is not infantil.
TYPE_KEYWORDS = (
    (
        "infantil",
        re.compile(
            r"\b(?:infantil|ninos|ninas|chicos|peques|familia|familiar|titeres|papa noel)\b"
        ),
    ),
    ("humor", re.compile(r"\b(?:stand up|standup|humor|humorista|comedia|impro)\b")),
    ("danza", re.compile(r"\b(?:danza|ballet|baile)\b")),
    (
        "teatro",
        re.compile(r"\b(?:obra|teatro|musical|monologo|unipersonal)\b"),
    ),
)
# Raw source category (L6): Ticketek's category.parent, the municipal agenda
# section and the Cual Pinta chip. Text outside this map means no type; a
# category is never a guess. Keys are normalize_key() of the source text.
CATEGORY_TYPES = {
    "musica": "musica",
    "festivales": "musica",
    "recital": "musica",
    "sesion de dj": "musica",
    "concierto clasico": "musica",
    "rave": "musica",
    "teatro": "teatro",
}


def show_type(event: dict) -> str | None:
    """One of `TYPE_LABELS`' ids for the event, or None when it can't be told.

    L6 order: the title first (it names the show itself), then the raw source
    category, then no type at all. The agenda hides untyped rows only when a
    visitor picks a type, so the fallback never invents a classification.
    """
    titles = f"{event.get('display_title') or ''} {event.get('title') or ''}"
    key = normalize_key(titles)
    for kind, pattern in TYPE_KEYWORDS:
        if pattern.search(key):
            return kind
    return CATEGORY_TYPES.get(normalize_key(event.get("category")))


def type_options(events: list[dict]) -> list[tuple[str, str, int]]:
    """Catalog types with their event count, in the fixed L6 label order.

    A type with no events is left out: the picker never offers a dead end.
    """
    counts: dict[str, int] = {}
    for event in events:
        kind = event.get("type")
        if kind:
            counts[kind] = counts.get(kind, 0) + 1
    return [
        (label, kind, counts[kind])
        for kind, label in TYPE_LABELS
        if counts.get(kind)
    ]


# The operating night ends at 06:00: a function that starts before it belongs
# to the previous night, so "31/12 · 20:00" and "1/1 · 01:00" are one show
# (S2 class A). `lib.dedupe.night_date` owns the rule for the pipeline, and the
# site build stays standard-library only (`import build_site` survives
# `python -S`, while lib/dedupe loads the fuzzy matcher), so `operating_night`
# is the site's reading of that rule; TestOneNightIsOneDate pins the two
# together.
NIGHT_END_MINUTES = 6 * 60


def operating_night(day: date, time: str | None) -> date:
    """The night a function starts on, from its date and start time.

    An unknown time stays on its own date: the row cannot say which night it
    is, so it is not moved on a guess.
    """
    if not time or ":" not in time:
        return day
    hour, _, minute = time.partition(":")
    try:
        minutes = int(hour) * 60 + int(minute)
    except ValueError:
        return day
    return day - timedelta(days=1) if minutes < NIGHT_END_MINUTES else day


def _same_function(
    first: tuple[str, str | None, str], second: tuple[str, str | None, str]
) -> bool:
    """Whether two published sessions can name the same function's night.

    Mirrors `lib.dedupe._nights_match` for single-session rows: the same
    operating night, and one night apart when a start before 06:00 explains
    the offset — across pages only, because one page writes its own calendar
    consistently, so its two late functions are two functions.
    """
    day_a, time_a, page_a = first
    day_b, time_b, page_b = second
    first_day = date.fromisoformat(day_a)
    second_day = date.fromisoformat(day_b)
    night_a = operating_night(first_day, time_a)
    night_b = operating_night(second_day, time_b)
    if night_a == night_b:
        return True
    if page_a == page_b:
        return False
    crosses = night_a != first_day or night_b != second_day
    if not crosses:
        return False
    return abs((night_a - night_b).days) == 1


def one_date_per_night(
    sessions: list[tuple[str, str | None, str]], shown_time: str | None
) -> list[str]:
    """One calendar date per operating night among a row's merged sessions.

    Sources disagree across midnight about one function: Cual Pinta writes
    "31/12 · 20:00" and Bombo "1/1 · 01:00". Keeping both dates made a single
    show say "+1 fecha", and pairing the earliest date with the shown time
    read as the wrong night ("Jue 31 · 01:00"). Sessions naming one night
    (`_same_function`, the rule the pipeline joined them with) collapse to the
    date of the publisher that owns the shown time, so date and time always
    come from the same page. Different nights are different functions and keep
    every date.

    `sessions` are (date, time, page) as the page published them; `page` tells
    the night rule which dates come from one calendar, and the caller has
    already dropped past dates.
    """
    groups: list[list[tuple[str, str | None, str]]] = []
    for session in sessions:
        joined = [
            group for group in groups
            if any(_same_function(session, other) for other in group)
        ]
        if not joined:
            groups.append([session])
            continue
        head = joined[0]
        head.append(session)
        # The night match is not transitive (one night of tolerance explains a
        # crossing start), so a session touching two groups joins them.
        for extra in joined[1:]:
            head.extend(extra)
            groups.remove(extra)
    return sorted(
        {
            min(
                group,
                key=lambda session: (
                    session[1] != shown_time,
                    _page_rank(session[2]),
                    session[0],
                ),
            )[0]
            for group in groups
        }
    )


def merge_members(
    members: list[dict],
    index: dict[str, dict],
    today: date,
    venue_hint: str | None = None,
    verdicts: dict | None = None,
) -> dict:
    """Merge cluster members (or a single event) into one site event."""
    shown_time = pick_field(members, "time")
    sessions = [
        (day, member.get("time"), member.get("source") or "")
        for member in members
        for day in upcoming_dates(member, today)
    ]
    dates = one_date_per_night(sessions, shown_time)
    resolved = resolve_venue(venue_hint or "", "", index)
    if resolved is None:
        for source in SOURCE_ORDER:
            for member in members:
                if member.get("source") != source:
                    continue
                resolved = resolve_venue(member.get("venue_name"), member.get("venue_raw"), index)
                if resolved:
                    break
            if resolved:
                break
    venue_name = (resolved or {}).get("name") or venue_hint or members[0].get("venue_name") or "Mar del Plata"
    venue_id = (resolved or {}).get("id") or slugify(venue_name)
    ticket_url, seller, ticket_member = pick_ticket_info(members)
    source_member = pick_source_member(members, ticket_member, verdicts)
    source_url = None
    if source_member:
        for field in ("raw_url", "ticket_url"):
            candidate = source_member.get(field)
            if linkable_source(candidate, verdicts or {}):
                source_url = candidate
                break
    # S3b: only an event with no other route to the show links the primary
    # listing a competitor's ficha points at.
    primary_url = primary_label = None
    if not ticket_url and not source_url:
        primary_url, primary_label = primary_source(members, verdicts or {})
    event = {
        "title": pick_field(members, "title") or venue_name,
        "venue_id": venue_id,
        "venue_name": venue_name,
        # Unknown and untiered venues count as small: only a curated tier
        # makes a venue big.
        "venue_tier": (resolved or {}).get("tier") or "chica",
        "address": venue_address(resolved, members),
        "dates": dates,
        "time": shown_time,
        "is_free": _merged_is_free(members),
        "price_min": pick_field(members, "price_min"),
        "price_text": pick_field(members, "price_text"),
        "ticket_url": ticket_url,
        "seller": seller,
        "image_url": pick_field(members, "image_url"),
        # The venue's own site (municipal panels) never becomes the Fuente
        # link: it is rendered as its own detail line.
        "venue_url": pick_field(members, "venue_url"),
        "sources": sorted({member.get("source", "") for member in members}),
        "source_name": (source_member or {}).get("source"),
        "source_url": source_url,
        "primary_url": primary_url,
        "primary_label": primary_label,
        "category": pick_field(members, "category"),
    }
    event["price_label"] = price_label(event)
    event["display_title"] = choose_display_title(members, event["title"])
    event["type"] = show_type(event)
    event["slug"] = f"{slugify(event['title'])}-{dates[0]}" if dates else slugify(event["title"])
    return event


def _same_site_event(left: dict, right: dict) -> bool:
    """Exact duplicate guard: same venue + normalized title + shared date."""
    if left["venue_id"] != right["venue_id"]:
        return False
    if _duplicate_title_key(left) != _duplicate_title_key(right):
        return False
    return bool(set(left["dates"]) & set(right["dates"]))


def merge_site_duplicates(left: dict, right: dict) -> dict:
    """Merge two exact duplicate site rows, filling gaps from either side."""
    merged = dict(left)
    merged["sources"] = sorted(set(left.get("sources") or []) | set(right.get("sources") or []))
    merged["is_free"] = bool(left.get("is_free") or right.get("is_free"))
    if not is_usable(merged.get("ticket_url")) and is_usable(right.get("ticket_url")):
        for field in ("ticket_url", "seller", "source_name", "source_url"):
            if is_usable(right.get(field)):
                merged[field] = right[field]
    elif not is_usable(merged.get("ticket_url")):
        for field in ("seller", "source_name", "source_url"):
            if not is_usable(merged.get(field)) and is_usable(right.get(field)):
                merged[field] = right[field]
    for field in ("time", "price_min", "price_text", "image_url", "address", "venue_url", "category"):
        if not is_usable(merged.get(field)) and is_usable(right.get(field)):
            merged[field] = right[field]
    # Each row already keeps one date per night; the union could still bring
    # back two dates of one night when the rows disagree across midnight, so
    # the night rule applies here too, each row being its own calendar.
    merged["dates"] = one_date_per_night(
        [
            (day, row.get("time"), side)
            for side, row in (("a", left), ("b", right))
            for day in row["dates"]
        ],
        merged.get("time"),
    )
    merged["price_label"] = price_label(merged)
    merged["type"] = show_type(merged)
    merged["slug"] = f"{slugify(merged['title'])}-{merged['dates'][0]}"
    return merged


def collapse_exact_duplicates(events: list[dict]) -> list[dict]:
    """Last line of defense: never render the same event twice.

    Dedupe already clusters fuzzy/slug matches. This guard only merges rows
    that still share the same canonical venue, normalized title and at least
    one date after that pass.
    """
    buckets: dict[tuple[str, str], list[dict]] = {}
    for event in events:
        buckets.setdefault((event["venue_id"], _duplicate_title_key(event)), []).append(event)
    collapsed: list[dict] = []
    for bucket in buckets.values():
        merged: list[dict] = []
        for event in bucket:
            for index, existing in enumerate(merged):
                if _same_site_event(existing, event):
                    merged[index] = merge_site_duplicates(existing, event)
                    break
            else:
                merged.append(event)
        collapsed.extend(merged)
    return collapsed


def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def collect_site_events(data_dir: Path, today: date) -> tuple[list[dict], list[dict], dict]:
    """Build the upcoming catalog: clusters merged, singles kept, past dropped."""
    normalized = load_json(data_dir / "events_normalized.json")
    deduped = load_json(data_dir / "events_deduped.json")
    registry = load_json(data_dir / "venues.json").get("venues", [])
    last_run_path = data_dir / "last_run.json"
    last_run = load_json(last_run_path) if last_run_path.exists() else {}

    index = venue_index(registry)
    clustered = {event_ref(member) for cluster in deduped.get("clusters", []) for member in cluster["events"]}
    # What the browser check recorded about each post: the only evidence that
    # lets a post be a "Fuente" link.
    checks_path = data_dir / "social_post_checks.json"
    verdicts = verdict_map(load_json(checks_path) if checks_path.exists() else None)

    events = [
        merge_members(cluster["events"], index, today, cluster.get("venue_name"), verdicts)
        for cluster in deduped.get("clusters", [])
    ]
    events += [
        merge_members([event], index, today, None, verdicts)
        for event in normalized
        if event_ref(event) not in clustered
    ]

    events = [
        event
        for event in events
        if event["dates"] and in_build_horizon(event["dates"], today)
    ]
    events = collapse_exact_duplicates(events)
    events.sort(key=lambda event: (event["dates"][0], event["time"] or "99:99", event["title"].casefold()))
    seen: dict[str, int] = {}
    for event in events:
        base = event["slug"]
        count = seen.get(base, 0)
        seen[base] = count + 1
        if count:
            event["slug"] = f"{base}-{count + 1}"
    annotate_runs(events)
    return events, registry, last_run


def show_key(event: dict) -> tuple[str, str]:
    """One show = one venue and one visible title, whatever its dates."""
    return event["venue_id"], _duplicate_title_key(event)


def annotate_runs(events: list[dict]) -> None:
    """Give every row the dates of its whole run in `run_dates`.

    Some sources publish each function of a show as its own event, so one
    show becomes several rows that share no date. The agenda keeps each
    function on its day; the run lets relevance and the cards see the show.
    """
    runs: dict[tuple[str, str], set[str]] = {}
    for event in events:
        runs.setdefault(show_key(event), set()).update(event["dates"])
    for event in events:
        event["run_dates"] = sorted(runs[show_key(event)])


def run_dates(event: dict) -> list[str]:
    """The dates of the event's whole run, or its own when not annotated."""
    return event.get("run_dates") or event["dates"]


def one_per_show(events: list[dict], taken: set | None = None) -> list[dict]:
    """One row per show (S1), at the show's first place in `events`.

    The row standing for the show is its next function among `events`, never
    the one that ranked best: a later function can rank higher (more sources,
    another price), and the card must still show the next date.
    """
    next_function: dict[tuple[str, str], dict] = {}
    for event in events:
        key = show_key(event)
        current = next_function.get(key)
        if current is None or primary_date(event) < primary_date(current):
            next_function[key] = event
    seen = set(taken or ())
    kept: list[dict] = []
    for event in events:
        key = show_key(event)
        if key in seen:
            continue
        seen.add(key)
        kept.append(next_function[key])
    return kept


def later_dates(event: dict) -> int:
    """How many dates of the show's run come after the card's date."""
    primary = primary_date(event)
    return sum(1 for day in run_dates(event) if day > primary)


def more_dates_label(event: dict) -> str | None:
    """"+N fechas" for a card whose show plays again later, else None."""
    extra = later_dates(event)
    return f"+{plural(extra, 'fecha', 'fechas')}" if extra else None



# Titles from the ticketeras arrive in shouty, date-stamped shapes
# ("SANTO PECADO EN ABBEY ROAD 16-10"). The data stays untouched; the display
# title prefers a member title that is already well cased and strips the date.
DATE_SUFFIX_RE = re.compile(r"[,\s-]*\b\d{1,2}[-/]\d{1,2}\b\s*$")
SPANISH_DATE_PHRASE_RE = re.compile(
    r"\b\d{1,2}\s*(?:de\s+)?"
    r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)"
    r"(?:\s*(?:de\s+)?\d{2,4})?\b",
    re.IGNORECASE,
)
WEEKDAY_PREFIX_RE = re.compile(
    r"^\s*(?:lun|mar|mi[eé]|jue|vie|s[áa]b|dom)[a-záéíóú]*\.?\s+\d{1,2}[-/]\d{1,2}\s+",
    re.IGNORECASE,
)
SMALL_WORDS = {
    "a", "al", "and", "con", "de", "del", "el", "en", "la", "las", "lo", "los",
    "o", "of", "para", "por", "the", "u", "vs", "y",
}
KEEP_CAPS = {"dj", "vj", "mc", "ii", "iii", "iv", "led", "mdp", "tv", "uv"}


def clean_title(text: str | None) -> str:
    """Drop a leading weekday+date, a Spanish date phrase and a trailing date."""
    value = WEEKDAY_PREFIX_RE.sub("", text or "")
    value = SPANISH_DATE_PHRASE_RE.sub("", value)
    value = DATE_SUFFIX_RE.sub("", value)
    return " ".join(value.split()).strip(" ,")


def looks_clean(text: str) -> bool:
    """True when the title is not shouted and carries no embedded date."""
    return any(char.islower() for char in text) and not re.search(r"\b\d{1,2}[-/]\d{1,2}\b", text)


def title_case(text: str) -> str:
    """'THE BEATLES SINFONICO' -> 'The Beatles Sinfonico'.

    Only all-caps words are rewritten, so a word that already mixes cases
    ("McCartney", "iPhone") survives the pass instead of being lowercased.
    """
    words = []
    for position, word in enumerate(text.split()):
        lowered = word.lower()
        if lowered in KEEP_CAPS:
            words.append(word.upper())
        elif position > 0 and lowered in SMALL_WORDS:
            words.append(lowered)
        elif _is_mixed_case(word):
            words.append(word)
        else:
            words.append(_capitalize_word(word))
    return " ".join(words)


def _is_mixed_case(word: str) -> bool:
    """True when the word carries both an uppercase and a lowercase letter."""
    return any(char.islower() for char in word) and any(char.isupper() for char in word)


def _capitalize_word(word: str) -> str:
    """Uppercase the first letter, left punctuation aside: '‘NORMA' -> '‘Norma'."""
    for index, char in enumerate(word):
        if char.isalpha():
            return word[:index] + char.upper() + word[index + 1:].lower()
    return word


def choose_display_title(members: list[dict], fallback: str) -> str:
    """Prefer a well-cased member title (seller order), else fix the fallback."""
    ranked = sorted(
        members,
        key=lambda member: SOURCE_ORDER.index(member["source"]) if member.get("source") in SOURCE_ORDER else len(SOURCE_ORDER),
    )
    candidates = [clean_title(member.get("title")) for member in ranked]
    candidates = [candidate for candidate in candidates if candidate]
    for candidate in candidates:
        if looks_clean(candidate):
            return candidate
    if candidates:
        return title_case(candidates[0])
    return clean_title(fallback) or fallback


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

MONTHS_ES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
WEEKDAY_FULL = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
THUMB_VARIANTS = 4


def primary_date(event: dict) -> str:
    """The date a row sits under: the first upcoming occurrence."""
    return event["dates"][0]


def in_weekend(iso: str, today: date) -> bool:
    start, end = weekend_window(today)
    return start <= date.fromisoformat(iso) <= end


def format_day_long(iso: str) -> str:
    """'2026-10-23' -> 'Viernes 23 de octubre'."""
    parsed = date.fromisoformat(iso)
    return f"{WEEKDAY_FULL[parsed.weekday()]} {parsed.day} de {MONTHS_ES[parsed.month - 1]}"


def format_month_year(day: date) -> str:
    """'Octubre 2026'."""
    return f"{MONTHS_ES[day.month - 1].capitalize()} {day.year}"


def month_counts(events: list[dict]) -> dict[str, int]:
    """Events per month, keyed by the month of the row's primary date."""
    counts: dict[str, int] = {}
    for event in events:
        key = primary_date(event)[:7]
        counts[key] = counts.get(key, 0) + 1
    return counts


def format_month_tab(key: str, today: date) -> str:
    """'Noviembre' for the current year, 'Enero 2027' otherwise."""
    year_text, month_text = key.split("-")
    year, month = int(year_text), int(month_text)
    label = MONTHS_ES[month - 1].capitalize()
    return label if year == today.year else f"{label} {year}"


def format_weekend_kicker(today: date) -> str:
    """'Jueves 22 — Domingo 25 · Octubre 2026' (single day collapses)."""
    start, end = weekend_window(today)
    month = format_month_year(start)
    if start == end:
        return f"{WEEKDAY_FULL[start.weekday()]} {start.day} · {month}"
    return f"{WEEKDAY_FULL[start.weekday()]} {start.day} — {WEEKDAY_FULL[end.weekday()]} {end.day} · {month}"


def thumb_variant(seed: str) -> int:
    """Stable 0..3 bucket so typographic thumbnails vary by venue."""
    return sum(ord(char) for char in (seed or "")) % THUMB_VARIANTS


def maps_url(address: str) -> str:
    return "https://www.google.com/maps/search/?api=1&query=" + quote(f"{address}, Mar del Plata, Argentina")


def search_blob(event: dict) -> str:
    """Normalized haystack for the client-side search box."""
    parts = [event.get("title") or "", event.get("venue_name") or "", event.get("address") or ""]
    return normalize_key(" ".join(parts))


def price_parts(event: dict) -> tuple[str, str] | None:
    """('$20.000', 'desde') / ('Gratis', '') / None."""
    label = event.get("price_label")
    if not label:
        return None
    if label == "Gratis":
        return ("Gratis", "")
    if label.startswith("Desde "):
        return (label[len("Desde "):], "desde")
    return (label, "entrada")


def sale_name(event: dict) -> str | None:
    """Where the ticket is sold when there is no event deep link.

    Prefers the seller the pipeline already detected, then the ticket host,
    then a note in the price text ("en puerta", "boletería").
    """
    seller = event.get("seller")
    if is_usable(seller):
        if str(seller).casefold() in {"boletería", "boleteria"}:
            return "Boletería"
        return str(seller)
    host = ticket_host(event.get("ticket_url"))
    if host:
        return host
    note = clean_price_text(event.get("price_text"))
    if note:
        low = note.casefold()
        if "boleter" in low:
            return "Boletería"
        if "en puerta" in low:
            return "En puerta"
    return None


def sale_label(event: dict) -> str | None:
    """User-facing sale hint: 'Venta en Bombo', 'En boletería', 'En puerta'."""
    name = sale_name(event)
    if not name:
        return None
    if name == "Boletería":
        return "En boletería"
    if name == "En puerta":
        return "En puerta"
    return f"Venta en {name}"


NO_PRICE_LABEL = "Sin info de precio"


def price_note(event: dict) -> str | None:
    """The small line under an unknown price that opens the ticket page.

    'Ver precio' says where the price lives without claiming one: «en Bombo»,
    «en boletería». S2: «en puerta» only when the source's price text says so.
    """
    name = sale_name(event)
    if not name:
        return None
    if name.casefold() == "en puerta":
        return "en puerta"
    if name.casefold() in {"boletería", "boleteria"}:
        return "en boletería"
    return f"en {name}"


def group_by_date(events: list[dict]) -> list[tuple[str, list[dict]]]:
    """Date -> events, ordered by date (events keep their date/time order)."""
    groups: dict[str, list[dict]] = {}
    for event in events:
        groups.setdefault(primary_date(event), []).append(event)
    return sorted(groups.items())


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def plural(count: int, singular: str, plural_form: str) -> str:
    return f"{count} {singular if count == 1 else plural_form}"


# Inline magnifier for the header and the drawer search: no icon font, no
# external request.
SEARCH_ICON = (
    '<svg class="search__icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">'
    '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></g>'
    "</svg>"
)


def render_header(rails: list[dict]) -> str:
    """Sticky header: wave brand, section anchors and the search box.

    Grandes only appears when its rail rendered: an anchor to a section that
    is not on the page is a dead link. Gratis lives in the agenda chips (S6),
    never here.
    """
    wave = (
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        '<path d="M2 15c3-4 5 4 8 0s5 4 8 0" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round"/>'
        '<path d="M2 9c3-4 5 4 8 0s5 4 8 0" fill="none" stroke="currentColor" '
        'stroke-width="1.4" stroke-linecap="round" opacity=".6"/>'
        "</svg>"
    )
    rail_ids = {rail["id"] for rail in rails}
    nav_links = [
        '<a href="#agenda">Agenda</a>',
        # "Salas" opens the agenda's sala picker; the default anchor still
        # jumps to the trigger for keyboard and screen readers.
        '<a href="#sala-trigger" data-sala-link>Salas</a>',
    ]
    if "r-grandes" in rail_ids:
        # Plain anchors: the rails never hide, so there is nothing to clear.
        nav_links.append('<a href="#r-grandes">Grandes</a>')
    return (
        '<header class="topbar">'
        '<div class="topbar__in">'
        '<a class="brand" href="#top" aria-label="Cartelera MDP, inicio">'
        f'<span class="brand__mark" aria-hidden="true">{wave}</span>'
        '<span class="brand__name">Cartelera<s>.</s></span>'
        '<span class="brand__city">Mar del Plata</span>'
        "</a>"
        '<nav class="topnav" aria-label="Secciones">'
        f'{"".join(nav_links)}'
        "</nav>"
        '<label class="search">'
        f"{SEARCH_ICON}"
        '<input type="search" id="search" placeholder="Banda, sala o dirección" '
        'aria-label="Buscar por banda, sala o dirección. Atajo: barra" autocomplete="off">'
        '<kbd class="search__kbd" aria-hidden="true">/</kbd>'
        "</label>"
        "</div>"
        "</header>"
    )


def ticketera_count(events: list[dict]) -> int:
    """Distinct ticketeras selling at least one event in the catalog."""
    return len({event["seller"] for event in events if event.get("seller")})


def render_intro(events: list[dict], today: date, venue_count: int | None = None) -> str:
    venues = venue_count if venue_count is not None else len({event["venue_id"] for event in events})
    free = sum(1 for event in events if event["is_free"])
    weekend_start, weekend_end = weekend_window(today)
    weekend_count = sum(
        1 for event in events if weekend_start.isoformat() <= primary_date(event) <= weekend_end.isoformat()
    )
    next_start, next_end = next_weekend_window(today)
    next_count = sum(
        1 for event in events if next_start.isoformat() <= primary_date(event) <= next_end.isoformat()
    )
    has_weekend = weekend_count > 0
    if has_weekend:
        kicker = format_weekend_kicker(today)
        heading = "Qué hay este finde<br>en <em>Mar del Plata</em>"
    else:
        kicker = "Próximos eventos"
        heading = "Qué hay<br>en <em>Mar del Plata</em>"
    # S4: the intro keeps only shortcuts. Each one lands on the agenda with its
    # own filter already applied, so the visitor never gets a dead end.
    shortcuts = []
    if weekend_count:
        shortcuts.append(
            f'<a href="#agenda" data-shortcut="weekend">Este finde <em>{weekend_count}</em></a>'
        )
    if next_count:
        shortcuts.append(
            f'<a href="#agenda" data-shortcut="next-weekend">Próximo finde <em>{next_count}</em></a>'
        )
    if free:
        shortcuts.append(
            f'<a class="shortcuts__free" href="#agenda" data-shortcut="free">Gratis <em>{free}</em></a>'
        )
    shortcuts_html = ""
    if shortcuts:
        shortcuts_html = (
            '<nav class="shortcuts" aria-label="Atajos a la agenda">'
            '<span class="shortcuts__label">Ir directo</span>'
            f'{"".join(shortcuts)}'
            "</nav>"
        )
    return (
        '<section class="intro" id="top" aria-labelledby="page-title">'
        "<div>"
        f'<p class="kicker">{esc(kicker)}</p>'
        f'<h1 id="page-title">{heading}</h1>'
        "</div>"
        '<ul class="intro__stats">'
        f'<li><b>{len(events)}</b><span>shows</span></li>'
        f'<li><b>{venues}</b><span>salas</span></li>'
        f'<li><b>{free}</b><span>gratis</span></li>'
        f'<li><b>{ticketera_count(events)}</b><span>ticketeras</span></li>'
        "</ul>"
        f"{shortcuts_html}"
        "</section>"
    )


def render_day_nav(groups: list[tuple[str, list[dict]]], today: date) -> str:
    """Segmented "Cuándo" control: weekend, its days, next weekend, months, Todo."""
    start, end = weekend_window(today)
    weekend_dates = [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]
    next_start, next_end = next_weekend_window(today)
    next_dates = [(next_start + timedelta(days=offset)).isoformat() for offset in range((next_end - next_start).days + 1)]
    by_date = dict(groups)
    weekend_count = sum(len(by_date.get(iso, [])) for iso in weekend_dates)
    next_count = sum(len(by_date.get(iso, [])) for iso in next_dates)
    buttons: list[str] = []
    if weekend_count:
        buttons.append(
            f'<button type="button" class="day is-on" data-view="weekend" data-label="Este finde" '
            f'aria-pressed="true"><b>Finde</b><i>{weekend_count}</i></button>'
        )
    for iso in weekend_dates:
        day_events = by_date.get(iso)
        if not day_events:
            continue
        parsed = date.fromisoformat(iso)
        buttons.append(
            f'<button type="button" class="day" data-view="{iso}" aria-pressed="false" '
            f'data-label="{esc(format_day_short(iso))}">'
            f'<b>{WEEKDAY_ABBR[parsed.weekday()]}</b><span>{parsed.day:02d}</span>'
            f'<i>{len(day_events)}</i></button>'
        )
    if next_count:
        buttons.append(
            '<button type="button" class="day day--next" data-view="next-weekend" '
            'data-label="Próximo finde" aria-pressed="false">'
            f'<b>Próx. finde</b><i>{next_count}</i></button>'
        )
    month_trigger, month_pop = render_month_menu(groups, today)
    if month_trigger:
        buttons.append(month_trigger)
    total = sum(len(day_events) for _, day_events in groups)
    all_active = " is-on" if not weekend_count else ""
    buttons.append(
        f'<button type="button" class="day day--all{all_active}" data-view="all" data-label="Toda la agenda" '
        f'aria-pressed="{"true" if not weekend_count else "false"}"><b>Todo</b><i>{total}</i></button>'
    )
    # The scrolling list is inside its own element so the month popup is not
    # clipped by the control's horizontal overflow.
    return (
        '<nav class="daynav" aria-label="Filtrar por día">'
        f'<div class="daynav__scroll">{"".join(buttons)}</div>'
        f"{month_pop}"
        "</nav>"
    )


def render_month_menu(
    groups: list[tuple[str, list[dict]]], today: date
) -> tuple[str, str]:
    """The "Mes ▾" trigger plus its popup, with every month's count.

    Months used to be a second nav row in the agenda head; they now live inside
    the segmented control, so there is one place to choose the period.
    """
    counts = month_counts([event for _iso, day_events in groups for event in day_events])
    keys = sorted(counts)[:MONTH_NAV_LIMIT]
    if not keys:
        return "", ""
    items = []
    for key in keys:
        label = format_month_tab(key, today)
        items.append(
            f'<li><button type="button" class="month-option" data-month="{esc(key)}" '
            f'data-label="{esc(label)}" aria-pressed="false">'
            f'<span>{esc(label)}</span><em>{counts[key]}</em></button></li>'
        )
    trigger = (
        '<span class="daynav__menu">'
        '<button type="button" class="day day--month" id="month-trigger" data-pop '
        'aria-haspopup="true" aria-controls="month-pop" aria-expanded="false" aria-pressed="false">'
        '<b id="month-label" data-month-label>Mes</b>'
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        '<path d="M6 9l6 6 6-6"/></svg>'
        "</button>"
        "</span>"
    )
    popup = (
        '<div class="agenda-bar__pop agenda-bar__pop--months" id="month-pop" '
        'role="group" aria-label="Elegir mes" hidden>'
        f'<ul class="agenda-bar__options">{"".join(items)}</ul>'
        "</div>"
    )
    return trigger, popup


def venue_options(
    events: list[dict], registry: list[dict] | None = None
) -> list[tuple[str, str, int]]:
    """Catalog venues with their event count, busiest first.

    `registry` limits the list to curated venues; events that failed to resolve
    to a registry entry (city names, bare addresses) are not filterable.
    """
    registry_ids = {venue["id"] for venue in registry} if registry is not None else None
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for event in events:
        venue_id = event["venue_id"]
        if registry_ids is not None and venue_id not in registry_ids:
            continue
        counts[venue_id] = counts.get(venue_id, 0) + 1
        names[venue_id] = event["venue_name"]
    return sorted(
        ((names[venue_id], venue_id, count) for venue_id, count in counts.items()),
        key=lambda row: (-row[2], row[0].casefold()),
    )


def render_sala_picker(venues: list[tuple[str, str, int]]) -> str:
    """The "Sala: todas" dropdown: a searchable list of every curated venue.

    It replaces the six inline chips and the "Más salas" drawer: one control,
    ordered by activity, with the search that used to live in the drawer.
    """
    if not venues:
        return ""
    options = "".join(
        f'<li><button type="button" class="sala-option" data-venue="{esc(venue_id)}" '
        f'data-search="{esc(name)}" data-label="{esc(name)}" aria-pressed="false">'
        f'<span class="sala-option__name">{esc(name)}</span>'
        f'<em>{count}</em></button></li>'
        for name, venue_id, count in venues
    )
    return (
        '<span class="agenda-bar__wrap">'
        '<button type="button" class="fchip fchip--sala" id="sala-trigger" data-pop '
        'aria-haspopup="true" aria-controls="sala-pop" aria-expanded="false" aria-pressed="false">'
        '<span id="sala-label" data-sala-label>Sala: todas</span>'
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        '<path d="M6 9l6 6 6-6"/></svg>'
        "</button>"
        '<div class="agenda-bar__pop agenda-bar__pop--sala" id="sala-pop" '
        'role="group" aria-label="Filtrar por sala" hidden>'
        '<label class="agenda-bar__search">'
        f"{SEARCH_ICON}"
        '<input type="search" id="sala-search" data-sala-search '
        f'placeholder="Buscar sala ({len(venues)})" aria-label="Buscar sala" autocomplete="off">'
        "</label>"
        f'<ul class="agenda-bar__options">{"".join(options)}</ul>'
        f'<p class="agenda-bar__foot">Ordenadas por cantidad de shows · {len(venues)} salas</p>'
        '<p class="sala-empty" id="venue-empty" hidden>No hay salas con ese nombre.</p>'
        "</div>"
        "</span>"
    )


def render_type_picker(types: list[tuple[str, str, int]]) -> str:
    """The "Tipo: todos" dropdown: one of the five show types, or none.

    Only rendered when the catalog has two or more types: with a single type
    there is nothing to narrow. One choice, like the sala picker, and the
    options are the types present in the agenda with their counts: a type with
    no events never appears, so the control can never lead to an empty agenda
    by itself. Picking the active option again clears it.
    """
    if len(types) < 2:
        return ""
    options = "".join(
        f'<li><button type="button" class="sala-option" data-type="{esc(kind)}" '
        f'data-label="{esc(label)}" aria-pressed="false">'
        f'<span class="sala-option__name">{esc(label)}</span>'
        f"<em>{count}</em></button></li>"
        for label, kind, count in types
    )
    return (
        '<span class="agenda-bar__wrap">'
        '<button type="button" class="fchip fchip--sala" id="type-trigger" data-pop '
        'aria-haspopup="true" aria-controls="type-pop" aria-expanded="false" aria-pressed="false">'
        '<span id="type-label" data-type-label>Tipo: todos</span>'
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        '<path d="M6 9l6 6 6-6"/></svg>'
        "</button>"
        '<div class="agenda-bar__pop agenda-bar__pop--sala" id="type-pop" '
        'role="group" aria-label="Filtrar por tipo" hidden>'
        f'<ul class="agenda-bar__options">{options}</ul>'
        '<p class="agenda-bar__foot">Los shows sin tipo no aparecen al elegir uno.</p>'
        "</div>"
        "</span>"
    )


def render_agenda_bar(
    events: list[dict],
    groups: list[tuple[str, list[dict]]],
    today: date,
    default_view: str,
    registry: list[dict] | None = None,
) -> str:
    """The sticky two-row filter bar under "La agenda" (S3).

    "Cuándo" carries the day tabs, the month menu and the agenda search;
    "Filtrar" carries gratis, online, the sala picker, the result count and the
    clear action. On a phone the second row becomes one "Filtros" button that
    opens the bottom sheet.
    """
    venues = venue_options(events, registry)
    free = sum(1 for event in events if event["is_free"])
    with_ticket = sum(1 for event in events if event.get("ticket_url"))
    # The default view hides the day groups whose primary date is outside the
    # weekend, so the server-rendered count matches what app.js paints.
    weekend_start, weekend_end = weekend_window(today)
    weekend_visible = sum(
        len(day_events)
        for iso, day_events in groups
        if weekend_start.isoformat() <= iso <= weekend_end.isoformat()
    )
    initial_visible = weekend_visible if default_view == "weekend" else len(events)
    summary = "Este finde" if default_view == "weekend" else "Toda la agenda"
    return (
        '<div class="agenda-bar" id="agenda-bar" role="group" aria-label="Filtros de la agenda">'
        '<div class="agenda-bar__row agenda-bar__row--when">'
        '<span class="agenda-bar__label">Cuándo</span>'
        f"{render_day_nav(groups, today)}"
        '<label class="agenda-search">'
        f"{SEARCH_ICON}"
        '<input type="search" id="agenda-search" data-agenda-search '
        'placeholder="Buscar artista, show o sala" aria-label="Buscar artista, show o sala" autocomplete="off">'
        "</label>"
        "</div>"
        '<div class="agenda-bar__row agenda-bar__row--filters">'
        '<span class="agenda-bar__label">Filtrar</span>'
        '<button type="button" class="fchip fchip--free" id="filter-free" data-filter="free" '
        f'aria-pressed="false">Gratis <em>{free}</em></button>'
        # Only events whose ticket_url opens a sale page: the client hides the
        # rest while this toggle is on, so no row leaves the payload.
        '<button type="button" class="fchip fchip--ticket" id="filter-ticket" data-filter="ticket" '
        f'aria-pressed="false">Con entrada online <em>{with_ticket}</em></button>'
        f"{render_sala_picker(venues)}"
        f"{render_type_picker(type_options(events))}"
        '<div class="agenda-bar__result">'
        '<p class="agenda-bar__count" aria-live="polite">'
        f'<b id="filter-count">{plural(initial_visible, "evento", "eventos")}</b>'
        f'<span class="agenda-bar__summary" id="filter-summary">{esc(summary)}</span>'
        "</p>"
        '<button type="button" class="agenda-bar__clear" id="clear-filters" data-clear-filters hidden>'
        "Limpiar filtros</button>"
        "</div>"
        "</div>"
        '<div class="agenda-bar__row agenda-bar__row--mobile">'
        '<button type="button" class="fchip agenda-bar__filters" id="mobile-filters" '
        'aria-controls="filter-sheet" aria-expanded="false">Filtros'
        '<span class="agenda-bar__badge" id="mobile-filter-count" hidden>0</span></button>'
        '<button type="button" class="agenda-bar__search-toggle" id="agenda-search-toggle" '
        'aria-controls="search" aria-label="Buscar en la agenda">'
        f"{SEARCH_ICON}"
        "</button>"
        "</div>"
        "</div>"
    )


def render_filter_sheet(events: list[dict], venues: list[tuple[str, str, int]]) -> str:
    """Phone-only bottom sheet: gratis, online and sala behind one "Filtros".

    The confirm button names the number of matching events, so the visitor
    knows what the sheet will leave on the agenda before dismissing it.
    """
    free = sum(1 for event in events if event["is_free"])
    options = ['<option value="">Todas las salas</option>']
    for name, venue_id, count in venues:
        options.append(f'<option value="{esc(venue_id)}">{esc(name)} ({count})</option>')
    types = type_options(events)
    type_select = ""
    if len(types) >= 2:
        type_choices = ['<option value="">Todos los tipos</option>']
        type_choices += [
            f'<option value="{esc(kind)}">{esc(label)} ({count})</option>'
            for label, kind, count in types
        ]
        type_select = (
            '<label class="sheet__pick" for="sheet-type">'
            "<span>Tipo</span>"
            f'<select id="sheet-type">{"".join(type_choices)}</select>'
            "</label>"
        )
    return (
        '<div class="sheet-scrim" id="filter-sheet-scrim" hidden></div>'
        '<div class="sheet" id="filter-sheet" role="dialog" aria-modal="true" '
        'aria-labelledby="filter-sheet-title" hidden>'
        '<div class="sheet__grab" aria-hidden="true"></div>'
        '<div class="sheet__head">'
        '<h2 id="filter-sheet-title">Filtros</h2>'
        '<button type="button" class="sheet__clear" id="sheet-clear">Limpiar</button>'
        "</div>"
        '<button type="button" class="sheet__toggle" id="sheet-free" aria-pressed="false">'
        f'<span>Gratis<small>{plural(free, "show", "shows")} sin entrada paga</small></span>'
        '<span class="sheet__switch" aria-hidden="true"></span>'
        "</button>"
        '<button type="button" class="sheet__toggle" id="sheet-ticket" aria-pressed="false">'
        '<span>Con entrada online<small>Comprás desde un link</small></span>'
        '<span class="sheet__switch" aria-hidden="true"></span>'
        "</button>"
        '<label class="sheet__pick" for="sheet-sala">'
        '<span>Sala</span>'
        f'<select id="sheet-sala">{"".join(options)}</select>'
        "</label>"
        f"{type_select}"
        f'<button type="button" class="sheet__apply" id="sheet-apply">'
        f'Ver {plural(len(events), "evento", "eventos")}</button>'
        "</div>"
    )


VENUE_TIER_POINTS = {"grande": 40, "media": 15}
SOURCE_POINTS = 8
SOURCE_POINTS_CAP = 24
# (points, percentile) bands, lowest first: an expensive ticket stands in for
# a big production. Cutoffs come from the catalog itself, so inflation never
# turns every show into a "big" one. The highest band a price reaches wins.
# The bands stay small: a pricey dinner show or a DJ night is not a bigger
# draw than a national band in the same venue.
PRICE_BANDS = ((3, 0.50), (6, 0.75), (10, 0.90))
MULTI_DATE_POINTS = 8

# Minor shows (S3): tributes, workshops and residencies. They rank below the
# rest and never count as big. Keywords match whole words of the title,
# accent- and case-insensitive.
MINOR_PENALTY = 30
MINOR_KEYWORDS_RE = re.compile(
    r"\b(?:tributos?|tributes?|homenajes?|covers?|candlelight|taller(?:es)?|workshops?"
    r"|masterclass(?:es)?|seminarios?|cursos?|karaoke|open mics?)\b"
)
# A run this long in a small venue is a weekly residency, not a season.
RESIDENCY_DATES = 4


def is_minor(event: dict) -> bool:
    """A tribute, workshop or residency: real, but not a show to feature."""
    titles = f"{event.get('display_title') or ''} {event.get('title') or ''}"
    if MINOR_KEYWORDS_RE.search(normalize_key(titles)):
        return True
    return (event.get("venue_tier") or "chica") == "chica" and len(run_dates(event)) >= RESIDENCY_DATES


def price_cutoffs(events: list[dict]) -> tuple[float, ...]:
    """Catalog price percentiles (p50, p75, p90) over paid events.

    Without any priced event the cutoffs are infinite: no price band matches.
    """
    prices = sorted(event["price_min"] for event in events if event.get("price_min"))
    if not prices:
        return (float("inf"),) * len(PRICE_BANDS)
    return tuple(
        prices[min(int(len(prices) * share), len(prices) - 1)]
        for _points, share in PRICE_BANDS
    )


def relevance(event: dict, cutoffs: tuple[float, ...]) -> int:
    """How big an event is: venue size, cross-listing, price and run length.

    Only real sellers and primary sources count as cross-listing: being on a
    discovery agenda (`NO_RELEVANCE_SOURCES`: the competitor agendas and the
    municipal one) is discovery, not evidence that the city cares. Flyer and
    ticket link are eligibility gates elsewhere, never points: almost every
    event has a flyer, so they would not tell one show from another.
    """
    score = VENUE_TIER_POINTS.get(event.get("venue_tier") or "chica", 0)
    own_sources = [
        source for source in event.get("sources") or [] if source not in NO_RELEVANCE_SOURCES
    ]
    extra_sources = max(len(own_sources) - 1, 0)
    score += min(extra_sources * SOURCE_POINTS, SOURCE_POINTS_CAP)
    price = event.get("price_min") or 0
    price_points = 0
    for (points, _share), cutoff in zip(PRICE_BANDS, cutoffs):
        if price >= cutoff:
            price_points = points
    score += price_points
    if is_minor(event):
        # The penalty replaces the run bonus: a residency's many dates add nothing.
        return score - MINOR_PENALTY
    if len(run_dates(event)) > 1:
        score += MULTI_DATE_POINTS
    return score


def _is_ticketed_show(event: dict) -> bool:
    """The base both ticketed strips share: flyer, purchase link, not minor.

    The strips are the visual, ticketed surface of the season, so a show that
    cannot offer a poster and a place to buy never enters either.
    """
    return bool(event.get("image_url") and event.get("ticket_url") and not is_minor(event))


def is_featured_event(event: dict) -> bool:
    """Whether a show may enter Destacados: the strict, paid gate.

    The shared base (flyer, purchase link, not minor) plus `is_free` exactly
    False and a known price above $0. An unknown price —`is_free` None, or no
    source publishing `price_min`— and a $0 show stay out: the hero promises
    "entradas a la venta" and the agenda already prints $0 as "Gratis".
    Editorial pins bypass this gate on purpose.
    """
    price = event.get("price_min")
    return (
        _is_ticketed_show(event)
        and event.get("is_free") is False
        and isinstance(price, (int, float))
        and price > 0
    )


def is_big(event: dict, cutoffs: tuple[float, ...]) -> bool:
    """Whether a show earns the "Grandes shows" rail.

    A big venue, or a relevance of at least `BIG_RELEVANCE`; and always a show
    that clears the shared base (flyer, purchase link, not minor) and is not
    free: `is_free` must not say True and no source may publish $0. Unlike
    Destacados, a show whose price nobody publishes still counts here: a
    ticketed show in a big room belongs to the season before the price lands.
    `cutoffs` must be the catalog-wide price percentiles so the agenda row and
    the rail agree on the same event.
    """
    return (
        _is_ticketed_show(event)
        and event.get("is_free") is not True
        and event.get("price_min") != 0
        and (
            event.get("venue_tier") == "grande"
            or relevance(event, cutoffs) >= BIG_RELEVANCE
        )
    )


EDITORIAL_KEYS = ("pin", "hide", "exclude", "excludeVenues", "music", "excludeTitles")
EMPTY_EDITORIAL = {key: [] for key in EDITORIAL_KEYS}


def load_editorial(data_dir: Path) -> dict:
    """Manual editorial lists from data/editorial.json.

    `pin`, `hide` and `exclude` curate slugs; `excludeVenues` excludes by
    normalized venue name, `music` rescues reviewed music from the automatic
    non-music filter, and `excludeTitles` excludes shows by normalized title
    phrase even when their slug or date changes.
    """
    path = data_dir / "editorial.json"
    if not path.exists():
        return {key: [] for key in EDITORIAL_KEYS}
    raw = load_json(path)
    return {
        key: [str(value) for value in raw.get(key) or []]
        for key in EDITORIAL_KEYS
    }


def _title_key(event: dict) -> str:
    """Normalized display + raw title for editorial phrase matching."""
    return normalize_key(f"{event.get('display_title') or ''} {event.get('title') or ''}")


def _relevance_key(cutoffs: tuple[float, ...]):
    # Minor shows (S3) go after every other show, whatever their score.
    return lambda event: (
        is_minor(event),
        -relevance(event, cutoffs),
        primary_date(event),
        event.get("time") or "99:99",
        event["title"].casefold(),
    )


def pick_featured(
    events: list[dict],
    today: date,
    limit: int = FEATURED_LIMIT,
    editorial: dict | None = None,
) -> list[dict]:
    """Up to `limit` featured events, most relevant first.

    Pinned events lead in editorial order, whatever their date; hidden events
    never appear. The rest must start within the horizon and clear the strict
    Destacados gate (`is_featured_event`: poster, purchase link, not minor,
    `is_free` False and a known price above $0), ranked by relevance, then
    date, time and title. The first pass keeps at most two events per venue,
    like the Grandes rail, and a second pass fills the strip when the catalog
    is thin. A pinned event counts against its venue's two.
    """
    editorial = editorial or EMPTY_EDITORIAL
    hidden = set(editorial.get("hide") or [])
    by_slug = {event["slug"]: event for event in events}
    chosen = [by_slug[slug] for slug in editorial.get("pin") or [] if slug in by_slug and slug not in hidden]
    chosen = chosen[:limit]
    chosen_slugs = {event["slug"] for event in chosen}
    venue_counts: dict[str, int] = {}
    for event in chosen:
        venue_counts[event["venue_id"]] = venue_counts.get(event["venue_id"], 0) + 1
    cutoffs = price_cutoffs(events)
    horizon = (today + timedelta(days=FEATURED_HORIZON_DAYS)).isoformat()
    # One card per show, ranked by its best function, showing its next one.
    ranked = one_per_show(
        sorted(
            (
                event
                for event in events
                if is_featured_event(event)
                and primary_date(event) <= horizon
                and event["slug"] not in hidden
                and event["slug"] not in chosen_slugs
            ),
            key=_relevance_key(cutoffs),
        ),
        taken={show_key(event) for event in chosen},
    )
    remaining = limit - len(chosen)
    if remaining > 0:
        chosen.extend(spread_by_venue(ranked, remaining, counts=venue_counts))
    return chosen


def render_featured_slide(event: dict, position: int = 1, total: int = 1) -> str:
    """One hero slide: 4:5 flyer, blurred backdrop, meta, coral CTA and price."""
    price = price_parts(event)
    price_html = ""
    if price:
        value, note = price
        suffix = f"<small>{esc(note)}</small>" if note else ""
        free_class = " feature__price--free" if event["is_free"] else ""
        price_html = f'<p class="feature__price{free_class}">{esc(value)}{suffix}</p>'
    elif event.get("ticket_url"):
        # S1: with a buy link the price slot opens that page instead of
        # claiming a price; S2: it never invents a sale channel.
        note = price_note(event)
        note_html = f"<small>{esc(note)}</small>" if note else ""
        price_html = (
            f'<a class="feature__price feature__price--link" href="{esc(event["ticket_url"])}" '
            f'target="_blank" rel="noopener" data-outbound="ticket" data-event-id="{esc(event["slug"])}">'
            f"Ver precio{note_html}</a>"
        )
    else:
        price_html = f'<p class="feature__price feature__price--dim">{NO_PRICE_LABEL}</p>'
    actions = []
    if event.get("ticket_url"):
        actions.append(
            f'<a class="btn btn--primary" href="{esc(event["ticket_url"])}" target="_blank" rel="noopener" '
            f'data-outbound="ticket" data-event-id="{esc(event["slug"])}">Sacar entrada</a>'
        )
    actions.append(
        f'<button type="button" class="btn btn--ghost js-share" data-event-id="{esc(event["slug"])}">'
        "Compartir</button>"
    )
    meta = [f"<li><b>{esc(format_day_long(primary_date(event)))}</b></li>"]
    if event.get("time"):
        meta.append(f"<li>{esc(event['time'])}</li>")
    more = more_dates_label(event)
    if more:
        meta.append(f"<li>{esc(more)}</li>")
    meta.append(f"<li>{esc(event['venue_name'])}</li>")
    sale = sale_label(event)
    if sale:
        meta.append(f"<li>{esc(sale)}</li>")
    label = event["display_title"]
    variant = thumb_variant(event["venue_id"])
    if event.get("image_url"):
        backdrop = (
            f'<img class="slide__bg" src="{esc(event["image_url"])}" alt="" loading="lazy" '
            'decoding="async" referrerpolicy="no-referrer" data-thumb>'
        )
        poster = (
            f'<img src="{esc(event["image_url"])}" alt="" loading="lazy" decoding="async" '
            'referrerpolicy="no-referrer" data-thumb>'
        )
    else:
        backdrop = ""
        poster = (
            f'<div class="feature__fallback t{variant}" aria-hidden="true">'
            f"<b>{esc(label)}</b></div>"
        )
    hidden = "" if position == 1 else " hidden"
    return (
        f'<article class="slide" data-slide data-feature="1" role="group" '
        f'aria-roledescription="diapositiva" aria-label="{position} de {total}" '
        f'data-event-id="{esc(event["slug"])}" data-title="{esc(event["display_title"])}" '
        f'data-venue-name="{esc(event["venue_name"])}" '
        f'data-when="{esc(format_when(event["dates"], event["time"]))}" '
        f'data-thumb-variant="{variant}"{hidden}>'
        f'<div class="slide__back slide__back--t{variant}" aria-hidden="true">'
        f"{backdrop}</div>"
        f'<div class="feature__poster">{poster}</div>'
        '<div class="slide__body">'
        f'<p class="kicker">Destacado · {position} de {total}</p>'
        f'<h3 class="slide__title">{esc(event["display_title"])}</h3>'
        f'<ul class="slide__meta">{"".join(meta)}</ul>'
        f'<div class="slide__cta">{"".join(actions)}{price_html}</div>'
        "</div>"
        "</article>"
    )


def render_featured(events: list[dict] | None) -> str:
    """One-at-a-time hero carousel over the featured selection, no autoplay."""
    if not events:
        return ""
    total = len(events)
    slides = "".join(
        render_featured_slide(event, position, total)
        for position, event in enumerate(events, start=1)
    )
    controls = ""
    if total > 1:
        dots = "".join(
            f'<button type="button" class="dots__dot" data-slide-to="{position - 1}" '
            f'aria-current="{"true" if position == 1 else "false"}" '
            f'aria-label="Destacado {position}: {esc(event["display_title"])}"></button>'
            for position, event in enumerate(events, start=1)
        )
        controls = (
            '<div class="featured__foot">'
            f'<div class="dots" role="group" aria-label="Elegir evento destacado">{dots}</div>'
            f'<p class="featured__count" id="featured-page-count">1 / {total}</p>'
            '<div class="arrows">'
            '<button type="button" class="featured__arrow" id="featured-prev" '
            'aria-label="Destacado anterior">'
            '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
            '<path d="M15 6l-6 6 6 6"/></svg></button>'
            '<button type="button" class="featured__arrow" id="featured-next" '
            'aria-label="Destacado siguiente">'
            '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
            '<path d="M9 6l6 6-6 6"/></svg></button>'
            "</div>"
            '<p class="sr-only" id="featured-status" aria-live="polite"></p>'
            "</div>"
        )
    return (
        '<section class="featured" data-featured aria-labelledby="featured-title">'
        '<div class="featured__head">'
        '<h2 class="kicker" id="featured-title">Destacados</h2>'
        '<span class="featured__note">Del finde y la semana</span>'
        "</div>"
        f'<div class="featured__slides">{slides}</div>'
        f"{controls}"
        "</section>"
    )


# ---------------------------------------------------------------------------
# Intent rails
# ---------------------------------------------------------------------------

RAIL_ARROW_PREV = (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M15 6l-6 6 6 6"/></svg>'
)
RAIL_ARROW_NEXT = (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M9 6l6 6-6 6"/></svg>'
)


def format_day_short(iso: str) -> str:
    """'2026-10-23' -> 'Viernes 23'."""
    parsed = date.fromisoformat(iso)
    return f"{WEEKDAY_FULL[parsed.weekday()]} {parsed.day}"


def rail_sessions(events: list[dict], start: date, end: date) -> list[dict]:
    """Events whose agenda row sits inside [start, end], ordered by that date.

    A rail keys each event by its primary date -- the date its agenda row
    sits under -- so "Ver todos" (a day or weekend view over that row) always
    shows every event the rail showed. A later session alone does not count.
    """
    start_iso, end_iso = start.isoformat(), end.isoformat()
    picked: list[tuple[str, dict]] = []
    for event in events:
        primary = primary_date(event)
        if start_iso <= primary <= end_iso:
            picked.append((primary, event))
    picked.sort(
        key=lambda row: (row[0], row[1].get("time") or "99:99", row[1]["title"].casefold())
    )
    return [event for _day, event in picked]


def _noche_rail(events: list[dict], today: date) -> dict | None:
    """Today's events; when the city is quiet, the next day that has any."""
    day_events = rail_sessions(events, today, today)
    day_iso = today.isoformat()
    title = "Esta noche"
    if not day_events:
        upcoming = sorted(
            {day for event in events for day in event["dates"] if day > today.isoformat()}
        )
        if not upcoming:
            return None
        day_iso = upcoming[0]
        when = date.fromisoformat(day_iso)
        day_events = rail_sessions(events, when, when)
        title = "Mañana" if (when - today).days == 1 else format_day_short(day_iso)
    return {
        "id": "r-noche",
        "title": title,
        "subtitle": f"{format_day_short(day_iso)} · {plural(len(day_events), 'show', 'shows')}",
        "events": day_events[:RAIL_LIMIT],
        "filter": {"view": day_iso},
    }


# One venue with a long season (a beach club's summer residency) must not
# fill the whole strip: the first pass keeps at most this many cards per
# venue, and a second pass fills the strip when the catalog is thin.
RAIL_PER_VENUE = 2


def spread_by_venue(
    ranked: list[dict],
    limit: int,
    per_venue: int = RAIL_PER_VENUE,
    counts: dict[str, int] | None = None,
) -> list[dict]:
    """The first `limit` of `ranked`, at most `per_venue` per venue when it can.

    `counts` seeds the per-venue tally with cards already chosen elsewhere (the
    Destacados hero's pinned events), so a manual pin counts against its venue.
    """
    chosen: list[dict] = []
    overflow: list[dict] = []
    counts = dict(counts or {})
    for event in ranked:
        if counts.get(event["venue_id"], 0) < per_venue:
            counts[event["venue_id"]] = counts.get(event["venue_id"], 0) + 1
            chosen.append(event)
        else:
            overflow.append(event)
        if len(chosen) == limit:
            return chosen
    return (chosen + overflow)[:limit]


def _grandes_rail(
    events: list[dict], today: date, cutoffs: tuple[float, ...], hidden: set[str]
) -> dict | None:
    """S5: the season's big shows, the ones worth planning around.

    Every candidate starts after this weekend, is paid and carries a poster and
    a ticket link (`is_big`), and was not hidden in the editorial file. Cards go
    by relevance, not by date: the strip is a ranking of the season, with at
    most two cards per venue while other venues have big shows.
    """
    _start, end = weekend_window(today)
    candidates = one_per_show(
        sorted(
            (
                event
                for event in events
                if primary_date(event) > end.isoformat()
                and event["slug"] not in hidden
                and is_big(event, cutoffs)
            ),
            key=_relevance_key(cutoffs),
        )
    )
    if not candidates:
        return None
    first = min(primary_date(event) for event in candidates)
    return {
        "id": "r-grandes",
        "title": "Grandes shows de la temporada",
        "subtitle": (
            f"{plural(len(candidates), 'show', 'shows')} · "
            f"desde {format_month_year(date.fromisoformat(first))} · entradas a la venta"
        ),
        "events": spread_by_venue(candidates, GRANDES_LIMIT),
        # "Ver todos" must show exactly what the rail stands for: every big
        # show from the first candidate's date on. The date comes from the
        # whole candidate set, not only from the capped cards, and the agenda
        # row publishes its big state so the client can ask for it.
        "filter": {"view": f"from:{first}", "big": True},
    }


def select_rails(
    events: list[dict], today: date, editorial: dict | None = None
) -> list[dict]:
    """The intent rails, in display order, without the thin ones.

    `hide` slugs leave both rails while the agenda still lists them (S4). The
    price cutoffs are catalog-wide so a rail and the agenda rows agree on
    which shows are big.
    """
    hidden = set((editorial or EMPTY_EDITORIAL).get("hide") or [])
    visible = [event for event in events if event["slug"] not in hidden]
    rails = [
        _noche_rail(visible, today),
        _grandes_rail(events, today, price_cutoffs(events), hidden),
    ]
    return [rail for rail in rails if rail and len(rail["events"]) >= RAIL_MIN_EVENTS]


def render_rail_card(event: dict) -> str:
    """One rail card: 4:5 poster or typographic tile, meta, price and action."""
    primary = primary_date(event)
    parsed = date.fromisoformat(primary)
    when = f"{WEEKDAY_ABBR[parsed.weekday()]} {parsed.day}"
    if event.get("time"):
        when += f" · {event['time']}"
    more = more_dates_label(event)
    if more:
        when += f" · {more}"
    if event["is_free"]:
        price_html = '<span class="rail-card__price rail-card__price--free">Gratis</span>'
    else:
        price = price_parts(event)
        if price:
            value, note = price
            note_html = f"<small>{esc(note)}</small>" if note else ""
            price_html = f'<span class="rail-card__price">{esc(value)}{note_html}</span>'
        elif event.get("ticket_url"):
            note = price_note(event)
            note_html = f"<small>{esc(note)}</small>" if note else ""
            price_html = (
                f'<a class="rail-card__price rail-card__price--link" href="{esc(event["ticket_url"])}" '
                f'target="_blank" rel="noopener" data-outbound="ticket" data-event-id="{esc(event["slug"])}">'
                f"Ver precio{note_html}</a>"
            )
        else:
            price_html = (
                f'<span class="rail-card__price rail-card__price--dim">{NO_PRICE_LABEL}</span>'
            )
    if event.get("ticket_url"):
        action = (
            f'<a class="rail-card__cta" href="{esc(event["ticket_url"])}" target="_blank" rel="noopener" '
            f'data-outbound="ticket" data-event-id="{esc(event["slug"])}">Entradas</a>'
        )
    else:
        action = (
            f'<a class="rail-card__cta" href="#agenda" '
            f'data-rail-event="{esc(event["slug"])}">Ver detalle</a>'
        )
    label = event["display_title"]
    variant = thumb_variant(event["venue_id"])
    if event.get("image_url"):
        poster = (
            f'<div class="rail-card__poster"><img src="{esc(event["image_url"])}" alt="" '
            'loading="lazy" decoding="async" referrerpolicy="no-referrer" data-thumb></div>'
        )
    else:
        poster = (
            f'<div class="rail-card__poster rail-card__poster--type t{variant}" '
            f'aria-hidden="true"><b>{esc(label)}</b></div>'
        )
    return (
        f'<article class="rail-card" data-rail-card data-id="{esc(event["slug"])}" '
        f'data-date="{primary}" data-thumb-variant="{variant}" '
        f'data-title="{esc(event["display_title"])}">'
        f"{poster}"
        '<div class="rail-card__body">'
        f'<h3 class="rail-card__title">{esc(event["display_title"])}</h3>'
        '<p class="rail-card__meta">'
        f'<span class="rail-card__when">{esc(when)}</span>'
        f'<span class="rail-card__venue">{esc(event["venue_name"])}</span>'
        "</p>"
        f'<p class="rail-card__foot">{price_html}{action}</p>'
        "</div>"
        "</article>"
    )


def render_rail(rail: dict) -> str:
    rail_id = rail["id"]
    cards = "".join(render_rail_card(event) for event in rail["events"])
    filter_state = rail.get("filter") or {}
    more = f'<a class="rail__all" href="#agenda">Ver todos {RAIL_ARROW_NEXT}</a>'
    if filter_state:
        attrs = " data-rail-all"
        if "view" in filter_state:
            attrs += f' data-rail-view="{esc(filter_state["view"])}"'
        if filter_state.get("free"):
            attrs += ' data-rail-free="1"'
        if filter_state.get("ticket"):
            attrs += ' data-rail-ticket="1"'
        if filter_state.get("big"):
            attrs += ' data-rail-big="1"'
        if filter_state.get("venue"):
            attrs += f' data-rail-venue="{esc(filter_state["venue"])}"'
        more = f'<a class="rail__all" href="#agenda"{attrs}>Ver todos {RAIL_ARROW_NEXT}</a>'
    return (
        f'<section class="rail" id="{rail_id}" aria-labelledby="{rail_id}-h" data-rail>'
        '<div class="rail__head">'
        "<div>"
        f'<h2 id="{rail_id}-h">{esc(rail["title"])}</h2>'
        f'<p class="rail__sub">{esc(rail["subtitle"])}</p>'
        "</div>"
        '<div class="rail__tools">'
        f"{more}"
        '<div class="arrows">'
        f'<button type="button" class="rail__arrow" data-dir="prev" '
        f'aria-label="Ver los shows anteriores de {esc(rail["title"])}" disabled>{RAIL_ARROW_PREV}</button>'
        f'<button type="button" class="rail__arrow" data-dir="next" '
        f'aria-label="Ver más shows de {esc(rail["title"])}">{RAIL_ARROW_NEXT}</button>'
        "</div>"
        "</div>"
        "</div>"
        f'<div class="rail__list" role="group" aria-label="{esc(rail["title"])}, raíl desplazable" '
        'tabindex="0">'
        f"{cards}"
        "</div>"
        "</section>"
    )


def render_rails(rails: list[dict]) -> str:
    if not rails:
        return ""
    body = "".join(render_rail(rail) for rail in rails)
    return f'<div class="rails" id="rails">{body}</div>'


def ticket_host(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url).netloc
    return host[4:] if host.startswith("www.") else host


def render_thumb(event: dict) -> str:
    variant = thumb_variant(event["venue_id"])
    if event.get("image_url"):
        return (
            '<div class="row__thumb">'
            f'<img src="{esc(event["image_url"])}" alt="" loading="lazy" decoding="async" '
            'referrerpolicy="no-referrer" data-thumb>'
            "</div>"
        )
    return (
        f'<div class="row__thumb row__thumb--type t{variant}" aria-hidden="true">'
        f"<b>{esc(event['display_title'])}</b></div>"
    )


def render_tags(event: dict) -> str:
    tags = []
    extra = len(event["dates"]) - 1
    if extra > 0:
        tags.append(f'<span class="tag tag--more">+{extra} fechas</span>')
    if not tags:
        return ""
    return " " + "".join(tags)


def render_row_details(event: dict) -> str:
    dates = " · ".join(format_day_long(iso) for iso in event["dates"])
    facts = [f"<p><b>Fechas:</b> {esc(dates)}</p>"]
    if event.get("address"):
        facts.append(f"<p><b>Dónde:</b> {esc(event['address'])}</p>")
    venue_url = venue_site_url(event.get("venue_url"))
    if venue_url:
        # The venue's own site, not the event page nor the fuente: its own line.
        # Validated again here: the snapshot may predate the collector's check.
        facts.append(
            f'<p><b>Sala:</b> <a class="btn btn--source" href="{esc(venue_url)}" '
            f'target="_blank" rel="noopener">Ver sitio de la sala ↗</a></p>'
        )
    if not event.get("ticket_url"):
        name = sale_name(event)
        if name:
            facts.append(f"<p><b>Venta:</b> {esc(name)}</p>")
    if event.get("source_url"):
        source_label = SOURCE_LABELS.get(event.get("source_name"), event.get("source_name") or "Fuente")
        if event["source_url"] == event.get("ticket_url"):
            # The chosen ficha is the sale page itself: the buy CTA already
            # opens it, so the source is named, not linked twice.
            facts.append(f"<p><b>Fuente:</b> {esc(source_label)}</p>")
        else:
            facts.append(
                f'<p><b>Fuente:</b> <a class="btn btn--source" href="{esc(event["source_url"])}" '
                f'target="_blank" rel="noopener">Ver en {esc(source_label)} ↗</a></p>'
            )
    elif own_sources := [s for s in event.get("sources") or [] if s not in AGGREGATOR_SOURCES]:
        labels = " + ".join(SOURCE_LABELS.get(source, source) for source in own_sources)
        facts.append(f"<p><b>Fuente:</b> {esc(labels)}</p>")
    actions = []
    if event.get("ticket_url"):
        # S1: the button names the seller, not the raw host; `sale_name` falls
        # back to the host only when the pipeline knows no seller.
        name = sale_name(event)
        label = f"Comprar en {name}" if name else "Comprar"
        actions.append(
            f'<a class="btn btn--primary" href="{esc(event["ticket_url"])}" target="_blank" rel="noopener" '
            f'data-outbound="ticket" data-event-id="{esc(event["slug"])}">{esc(label)} ↗</a>'
        )
    elif event.get("primary_url"):
        # S3b: a link to the original listing, never a read. The competitor
        # that revealed it stays unnamed.
        actions.append(
            f'<a class="btn btn--ghost" href="{esc(event["primary_url"])}" target="_blank" rel="noopener">'
            f"Ver en {esc(event["primary_label"])} ↗</a>"
        )
    if event.get("address"):
        actions.append(
            f'<a class="btn btn--ghost" href="{esc(maps_url(event["address"]))}" target="_blank" rel="noopener">'
            "Cómo llegar</a>"
        )
    actions.append(
        f'<button type="button" class="btn btn--ghost js-share" data-event-id="{esc(event["slug"])}">'
        "Compartir</button>"
    )
    return (
        f'<div class="row__details" id="detail-{esc(event["slug"])}" hidden>'
        f'<div class="row__facts">{"".join(facts)}</div>'
        f'<div class="row__actions">{"".join(actions)}</div>'
        "</div>"
    )


def render_row(event: dict, today: date, big: bool = False) -> str:
    slug = esc(event["slug"])
    primary = primary_date(event)
    price = price_parts(event)
    sale = sale_label(event)
    if event["is_free"]:
        price_html = '<span class="row__price row__price--free">Gratis<small>sin entrada</small></span>'
    elif price:
        value, note = price
        if not event.get("ticket_url") and sale:
            note = sale
        note_html = f"<small>{esc(note)}</small>" if note else ""
        price_html = f'<span class="row__price">{esc(value)}{note_html}</span>'
    elif event.get("ticket_url"):
        # S1: a buy link never sits next to a "Consultar". The price cell opens
        # the same ticket page and names where the price lives.
        note = price_note(event)
        note_html = f"<small>{esc(note)}</small>" if note else ""
        price_html = (
            f'<a class="row__price row__price--link" href="{esc(event["ticket_url"])}" target="_blank" '
            f'rel="noopener" data-outbound="ticket" data-event-id="{slug}">'
            f"Ver precio{note_html}</a>"
        )
    else:
        # S2: no price is stated as such; "en puerta" only when the source says it.
        note = sale or ("según la fuente" if event.get("source_url") else None)
        note_html = f"<small>{esc(note)}</small>" if note else ""
        price_html = (
            f'<span class="row__price row__price--dim">{NO_PRICE_LABEL}{note_html}</span>'
        )

    if event.get("ticket_url"):
        cta = (
            f'<a class="row__cta row__cta--buy" href="{esc(event["ticket_url"])}" target="_blank" '
            f'rel="noopener" data-outbound="ticket" data-event-id="{slug}">Entradas</a>'
        )
    else:
        cta = ""

    if event.get("time"):
        time_html = f'<b>{esc(event["time"])}</b><small>hs</small>'
    else:
        # A row without a published time keeps the badge's footprint, so the
        # poster column stays aligned down the day.
        time_html = '<b class="row__time--none">—</b>'
    venue = esc(event["venue_name"])
    address = f'<i>·</i>{esc(event["address"])}' if event.get("address") else ""
    # The seller only earns a second line when the price cell does not already
    # name it: a row with a buy link but no price says "en Bombo" under the
    # price, so the meta line would repeat it.
    sale_html = (
        f'<span class="row__sale">{esc(sale)}</span>'
        if event.get("ticket_url") and sale and price
        else ""
    )
    attrs = (
        f'data-row data-id="{slug}" data-date="{primary}" '
        f'data-in-weekend="{1 if in_weekend(primary, today) else 0}" '
        f'data-free="{1 if event["is_free"] else 0}" data-venue="{esc(event["venue_id"])}" '
        f'data-type="{esc(event.get("type") or "")}" '
        f'data-ticket="{1 if event.get("ticket_url") else 0}" '
        f'data-big="{1 if big else 0}" '
        f'data-search="{esc(search_blob(event))}" data-thumb-variant="{thumb_variant(event["venue_id"])}" '
        f'data-title="{esc(event["display_title"])}" data-venue-name="{esc(event["venue_name"])}" '
        f'data-when="{esc(format_when(event["dates"], event["time"]))}" '
        f'data-dates="{esc(" ".join(event["dates"]))}"'
    )
    return (
        f'<article class="row" {attrs}>'
        f'<div class="row__time">{time_html}</div>'
        f"{render_thumb(event)}"
        '<div class="row__main">'
        f'<h3 class="row__title">{esc(event["display_title"])}</h3>'
        f'<p class="row__meta"><span class="row__venue">{venue}</span>{address}{sale_html}{render_tags(event)}</p>'
        "</div>"
        f'<div class="row__side">{price_html}{cta}</div>'
        f'<button type="button" class="row__more js-disclose" aria-expanded="false" '
        f'aria-controls="detail-{slug}" aria-label="Ver detalle de {esc(event["display_title"])}">'
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg>'
        "</button>"
        f"{render_row_details(event)}"
        "</article>"
    )


def render_agenda(
    groups: list[tuple[str, list[dict]]],
    today: date,
    default_view: str,
    bar: str = "",
    big_slugs: frozenset[str] = frozenset(),
) -> str:
    """The full day-by-day agenda: heading, sticky filter bar, day blocks."""
    blocks = []
    for iso, day_events in groups:
        weekend = in_weekend(iso, today)
        hidden = "" if default_view in {"weekend", "all"} and (default_view == "all" or weekend) else " hidden"
        parsed = date.fromisoformat(iso)
        rows = "\n".join(
            render_row(event, today, big=event["slug"] in big_slugs) for event in day_events
        )
        blocks.append(
            f'<section class="daygroup" data-date="{iso}" data-in-weekend="{1 if weekend else 0}"'
            f'{hidden} aria-label="{esc(format_day_long(iso))}">'
            '<div class="daygroup__head">'
            '<h2 class="daygroup__title">'
            f'<b class="daygroup__num">{parsed.day}</b>'
            f'<span class="daygroup__weekday">{WEEKDAY_FULL[parsed.weekday()]}</span>'
            f'<em class="daygroup__month">{MONTHS_ES[parsed.month - 1]}</em>'
            "</h2>"
            f'<span class="daygroup__count">{plural(len(day_events), "evento", "eventos")}</span>'
            "</div>"
            f'<div class="daygroup__list">{rows}</div>'
            "</section>"
        )
    return (
        '<section class="agenda" id="agenda" aria-labelledby="agenda-title">'
        '<div class="agenda__head">'
        '<h2 class="agenda__title" id="agenda-title">La <em>agenda</em></h2>'
        "</div>"
        f"{bar}"
        f'<div class="agenda__list">{"".join(blocks)}</div>'
        "</section>"
    )


def render_json_ld(weekend: list[dict]) -> str:
    items = []
    for position, event in enumerate(weekend, start=1):
        start_date = event["dates"][0] + (f"T{event['time']}" if event["time"] else "")
        address = {"@type": "PostalAddress", "addressLocality": "Mar del Plata"}
        if event.get("address"):
            address["streetAddress"] = event["address"]
        item = {
            "@type": "Event",
            "name": event["display_title"],
            "startDate": start_date,
            "location": {"@type": "Place", "name": event["venue_name"], "address": address},
            "url": event["ticket_url"] or SITE_URL,
        }
        if event["is_free"]:
            item["isAccessibleForFree"] = True
        elif event["price_min"] is not None:
            item["offers"] = {
                "@type": "Offer",
                "price": event["price_min"],
                "priceCurrency": "ARS",
                "url": event["ticket_url"] or SITE_URL,
            }
        items.append({"@type": "ListItem", "position": position, "item": item})
    payload = [
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": SITE_NAME,
            "url": SITE_URL,
            "inLanguage": "es-AR",
        },
        {
            "@context": "https://schema.org",
            "@type": "ItemList",
            "name": "Este finde en Mar del Plata",
            "itemListElement": items,
        },
    ]
    return json.dumps(payload, ensure_ascii=False, indent=2).replace("</", "<\\/")


def render_footer(last_run: dict) -> str:
    updated = format_updated(last_run)
    updated_html = f"<p>Actualizado {esc(updated)}</p>" if updated else ""
    return (
        '<footer class="foot">'
        '<div class="foot__in">'
        '<div class="foot__brand">'
        '<p class="foot__mark">Cartelera<span>.</span></p>'
        "<p>Mar del Plata · Argentina</p>"
        "</div>"
        '<p class="foot__note">Datos de <b>agenda municipal</b>, <b>Articket</b>, <b>CultuTickets</b> y <b>Club TRI</b>. '
        "La compra se hace en el sitio oficial de cada ticketera.</p>"
        f'<div class="foot__meta">{updated_html}</div>'
        "</div>"
        "</footer>"
    )


def events_payload(events: list[dict], today: date) -> dict:
    """Everything app.js needs, inlined so the page never fetches anything."""
    start, end = weekend_window(today)
    next_start, next_end = next_weekend_window(today)
    seven_start, seven_end = window_bounds("7days", today)
    return {
        "site": {"name": SITE_NAME, "url": SITE_URL},
        "today": today.isoformat(),
        "windows": {
            "weekend": {"start": start.isoformat(), "end": end.isoformat()},
            "next_weekend": {"start": next_start.isoformat(), "end": next_end.isoformat()},
            "7days": {"start": seven_start.isoformat(), "end": seven_end.isoformat()},
        },
        "events": [
            {
                "id": event["slug"],
                "title": event["display_title"],
                "venue_id": event["venue_id"],
                "venue_name": event["venue_name"],
                "address": event["address"],
                "dates": event["dates"],
                "time": event["time"],
                "is_free": event["is_free"],
                "type": event.get("type"),
                "price_label": event["price_label"],
                "ticket_url": event["ticket_url"],
                "image_url": event["image_url"],
            }
            for event in events
        ],
    }


def render_index(
    events: list[dict],
    last_run: dict,
    today: date,
    registry: list[dict] | None = None,
    editorial: dict | None = None,
) -> str:
    groups = group_by_date(events)
    start, end = weekend_window(today)
    weekend = [event for event in events if matches_window(event["dates"], "weekend", today)]
    has_weekend = bool(weekend)
    default_view = "weekend" if has_weekend else "all"
    cutoffs = price_cutoffs(events)
    big_slugs = frozenset(event["slug"] for event in events if is_big(event, cutoffs))
    rails_list = select_rails(events, today, editorial=editorial)
    featured = render_featured(pick_featured(events, today, editorial=editorial))
    rails = render_rails(rails_list)
    venue_options_html = venue_options(events, registry)
    venue_count = len(venue_options_html) if registry is not None else None
    agenda_bar = render_agenda_bar(events, groups, today, default_view, registry)
    filter_sheet = render_filter_sheet(events, venue_options_html)
    if events:
        empty_html = (
            '<p class="empty-state" id="empty-state" hidden>'
            "No hay eventos con esos filtros. "
            '<button type="button" data-clear-filters>Limpiar filtros</button>'
            "</p>"
        )
    else:
        empty_html = '<p class="empty-state" id="empty-state">No hay eventos cargados todavía.</p>'
    payload = json.dumps(events_payload(events, today), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    title = f"{SITE_NAME} — Qué hay este finde en Mar del Plata"
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(SITE_DESCRIPTION)}">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#040b1c">
<link rel="canonical" href="{esc(SITE_URL)}">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:locale" content="es_AR">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(SITE_DESCRIPTION)}">
<meta property="og:url" content="{esc(SITE_URL)}">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="assets/style.css">
<script type="application/ld+json">
{render_json_ld(weekend)}
</script>
</head>
<body>
<a class="skip-link" href="#agenda">Saltar a la agenda</a>
{render_header(rails_list)}
<main class="shell">
{render_intro(events, today, venue_count)}
{featured}
{rails}
{render_agenda(groups, today, default_view, agenda_bar, big_slugs)}
{filter_sheet}
{empty_html}
{render_footer(last_run)}
</main>
<script id="events-data" type="application/json">{payload}</script>
<script src="assets/filter.js"></script>
<script src="assets/app.js"></script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Build entry point
# ---------------------------------------------------------------------------


def build(data_dir: Path = DEFAULT_DATA_DIR, out_dir: Path = DEFAULT_OUT_DIR, today: date | None = None) -> dict:
    """Generate the static site; returns a small stats summary."""
    today = today or today_in_art()
    events, registry, last_run = collect_site_events(data_dir, today)
    editorial = load_editorial(data_dir)
    slugs = {event["slug"] for event in events}
    unmatched = [
        slug
        for key in ("pin", "hide", "exclude", "music")
        for slug in editorial[key]
        if slug not in slugs
    ]
    venue_keys = {normalize_key(event.get("venue_name")) for event in events}
    excluded_venues = set()
    for raw_venue in editorial["excludeVenues"]:
        venue_key = normalize_key(raw_venue)
        if not venue_key or venue_key not in venue_keys:
            unmatched.append(raw_venue)
        else:
            excluded_venues.add(venue_key)
    title_keys = [_title_key(event) for event in events]
    patterns = [normalize_key(pattern) for pattern in editorial["excludeTitles"]]
    for raw_pattern, pattern in zip(editorial["excludeTitles"], patterns):
        if not pattern or not any(pattern in key for key in title_keys):
            unmatched.append(raw_pattern)
    # S1: curated exclusions, title patterns, venue names and the automatic
    # non-music type (title keywords or source Teatro category) keep non-music
    # out of every surface. `music` rescues reviewed music that the type
    # filter would drop.
    excluded = set(editorial["exclude"])
    music = set(editorial["music"])
    active_patterns = [pattern for pattern in patterns if pattern]
    events = [
        event
        for event in events
        if event["slug"] not in excluded
        and not any(pattern in _title_key(event) for pattern in active_patterns)
        and normalize_key(event.get("venue_name")) not in excluded_venues
        and (
            event["slug"] in music
            or (
                event.get("type") not in NON_MUSIC_TYPES
                and CATEGORY_TYPES.get(normalize_key(event.get("category"))) != "teatro"
            )
        )
    ]
    # S2: the published catalog is music only, so every row and payload entry
    # names that one type instead of a stale empty/Teatro/Danza classification.
    for event in events:
        event["type"] = "musica"
    weekend_count = sum(1 for event in events if matches_window(event["dates"], "weekend", today))

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "assets").mkdir(exist_ok=True)
    (out_dir / "index.html").write_text(
        render_index(events, last_run, today, registry=registry, editorial=editorial), encoding="utf-8"
    )
    shutil.copyfile(ASSETS_SRC / "style.css", out_dir / "assets" / "style.css")
    shutil.copyfile(ASSETS_SRC / "filter.js", out_dir / "assets" / "filter.js")
    shutil.copyfile(ASSETS_SRC / "app.js", out_dir / "assets" / "app.js")
    shutil.copyfile(ASSETS_SRC / "favicon.svg", out_dir / "favicon.svg")

    return {
        "today": today.isoformat(),
        "upcoming": len(events),
        "weekend": weekend_count,
        "venues": len(venue_options(events, registry)),
        # Editorial slugs go stale when an event passes or its title changes:
        # the summary names them so they can be cleaned up.
        "editorial_unmatched": unmatched,
        "files": ["index.html", "assets/style.css", "assets/filter.js", "assets/app.js", "favicon.svg"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the Cartelera MDP static site.")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="output directory (default: site/)")
    parser.add_argument("--today", default=None, help="override today's date (YYYY-MM-DD), for deterministic builds")
    args = parser.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else None
    stats = build(out_dir=Path(args.out), today=today)
    print(f"{SITE_NAME} -> {args.out}")
    print(f"today: {stats['today']}")
    print(f"upcoming events: {stats['upcoming']}")
    print(f"weekend events: {stats['weekend']}")
    print(f"venues: {stats['venues']}")
    for slug in stats["editorial_unmatched"]:
        print(f"editorial: no event matches {slug}")
    for name in stats["files"]:
        print(f"  wrote {Path(args.out) / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
