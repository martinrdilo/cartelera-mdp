"""Tests for the Punto Mar del Plata collector (HTML listing + JSON-LD detail).

The site closed its JSON API: every `/api/*` path answers 403 with a
same-origin token and robots.txt declares `Disallow: /api/`, so the collector
reads the public agenda (`/actividades?categoria=1`) and each detail page's
`<script id="schema-event">` JSON-LD block instead.

Every test is offline: `_fetch_page`/`_fetch_detail` are replaced with the
fixtures under tests/fixtures/punto*, and the autouse `no_network` guard turns
any real `requests` call into a test failure.
"""

import json
import re
from datetime import date
from pathlib import Path

import pytest
import requests

import collectors.punto as punto

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TODAY = date(2026, 11, 29)
MUSIC_SLUGS = [
    "fiesta-plop-atiende-al-demonio-20501",
    "perfume-en-club-tri-20646",
    "vinmusic-mdq-cheers-2026-20331",
]


def _load_html(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def _schema_event(payload):
    return (
        '<html><head><script id="schema-event" type="application/ld+json">'
        + json.dumps(payload)
        + "</script></head></html>"
    )


def _listing(cards, next_page=False):
    """Minimal listing page: `cards` markup plus the optional `Siguiente` pill."""
    pagination = (
        '<div class="flex justify-center gap-3 mt-10">'
        '<a class="pill" href="/actividades?pagina=2">Siguiente →</a></div>'
        if next_page
        else ""
    )
    return f'<html><body><main id="main">{cards}{pagination}</main></body></html>'


def _card(href, category, date_text, title, foto="2026-demo.webp"):
    """One server-rendered card, in the unfiltered listing template."""
    thumb = f'<div class="thumb cat-{category}">' if category else '<div class="thumb">'
    return (
        f'<a class="card" href="{href}">'
        f"{thumb}<img src=\"/recursos/actividades/2026/{foto}\"/></div>"
        f'<div class="p-5"><span class="date">{date_text}</span>'
        f'<span class="f-mono text-[10px] uppercase opacity-60">{category}</span>'
        f'<h3 class="text-2xl mb-2">{title}</h3></div></a>'
    )


def _card_record(**overrides):
    """A raw record as `parse_listing` builds it (no detail yet)."""
    record = {
        "source": "punto",
        "slug": "perfume-en-club-tri-20646",
        "codigo": 20646,
        "titulo": "Perfume en Club TRI",
        "categoria": "conciertos",
        "fechaTexto": "jue 3 dic · 21:00",
        "foto": "2026-perfume-en-club-tri-20646.webp",
        "image_year": "2026",
        "desde": None,
        "hasta": None,
        "horaInicio": None,
        "lugar": "Teatro Club El Tri",
        "locacionNombre": None,
        "detail": None,
    }
    record.update(overrides)
    return record


def _api_record(**overrides):
    """A raw record in the old JSON API shape, as data/raw/punto.json holds it.

    The pipeline reuses those records when `collect()` fails (S1), so
    `normalize()` must keep accepting them unchanged.
    """
    record = {
        "codigo": 999,
        "slug": "demo-999",
        "titulo": "Demo",
        "lugar": None,
        "desde": "2026-11-01",
        "hasta": "2026-11-01",
        "horaInicio": "20:00:00",
        "foto": "2026-demo-999.webp",
        "locacionNombre": "Club TRI",
        "detail": None,
    }
    record.update(overrides)
    return record


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test may touch the network; pacing and the inferred year are pinned."""

    def forbidden(*args, **kwargs):
        raise AssertionError(f"network access attempted: {args!r} {kwargs!r}")

    monkeypatch.setattr(punto.requests, "get", forbidden)
    monkeypatch.setattr(punto.requests.Session, "request", forbidden)
    monkeypatch.setattr(punto, "REQUEST_DELAY", 0)
    # The card fallback infers the year from today; pin it for the whole module.
    monkeypatch.setattr(punto, "_today", lambda: TODAY, raising=False)


@pytest.fixture
def offline_punto(monkeypatch):
    """Wire collect() to the listing fixture; two details parse, one fails."""
    details = {
        "fiesta-plop-atiende-al-demonio-20501": _load_html("punto_detail_fiesta.html"),
        "vinmusic-mdq-cheers-2026-20331": _load_html("punto_detail_vinmusic.html"),
    }
    calls = {"pages": [], "details": []}

    def fetch_page(page):
        calls["pages"].append(page)
        return _load_html("punto_listing.html") if page == 1 else _listing("")

    def fetch_detail(slug):
        calls["details"].append(slug)
        html = details.get(slug)
        if html is None:
            raise requests.RequestException("detail unavailable")
        return punto.parse_detail(html)

    monkeypatch.setattr(punto, "_fetch_page", fetch_page)
    monkeypatch.setattr(punto, "_fetch_detail", fetch_detail)
    return calls


class TestParseListing:
    def test_keeps_only_the_music_cards(self):
        records = punto.parse_listing(_load_html("punto_listing.html"))

        assert [record["slug"] for record in records] == MUSIC_SLUGS
        assert {record["categoria"] for record in records} == {"conciertos"}

    def test_skips_the_promo_card_that_has_no_activity_href(self):
        records = punto.parse_listing(_load_html("punto_listing.html"))

        assert all(record["slug"] for record in records)
        assert len(records) == 3

    def test_extracts_slug_id_title_date_text_and_image(self):
        record = punto.parse_listing(_load_html("punto_listing.html"))[0]

        assert record == _card_record(
            slug="fiesta-plop-atiende-al-demonio-20501",
            codigo=20501,
            titulo="Fiesta Plop atiende al demonio",
            categoria="conciertos",
            fechaTexto="24 oct",
            foto="2026-fiesta-plop-atiende-al-demonio-20501.webp",
            lugar=None,
        )

    def test_range_and_time_text_stay_verbatim_for_the_fallback(self):
        records = {record["slug"]: record for record in punto.parse_listing(_load_html("punto_listing.html"))}

        assert records["perfume-en-club-tri-20646"]["fechaTexto"] == "jue 3 dic · 21:00"
        assert records["vinmusic-mdq-cheers-2026-20331"]["fechaTexto"] == "del 5 dic al 6 dic · 18:00"

    def test_category_less_card_is_trusted_to_the_server_filter(self):
        html = _listing(_card("/actividades/demo-1", None, "24 oct", "Demo"))

        records = punto.parse_listing(html)

        assert [record["slug"] for record in records] == ["demo-1"]
        assert records[0]["categoria"] is None

    def test_non_activity_href_is_ignored(self):
        html = _listing('<a class="card" href="/noticias/una-nota">Nota</a>')

        assert punto.parse_listing(html) == []


class TestCollect:
    def test_collects_every_page_and_enriches_each_event(self, offline_punto):
        records = punto.collect()

        assert offline_punto["pages"] == [1, 2]
        assert [record["slug"] for record in records] == MUSIC_SLUGS
        assert offline_punto["details"] == MUSIC_SLUGS
        assert all(record["source"] == "punto" for record in records)
        assert all("detail" in record for record in records)

    def test_detail_failure_keeps_event_and_logs(self, offline_punto, capsys):
        records = punto.collect()

        perfume = next(record for record in records if record["slug"] == "perfume-en-club-tri-20646")
        assert perfume["detail"] is None
        assert "[punto] detail perfume-en-club-tri-20646 failed" in capsys.readouterr().err
        assert len(records) == 3

    def test_jsonld_values_override_the_card_text(self, offline_punto):
        records = {record["slug"]: record for record in punto.collect()}

        fiesta = records["fiesta-plop-atiende-al-demonio-20501"]
        assert fiesta["desde"] == "2026-10-24"
        assert fiesta["hasta"] == "2026-10-24"
        assert fiesta["horaInicio"] == "23:59:00"
        assert fiesta["lugar"] == "Teatro Club El Tri"
        assert fiesta["titulo"] == "Fiesta Plop atiende al demonio"

    def test_first_page_failure_propagates(self, monkeypatch):
        def fetch_page(page):
            raise requests.RequestException("boom")

        monkeypatch.setattr(punto, "_fetch_page", fetch_page)

        with pytest.raises(requests.RequestException):
            punto.collect()

    def test_later_page_failure_keeps_what_was_collected(self, monkeypatch, capsys):
        def fetch_page(page):
            if page == 1:
                return _listing(_card("/actividades/demo-1", "conciertos", "24 oct", "Demo"), next_page=True)
            raise requests.RequestException("boom")

        monkeypatch.setattr(punto, "_fetch_page", fetch_page)
        monkeypatch.setattr(punto, "_fetch_detail", lambda slug: None)

        records = punto.collect()

        assert [record["slug"] for record in records] == ["demo-1"]
        assert "[punto] page 2 failed" in capsys.readouterr().err

    def test_stops_when_a_page_has_no_cards(self, monkeypatch):
        calls = []

        def fetch_page(page):
            calls.append(page)
            return _listing("", next_page=True)

        monkeypatch.setattr(punto, "_fetch_page", fetch_page)
        monkeypatch.setattr(punto, "_fetch_detail", lambda slug: None)

        assert punto.collect() == []
        assert calls == [1]

    def test_stops_when_the_page_advertises_no_next_page(self, monkeypatch):
        calls = []

        def fetch_page(page):
            calls.append(page)
            return _listing(_card("/actividades/demo-1", "conciertos", "24 oct", "Demo"))

        monkeypatch.setattr(punto, "_fetch_page", fetch_page)
        monkeypatch.setattr(punto, "_fetch_detail", lambda slug: None)

        assert len(punto.collect()) == 1
        assert calls == [1]

    def test_max_pages_caps_the_listing_loop(self, monkeypatch):
        calls = []

        def fetch_page(page):
            calls.append(page)
            return _listing(
                _card(f"/actividades/demo-{page}", "conciertos", "24 oct", f"Demo {page}"),
                next_page=True,
            )

        monkeypatch.setattr(punto, "_fetch_page", fetch_page)
        monkeypatch.setattr(punto, "_fetch_detail", lambda slug: None)
        monkeypatch.setattr(punto, "MAX_PAGES", 2)

        assert len(punto.collect()) == 2
        assert calls == [1, 2]


class TestRequestContract:
    class FakeResponse:
        def __init__(self, text="", status_code=200):
            self.text = text
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise punto.requests.HTTPError(f"{self.status_code} Client Error")

    def test_listing_page_requests_the_public_html_not_the_api(self, monkeypatch):
        seen = []

        def fake_get(url, params=None, headers=None, timeout=None):
            seen.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
            return self.FakeResponse(_load_html("punto_listing.html"))

        monkeypatch.setattr(punto.requests, "get", fake_get)

        punto._fetch_page(1)

        assert seen == [
            {
                "url": "https://puntomardelplata.com/actividades",
                "params": {"categoria": "1"},
                "headers": None,
                "timeout": 30,
            }
        ]
        assert "api" not in seen[0]["url"]

    def test_later_page_adds_the_pagina_parameter(self, monkeypatch):
        seen = {}

        def fake_get(url, params=None, headers=None, timeout=None):
            seen.update(params=params)
            return self.FakeResponse(_load_html("punto_listing.html"))

        monkeypatch.setattr(punto.requests, "get", fake_get)

        punto._fetch_page(3)

        assert seen["params"] == {"categoria": "1", "pagina": 3}

    def test_detail_page_requests_the_public_event_url(self, monkeypatch):
        seen = {}
        html = _schema_event({"@type": "Event", "offers": {"url": "https://venti.live/e/1"}})

        def fake_get(url, params=None, headers=None, timeout=None):
            seen.update(url=url, params=params, headers=headers, timeout=timeout)
            return self.FakeResponse(html)

        monkeypatch.setattr(punto.requests, "get", fake_get)

        detail = punto._fetch_detail("perfume-en-club-tri-20646")

        assert seen == {
            "url": "https://puntomardelplata.com/actividades/perfume-en-club-tri-20646",
            "params": None,
            "headers": None,
            "timeout": 30,
        }
        assert detail["seller"] == "Venti"

    def test_a_429_is_retried_before_giving_up_the_detail(self, monkeypatch):
        # The site answers 429 well under robots.txt's crawl-delay; the retry
        # keeps the ticket fields instead of dropping them for that event.
        html = _schema_event({"@type": "Event", "offers": {"url": "https://venti.live/e/1"}})
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            if len(calls) == 1:
                return self.FakeResponse("", status_code=429)
            return self.FakeResponse(html)

        slept = []
        monkeypatch.setattr(punto.requests, "get", fake_get)
        monkeypatch.setattr(punto.time, "sleep", lambda seconds: slept.append(seconds))

        detail = punto._fetch_detail("perfume-en-club-tri-20646")

        assert len(calls) == 2
        assert slept == [punto.RETRY_DELAY]
        assert detail["seller"] == "Venti"

    def test_a_persistent_429_gives_up_after_the_retries(self, monkeypatch):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            return self.FakeResponse("", status_code=429)

        monkeypatch.setattr(punto.requests, "get", fake_get)
        monkeypatch.setattr(punto.time, "sleep", lambda seconds: None)

        with pytest.raises(punto.requests.HTTPError):
            punto._fetch_detail("perfume-en-club-tri-20646")

        assert len(calls) == punto.MAX_ATTEMPTS

    def test_the_pacing_respects_the_site_limits(self):
        # The offline fixture zeroes REQUEST_DELAY, so read the configured
        # values from the module source instead of the patched module.
        source = Path(punto.__file__).read_text(encoding="utf-8")
        delay = float(re.search(r"^REQUEST_DELAY = ([0-9.]+)", source, re.M).group(1))
        retry = float(re.search(r"^RETRY_DELAY = ([0-9.]+)", source, re.M).group(1))
        assert delay >= 2.0
        assert retry > delay

    def test_module_urls_never_point_at_the_closed_api(self):
        assert "api" not in punto.LIST_URL
        assert "api" not in punto.DETAIL_URL


class TestParseDetail:
    def test_reads_the_jsonld_event_fields(self):
        detail = punto.parse_detail(_load_html("punto_detail_vinmusic.html"))

        assert detail["name"] == "Vinmusic MDQ - Cheers 2026"
        assert detail["start_date"] == "2026-12-05"
        assert detail["end_date"] == "2026-12-06"
        assert detail["start_time"] == "18:00:00"
        assert detail["venue_name"] == "Sheraton Mar del Plata Hotel, Leandro N. Alem 4221, Mar del Plata"
        assert detail["ticket_url"] == "https://venti.live/evento/vinmusic-mdq-aniversario-ii"
        assert detail["seller"] == "Venti"

    def test_accepts_a_day_only_end_date(self):
        detail = punto.parse_detail(_load_html("punto_detail_fiesta.html"))

        assert detail["start_date"] == "2026-10-24"
        assert detail["end_date"] == "2026-10-24"
        assert detail["start_time"] == "23:59:00"
        assert detail["venue_name"] == "Teatro Club El Tri"

    def test_missing_jsonld_block_raises(self):
        with pytest.raises(ValueError):
            punto.parse_detail("<html><body>no schema here</body></html>")

    def test_articket_offer_is_recognized(self):
        detail = punto.parse_detail(
            _schema_event(
                {"@type": "Event", "offers": {"url": "https://articket.com.ar/noche-flamenca/"}}
            )
        )

        event = punto.normalize([_api_record(detail=detail)])[0]

        assert event.ticket_url == "https://articket.com.ar/noche-flamenca/"
        assert event.seller == "Articket"

    @pytest.mark.parametrize(
        ("url", "seller"),
        [
            ("https://venti.live/evento/1", "Venti"),
            ("https://articket.com.ar/obra/1", "Articket"),
            ("https://cultutickets.com/evento/1", "CultuTickets"),
            ("https://ticketek.com.ar/show/1", "Ticketek"),
            ("https://plateanet.com/evento/1", "Plateanet"),
            ("https://wearebombo.com/evento/1", "Bombo"),
            ("https://tuentrada.com/evento/1", "TuEntrada"),
            ("https://unica-cartelera.com.ar/obra/1", "Única Cartelera"),
        ],
    )
    def test_offer_host_selects_seller(self, url, seller):
        detail = punto.parse_detail(_schema_event({"@type": "Event", "offers": {"url": url}}))

        assert detail["ticket_url"] == url
        assert detail["seller"] == seller

    def test_unknown_offer_host_has_no_seller(self):
        detail = punto.parse_detail(
            _schema_event({"@type": "Event", "offers": {"url": "https://example.test/tickets"}})
        )

        assert detail["ticket_url"] == "https://example.test/tickets"
        assert detail["seller"] is None

    def test_offers_list_yields_the_lowest_price(self):
        detail = punto.parse_detail(
            _schema_event(
                {
                    "@type": "Event",
                    "offers": [
                        {"url": "https://articket.com.ar/demo/", "price": "15000", "priceCurrency": "ARS"},
                        {"url": "https://articket.com.ar/demo/", "price": "12000", "priceCurrency": "ARS"},
                    ],
                }
            )
        )

        assert detail["price_min"] == 12000.0
        assert detail["price_text"] == "$12000"
        assert detail["currency"] == "ARS"


class TestCardDates:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("29 nov", ("2026-11-29", "2026-11-29", None)),
            ("jue 3 dic · 21:00", ("2026-12-03", "2026-12-03", "21:00")),
            ("del 5 dic al 6 dic · 18:00", ("2026-12-05", "2026-12-06", "18:00")),
            # An ongoing range keeps the current year: 2 Sep - 30 Nov is still
            # running on 2026-11-29, so it must not roll to 2027.
            ("2 sep - 30 nov", ("2026-09-02", "2026-11-30", None)),
            ("sáb 24 oct", ("2026-10-24", "2026-10-24", None)),
            ("28 dic - 3 ene", ("2026-12-28", "2027-01-03", None)),
            ("", (None, None, None)),
            ("sin fecha", (None, None, None)),
        ],
    )
    def test_card_text_is_parsed_with_a_pinned_today(self, text, expected):
        assert punto._card_dates(text, today=TODAY) == expected


class TestNormalize:
    def test_single_day_event_from_the_html_listing(self, offline_punto):
        events = {event.source_event_id: event for event in punto.normalize(punto.collect())}

        fiesta = events["20501"]
        assert fiesta.source == "punto"
        assert fiesta.source_event_id == "20501"
        assert fiesta.title == "Fiesta Plop atiende al demonio"
        assert fiesta.venue_name == "Teatro Club El Tri"
        assert fiesta.venue_raw == "Teatro Club El Tri"
        assert fiesta.date_start == "2026-10-24"
        assert fiesta.date_end == "2026-10-24"
        assert fiesta.occurrences == ["2026-10-24"]
        assert fiesta.recurrence_unknown is False
        assert fiesta.time == "23:59"
        assert fiesta.image_url == (
            "https://puntomardelplata.com/recursos/actividades/2026/"
            "2026-fiesta-plop-atiende-al-demonio-20501.webp"
        )
        assert fiesta.city == "Mar del Plata"
        assert fiesta.raw_url == (
            "https://puntomardelplata.com/actividades/fiesta-plop-atiende-al-demonio-20501"
        )
        assert fiesta.ticket_url == "https://articket.com.ar/FIESTA-PLOP-ATIENDE-AL-DEMONIO/"
        assert fiesta.seller == "Articket"

    def test_multi_day_range_never_invents_dates(self, offline_punto):
        events = {event.source_event_id: event for event in punto.normalize(punto.collect())}

        vinmusic = events["20331"]
        assert vinmusic.date_start == "2026-12-05"
        assert vinmusic.date_end == "2026-12-06"
        assert vinmusic.occurrences == []
        assert vinmusic.recurrence_unknown is True
        assert vinmusic.venue_name == "Sheraton Mar del Plata Hotel"
        assert vinmusic.venue_raw == "Sheraton Mar del Plata Hotel, Leandro N. Alem 4221, Mar del Plata"
        assert vinmusic.ticket_url == "https://venti.live/evento/vinmusic-mdq-aniversario-ii"
        assert vinmusic.seller == "Venti"

    def test_failed_detail_falls_back_to_the_card_text_and_venue(self, offline_punto):
        events = {event.source_event_id: event for event in punto.normalize(punto.collect())}

        perfume = events["20646"]
        assert perfume.title == "Perfume en Club TRI"
        assert perfume.date_start == "2026-12-03"
        assert perfume.date_end == "2026-12-03"
        assert perfume.occurrences == ["2026-12-03"]
        assert perfume.time == "21:00"
        assert perfume.venue_name == "Teatro Club El Tri"
        assert perfume.image_url == (
            "https://puntomardelplata.com/recursos/actividades/2026/2026-perfume-en-club-tri-20646.webp"
        )
        assert perfume.ticket_url is None
        assert perfume.seller is None
        assert perfume.price_min is None

    def test_price_supplies_price_fields_and_is_free(self):
        detail = punto.parse_detail(
            _schema_event(
                {
                    "@type": "Event",
                    "offers": [
                        {
                            "url": "https://articket.com.ar/demo/",
                            "price": "15000",
                            "priceCurrency": "ARS",
                        }
                    ],
                }
            )
        )

        event = punto.normalize([_card_record(detail=detail)])[0]

        assert event.price_min == 15000.0
        assert event.price_text == "$15000"
        assert event.currency == "ARS"
        assert event.is_free is False

    def test_zero_price_marks_the_event_free(self):
        detail = punto.parse_detail(
            _schema_event({"@type": "Event", "offers": {"price": "0", "priceCurrency": "ARS"}})
        )

        event = punto.normalize([_card_record(detail=detail)])[0]

        assert event.is_free is True

    def test_missing_detail_leaves_ticket_fields_empty(self):
        event = punto.normalize([_api_record(detail=None)])[0]

        assert event.ticket_url is None
        assert event.seller is None
        assert event.price_min is None
        assert event.price_text is None
        assert event.currency is None
        assert event.is_free is None

    def test_invalid_start_time_is_dropped(self):
        event = punto.normalize([_api_record(horaInicio="25:99:00")])[0]

        assert event.time is None

    def test_old_api_raw_records_still_normalize(self):
        event = punto.normalize([_api_record()])[0]

        assert event.source == "punto"
        assert event.source_event_id == "999"
        assert event.title == "Demo"
        assert event.venue_name == "Club TRI"
        assert event.venue_raw == "Club TRI"
        assert event.date_start == "2026-11-01"
        assert event.date_end == "2026-11-01"
        assert event.occurrences == ["2026-11-01"]
        assert event.time == "20:00"
        assert event.image_url == (
            "https://puntomardelplata.com/recursos/actividades/2026/2026-demo-999.webp"
        )
        assert event.raw_url == "https://puntomardelplata.com/actividades/demo-999"
