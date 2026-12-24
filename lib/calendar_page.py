"""The calendar page (calendario/index.html) and its inline payload.

Kept outside build_site.py so the home generator stays focused on the agenda:
this module owns only the calendar page markup, its metadata and the small
per-event payload the browser script reads. It never imports build_site; the
home passes its already-rendered header/footer/bottom bar so both pages share
one shell with the right relative root prefix.

Standard library only.
"""

from __future__ import annotations

import html
import json
from datetime import date
from urllib.parse import urlparse

from lib.sources import AGGREGATOR_SOURCES, SOURCE_LABELS

MONTHS_ES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

SITE_DESCRIPTION = (
    "Navegá los eventos por día en un calendario mensual, con filtros por "
    "gratis, grandes shows y búsqueda por artista, show o sala."
)

PRICE_PLACEHOLDERS = {
    "comprar",
    "comprar entradas",
    "ver",
    "ver entradas",
    "entradas",
    "más info",
    "mas info",
}


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def _safe_http_url(value) -> str | None:
    """Only absolute http(s) links reach the calendar page or its payload."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or any(char.isspace() for char in candidate):
        return None
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return candidate


def _fallback_seller(event: dict) -> str | None:
    """Where the ticket is sold, matching build_site.sale_name when no callback."""
    seller = event.get("seller")
    if isinstance(seller, str):
        name = seller.strip()
        if name and name.casefold() not in PRICE_PLACEHOLDERS:
            if name.casefold() in {"boletería", "boleteria"}:
                return "Boletería"
            return name
    ticket = _safe_http_url(event.get("ticket_url"))
    if ticket:
        host = urlparse(ticket).netloc.removeprefix("www.")
        if host:
            return host
    note = event.get("price_text")
    if isinstance(note, str):
        low = note.casefold()
        if "boleter" in low:
            return "Boletería"
        if "en puerta" in low:
            return "En puerta"
    return None


def _source_fields(event: dict) -> tuple[str | None, str | None]:
    """Source link + label following render_row_details' fallbacks.

    A linked source keeps its label; when no link survives only the plain
    non-aggregator source names remain, exactly as the home details do.
    """
    source_url = _safe_http_url(event.get("source_url"))
    if source_url:
        source_name = event.get("source_name")
        label = SOURCE_LABELS.get(source_name, source_name or "Fuente")
        return source_url, label
    own_sources = [
        source for source in event.get("sources") or [] if source not in AGGREGATOR_SOURCES
    ]
    if own_sources:
        return None, " + ".join(SOURCE_LABELS.get(source, source) for source in own_sources)
    return None, None


def calendar_payload(
    events: list[dict], sale_name_fn=None, big_slugs: frozenset[str] = frozenset()
) -> dict:
    """Only the per-event data the calendar script needs, and nothing else.

    `big_slugs` are the shows that carry the star; the caller decides them.
    """
    seller_for = sale_name_fn or _fallback_seller
    items = []
    for event in events:
        ticket_url = _safe_http_url(event.get("ticket_url"))
        source_url, source_label = _source_fields(event)
        primary_url = _safe_http_url(event.get("primary_url"))
        primary_label = event.get("primary_label") if primary_url else None
        seller = seller_for(event)
        items.append(
            {
                "id": event.get("slug") or event.get("id") or "",
                "title": event.get("display_title") or event.get("title") or "",
                "venue": event.get("venue_name") or "",
                "address": event.get("address") or None,
                "dates": sorted(event.get("dates") or []),
                "time": event.get("time") or None,
                "is_free": event.get("is_free"),
                "price_label": event.get("price_label"),
                "seller": seller if isinstance(seller, str) and seller.strip() else None,
                "ticket_url": ticket_url,
                "primary_url": primary_url,
                "primary_label": primary_label,
                "source_url": source_url,
                "source_label": source_label,
                "image_url": _safe_http_url(event.get("image_url")),
                "big": event.get("slug") in big_slugs,
            }
        )
    return {"events": items}


def render_bottom_bar(root: str = "", current: str = "home") -> str:
    """Phone-only bottom navigation shared by the home and the calendar.

    `root` is "" for the home and "../" for calendario/; `current` marks the
    active tab (`home` or `calendar`).
    """
    home_href = "#top" if not root else root
    saved_href = "#mis-eventos" if root else f"{root}calendario/#mis-eventos"
    items = [
        ("home", "Inicio", home_href),
        ("agenda", "Agenda", f"{root}#agenda"),
        ("calendar", "Calendario", f"{root}calendario/"),
        ("saved", "Mis eventos", saved_href),
    ]
    links = []
    for tab, label, href in items:
        active = ' aria-current="page"' if tab == current else ""
        saved_attrs = ' data-saved-link aria-label="Mis eventos"' if tab == "saved" else ""
        badge = (
            '<b class="bottom-bar__count" data-saved-count aria-hidden="true" hidden>0</b>'
            if tab == "saved"
            else ""
        )
        links.append(
            f'<a class="bottom-bar__item{" is-active" if tab == current else ""}" '
            f'href="{esc(href)}"{active}{saved_attrs}>'
            f'<span>{esc(label)}</span>{badge}</a>'
        )
    return (
        '<nav class="bottom-bar" aria-label="Navegación principal">'
        f'{"".join(links)}'
        "</nav>"
    )


def _month_title(today: date) -> str:
    return (
        f'<span class="month__name">{MONTHS_ES[today.month - 1].capitalize()}</span> '
        f'<span class="month__year">{today.year}</span>'
    )


def render_calendar_page(
    events_or_payload,
    today: date,
    header: str,
    footer: str,
    bottom_bar: str = "",
    site_name: str = "Cartelera MDP",
    site_url: str = "https://martinrdilo.github.io/cartelera-mdp/",
    sale_name_fn=None,
    big_slugs: frozenset[str] = frozenset(),
) -> str:
    """The full calendario/index.html document.

    `events_or_payload` accepts either the filtered site catalog or an already
    built payload dict (the tests use the latter to check escaping directly).
    """
    if isinstance(events_or_payload, dict) and "events" in events_or_payload:
        payload = events_or_payload
    else:
        payload = calendar_payload(events_or_payload, sale_name_fn, big_slugs)
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/"
    )
    canonical = f'{site_url.rstrip("/")}/calendario/'
    title = f"Calendario de eventos — {site_name}"
    month_title = _month_title(today)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(SITE_DESCRIPTION)}">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#040b1c">
<link rel="canonical" href="{esc(canonical)}">
<link rel="icon" href="../favicon.svg" type="image/svg+xml">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(site_name)}">
<meta property="og:locale" content="es_AR">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(SITE_DESCRIPTION)}">
<meta property="og:url" content="{esc(canonical)}">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="../assets/style.css">
<link rel="stylesheet" href="../assets/calendar.css">
</head>
<body>
<a class="skip-link" href="#contenido">Saltar al contenido</a>
{header}
<main class="shell calendar-shell" id="contenido">
<noscript>
<p class="noscript">El calendario necesita JavaScript. <a href="../#agenda">Ver la agenda completa</a>.</p>
</noscript>
<section class="pagehead" aria-labelledby="page-title">
<div>
<p class="kicker">Calendario de eventos</p>
<h1 id="page-title">La <em>agenda</em></h1>
</div>
<div class="controls">
<nav class="seg" aria-label="Vista de la agenda">
<a href="../#agenda">Lista</a>
<a href="../calendario/" aria-current="page">Calendario</a>
</nav>
</div>
</section>
<section class="filters" id="filters" aria-label="Filtros de eventos">
<div class="filters__row">
<span class="label filters__label" aria-hidden="true">Filtrar</span>
<div class="filters__chips">
<button type="button" class="chip chip--free" id="f-free" aria-pressed="false">Gratis</button>
<button type="button" class="chip" id="f-big" aria-pressed="false">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 2.5c.6 5.1 3.9 8.4 9 9-5.1.6-8.4 3.9-9 9-.6-5.1-3.9-8.4-9-9 5.1-.6 8.4-3.9 9-9Z" fill="currentColor"/></svg>
Grandes shows
</button>
</div>
<label class="search">
<span class="sr-only">Buscar por artista, show o sala</span>
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
<circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="2"/>
<path d="M16 16l4.5 4.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
</svg>
<input type="search" id="f-q" placeholder="Buscar artista, show o sala" autocomplete="off" spellcheck="false">
</label>
<button type="button" class="clear" id="f-clear" disabled>Limpiar filtros</button>
</div>
</section>
<div class="layout" id="calendar-layout">
<section class="calendar" aria-labelledby="month-title">
<div class="monthbar">
<button type="button" class="iconbtn" id="prev-month" aria-label="Mes anterior">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14.5 6 8.5 12l6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
</button>
<div class="monthbar__titles">
<h2 class="month__title" id="month-title">{month_title}</h2>
<p class="month__count" id="month-count" aria-live="polite"></p>
</div>
<button type="button" class="iconbtn" id="next-month" aria-label="Mes siguiente">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9.5 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
</button>
<button type="button" class="todaybtn" id="today-btn">Hoy</button>
</div>
<div class="weekdays" aria-hidden="true">
<span>Lun</span><span>Mar</span><span>Mié</span><span>Jue</span><span>Vie</span><span>Sáb</span><span>Dom</span>
</div>
<div class="grid" id="day-grid" role="group" aria-label="Días del mes"></div>
<ul class="legend" aria-label="Referencias del calendario">
<li><span class="swatch swatch--sel" aria-hidden="true"></span>Seleccionado</li>
<li><span class="swatch swatch--today" aria-hidden="true"></span>Hoy</li>
<li><span class="swatch swatch--past" aria-hidden="true"></span>Pasado</li>
<li><span class="swatch swatch--int" aria-hidden="true"><i></i></span>Barra = eventos</li>
<li><span class="swatch swatch--big" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 2.5c.6 5.1 3.9 8.4 9 9-5.1.6-8.4 3.9-9 9-.6-5.1-3.9-8.4-9-9 5.1-.6 8.4-3.9 9-9Z" fill="currentColor"/></svg></span>Gran show</li>
<li><span class="swatch swatch--saved" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 20.6 4.9 13.9a4.7 4.7 0 0 1 0-6.8 4.6 4.6 0 0 1 6.6 0l.5.5.5-.5a4.6 4.6 0 0 1 6.6 0 4.7 4.7 0 0 1 0 6.8Z" fill="currentColor"/></svg></span>Guardado</li>
</ul>
</section>
<section class="daypanel" id="daypanel" aria-labelledby="daypanel-title">
<div class="daypanel__head">
<div class="daypanel__top">
<button type="button" class="iconbtn" id="prev-day" aria-label="Día anterior">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14.5 6 8.5 12l6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
</button>
<h2 class="daypanel__title" id="daypanel-title" tabindex="-1"></h2>
<button type="button" class="iconbtn" id="next-day" aria-label="Día siguiente">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9.5 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
</button>
</div>
<p class="daypanel__sub" id="daypanel-sub" hidden></p>
</div>
<div class="daypanel__list" id="daypanel-list"></div>
</section>
</div>
<section class="savedview" id="savedview" hidden aria-labelledby="saved-title"></section>
<p class="savedstatus" id="saved-status" role="status" aria-live="polite" hidden></p>
{footer}
{bottom_bar}
</main>
<dialog class="detail" id="detail-dialog" aria-labelledby="detail-title">
<div class="detail__inner">
<div class="detail__grab" aria-hidden="true"></div>
<button type="button" class="detail__close" id="detail-close" aria-label="Cerrar detalle">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6 6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
</button>
<div class="detail__top">
<div class="detail__poster" id="detail-poster" aria-hidden="true"></div>
<div class="detail__head">
<p class="detail__when" id="detail-when"></p>
<h2 class="detail__title" id="detail-title"></h2>
<p class="detail__big" id="detail-big" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 2.5c.6 5.1 3.9 8.4 9 9-5.1.6-8.4 3.9-9 9-.6-5.1-3.9-8.4-9-9 5.1-.6 8.4-3.9 9-9Z" fill="currentColor"/></svg>
Gran show
</p>
</div>
<dl class="facts">
<div class="facts__row"><dt>Sala</dt><dd id="detail-venue"></dd></div>
<div class="facts__row" id="detail-address-row"><dt>Dirección</dt><dd id="detail-address"></dd></div>
<div class="facts__row"><dt>Precio</dt><dd id="detail-price"></dd></div>
<div class="facts__row" id="detail-source-row" hidden><dt>Fuente</dt><dd id="detail-source"></dd></div>
</dl>
</div>
<div class="detail__actions">
<div class="detail__buy" id="detail-buy"></div>
<div class="detail__secondary">
<button type="button" class="btn btn--ghost" id="detail-save" aria-pressed="false">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 20.6 4.9 13.9a4.7 4.7 0 0 1 0-6.8 4.6 4.6 0 0 1 6.6 0l.5.5.5-.5a4.6 4.6 0 0 1 6.6 0 4.7 4.7 0 0 1 0 6.8Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>
<span id="detail-save-label">Guardar</span>
</button>
<button type="button" class="btn btn--ghost" id="detail-share">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
<path d="M12 15V4m0 0L8.3 7.7M12 4l3.7 3.7M5.5 13.5V18a1.5 1.5 0 0 0 1.5 1.5h10A1.5 1.5 0 0 0 18.5 18v-4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
<span>Compartir</span>
</button>
<a class="btn btn--ghost" id="detail-maps" target="_blank" rel="noopener" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
<path d="M12 21s6-5.3 6-10a6 6 0 1 0-12 0c0 4.7 6 10 6 10Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
<circle cx="12" cy="11" r="2.2" fill="none" stroke="currentColor" stroke-width="1.8"/>
</svg>
<span>Cómo llegar</span>
</a>
</div>
<p class="detail__status" id="detail-status" role="status" aria-live="polite"></p>
</div>
<div class="detail__dates" id="detail-dates" hidden>
<p class="label">También se presenta</p>
<div class="datebtns" id="detail-date-btns"></div>
</div>
<div class="detail__pager">
<button type="button" class="btn btn--ghost" id="detail-prev">
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14.5 6 8.5 12l6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
<span>Anterior</span>
</button>
<span class="detail__pos" id="detail-pos"></span>
<button type="button" class="btn btn--ghost" id="detail-next">
<span>Siguiente</span>
<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9.5 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
</button>
</div>
<p class="detail__note">Mis eventos se guardan en este navegador.</p>
</div>
</dialog>
<script id="events-data" type="application/json">{payload_json}</script>
<script src="../assets/saved.js"></script>
<script src="../assets/calendar.js"></script>
</body>
</html>
"""
