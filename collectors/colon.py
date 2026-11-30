"""Teatro Municipal Colón collector (mardelplata.gob.ar/colonprogramacion).

The monthly program is malformed Drupal 7 HTML: two ``div.well.span5`` columns
whose wrapper ``<p>`` contains one nested ``<p>`` per visible line. The
collector reads those lines in document order, tracks the month header
(OCTUBRE) across both columns, and turns every "<weekday> <day> a las <time>
hs" line into one raw record with its title, description lines and price
lines. Raw records stay JSON-ready so they can be stored as evidence.

The month header is not a line: in the October 2026 page it was its own
``<p>`` ("OCTUBRE"), but in the December 2026 page it is bare text inside a
wrapper ``<div>``, so both shapes are read. A page whose dated lines have no
month anywhere raises instead of emitting records ``normalize()`` would drop.
"""

import hashlib
import re
import sys
from datetime import date

import requests
from bs4 import BeautifulSoup, Comment, NavigableString

from lib.schema import Event

BASE = "https://www.mardelplata.gob.ar"
LIST_URL = f"{BASE}/colonprogramacion"
USER_AGENT = "cartelera-mdp-pipeline/0.2 (local research)"
SOURCE = "colon"
VENUE_NAME = "Teatro Municipal Colón"
CITY = "Mar del Plata"
YEAR_WINDOW_DAYS = 180

_MONTHS = {
    "ENERO": 1,
    "FEBRERO": 2,
    "MARZO": 3,
    "ABRIL": 4,
    "MAYO": 5,
    "JUNIO": 6,
    "JULIO": 7,
    "AGOSTO": 8,
    "SEPTIEMBRE": 9,
    "SETIEMBRE": 9,
    "OCTUBRE": 10,
    "NOVIEMBRE": 11,
    "DICIEMBRE": 12,
}
_TIME = r"(\d{1,2})(?::(\d{2}))?"
_DATE_RE = re.compile(
    r"^(Lunes|Martes|Mi[eé]rcoles|Jueves|Viernes|S[aá]bado|Domingo)"
    rf"\s+(\d{{1,2}})\s+a\s+las\s+{_TIME}(?:\s+y\s+{_TIME})?\s*hs?\.?$",
    re.IGNORECASE,
)
_PRICE_HINT_RE = re.compile(r"entrada|localidad|\$|gratuit|libre", re.IGNORECASE)
_PRICE_AMOUNT_RE = re.compile(r"\$\s*([\d.,]+)")
_LINE_BLOCK_TAGS = ("p", "div")


def _fetch_page():
    response = requests.get(
        LIST_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )
    response.raise_for_status()
    return response.text


def _clean_line(text):
    return " ".join(text.split())


def _column_lines(node):
    """Yield the visible lines of one program column, in document order.

    Drupal wraps the whole column in nested ``<p>``/``<div>`` containers, so a
    line is either an innermost block (a ``<p>`` read as a whole, its inline
    tags joined by spaces) or the bare text that sits directly inside a
    wrapper ``<div>`` -- the shape the month header takes since the December
    2026 page (``<div>DICIEMBRE<br/><br/><p>...</p></div>``).
    """
    for child in node.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            text = _clean_line(str(child))
            if text:
                yield text
            continue
        name = getattr(child, "name", None)
        if name is None or name == "br":
            continue
        if child.find(_LINE_BLOCK_TAGS) is None:
            # Innermost block: the whole element is one visible line.
            text = _clean_line(child.get_text(" "))
            if text:
                yield text
            continue
        if name in _LINE_BLOCK_TAGS:
            yield from _column_lines(child)
            continue
        # An inline element that still wraps blocks (rare): keep its text.
        text = _clean_line(child.get_text(" "))
        if text:
            yield text


def _program_lines(html):
    """Return the visible program lines of both columns, in document order."""
    soup = BeautifulSoup(html, "html.parser")
    lines = []
    for column in soup.select("div.well.span5"):
        lines.extend(_column_lines(column))
    return lines


def _fill_missing_month(records, page_months):
    """Give monthless records the page month when the page shows only one.

    The header appears once, at the top of the first column; a record that
    precedes it still belongs to that month. With several months on the page
    there is nothing reliable to infer from, so those records stay monthless
    and ``normalize()`` reports the loss instead of dropping them silently.
    """
    if len(page_months) != 1:
        return
    only_month = next(iter(page_months))
    for record in records:
        if record["month"] is None:
            record["month"] = only_month


def parse_page(html):
    """Parse the monthly program page into JSON-ready raw records (pure)."""
    records = []
    month = None
    page_months = set()
    current = None
    for line in _program_lines(html):
        month_number = _MONTHS.get(line.upper())
        if month_number is not None:
            month = month_number
            page_months.add(month_number)
            continue
        match = _DATE_RE.match(line)
        if match:
            day = int(match.group(2))
            hour = int(match.group(3))
            minute = int(match.group(4) or 0)
            current = {
                "title": "",
                "day": day,
                "month": month,
                "time": f"{hour:02d}:{minute:02d}",
                "price_lines": [],
                "description_lines": [],
            }
            records.append(current)
            continue
        if current is None:
            continue
        if not current["title"]:
            current["title"] = line
            continue
        if _PRICE_HINT_RE.search(line):
            current["price_lines"].append(line)
        else:
            current["description_lines"].append(line)

    _fill_missing_month(records, page_months)
    monthless = [record for record in records if record["month"] is None]
    if records and len(monthless) == len(records):
        raise ValueError(
            "colon: the program page has dated lines but no month header "
            f"(first: day {records[0]['day']} {records[0]['title']!r}); "
            "refusing to emit records without a month"
        )

    return [
        {
            "source": SOURCE,
            "title": record["title"],
            "day": record["day"],
            "month": record["month"],
            "time": record["time"],
            "price_lines": record["price_lines"],
            "description": "\n".join(record["description_lines"]),
            "raw_url": LIST_URL,
        }
        for record in records
    ]


def _parse_price(raw):
    """Parse an es-AR amount ("25.000", "$ 25.000,50"); None when invalid."""
    if not raw:
        return None
    text = raw.replace("$", "").replace(" ", "").strip()
    if not text:
        return None
    if "," in text:
        integer, _, decimal = text.rpartition(",")
        integer = integer.replace(".", "")
        text = f"{integer}.{decimal}" if decimal else integer
    else:
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def _cheapest_price(price_lines):
    """Return (minimum amount, the line that produced it) across all lines."""
    price_min = None
    price_text = None
    for line in price_lines:
        for match in _PRICE_AMOUNT_RE.finditer(line):
            value = _parse_price(match.group(1))
            if value is None:
                continue
            if price_min is None or value < price_min:
                price_min = value
                price_text = line.strip()
    return price_min, price_text


def _resolve_date(month, day, today):
    """Resolve the month/day pair to the closest year around today.

    Invalid dates return None. A candidate more than 180 days in the past
    moves to the next year; one more than 180 days in the future moves to the
    previous year.
    """
    if month is None or day is None:
        return None
    try:
        candidate = date(today.year, month, day)
        if (today - candidate).days > YEAR_WINDOW_DAYS:
            candidate = date(today.year + 1, month, day)
        elif (candidate - today).days > YEAR_WINDOW_DAYS:
            candidate = date(today.year - 1, month, day)
    except ValueError:
        return None
    return candidate


def collect():
    """Fetch the monthly program once; request failures propagate."""
    return parse_page(_fetch_page())


def normalize(records):
    events = []
    today = date.today()
    dropped = 0
    for record in records:
        resolved = _resolve_date(record["month"], record["day"], today)
        if resolved is None:
            dropped += 1
            continue
        iso = resolved.isoformat()
        price_lines = record.get("price_lines") or []
        price_min, price_text = _cheapest_price(price_lines)
        if price_min is not None:
            is_free = False
        elif any(
            "gratuit" in line.lower() or "libre" in line.lower() for line in price_lines
        ):
            is_free = True
        else:
            is_free = None
        title = record["title"]
        ticket_haystack = " ".join(
            [record.get("description") or "", *price_lines]
        ).lower()
        seller = "Fever" if "feverup" in ticket_haystack else None
        events.append(
            Event(
                source=SOURCE,
                source_event_id=f"{iso}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:10]}",
                title=title,
                venue_name=VENUE_NAME,
                venue_raw=VENUE_NAME,
                date_start=iso,
                date_end=iso,
                occurrences=[iso],
                recurrence_unknown=False,
                time=record.get("time"),
                is_free=is_free,
                price_text=price_text,
                price_min=price_min,
                currency="ARS" if price_min is not None else None,
                seller=seller,
                ticket_url=None,
                city=CITY,
                raw_url=LIST_URL,
            )
        )
    if dropped and events:
        print(
            f"[colon] dropped {dropped} of {len(records)} records without a resolvable date",
            file=sys.stderr,
        )
    if records and not events:
        # 0 events out of a non-empty page is the silent-loss bug: the raw
        # records exist but nothing resolved, so fail loudly instead.
        raise ValueError(
            f"colon: none of the {len(records)} raw records has a resolvable "
            f"date (first: month={records[0]['month']!r} "
            f"day={records[0]['day']!r}); the parser must resolve the month"
        )
    return events
