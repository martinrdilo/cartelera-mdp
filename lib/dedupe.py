"""Cross-source dedupe.

Strategy:
1. Gate: events only compare inside the same canonical venue (registry id,
   normalized raw name fallback).
2. Night match: a function that starts between 00:00 and 05:59 belongs to
   the night of the previous calendar day, so the gates compare operating
   nights instead of calendar dates. Only cross-source pairs read the two
   ambiguities: a start of exactly 00:00 may name the night of its own date
   as well as the one before it, and an untimed row also answers its calendar
   date — but two 00:00 placeholders match on their own date alone, and one
   source writes its own calendar consistently, so its own rows keep the
   exact night. A side without known sessions (range without recurrence
   info, parse failure) falls back to its start date.
3. Exact join: the same seller event page on both sides — the seller's own
   id when it has one (`/evento/<id>` and `/evento/<slug>-<id>` are one
   Bombo event), else the page slug — when the known nights intersect or one
   side has none (sellers reuse one page for every function of a show). A
   source that names its event record in the page it publishes (Dogma's
   `/web/event/<id>`, Venti's `/evento/<urlName>` built from the API record)
   carries that record on the ticket side too, so a row whose ticket page is
   another row's own page (`raw_url`) is that row's event.
4. Title fallback: exact name evidence first (a title whose tokens spell one
   token of the other, or the same name behind a wrapper noun such as
   "Fiesta"/"Noche"), then rapidfuzz token_set_ratio over normalized titles,
   threshold ~85 (tuned against the live corpus; see REPORT.md). A title that
   only repeats its own venue ("SABADO 9/1 JONES" at Jones) names no show
   and is not name evidence.
5. Cross-venue identities: the same significant tokens in another billing
   order, or a bare series title (brand plus a format word or the other
   row's venue word) against a title that opens with that brand, join across
   venue spellings when the night matches. The venue field can be a zone or
   an event name, so the title is the stronger evidence there. A venue string
   is free text (class B): the registry learns every spelling the corpus
   proves is one room (`data/venues.json`), and an identical title on one
   night still joins across two different strings when the row names the
   artist, a city or no room at all, guarded by start time and price.
6. Artist-only row: a discovery row from a competitor agenda that
   republishes an artist feed (Bandsintown) and whose title is exactly a
   two-word artist name joins the only event at its venue and date when that
   event carries a non-aggregator listing, the start times do not contradict
   it, no member sells the show on another ticket page, and the agenda did
   not already name another artist alone.
7. Date-only title: a title that names only its date ("08 enero 2027")
   carries no name evidence, so it joins one venue+date candidate instead of
   opening a second card beside the real event.
8. Midnight window: two rows of one room on one operating night, one of
   which starts between 00:00 and 05:59, and whose titles share a title token
   that names the show are one function under two names (the municipal agenda
   names the party, the seller the occasion), when start times and prices
   agree. The same predicate the site guard
   (`verify.duplicates.site_row_findings`) reports as `night_crossing`.
9. Shared brand: one room and one night are one show when both titles open
   with the same brand and only the tail differs (“Caudillo - Homenaje a
   Ricardo Iorio” against the night's bill), or when a cycle prefix bills the
   other row's name at its tail (“CICLO ROCK A BUEN PUERTO - … - ULTRASAW”),
   and the pair names a price inside the spread dedupe accepts. Both start
   times have to be known for the brand join: without them the brand is the
   only datum, and one brand with two tails on one night is also what a
   series that runs several programmes looks like. Genre, wrapper and
   occasion words are never the brand; a title that names one function of
   the show (“1er FUNCIÓN”, “19hs”) stands aside, so a series that runs
   several programmes a night stays apart.
10. Program row: a series the room publishes night by night (the same title
   skeleton, weekday and date tokens removed, on three or more nights) joins
   the only line-up row of one of those nights; with two or more line-ups
   competing the night is ambiguous and the rule joins none.

Returns clusters of >= 2 events with per-pair evidence.
"""

import re
from datetime import date, timedelta
from urllib.parse import urlparse

from rapidfuzz import fuzz

from lib.sources import AGGREGATOR_SOURCES
from lib.venues import normalize_name, resolve, venue_key

# Hosts whose URL path ends in a stable event slug (exact join signal).
TICKET_HOSTS = (
    "articket.com.ar",
    "cultutickets.com",
    "passline.com",
    "ticketmas.ar",
    "ticketek.com.ar",
    "venti.live",
    "wearebombo.com",
    "tuentrada.com",
    "plateanet.com",
    "unica-cartelera.com.ar",
    "flashpass.com.ar",
)

# A readable page slug names the page; these sources name the event record
# itself in the URL, so the page is the event. Dogma's `/web/event/<id>` is
# its record id, and Venti's `/evento/<urlName>` is built from the record the
# API returns (`collectors/venti.py`), whatever organiser segment follows it.
DOGMA_EVENT_HOST = "getdogma.app"
VENTI_EVENT_HOST = "venti.live"

DEFAULT_THRESHOLD = 85

# CultuTickets embeds date and city prefixes in titles ("VIER 16 DE OKTUBRE
# MDP UNA OBRA REDONDA"). Qué Hacemos prints its dates with dots after the
# weekday ("JUE 24.12 - XMAS ..."). They are stripped before title comparison
# so they neither create nor block matches. Source titles stay untouched.
_WEEKDAY = r"(?:lun|mar|mi[eé]|jue|vie|s[aá]b|dom)[a-záéíóú]*\.?"
_MONTH = r"(?:ene|feb|mar|abr|may|jun|jul|ago|sep|set|oct|okt|nov|dic)[a-záéíóú]*"
_TITLE_DATE_PREFIX_RE = re.compile(
    rf"^(?:{_WEEKDAY}\s+)?"
    rf"(?:\d{{1,2}}\s*[./-]\s*\d{{1,2}}(?:\s*[./-]\s*\d{{2,4}})?"
    rf"|\d{{1,2}}\s+de\s+{_MONTH}(?:\s+\d{{4}})?"
    rf"|\d{{1,2}}\s*[./-]\s*{_MONTH}(?:\s*[./-]\s*\d{{2,4}})?"
    rf"|\d{{1,2}}\s+{_MONTH}(?:\s+\d{{4}})?)"
    rf"(?:\s+(?:mdp|mar\s+del\s+plata)\b)?\s*[-–:]?\s*",
    re.IGNORECASE,
)


# Venue fingerprint: the registry (data/venues.json via lib.venues) resolves
# every known spelling to a canonical id; unknown venues fall back to their
# normalized raw name. See REPORT.md for the venue inventory.
def canonical_venue(value):
    """Canonical fingerprint: registry id when resolvable, else normalized raw."""
    return venue_key(value)


def normalize_text(value):
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    return normalize_name(value)


def _event_segment(host, segments):
    """The URL segment naming the seller's event page (not its venue/lineup).

    Ticketek puts the event first and the venue second
    (`/hairspray/teatro-tronador`), so its event slug is the first segment;
    the other sellers end their URLs with the event slug. Flashpass can
    append a seller segment after it (`.../eventos/<event>/<vendedor>`) and
    Venti the organiser (`.../evento/<event>/umano`), so both name the
    segment after their marker.
    """
    if "ticketek.com.ar" in host:
        return segments[0]
    if "flashpass.com.ar" in host and "eventos" in segments:
        return segments[segments.index("eventos") + 1]
    if VENTI_EVENT_HOST in host and "evento" in segments:
        return segments[segments.index("evento") + 1]
    return segments[-1]


def extract_slug(url):
    """Return "<host>:<event-slug>" for known ticket hosts, else None."""
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if not any(known in host for known in TICKET_HOSTS):
        return None
    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]
    if not segments:
        return None
    return f"{host}:{_event_segment(host, segments).lower()}"


# The seller's own event id, which outlives the readable slug placed around
# it. Bombo serves one event under both `/evento/<hex>` and
# `/evento/<readable-slug>-<hex>` (Cual Pinta links the first, Bombo the
# second); Flashpass and Alpogo append a numeric id to the slug. The query
# string and fragment only carry tracking, never another event.
HEX_ID_HOSTS = ("wearebombo.com",)
NUMERIC_ID_HOSTS = ("flashpass.com.ar", "alpogo.com")
_HEX_EVENT_ID_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{16,64})$", re.IGNORECASE)
_NUMERIC_EVENT_ID_RE = re.compile(r"-(\d{3,})$")


def canonical_seller_id(url):
    """Return "<host>:<the seller's event id>" for that event, else None.

    Two rows of the same seller event must share one identity even when the
    readable slug or the query string differs: `/evento/6ac79...` and
    `/evento/ano-nuevo-en-mute-miss-monique-6ac79...` are one Bombo event,
    and a Flashpass/Alpogo page keeps its trailing numeric id. Sellers
    without an opaque id (Passline, Ticketek) return None: their readable
    slug names the page, not the event, so it cannot prove two rows are one
    show.
    """
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]
    if not segments:
        return None
    segment = _event_segment(host, segments)
    if any(known in host for known in HEX_ID_HOSTS):
        match = _HEX_EVENT_ID_RE.search(segment)
        if match:
            return f"{host}:{match.group(1).lower()}"
    if any(known in host for known in NUMERIC_ID_HOSTS):
        match = _NUMERIC_EVENT_ID_RE.search(segment)
        if match:
            return f"{host}:{match.group(1)}"
    return None


def seller_identity(url):
    """One identity for one seller event page, whatever its URL shape.

    The seller's own event id outlives the readable slug it is wrapped in
    (`/evento/<id>` and `/evento/<slug>-<id>` are one Bombo event), so it is
    the page identity when the seller has one. Sellers without an opaque id
    are identified by their page slug alone.
    """
    return canonical_seller_id(url) or extract_slug(url)


def event_record_identity(url):
    """The event record a page URL names, when the source keys one.

    Stronger than a readable page slug: Bombo's hex id, a Flashpass/Alpogo
    trailing number, Dogma's event id and Venti's event page all name the
    event itself, not a page a seller typed. Two rows naming one record are
    one event, and a row whose ticket page is another row's own page
    (`raw_url`) is that row's event.
    """
    canonical = canonical_seller_id(url)
    if canonical:
        return canonical
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]
    if not segments:
        return None
    if DOGMA_EVENT_HOST in host and "event" in segments:
        return f"{host}:{segments[segments.index('event') + 1].lower()}"
    if VENTI_EVENT_HOST in host and "evento" in segments:
        return f"{host}:{segments[segments.index('evento') + 1].lower()}"
    return None


def _event_pages(event):
    """(page, kind) for every page that names one event for this row.

    The ticket page is the seller's own event id when it has one, else the
    readable slug. A source that names its event record in the page it
    publishes adds that record: Dogma keeps the ficha at
    `/web/event/<id>` and Qué Hacemos links that page as its `ticket_url`, so
    the two rows meet on the record even though their ticket URLs differ.
    """
    ticket_page = seller_identity(event.ticket_url)
    if ticket_page:
        kind = (
            "canonical_seller_id"
            if canonical_seller_id(event.ticket_url) == ticket_page
            else "ticket_slug"
        )
        yield ticket_page, kind
    for url in (event.ticket_url, event.raw_url):
        record = event_record_identity(url)
        if record and record != ticket_page:
            yield record, "event_record"


# Standalone numeric date tokens ("22.10", "31/10", "16-10-2026") appear in
# Bombo/Venti/Articket titles. Some sources put a space before the separator
# ("Mariano Mellino 08 .01.2027"); the token still names the date. Remove it
# anywhere in the title for matching; the source title itself stays untouched.
_DATE_TOKEN_RE = re.compile(
    r"(?<!\d)\d{1,2}\s*[./-]\s*\d{1,2}(?:\s*[./-]\s*\d{2,4})?(?!\d)"
)
# Spanish date phrases ("Colyn 21 noviembre 2026", "Solomun 2 enero 2027")
# name the event's date, not a different show: strip them for matching.
_SPANISH_MONTH = (
    r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|setiembre|octubre|noviembre|diciembre)"
)
_SPANISH_DATE_PHRASE_RE = re.compile(
    rf"(?<!\d)\d{{1,2}}\s*(?:de\s+)?{_SPANISH_MONTH}(?:\s*(?:de\s+)?\d{{2,4}})?(?!\d)",
    re.IGNORECASE,
)
# Edition markers ("Vol. 3", "Volumen III", "Edición 2") name the same event's
# edition, not a different show; strip them for matching only.
_EDITION_RE = re.compile(
    r"\b(?:vol(?:umen)?|edici[oó]n)\.?\s*(?:[ivxlcdm]+|\d+)\b",
    re.IGNORECASE,
)


def strip_title_noise(title):
    """Remove date/city noise (prefix, standalone dates, separators) before matching."""
    cleaned = _TITLE_DATE_PREFIX_RE.sub("", title or "")
    cleaned = _DATE_TOKEN_RE.sub(" ", cleaned)
    cleaned = _SPANISH_DATE_PHRASE_RE.sub(" ", cleaned)
    cleaned = _EDITION_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[|]+", " ", cleaned)
    return " ".join(cleaned.split()).strip(" -–,:|")


def _names_an_event(event):
    """True when the title says which event it is, not only when it happens.

    "08 enero 2027" is the date alone: `strip_title_noise` leaves nothing, so
    the title carries no name evidence and no title rule can pair it.
    """
    return bool(normalize_text(strip_title_noise(event.title)))


def title_similarity(title_a, title_b):
    """token_set_ratio over normalized titles (0-100)."""
    return fuzz.token_set_ratio(
        normalize_text(strip_title_noise(title_a)),
        normalize_text(strip_title_noise(title_b)),
    )


# Connectors and venue words do not identify an event. Removing them lets
# "Diego Torres - Mi Norte y Mi Sur" match "Diego Torres en Arena Mardel Plata"
# once the venue+date gate already holds. "mdq" is the city nickname, like
# "mdp"/"mardel": two Vinmusic editions at one hotel share "VINMUSIC MDQ", so
# the place must not become the evidence that names the show.
_TITLE_STOPWORDS = {
    "a", "al", "and", "con", "de", "del", "el", "en", "la", "las", "lo",
    "los", "o", "para", "por", "presenta", "presentan", "the", "u", "un",
    "una", "y", "vs", "mar", "plata", "mardel", "mdp", "mdq",
}


def _venue_tokens(event):
    raw = event.venue_name or event.venue_raw or ""
    if "," in raw:
        raw = raw.split(",", 1)[0]
    return set(normalize_text(raw).split())


def _significant_tokens(event):
    """Title tokens with connectors and the event's own venue removed."""
    tokens = normalize_text(strip_title_noise(event.title)).split()
    venue = _venue_tokens(event)
    return [token for token in tokens if token not in _TITLE_STOPWORDS and token not in venue]


def _all_tokens_match(shorter, longer, threshold=85.0):
    """True when every token of `shorter` has a close token in `longer`."""
    if len(shorter) < 2 or len(longer) < 2:
        return None
    scores = []
    for token in shorter:
        score = max(fuzz.ratio(token, other) for other in longer)
        if score < threshold:
            return None
        scores.append(score)
    return round(float(min(scores)), 1)


def _core_title_match(event_a, event_b):
    """One title's significant tokens are contained in the other's."""
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    if len(tokens_a) <= len(tokens_b):
        return _all_tokens_match(tokens_a, tokens_b)
    return _all_tokens_match(tokens_b, tokens_a)


def _prefix_title_match(event_a, event_b):
    """The first two significant tokens (usually the artist) fuzzy-match."""
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    if len(tokens_a) < 2 or len(tokens_b) < 2:
        return None
    scores = [fuzz.ratio(tokens_a[index], tokens_b[index]) for index in range(2)]
    if min(scores) < 88:
        return None
    return round(float(min(scores)), 1)


def _single_token_match(event_a, event_b):
    """A one-token title (e.g. "DANTE") inside the other title's tokens."""
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    if len(tokens_a) == 1 and len(tokens_b) > 1:
        short, longer = tokens_a[0], tokens_b
    elif len(tokens_b) == 1 and len(tokens_a) > 1:
        short, longer = tokens_b[0], tokens_a
    else:
        return None
    if len(short) < 4 or short in _GENRE_WORDS:
        return None
    score = max(fuzz.ratio(short, token) for token in longer)
    return round(float(score), 1) if score >= 90 else None


# Wrapper nouns name the kind of night, not which one: the municipal agenda
# lists a party by its own name ("Fiesta La Nosti") while the seller appends
# the anniversary bill, and Cual Pinta brands the same party ("¡FIESTA EN MAR
# DEL RASTONE! 50% RASTA, 50% STONE") that CultuTickets sells as "NOCHE
# RASTONE".
_NIGHT_WRAPPER_WORDS = {
    "fiesta", "fiestas", "fieston", "noche", "noches", "show", "shows",
    "party", "previa",
}

# Genres and formats name a kind of night too, never which one: "Fiesta Rock"
# and "Rock de Cámara" are two shows at one venue on one date. Titles here are
# already normalized (lowercase, accents dropped), so only single-token forms.
_GENRE_WORDS = (
    "rock", "pop", "jazz", "trap", "house", "techno", "cumbia", "cuarteto",
    "folklore", "folclore", "reggae", "funk", "soul", "electronica", "indie",
    "punk", "metal", "hiphop", "rap", "salsa", "bachata", "tango", "blues",
    "acustico", "sinfonico", "orquesta", "festival", "fiesta", "noche",
    "party", "live", "show", "concierto", "recital", "edition", "edicion",
)


def _wrapper_name_is_weak(event):
    """True when a wrapper title keeps only genre/format words as its name.

    This is the gate before the fuzzy fallback, so it stays stricter than
    `_name_is_weak` (the wrapper rule's own check): a fuzzy score must not
    rest on a short multi-token name, while a named wrapper may still match by
    the rule above.
    """
    tokens = set(_significant_tokens(event))
    name = tokens - _NIGHT_WRAPPER_WORDS
    return bool(tokens & _NIGHT_WRAPPER_WORDS) and (
        not name or all(len(token) < 5 or token in _GENRE_WORDS for token in name)
    )


def _name_is_weak(name):
    """True when a wrapper title's own name cannot identify the event.

    A single short token ("90s") or a genre/format word ("Rock") names a kind
    of night, not which one; a multi-token name ("Plop Bom") is a name even
    when one of its tokens is short.
    """
    if not name or all(token in _GENRE_WORDS for token in name):
        return True
    if len(name) == 1:
        return len(next(iter(name))) < 5
    return all(len(token) < 3 for token in name)


def _wrapper_title_match(event_a, event_b):
    """One title is the other's own name behind a wrapper noun.

    Match only when one side carries a wrapper token, that side's tokens once
    the wrapper is removed are a subset of the other side's significant
    tokens, and every surviving name token is at least five characters and
    absent from the genre/format list. Both directions run on the token sets,
    so the outcome is identical when the rows swap and a genre name ("Fiesta
    Rock") cannot stand as the name in either order.
    """
    tokens_a = set(_significant_tokens(event_a))
    tokens_b = set(_significant_tokens(event_b))
    for wrapped, other in ((tokens_a, tokens_b), (tokens_b, tokens_a)):
        if not wrapped & _NIGHT_WRAPPER_WORDS:
            continue
        name = wrapped - _NIGHT_WRAPPER_WORDS
        if name and len(name) <= 3 and name <= other and not _name_is_weak(name):
            return 100.0
    return None


def _concatenated_title_match(event_a, event_b):
    """One title's tokens spell a whole token of the other title.

    Articket glues the festival name into a single word and appends the bill
    ("RETROPARTUZAFEST - CHARLY MORENO Y LOS CHIKILINES"), so the municipal
    title ("Retropartuza Fest") never matches token by token. The rule is
    symmetric: both directions are tried, so it does not matter which side
    carries the concatenated name (the seller may glue it on either side).
    The joined name must be a whole token on the other side and at least
    eight characters, so a short title cannot match a morpheme of an
    unrelated one.
    """
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    for short, longer in ((tokens_a, tokens_b), (tokens_b, tokens_a)):
        if len(short) < 2:
            continue
        joined = "".join(short)
        if len(joined) >= 8 and joined in longer:
            return 100.0
    return None


def _single_significant_token(event):
    """The only significant token when the title reduces to one ("Colyn")."""
    tokens = _significant_tokens(event)
    if len(tokens) == 1 and len(tokens[0]) >= 4:
        return tokens[0]
    return None


def series_prefix_conflict(event_a, event_b):
    """True when two titles share a long series prefix but differ in the entry.

    A series publishes every entry under one shared prefix, and it need not
    announce itself: a film festival ("41° Festival Internacional de Cine:
    <film>") does, a concert cycle ("Concierto de Piano Barroco: <pianist>")
    does not. Because no marker list covers every such prefix, the guard does
    not try to recognise one: any three-token opening whose tails are
    dissimilar may hide two entries, so a fuzzy score inflated by that
    opening is not evidence. Only a signal that proves one event on its own
    (the shared ticket slug, decided before this guard) may still join the
    rows.
    """
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    common = 0
    for token_a, token_b in zip(tokens_a, tokens_b):
        if fuzz.ratio(token_a, token_b) < 90:
            break
        common += 1
    if common < 3:
        return False
    tail_a = " ".join(tokens_a[common:])
    tail_b = " ".join(tokens_b[common:])
    if not tail_a or not tail_b:
        return False
    return fuzz.token_set_ratio(tail_a, tail_b) < 85


# --- Reported duplicates (correcciones de agenda, S4) ---------------------
# The pairs below were published twice on the site. Each rule names the
# evidence it joins on and leaves a counter-example in tests/test_dedupe.py,
# so a later widening cannot silently pull a different show in.

_CREDIT_PREPOSITIONS = {"por", "con", "feat", "ft"}
_FORMAT_WORDS = {"fiesta", "fieston", "fest", "party", "festival"}


def _venue_word_tokens(event):
    """Words of the event's own venue name, before the address."""
    raw = (event.venue_name or event.venue_raw or "").split(",", 1)[0]
    return set(normalize_text(raw).split())


def _permuted_title_match(event_a, event_b):
    """Both titles carry exactly the same significant tokens, in any order.

    One source writes "Nick Warren - Sunset Night" and another "Sunset Night
    - Nick Warren": the billing order is not a different show. Requiring the
    whole token set (not a subset) and at least three tokens keeps a two-word
    generic title and any title that adds an act or an edition out.
    """
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    if len(tokens_a) < 3 or len(tokens_a) != len(tokens_b):
        return None
    if tokens_a == tokens_b or sorted(tokens_a) != sorted(tokens_b):
        return None
    return 100.0


def _credit_title_match(event_a, event_b):
    """A bare two-token artist name the other title credits after "por"/"con".

    "David Lebón" is the artist; "Seru Girán por Lebón y Aznar" is the same
    show because it names him as the performer. A title that credits another
    surname, or that keeps only one word before the preposition, does not
    match.
    """
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    for name, other in ((tokens_a, event_b), (tokens_b, event_a)):
        if len(name) != 2:
            continue
        if any(token in _GENRE_WORDS or token in _NIGHT_WRAPPER_WORDS for token in name):
            continue
        if any(len(token) < 3 for token in name):
            continue
        surname = name[-1]
        if len(surname) < 5:
            continue
        words = normalize_text(strip_title_noise(other.title)).split()
        for index, word in enumerate(words[:-1]):
            if word not in _CREDIT_PREPOSITIONS:
                continue
            if fuzz.ratio(words[index + 1], surname) < 90:
                continue
            if index < 2:
                continue
            return 100.0
    return None


def _series_title_match(event_a, event_b):
    """One title is the brand plus a format/venue word; the other opens alike.

    "WASABI FEST" and "WASABI La Fiesta mas Picante" are one recurring party:
    the first names only the brand and its format, the second opens with the
    same brand and a format word, and the rest is a tagline. "Sunset en
    Gardens" names the brand plus the other row's venue short name ("Casa
    Calamar Gardens") while that row says "SUNSET ELECTRÓNICA". A title that
    keeps another event word ("WASABI AFTER BEACH") is not bare and stays
    apart, and a tail that names only the bare row's own venue never crosses
    to a different venue spelling.
    """
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    venue_words = _venue_word_tokens(event_a) | _venue_word_tokens(event_b)
    allowed_tails = _FORMAT_WORDS | set(_GENRE_WORDS) | venue_words
    same_venue = venue_key(event_a.venue_name or event_a.venue_raw) == venue_key(
        event_b.venue_name or event_b.venue_raw
    )
    for bare_tokens, other_tokens, other in (
        (tokens_a, tokens_b, event_b),
        (tokens_b, tokens_a, event_a),
    ):
        if len(bare_tokens) != 2 or len(other_tokens) < 2:
            continue
        brand, tail = bare_tokens
        if len(brand) < 5 or brand in _GENRE_WORDS or brand in _NIGHT_WRAPPER_WORDS:
            continue
        if other_tokens[0] != brand or tail == other_tokens[1]:
            continue
        if tail not in _FORMAT_WORDS and tail not in venue_words:
            continue
        # A format-only tail is not enough to cross venue spellings: the bare
        # title must name the other row's venue for that ("Sunset en
        # Gardens"), and a word of its own venue proves nothing about the
        # other night.
        if not same_venue and tail not in _venue_word_tokens(other):
            continue
        if other_tokens[1] not in allowed_tails:
            continue
        return 100.0
    return None


def _artist_feed_listing(event):
    """True when the row's own page is an artist feed (Bandsintown).

    Qué Hacemos republishes the Bandsintown feed, whose pages are artist
    pages, so a two-word title there is the artist's name. The same agenda
    also republishes seller pages (Plateanet obra), whose short titles name
    the show instead ("CANCIONES DEL ALMA"), so only the artist feed makes a
    title an artist name.
    """
    host = urlparse(event.raw_url or "").netloc.lower()
    return "bandsintown.com" in host


def _bare_artist_name(event):
    """True when an artist feed lists the event as exactly a two-word name."""
    if not _artist_feed_listing(event):
        return False
    tokens = _significant_tokens(event)
    if len(tokens) != 2 or any(len(token) < 3 for token in tokens):
        return False
    if any(token in _GENRE_WORDS or token in _NIGHT_WRAPPER_WORDS for token in tokens):
        return False
    return max(len(token) for token in tokens) >= 5


def _ticket_identity_conflict(event, members):
    """True when the row's own ticket page is absent from every cluster member.

    A row that carries its own sale page is not a discovery-only row: when no
    member shares that page, it is a second show at the same venue and date
    (Auditorium 20/12: Plateanet 33381 vs 32489). A row without a known page
    adds no evidence either way.
    """
    own = extract_slug(event.ticket_url)
    if own is None:
        return False
    return own not in {extract_slug(member.ticket_url) for member in members}


def _same_source_artist_conflict(event, members):
    """True when the cluster already holds another artist-only row of its source.

    The agenda publishing the event and the artist alone ("Sunset Night -
    Nick Warren" plus "Nicolas Rada") is the case the join exists for. Two
    artist-only rows of the same agenda are two shows, unless the event's own
    title names the joining artist too (CCAVE 11/12: "Isla Mujeres, Mora y los
    Metegoles" holds both acts).
    """
    same_source = [
        member
        for member in members
        if member.source == event.source and _bare_artist_name(member)
    ]
    if not same_source:
        return False
    if all(
        normalize_text(strip_title_noise(member.title))
        == normalize_text(strip_title_noise(event.title))
        for member in same_source
    ):
        return False
    return not any(
        member.source not in AGGREGATOR_SOURCES
        and _core_title_match(member, event) is not None
        for member in members
    )


def venue_group_key(event):
    """Grouping key: canonical venue fingerprint."""
    return canonical_venue(event.venue_name or event.venue_raw)


def occurrences_of(event):
    """Known session dates; falls back to the start date when none are known."""
    if event.occurrences:
        return set(event.occurrences)
    return {event.date_start} if event.date_start else set()


def _minutes_of_day(value):
    """Minutes since midnight for an "HH:MM" start time, None when absent."""
    if not value or ":" not in value:
        return None
    hour, minute = value.split(":", 1)
    try:
        return int(hour) * 60 + int(minute)
    except ValueError:
        return None


# The operating night: a function that starts between 00:00 and 05:59 belongs
# to the night of the previous calendar day (S2 class A). The date gate keeps
# the night, not the calendar day the seller wrote, so "Jue 31 · 20:00" and
# "Vie 1 · 01:00" meet. 06:00 is a morning function and stays on its date.
NIGHT_END_MINUTES = 6 * 60


def night_date(day, time):
    """The night a function starts on, from its date and start time.

    An unknown time stays on its own date: the row cannot say which night it
    is, so it is not moved on a guess (see `_nights_match` for the rows that
    still name both nights: the 00:00 placeholder and the untimed row).
    """
    minutes = _minutes_of_day(time)
    if minutes is not None and minutes < NIGHT_END_MINUTES:
        return day - timedelta(days=1)
    return day


def _crosses_midnight(event):
    """True when the row's start time is between 00:00 and 05:59."""
    minutes = _minutes_of_day(event.time)
    return minutes is not None and minutes < NIGHT_END_MINUTES


def _occurrence_dates(event):
    """The calendar dates the row publishes, whichever night they belong to."""
    return {date.fromisoformat(day) for day in occurrences_of(event)}


def _exact_nights(event):
    """The night each known session belongs to (`night_date`), no ambiguity."""
    return {night_date(day, event.time) for day in _occurrence_dates(event)}


def _nights_of(event):
    """Every night the row's known sessions can name.

    A start of exactly 00:00 is ambiguous: sources use it as a placeholder for
    "that night", so the row names the night of its own date as well as the
    night before it. `_nights_match` decides when that ambiguity may bridge a
    pair; two placeholders are not one night for sharing the date between
    them.
    """
    days = _occurrence_dates(event)
    nights = {night_date(day, event.time) for day in days}
    if _minutes_of_day(event.time) == 0:
        nights |= days
    return nights


def _nights_match(event_a, event_b):
    """Whether the two rows can name the same night (`night_date`).

    The priority is one night, not one calendar day, so the same party written
    "Jue 31 · 20:00" by one source and "Vie 1 · 01:00" by another is one
    event, while two rows on consecutive nights stay two even when one of them
    starts after midnight.

    Two ambiguities are read, and both only across sources:

    - A start of exactly 00:00 is a placeholder for "that night", so the row
      also answers the night of its own date. It bridges a row with a real
      time (`00:00` on 7/1 against the party at `23:30` that night) but never
      another placeholder: two 00:00 rows on consecutive dates would share
      the date between them, and they are two nights.
    - A row with no time cannot say which night it means, so its date may also
      answer the other row's calendar date: Qué Hacemos publishes "Miss
      Monique" untimed on 01/01 for the night that began on 31/12.

    One seller writes its own calendar consistently, so its own two rows keep
    the exact night: its 00:00 and 23:00 rows of one date are two functions,
    and its untimed row does not borrow the other row's date.
    """
    nights_a = _exact_nights(event_a)
    nights_b = _exact_nights(event_b)
    if nights_a & nights_b:
        return True
    if event_a.source == event_b.source:
        return False
    minutes_a = _minutes_of_day(event_a.time)
    minutes_b = _minutes_of_day(event_b.time)
    if minutes_a is None or minutes_b is None:
        untimed, other = (
            (event_a, event_b) if minutes_a is None else (event_b, event_a)
        )
        return bool(
            _occurrence_dates(untimed)
            & (_exact_nights(other) | _occurrence_dates(other))
        )
    if minutes_a == 0 and minutes_b == 0:
        return False
    if minutes_a == 0:
        return bool(_occurrence_dates(event_a) & nights_b)
    if minutes_b == 0:
        return bool(_occurrence_dates(event_b) & nights_a)
    return False


def _dates_match(event_a, event_b):
    """The two rows must be able to name one night (see `_nights_match`)."""
    return _nights_match(event_a, event_b)


def _times_compatible(event_a, event_b):
    """Two start times do not contradict one event unless they are far apart.

    Sources disagree by minutes (doors 23:30, start 23:55) and past midnight
    ("01:00" is the night of the same date), but four hours apart is a second
    function at a venue that runs two. A missing time leaves the question
    open; this is a guard for the artist-only join, not a date rule.
    """
    first, second = _minutes_of_day(event_a.time), _minutes_of_day(event_b.time)
    if first is None or second is None:
        return True
    difference = abs(first - second)
    return min(difference, 24 * 60 - difference) <= 120


def _slug_dates_compatible(event_a, event_b):
    """A shared ticket page joins one night, so known nights must intersect.

    Sellers keep one slug for every function of a show
    ("cumbia-grande-en-el-tri" serves both the 22/11 and the 19/12 night at
    Club TRI), so the slug alone is not proof of one event. When either side
    carries no session list the slug stays the only evidence and the pair
    joins.
    """
    occurrences_a = set(event_a.occurrences or [])
    occurrences_b = set(event_b.occurrences or [])
    if occurrences_a and occurrences_b:
        return _nights_match(event_a, event_b)
    return True


def _display_venue(event):
    """Registry display name when resolvable, else the source's own name."""
    raw = event.venue_name or event.venue_raw
    resolved = resolve(raw)
    return resolved[1] if resolved else raw


def _names_only_its_venue(event):
    """True when the title says no more than the room it already names.

    "SABADO 9/1 JONES" at Jones repeats the venue once the date is gone: it
    names no show, so it cannot be the name evidence that pairs two rows
    (Jones runs a different party every night of the week under that title).
    The sale page still joins the two rows, and the venue+date gate still
    holds for the caller.
    """
    tokens = set(normalize_text(strip_title_noise(event.title)).split())
    return bool(tokens) and tokens <= _venue_tokens(event)


# --- The room is a string (S2 class B) -----------------------------------
# A venue field is free text, so one room reaches dedupe under several
# spellings: the registry alias, the beach strip and the room together
# ("Playas Alfar - Balneario 11 - Samsara Beach"), the artist's own name, or
# the bare city. The gate compares one fingerprint, so two rows of one show
# never met. The registry learns every spelling the corpus proves is the same
# room (`data/venues.json`, via lib.venues); what no entry can prove is closed
# by the two rules below.

# Occasion words name the night, not the show: "NEW YEAR'S EVE" at two beach
# clubs is two parties (S3), so a title made only of them is not name evidence.
_OCCASION_WORDS = {
    "ano", "nuevo", "new", "year", "years", "eve", "nye", "navidad",
    "christmas", "xmas", "nochebuena",
}

# What dedupe already accepts as one show's seller spread reaches 3.75x in
# this corpus (140 clusters with two prices: p95 3.12x), so four times is the
# first factor outside it: a wider gap contradicts one event.
MAX_PRICE_RATIO = 4.0


def _prices_compatible(event_a, event_b):
    """Two prices do not contradict one show unless far outside its spread."""
    first, second = event_a.price_min, event_b.price_min
    if not first or not second:
        return True
    low, high = sorted((float(first), float(second)))
    return high <= low * MAX_PRICE_RATIO


def _venue_names_a_room(event):
    """True when the venue field names a room the other row can contradict.

    A blank field, the bare city and the event's own title (the band's name in
    the venue field of its own show) name no room at all, so they cannot stand
    as a *different* room beside the other row's venue.
    """
    raw = event.venue_name or event.venue_raw or ""
    if not normalize_text(raw):
        return False
    if normalize_text(raw) == normalize_text(event.city or ""):
        return False
    return not _names_only_its_venue(event)


def _title_name_tokens(event):
    """The title's own words, keeping a room the title also names.

    `_significant_tokens` drops the row's venue words, which is wrong here: an
    artist-as-venue row carries its own title in the venue field, so every
    token would disappear. Connectors still go.
    """
    tokens = normalize_text(strip_title_noise(event.title)).split()
    return [token for token in tokens if token not in _TITLE_STOPWORDS]


def _names_a_show(tokens):
    """True when the tokens hold a word that names a show, not a kind of night."""
    return any(
        len(token) >= 3
        and token not in _GENRE_WORDS
        and token not in _NIGHT_WRAPPER_WORDS
        and token not in _FORMAT_WORDS
        and token not in _OCCASION_WORDS
        for token in tokens
    )


def _venue_spellings_meet(event_a, event_b):
    """Whether two different venue strings can still be one room.

    Two strings name one room when one of them spells the other out ("Faro
    Norte" inside "Microdestileria Restinga Gin - Faro Norte"), or when a side
    names no room at all. Two rooms the registry knows, and two unrelated
    unknown strings, stay two rooms: a title alone cannot overrule a venue,
    because a tour plays two theatres the same night.
    """
    if not (_venue_names_a_room(event_a) and _venue_names_a_room(event_b)):
        return True
    words_a = _venue_word_tokens(event_a)
    words_b = _venue_word_tokens(event_b)
    return bool(words_a) and bool(words_b) and (
        words_a <= words_b or words_b <= words_a
    )


def _cross_venue_title_match(event_a, event_b):
    """One visible title on one night, whatever room each row names.

    The municipal agenda sells Fiestom Festival at the zone ("Faro Norte"),
    the seller at the microdestilería in it; ElevenFlow publishes El Plan de
    La Mariposa with the band's name in the venue field. Two different strings
    of one show, so the venue gate keeps them apart for ever. Identical
    normalized titles on the same night are the same show when the strings can
    still be one room (`_venue_spellings_meet`), the title names a show, and
    start times and prices do not contradict it. Two rows that both name real
    rooms need at least two words of title before this edge overrules the
    venue gate.
    """
    if venue_group_key(event_a) == venue_group_key(event_b):
        # One canonical room: the venue pass owns the pair and every title
        # rule it already has, so this edge would only record it twice.
        return None
    title_a = normalize_text(strip_title_noise(event_a.title))
    title_b = normalize_text(strip_title_noise(event_b.title))
    if not title_a or title_a != title_b:
        return None
    if not _venue_spellings_meet(event_a, event_b):
        return None
    tokens = _title_name_tokens(event_a)
    if not _names_a_show(tokens):
        return None
    if len(tokens) < 2 and _venue_names_a_room(event_a) and _venue_names_a_room(event_b):
        return None
    # Two identical titles never share a prefix with different tails, so the
    # series guard cannot fire today; it stays as the guard on the day this
    # identity widens from whole titles to names.
    if series_prefix_conflict(event_a, event_b):
        return None
    if not _times_compatible(event_a, event_b):
        return None
    if not _prices_compatible(event_a, event_b):
        return None
    return 100.0


# --- One brand, two tails (S2 class C) -------------------------------------
# The municipal agenda bills a show by its headliner plus what the night is
# ("Caudillo - Homenaje a Ricardo Iorio"); the seller bills the same night by
# the headliner plus the rest of the bill ("CAUDILLO - PARCAS SANGRIENTAS -
# MUTILACION NACIONAL"). One room and one night already hold (the venue gate
# and the date gate of the caller); the shared brand is what says the two
# bills are one show.

_WEEKDAY_WORDS = {
    "lun", "lunes", "mar", "martes", "mie", "miercoles", "jue", "jueves",
    "vie", "viernes", "sab", "sabado", "dom", "domingo",
}
_MONTH_WORDS = {
    "ene", "enero", "feb", "febrero", "abr", "abril", "may", "mayo", "jun",
    "junio", "jul", "julio", "ago", "agosto", "sep", "sept", "set",
    "setiembre", "septiembre", "oct", "okt", "octubre", "nov", "noviembre",
    "dic", "diciembre",
}

# Words that name a kind of night, the occasion, or the listing itself: they
# cannot be the brand that identifies one show (S3: two New Year's Eve parties
# are not one party). `_TITLE_STOPWORDS` already drops the connectors, and the
# genre/wrapper lists already hold "fiesta" and the format words.
_GENERIC_BRAND_WORDS = (
    set(_GENRE_WORDS)
    | set(_NIGHT_WRAPPER_WORDS)
    | set(_OCCASION_WORDS)
    | _WEEKDAY_WORDS
    | _MONTH_WORDS
    | {"ciclo"}
)

# A decade is one brand in every spelling the sources use: "80´s", "80's",
# "80s" and "80" all reach the token list as the digits plus an optional
# plural, so the comparison reads the digits alone.
_DECADE_TOKEN_RE = re.compile(r"^(\d{2})s?$")

# One function of a show, not the show: an ordinal entry ("1er", "2da"), the
# word itself ("primera función"), or the start hour written in the title
# ("19hs", "23hs").
_FUNCTION_TOKEN_RE = re.compile(
    r"^(?:\d{1,2}(?:er|ra|ro|da|do|ta|to|mo|vo|no)|funcion|funciones|\d{1,2}hs?)$"
)


def _brand_token(event):
    """The title's first name token, skipping the words that name a kind of night."""
    for token in _significant_tokens(event):
        if token in _GENERIC_BRAND_WORDS:
            continue
        return token
    return None


def _brand_key(token):
    """One brand in every spelling: a decade keeps only its digits."""
    match = _DECADE_TOKEN_RE.match(token)
    return match.group(1) if match else token


def _names_a_function(title):
    """True when the title names one function of a show instead of the show."""
    tokens = normalize_text(title).split()
    return any(_FUNCTION_TOKEN_RE.match(token) for token in tokens)


def _brand_score(event_a, event_b):
    """Both bills open with the same brand, or None."""
    first, second = _brand_token(event_a), _brand_token(event_b)
    if not first or not second:
        return None
    score = fuzz.ratio(_brand_key(first), _brand_key(second))
    return round(float(score), 1) if score >= 90 else None


def _start_and_price_hold(event_a, event_b):
    """Class C's own guards: one night's start window and one price spread.

    The premise of the rule is a *sale* listing: the seller bills one night and
    an agenda names it. A price is what makes a row that listing, and every
    pair of the corpus that this rule joins names one. Without it, the only
    datum left is the brand, and a brand that comes back with different tails
    on one night is also what a series with several programmes looks like
    (Candlelight runs different setlists the same night at the Colón, VINMUSIC
    two editions of one hotel evening), so the brand alone stands aside.
    """
    if not (event_a.price_min or event_b.price_min):
        return False
    return _times_compatible(event_a, event_b) and _prices_compatible(event_a, event_b)


def _shared_brand_match(event_a, event_b):
    """One brand at the head of two bills of one night (S2 class C).

    "Caudillo - Homenaje a Ricardo Iorio" and "CAUDILLO - PARCAS SANGRIENTAS -
    MUTILACION NACIONAL" are the tribute and the bill of one Abbey Road night;
    the tails diverge, the brand does not. Both start times have to be known:
    without them the only datum left is the brand, and one brand with two tails
    on one night is also what a series with several programmes looks like
    (Candlelight runs different setlists the same night at the Colón). Start
    times and prices still have to agree, and a title that names one function
    of the show stands aside: a shared brand cannot say which function a row
    is, and the seller writes the hour into the title ("1er. Función - 19HS.")
    while the venue writes it in its own time field (S3: Boom Boom Kid's two
    functions stay two cards).
    """
    if _names_a_function(event_a.title) or _names_a_function(event_b.title):
        return None
    if (
        _minutes_of_day(event_a.time) is None
        or _minutes_of_day(event_b.time) is None
    ):
        return None
    if not _start_and_price_hold(event_a, event_b):
        return None
    return _brand_score(event_a, event_b)


_CYCLE_MARKERS = {"ciclo"}


def _cycle_billing_match(event_a, event_b):
    """A cycle title whose tail bills the other row's name (S2 class C).

    "CICLO ROCK A BUEN PUERTO - NICOLAS CENTURION - ULTRASAW" is the cycle's
    night for Ultrasaw, and the other row says exactly that ("Ultrasaw presenta
    su propuesta..."). The cycle words name the series, so the name that
    identifies the show sits at the tail: a title that opens with the marker
    joins the row whose brand the tail bills, and a tail that does not name it
    (": ... - NICOLAS CENTURION" alone) is the cycle's other night.
    """
    if not _start_and_price_hold(event_a, event_b):
        return None
    tokens_a = _significant_tokens(event_a)
    tokens_b = _significant_tokens(event_b)
    for cycle_tokens, other in ((tokens_a, event_b), (tokens_b, event_a)):
        if not cycle_tokens or cycle_tokens[0] not in _CYCLE_MARKERS:
            continue
        brand = _brand_token(other)
        if not brand:
            continue
        key = _brand_key(brand)
        if any(fuzz.ratio(key, _brand_key(token)) >= 90 for token in cycle_tokens[1:]):
            return 100.0
    return None


# --- A program row and its line-up (S2 class D) ----------------------------
# A club publishes its weekly night as a dated row per date ("UMN ELECTRONIK |
# Vie 15 de Enero") while an agenda publishes that night's line-up alone
# ("Sasha y John Digweed, 15.01.2027"). The series row is the one whose title
# skeleton, weekday and date tokens removed, comes back on three or more
# nights at that room; its night's only line-up row is that night's bill.
PROGRAM_MIN_NIGHTS = 3


def _title_skeleton(title):
    """The title with weekday and date tokens removed (a program's own name)."""
    tokens = normalize_text(strip_title_noise(title)).split()
    return " ".join(
        token
        for token in tokens
        if token not in _WEEKDAY_WORDS and token not in _MONTH_WORDS
    )


def _names_its_own_night(event):
    """True when the title carries a weekday or the row's own room.

    "MARTES 05/1 JONES X PULEM" at Jones lists the date and the room itself, so
    it is a parallel listing of the night, not a line-up billing; a billing
    names the artists alone ("Sasha y John Digweed, 15.01.2027"). S3's Jones
    night sells two different parties, and this is what keeps the second one
    out of the series' card.
    """
    tokens = normalize_text(event.title).split()
    return any(token in _WEEKDAY_WORDS for token in tokens) or bool(
        set(tokens) & _venue_tokens(event)
    )


def _night_crossing_match(event_a, event_b):
    """One function published under two names across the same midnight window.

    The municipal agenda names the party it knows ("Saoko Fiesta Post Brindis")
    and the seller names the occasion ("SAOKO NAVIDAD"), both at Casa del Mar
    on Christmas night at 00:30. What makes them one row is what the site guard
    already treats as a duplicate: one room, one operating night
    (`_nights_match`), a side that starts between 00:00 and 05:59, and a shared
    title token that names the show — the wrapper word alone ("Fiesta Rock"
    against "Fiesta Pop") names no party. Start times and prices still have to
    agree, and a weekday apart is not the same night (La Carpa's Cachengue Fest
    against the WASABI of two nights before).
    """
    if not (_crosses_midnight(event_a) or _crosses_midnight(event_b)):
        return None
    if not _nights_match(event_a, event_b):
        return None
    shared = {
        token
        for token in set(_significant_tokens(event_a)) & set(_significant_tokens(event_b))
        if token not in _GENERIC_BRAND_WORDS
    }
    if not shared:
        return None
    if not _times_compatible(event_a, event_b):
        return None
    if not _prices_compatible(event_a, event_b):
        return None
    return 100.0


def _pair_evidence(event_a, event_b, threshold):
    slug_a = extract_slug(event_a.ticket_url)
    slug_b = extract_slug(event_b.ticket_url)
    if slug_a and slug_a == slug_b:
        return {"kind": "ticket_slug", "score": 100.0, "slug": slug_a}
    if _names_only_its_venue(event_a) or _names_only_its_venue(event_b):
        return None
    if event_a.source == event_b.source:
        # Fuzzy matching is for the same event published by different sources.
        # Within one source, near titles usually mean different shows that
        # share a venue, date or series prefix (e.g. film-festival screenings).
        # Only an exact normalized title is evidence of a duplicate there.
        title_a = normalize_text(strip_title_noise(event_a.title))
        title_b = normalize_text(strip_title_noise(event_b.title))
        if title_a and title_a == title_b:
            return {"kind": "title_fuzzy", "score": 100.0}
        # Municipal truncations ("Patricia Luca - Ahora Solo Faltas Tú." vs
        # "Patricia Lucas") are the same show: accept core-token containment.
        core_score = _core_title_match(event_a, event_b)
        if core_score is not None:
            return {"kind": "title_core", "score": core_score}
        single_score = _single_token_match(event_a, event_b)
        if single_score is not None:
            return {"kind": "title_core", "score": single_score}
        return None
    if series_prefix_conflict(event_a, event_b):
        return None
    credit_score = _credit_title_match(event_a, event_b)
    if credit_score is not None:
        return {"kind": "title_credit", "score": credit_score}
    concatenated_score = _concatenated_title_match(event_a, event_b)
    if concatenated_score is not None:
        return {"kind": "title_core", "score": concatenated_score}
    wrapper_score = _wrapper_title_match(event_a, event_b)
    if wrapper_score is not None:
        return {"kind": "title_core", "score": wrapper_score}
    # Identical titles name one event whatever they say ("Fiesta Fa"); a
    # wrapper that keeps only a genre or format ("Fiesta Rock") names none,
    # so the fuzzy subset signal must not merge two shows on that word.
    same_title = normalize_text(strip_title_noise(event_a.title)) == normalize_text(
        strip_title_noise(event_b.title)
    )
    if not same_title and (_wrapper_name_is_weak(event_a) or _wrapper_name_is_weak(event_b)):
        return None
    score = title_similarity(event_a.title, event_b.title)
    if score >= threshold:
        return {"kind": "title_fuzzy", "score": round(float(score), 1)}
    core_score = _core_title_match(event_a, event_b)
    if core_score is not None:
        return {"kind": "title_core", "score": core_score}
    prefix_score = _prefix_title_match(event_a, event_b)
    if prefix_score is not None:
        return {"kind": "title_prefix", "score": prefix_score}
    # A one-token title inside the other side's bill is the same event, not a
    # second function: one source publishes the artist alone ("Joystick") and
    # the other lists the whole night ("JOYSTIK presenta Diarios de Humo junto
    # a (Sideral)"). The artist's own blurb names the same show.
    single_score = _single_token_match(event_a, event_b)
    if single_score is not None:
        return {"kind": "title_core", "score": single_score}
    # Same room, same night, one brand and two tails (S2 class C), after the
    # night-crossing edge: that edge's evidence is what the site guard already
    # reports for the pairs it covers, so it keeps the pair when both apply.
    crossing_score = _night_crossing_match(event_a, event_b)
    if crossing_score is not None:
        return {"kind": "night_crossing", "score": crossing_score}
    cycle_score = _cycle_billing_match(event_a, event_b)
    if cycle_score is not None:
        return {"kind": "title_cycle", "score": cycle_score}
    brand_score = _shared_brand_match(event_a, event_b)
    if brand_score is not None:
        return {"kind": "title_brand", "score": brand_score}
    return None


def _event_ref(event):
    return f"{event.source}:{event.source_event_id}"


def cluster_events(events, threshold=DEFAULT_THRESHOLD):
    """Cluster duplicate events; returns a list of clusters with evidence.

    Venue groups gate title matching, but a shared seller event page joins
    events across venues: the same page is the same event even when one
    source publishes the wrong venue. The page still has to name a shared
    night.

    Each cluster: {"venue": canonical id or normalized name,
    "venue_name": display name, "dates": known session dates (union of the
    members), "events": [...], "pairs": [...]}.

    A row whose title is only its date ("08 enero 2027") names nothing, so it
    joins the single named cluster at its venue and date that another source
    names and that holds no unnamed row yet; each root takes at most one, and
    two nameless rows never join, so the clusters never depend on input order.
    """
    # Positions are within the dated events: every structure below (parent,
    # titles, pages, venue groups) indexes this list, never `events`.
    indexed = list(enumerate(event for event in events if event.date_start))
    if not indexed:
        return []

    parent = list(range(len(indexed)))
    # A cluster may hold at most one title per source: the same-source rule
    # must also hold transitively, or a cross-source bridge can merge two
    # distinct shows of one source (e.g. two Halloween shows). Strong identity
    # signals (shared seller event page, core-token containment) still allow
    # the legitimate truncated variants of one show.
    titles = {
        index: {event.source: (normalize_text(strip_title_noise(event.title)), event)}
        for index, event in indexed
    }
    # Every row's own event pages (`_event_pages`): the seller's event id when
    # it has one, else the page slug, plus the record a source names in the
    # page it publishes. One notion of page identity, used by the page edge
    # below and by the same-source title check.
    pages = {
        index: {page for page, _kind in _event_pages(event)}
        for index, event in indexed
    }
    # Roots that already received a nameless row. `titles` cannot answer this:
    # the merge lets the receiving root's named title overwrite the empty one,
    # so the nameless row would leave no evidence behind.
    nameless_roots = set()

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def corroborating_sources(event, root_titles, own_source):
        """Sources in the cluster that independently name this event."""
        sources = set()
        if _names_only_its_venue(event):
            return sources
        for source, (_title, other_event) in root_titles.items():
            if source == own_source:
                continue
            if _names_only_its_venue(other_event):
                continue
            if _core_title_match(event, other_event) is not None:
                sources.add(source)
            elif _single_token_match(event, other_event) is not None:
                sources.add(source)
            elif title_similarity(event.title, other_event.title) >= DEFAULT_THRESHOLD:
                sources.add(source)
        return sources

    def same_source_pair_corroborated(event_a, event_b, combined, own_source):
        """True when one shared third source names both same-source events.

        Requiring the same source for both is what stops two different shows
        at one venue/date from merging just because each has its own bridge.
        """
        if not (_single_significant_token(event_a) or _single_significant_token(event_b)):
            return False
        shared = corroborating_sources(event_a, combined, own_source) & corroborating_sources(
            event_b, combined, own_source
        )
        return bool(shared)

    def same_source_corroboration(left, right):
        """Evidence for two same-source rows joined through a third source."""
        left_event = indexed[left][1]
        right_event = indexed[right][1]
        combined = {**titles[find(left)], **titles[find(right)]}
        if same_source_pair_corroborated(
            left_event, right_event, combined, left_event.source
        ):
            return {"kind": "title_corroborated", "score": 100.0}
        return None

    def compatible(left_root, right_root):
        if pages[left_root] & pages[right_root]:
            return True
        for source, (title, event) in titles[left_root].items():
            if source not in titles[right_root]:
                continue
            other_title, other_event = titles[right_root][source]
            if other_title == title:
                continue
            page_left = seller_identity(event.ticket_url)
            page_right = seller_identity(other_event.ticket_url)
            if page_left and page_left == page_right:
                continue
            if _core_title_match(event, other_event) is not None:
                continue
            if _single_token_match(event, other_event) is not None:
                continue
            if _credit_title_match(event, other_event) is not None:
                continue
            # Two titles from the same source can still name one event when
            # one reduces to a single artist token and a shared third source
            # in the two clusters corroborates both (Qué Hacemos publishes
            # both "MUTE OPENING" and "Colyn 21 noviembre 2026" for the
            # opening, and Bombo names both). The single-token requirement
            # keeps two distinct two-artist shows (e.g. "HALLOWEEN KIDS" /
            # "HALLOWEEN NICO MATTIOLI") apart even when a combined bridge
            # lists both.
            combined = {**titles[left_root], **titles[right_root]}
            if same_source_pair_corroborated(event, other_event, combined, source):
                continue
            return False
        return True

    def union(left, right):
        root_left, root_right = find(left), find(right)
        if root_left == root_right:
            return True
        if not compatible(root_left, root_right):
            return False
        parent[root_right] = root_left
        titles[root_left] = {**titles[root_left], **titles[root_right]}
        pages[root_left] = pages[root_left] | pages[root_right]
        # The mark follows the surviving root; the absorbed one is never a root
        # again, so its stale entry can no longer match.
        if root_left in nameless_roots or root_right in nameless_roots:
            nameless_roots.add(root_left)
        return True

    pairs = []

    # Cross-venue page edges: one event page is the same event when both sides
    # name a shared night. The seller's own event id is the identity when there
    # is one (the bare and the titled Bombo page are one event), else the page
    # slug, and a source that names its event record in the page it publishes
    # adds that record (`_event_pages`): the row that links another source's
    # ficha as its ticket meets the row that publishes it. Sellers reuse a page
    # for every night of a show, so the date gate applies here too.
    by_page = {}
    page_kinds = {}
    for index, event in indexed:
        for page, kind in _event_pages(event):
            by_page.setdefault(page, []).append(index)
            page_kinds.setdefault(page, kind)
    for page, positions in by_page.items():
        kind = page_kinds[page]
        positions = sorted(set(positions))
        for offset, other in enumerate(positions[1:], start=1):
            # Every compatible earlier row, not just the first: a multi-night
            # page bridges rows that share only one night each, and anchoring
            # on a single candidate made the result depend on input order.
            anchors = [
                candidate
                for candidate in positions[:offset]
                if _slug_dates_compatible(indexed[candidate][1], indexed[other][1])
            ]
            for anchor in anchors:
                union(anchor, other)
                # One record per compatible anchor: the union above merges all
                # of them, so naming only the last one hid the rest of the
                # bridge and tied the evidence to the input order. Sorting the
                # two refs makes each record read the same in either order.
                first, second = sorted(
                    (
                        _event_ref(indexed[anchor][1]),
                        _event_ref(indexed[other][1]),
                    )
                )
                pairs.append(
                    {
                        "a": first,
                        "b": second,
                        "kind": kind,
                        "score": 100.0,
                        "slug": page,
                    }
                )

    # Cross-venue title identities: one visible title on one night (the class-B
    # edge), billing order and bare series rows. The venue field can be a zone
    # ("Playa Grande"), an event name or the artist, so a title that is exactly
    # the same words on the same night is stronger evidence than the venue
    # spelling; the series rule needs the bare title to name only the brand
    # plus a format or the other row's venue word. The buckets are operating
    # nights, not calendar dates: the same night reaches the corpus written
    # 23:30 on D and 00:30 on D+1, and the identical-title edge has to see the
    # pair (R3-003).
    by_night = {}
    for index, event in indexed:
        for night in _nights_of(event):
            by_night.setdefault(night, []).append(index)
    seen_pairs = set()
    for positions in by_night.values():
        for left_position, left in enumerate(positions):
            for right in positions[left_position + 1 :]:
                pair_key = (min(left, right), max(left, right))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                left_event = indexed[left][1]
                right_event = indexed[right][1]
                if not _dates_match(left_event, right_event):
                    continue
                rules = [(_cross_venue_title_match, "title_identical")]
                if left_event.date_start == right_event.date_start:
                    # Billing order and the series rule keep the scope they had:
                    # one calendar date on both sides.
                    rules += [
                        (_permuted_title_match, "title_permuted"),
                        (_series_title_match, "title_series"),
                    ]
                evidence = None
                for rule, kind in rules:
                    score = rule(left_event, right_event)
                    if score is not None:
                        evidence = {"kind": kind, "score": score}
                        break
                if evidence is None:
                    continue
                if not union(left, right):
                    continue
                pairs.append(
                    {
                        "a": _event_ref(left_event),
                        "b": _event_ref(right_event),
                        **evidence,
                    }
                )

    # Venue edges: title evidence inside the same canonical venue.
    groups = {}
    for index, event in indexed:
        groups.setdefault(venue_group_key(event), []).append(index)
    for group in groups.values():
        for left_position, left in enumerate(group):
            for right in group[left_position + 1 :]:
                if not _dates_match(indexed[left][1], indexed[right][1]):
                    continue
                evidence = _pair_evidence(indexed[left][1], indexed[right][1], threshold)
                if evidence is None:
                    continue
                if not union(left, right):
                    continue
                pairs.append(
                    {
                        "a": _event_ref(indexed[left][1]),
                        "b": _event_ref(indexed[right][1]),
                        **evidence,
                    }
                )

    # Second pass: same-source rows that a cross-source member corroborates.
    # "Colyn 21 noviembre 2026" and "MUTE OPENING" are both Qué Hacemos, but
    # Bombo and Cual Pinta list the same opening; the single-artist title may
    # join the cluster after the cross-source edges above are built.
    for group in groups.values():
        for left_position, left in enumerate(group):
            for right in group[left_position + 1 :]:
                if indexed[left][1].source != indexed[right][1].source:
                    continue
                if find(left) == find(right):
                    continue
                if not _dates_match(indexed[left][1], indexed[right][1]):
                    continue
                evidence = same_source_corroboration(left, right)
                if evidence is None:
                    continue
                if not union(left, right):
                    continue
                pairs.append(
                    {
                        "a": _event_ref(indexed[left][1]),
                        "b": _event_ref(indexed[right][1]),
                        **evidence,
                    }
                )

    named_roots = {
        find(index) for index, event in indexed if _names_an_event(event)
    }

    # A row that is only an artist's name carries no event name. When the
    # competitor agenda republishes a discovery feed (Bandsintown, AllMusic
    # Parties) it publishes the artist alone; that row belongs to the only
    # event of its venue and date when the event carries a real listing and
    # the start times do not contradict it (Nicolas Rada is billed inside the
    # only Sunset Night at La Normandina on 02/01). It cannot contradict a
    # name it does not carry, so the join skips `compatible()` like the
    # date-only pass below; two named events leave it unanswered, a root with
    # only competitor agendas proves nothing, times hours apart are a second
    # function, and the two negative identities below (its own ticket page and
    # another artist-only row of the same agenda) keep a second sale page out.
    members_by_root = {}
    for index in range(len(indexed)):
        members_by_root.setdefault(find(index), []).append(index)
    for group in groups.values():
        for position in sorted(group):
            event = indexed[position][1]
            if event.source not in AGGREGATOR_SOURCES or not _bare_artist_name(event):
                continue
            own = find(position)
            if members_by_root.get(own) != [position]:
                continue
            group_roots = {find(other) for other in group}
            candidates = set()
            for root in group_roots:
                if root == own or root not in named_roots:
                    continue
                members = members_by_root.get(root)
                if not members:
                    continue
                if all(_bare_artist_name(indexed[member][1]) for member in members):
                    continue
                root_sources = {indexed[member][1].source for member in members}
                if not root_sources - set(AGGREGATOR_SOURCES):
                    continue
                if root_sources <= {event.source}:
                    continue
                member_events = [indexed[member][1] for member in members]
                if _ticket_identity_conflict(event, member_events):
                    continue
                if _same_source_artist_conflict(event, member_events):
                    continue
                matching = [
                    indexed[member][1]
                    for member in members
                    if _dates_match(event, indexed[member][1])
                ]
                if matching and all(
                    _times_compatible(event, other) for other in matching
                ):
                    candidates.add(root)
            if len(candidates) != 1:
                continue
            target = candidates.pop()
            parent[own] = target
            titles[target] = {**titles[own], **titles[target]}
            pages[target] = pages[target] | pages[own]
            joined = members_by_root.pop(own)
            members_by_root[target] = members_by_root[target] + joined
            anchor = min(
                (indexed[member][1] for member in members_by_root[target]),
                key=_event_ref,
            )
            pairs.append(
                {
                    "a": _event_ref(event),
                    "b": _event_ref(anchor),
                    "kind": "title_artist_only",
                    "score": 100.0,
                }
            )

    # A title that names only its date ("08 enero 2027") carries no name
    # evidence, so no title rule can pair it: it would publish its own card
    # beside the event the venue and date already offer. It joins one of them,
    # never several, because a nameless row must not bridge two real events.
    # The rule is symmetric: which side carries the date does not matter, and
    # it cannot fire between two named titles.
    for group in groups.values():
        for position in sorted(group, key=lambda index: _event_ref(indexed[index][1])):
            event = indexed[position][1]
            if _names_an_event(event):
                continue
            own = find(position)
            if own in named_roots:
                continue
            candidates = set()
            for other in group:
                root = find(other)
                # Only a root that names itself may receive a nameless row.
                if root not in named_roots or root in candidates:
                    continue
                if not _dates_match(event, indexed[other][1]):
                    continue
                # Within one source a fuzzy name is not evidence, so a
                # same-source row is never a candidate here either.
                if set(titles[root]) <= {event.source}:
                    continue
                # A root may receive at most one nameless row, from any
                # source: two of them cannot say which event they are, so the
                # second one would publish a distinct event in the same card.
                if root in nameless_roots:
                    continue
                candidates.add(root)
            if len(candidates) == 1:
                target = candidates.pop()
            else:
                # Several events share the venue and date. The row adds no
                # name, so it cannot say which one it is: join the one its own
                # source has not already named, and only when that one is
                # unambiguous.
                silent = [
                    root for root in candidates if event.source not in titles[root]
                ]
                if len(silent) != 1:
                    continue
                target = silent[0]
            # A nameless title cannot contradict a named one, so this join
            # skips `compatible()`: the candidate keeps its own titles.
            parent[own] = target
            titles[target] = {**titles[own], **titles[target]}
            pages[target] = pages[target] | pages[own]
            nameless_roots.add(target)
            pairs.append(
                {
                    "a": _event_ref(event),
                    "b": _event_ref(indexed[target][1]),
                    "kind": "title_absent",
                    "score": 100.0,
                }
            )

    # A recurring program row (S2 class D) is the series a room publishes night
    # by night; the only line-up row of one of those nights is its bill. Three
    # separate rows on three nights make a program: a single row listing
    # several dates is already one card, so it never becomes one.
    program_rows = set()
    for group in groups.values():
        by_skeleton = {}
        for position in group:
            skeleton = _title_skeleton(indexed[position][1].title)
            if skeleton:
                by_skeleton.setdefault(skeleton, []).append(position)
        for positions in by_skeleton.values():
            nights = {
                night
                for position in positions
                for night in _nights_of(indexed[position][1])
            }
            if len(positions) >= PROGRAM_MIN_NIGHTS and len(nights) >= PROGRAM_MIN_NIGHTS:
                program_rows.update(positions)
    for _venue, group in sorted(groups.items()):
        ordered = sorted(group, key=lambda index: _event_ref(indexed[index][1]))
        for position in ordered:
            if position not in program_rows:
                continue
            event = indexed[position][1]
            own = find(position)
            candidates = {}
            joined_line_up = False
            for other in ordered:
                other_event = indexed[other][1]
                # A second program is not a line-up, and one source that lists
                # the night twice is listing two shows, not one billing.
                if other in program_rows or other_event.source == event.source:
                    continue
                if not _dates_match(event, other_event):
                    continue
                if not _times_compatible(event, other_event):
                    continue
                # A line-up bills artists, so it names an event: a row whose
                # title is only its date is the date-only pass's business.
                if not _names_an_event(other_event):
                    continue
                if _names_its_own_night(other_event):
                    continue
                root = find(other)
                if root == own:
                    # The page identity already put this night's line-up in the
                    # cluster: any second line-up is another one, so the series
                    # row still cannot say which (S2-D, the UMANO 29/01 night
                    # whose two line-ups are billed apart).
                    joined_line_up = True
                    continue
                candidates.setdefault(root, other_event)
            if joined_line_up or len(candidates) != 1:
                # Two or more line-ups of one night: the series row cannot say
                # which one it is, so none of them joins (no guessing).
                continue
            target, line_up = next(iter(candidates.items()))
            # A program title names the series, not the show, so it cannot veto
            # the line-up's own name: `compatible()` compares titles and would
            # refuse the pair this rule exists for.
            parent[own] = target
            titles[target] = {**titles[own], **titles[target]}
            pages[target] = pages[target] | pages[own]
            pairs.append(
                {
                    "a": _event_ref(event),
                    "b": _event_ref(line_up),
                    "kind": "program_line_up",
                    "score": 100.0,
                }
            )

    components = {}
    for index, event in indexed:
        components.setdefault(find(index), []).append(event)
    clusters = []
    for members in components.values():
        if len(members) < 2:
            continue
        refs = {_event_ref(event) for event in members}
        dates = sorted({date for event in members for date in occurrences_of(event)})
        clusters.append(
            {
                "venue": venue_group_key(members[0]),
                "venue_name": _display_venue(members[0]),
                "dates": dates,
                "events": [event.to_dict() for event in members],
                "pairs": [p for p in pairs if p["a"] in refs and p["b"] in refs],
            }
        )
    return clusters
