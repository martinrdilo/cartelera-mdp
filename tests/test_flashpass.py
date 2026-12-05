"""Tests for the Flashpass collector (sitemap enumeration + SSR detail pages).

Every test is offline: the sitemap and the detail pages are real captures
(`tests/fixtures/flashpass_*`) and `_fetch_sitemap` / `_fetch_detail` are
replaced, so `collect()` never touches the network.

The detail fixtures were captured live on 2026-12-05: a Mar del Plata event
(La Carpa, cross-midnight UTC start), El Calamar Loco in Chapadmalal (inside
the Mar del Plata bbox) and the San Clemente one (outside it).
"""

import json
from pathlib import Path

import pytest
import requests

import collectors.flashpass as flashpass

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASE = "https://events.flashpass.com.ar"
SITEMAP_URL = f"{BASE}/sitemap.xml"
EVENT_URL = f"{BASE}/eventos/{{slug}}"

SITEMAP_FIXTURE = "flashpass_sitemap.xml"
MDP_SLUG = "2612-wasabi-fest-en-mar-del-plata-9498"
CALAMAR_SLUG = "el-calamar-loco-7-aniversario-9683"
OUTSIDE_SLUG = "2201-wasabi-fest-en-san-clemente-5764"
MDP_FIXTURE = f"flashpass_detail_{MDP_SLUG}.html"
CALAMAR_FIXTURE = f"flashpass_detail_{CALAMAR_SLUG}.html"
OUTSIDE_FIXTURE = f"flashpass_detail_{OUTSIDE_SLUG}.html"

MDP_IMAGE = "https://cdn.flashpass.com.ar/events/portadas/ePt6Yb5NJeyw.webp"
MDP_VENUE_RAW = (
    "La Carpa Mar del Plata, Paraje Alfar, Ruta Provincial 11, "
    "Mar del Plata, Provincia de Buenos Aires, Argentina"
)


def _read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def _sitemap(*urls):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{url}</loc></url>" for url in urls)
        + "</urlset>"
    )


def _rsc_event(**overrides):
    """One `eventData.event` payload as the detail page carries it."""
    event = {
        "id": 1234,
        "name": "Demo",
        "starts_at": "2026-12-27T02:55:00Z",
        "ends_at": "2026-12-27T09:05:00Z",
        "timezone": "America/Argentina/Buenos_Aires",
        "venue": "Teatro Demo",
        "venue_latitude": -38.0,
        "venue_longitude": -57.55,
        "venue_google_formatted_address": "Teatro Demo, Mar del Plata, Argentina",
        "estado": "Activo",
        "event_url": "demo-1111",
        "portada": "https://cdn.flashpass.com.ar/events/portadas/demo.webp",
    }
    event.update(overrides)
    return event


def _ld_event(**overrides):
    payload = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": "Demo",
        "image": "https://cdn.flashpass.com.ar/events/portadas/demo.webp",
        # Localized text on purpose: never a parseable date.
        "startDate": "SÁB 26 DE DIC 2026 | 23:55 - 06:05",
        "eventStatus": "https://schema.org/EventScheduled",
        "location": {
            "@type": "Place",
            "name": "Teatro Demo",
            "address": {
                "@type": "PostalAddress",
                "streetAddress": "Teatro Demo, Mar del Plata, Argentina",
            },
            "geo": {"@type": "GeoCoordinates", "latitude": -38.0, "longitude": -57.55},
        },
        "offers": {
            "@type": "AggregateOffer",
            "lowPrice": 15000,
            "highPrice": 25000,
            "priceCurrency": "ARS",
            "availability": "https://schema.org/InStock",
            "url": EVENT_URL.format(slug="demo-1111"),
        },
    }
    payload.update(overrides)
    return payload


def _detail_page(event=None, ld=None):
    """A minimal Next.js detail page: an RSC flight chunk plus JSON-LD."""
    body = ""
    if event is not None:
        flight = (
            '1:["$","div",null,{"eventData":{"member_club":null,"success":"1","event":'
            + json.dumps(event)
            + "}}]"
        )
        body += "<script>self.__next_f.push([1," + json.dumps(flight) + "])</script>"
    if ld is not None:
        body += (
            '<div hidden id="S:2"><script type="application/ld+json">'
            + json.dumps(ld)
            + "</script></div>"
        )
    return f"<html><body>{body}</body></html>"


def _record(**overrides):
    """One raw record shaped like `parse_detail` output."""
    record = {
        "source": "flashpass",
        "event_id": "1234",
        "slug": "demo-1111",
        "name": "Demo",
        "starts_at": "2026-12-27T02:55:00Z",
        "ends_at": "2026-12-27T09:05:00Z",
        "timezone": "America/Argentina/Buenos_Aires",
        "estado": "Activo",
        "event_status": "https://schema.org/EventScheduled",
        "venue_name": "Teatro Demo",
        "street_address": "Teatro Demo, Mar del Plata, Argentina",
        "latitude": -38.0,
        "longitude": -57.55,
        "price": 15000,
        "currency": "ARS",
        "image_url": "https://cdn.flashpass.com.ar/events/portadas/demo.webp",
        "url": EVENT_URL.format(slug="demo-1111"),
    }
    record.update(overrides)
    return record


def _install(monkeypatch, pages, cap=None):
    """Wire collect() to synthetic pages (url -> html); returns fetched URLs."""
    calls = []
    monkeypatch.setattr(flashpass, "REQUEST_DELAY", 0)
    monkeypatch.setattr(flashpass, "_fetch_sitemap", lambda: _sitemap(*pages))

    def fetch_detail(url):
        calls.append(url)
        return flashpass.parse_detail(pages[url])

    monkeypatch.setattr(flashpass, "_fetch_detail", fetch_detail)
    if cap is not None:
        monkeypatch.setattr(flashpass, "MAX_DETAILS", cap)
    return calls


@pytest.fixture
def flashpass_source(monkeypatch):
    """Wire collect() to the three real detail fixtures behind a small sitemap."""
    urls = {
        MDP_SLUG: EVENT_URL.format(slug=MDP_SLUG),
        CALAMAR_SLUG: EVENT_URL.format(slug=CALAMAR_SLUG),
        OUTSIDE_SLUG: EVENT_URL.format(slug=OUTSIDE_SLUG),
    }
    fixtures = {
        MDP_SLUG: MDP_FIXTURE,
        CALAMAR_SLUG: CALAMAR_FIXTURE,
        OUTSIDE_SLUG: OUTSIDE_FIXTURE,
    }
    calls = {"sitemap": 0, "details": []}

    def fetch_sitemap():
        calls["sitemap"] += 1
        return _sitemap(*urls.values())

    def fetch_detail(url):
        calls["details"].append(url)
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        return flashpass.parse_detail(_read(fixtures[slug]))

    monkeypatch.setattr(flashpass, "REQUEST_DELAY", 0)
    monkeypatch.setattr(flashpass, "_fetch_sitemap", fetch_sitemap)
    monkeypatch.setattr(flashpass, "_fetch_detail", fetch_detail)
    return urls, calls


class TestParseSitemap:
    def test_keeps_every_event_url_from_the_real_sitemap(self):
        urls = flashpass.parse_sitemap(_read(SITEMAP_FIXTURE))

        assert len(urls) == 325
        assert urls[0] == EVENT_URL.format(slug="aura-mata-buzios-1201-6382")
        assert urls[-1] == EVENT_URL.format(slug="epic-07-dic-lunes-edicion-especial-2231")
        assert all(url.startswith(EVENT_URL.format(slug="")) for url in urls)

    def test_ignores_non_event_urls(self):
        xml = _sitemap(
            BASE,
            f"{BASE}/legal",
            f"{BASE}/terminos-y-condiciones",
            EVENT_URL.format(slug="demo"),
        )

        assert flashpass.parse_sitemap(xml) == [EVENT_URL.format(slug="demo")]

    def test_empty_input_returns_no_urls(self):
        assert flashpass.parse_sitemap("") == []


class TestOrderingAndCap:
    def test_mar_del_plata_slugs_are_fetched_first(self):
        urls = flashpass.order_urls(flashpass.parse_sitemap(_read(SITEMAP_FIXTURE)))

        assert len(urls) == 325
        assert urls[0] == EVENT_URL.format(slug=MDP_SLUG)
        assert all("mar-del-plata" in url for url in urls[:11])
        assert "mar-del-plata" not in urls[11]
        # Reordering never drops or invents a URL.
        assert set(urls) == set(flashpass.parse_sitemap(_read(SITEMAP_FIXTURE)))

    def test_default_cap_covers_a_whole_sweep(self):
        assert flashpass.MAX_DETAILS >= len(flashpass.parse_sitemap(_read(SITEMAP_FIXTURE)))

    def test_cap_never_drops_an_mar_del_plata_slug(self, monkeypatch):
        mdp_url = EVENT_URL.format(slug=MDP_SLUG)
        other_url = EVENT_URL.format(slug="demo-1111")
        pages = {
            other_url: _detail_page(event=_rsc_event(), ld=_ld_event()),
            mdp_url: _detail_page(
                event=_rsc_event(event_url=MDP_SLUG),
                ld=_ld_event(offers=_ld_event()["offers"] | {"url": mdp_url}),
            ),
        }

        calls = _install(monkeypatch, pages, cap=1)

        records = flashpass.collect()

        assert calls == [mdp_url]
        assert [record["slug"] for record in records] == [MDP_SLUG]


class TestCityFilter:
    def test_mar_del_plata_and_chapadmalal_are_kept_and_san_clemente_is_not(self, flashpass_source):
        urls, calls = flashpass_source

        records = flashpass.collect()

        assert calls["sitemap"] == 1
        assert calls["details"] == [urls[MDP_SLUG], urls[CALAMAR_SLUG], urls[OUTSIDE_SLUG]]
        assert [record["slug"] for record in records] == [MDP_SLUG, CALAMAR_SLUG]

    def test_chapadmalal_coordinates_are_inside_the_bbox(self):
        record = flashpass.parse_detail(_read(CALAMAR_FIXTURE))

        assert record["latitude"] == pytest.approx(-38.1768091)
        assert record["longitude"] == pytest.approx(-57.6461599)

    @pytest.mark.parametrize(
        ("latitude", "longitude", "kept"),
        [
            (-38.3, -57.8, True),
            (-37.8, -57.2, True),
            (-38.31, -57.55, False),
            (-37.79, -57.55, False),
            (-38.0, -57.81, False),
            (-38.0, -57.19, False),
        ],
    )
    def test_bbox_bounds(self, monkeypatch, latitude, longitude, kept):
        url = EVENT_URL.format(slug="demo-1111")
        pages = {
            url: _detail_page(
                event=_rsc_event(venue_latitude=latitude, venue_longitude=longitude),
                ld=_ld_event(),
            )
        }
        _install(monkeypatch, pages)

        assert [record["slug"] for record in flashpass.collect()] == (
            ["demo-1111"] if kept else []
        )

    def test_missing_coordinates_fall_back_to_the_address_text(self, monkeypatch):
        inside = EVENT_URL.format(slug="inside-1111")
        outside = EVENT_URL.format(slug="outside-2222")
        pages = {
            inside: _detail_page(
                event=_rsc_event(
                    event_url="inside-1111",
                    venue_latitude=None,
                    venue_longitude=None,
                    venue_google_formatted_address="Teatro Colón, Mar del Plata, Argentina",
                ),
                ld=_ld_event(
                    location={
                        "@type": "Place",
                        "name": "Teatro Colón",
                        "address": {
                            "@type": "PostalAddress",
                            "streetAddress": "Teatro Colón, Mar del Plata, Argentina",
                        },
                    }
                ),
            ),
            outside: _detail_page(
                event=_rsc_event(
                    event_url="outside-2222",
                    venue_latitude=None,
                    venue_longitude=None,
                    venue_google_formatted_address="Estadio, Quilmes, Buenos Aires, Argentina",
                ),
                ld=_ld_event(
                    location={
                        "@type": "Place",
                        "name": "Estadio",
                        "address": {
                            "@type": "PostalAddress",
                            "streetAddress": "Estadio, Quilmes, Buenos Aires, Argentina",
                        },
                    }
                ),
            ),
        }
        _install(monkeypatch, pages)

        assert [record["slug"] for record in flashpass.collect()] == ["inside-1111"]


class TestLocalTime:
    def test_utc_start_becomes_the_previous_local_day_across_midnight(self):
        record = flashpass.parse_detail(_read(MDP_FIXTURE))
        event = flashpass.normalize([record])[0]

        assert record["starts_at"] == "2026-12-27T02:55:00Z"
        assert event.date_start == "2026-12-26"
        assert event.date_end == "2026-12-26"
        assert event.occurrences == ["2026-12-26"]
        assert event.time == "23:55"

    def test_same_day_utc_start_keeps_its_local_date(self):
        event = flashpass.normalize([flashpass.parse_detail(_read(CALAMAR_FIXTURE))])[0]

        assert event.date_start == "2026-12-05"
        assert event.time == "18:00"

    def test_localized_json_ld_start_date_is_never_parsed_as_a_date(self):
        page = _detail_page(ld=_ld_event())

        # The JSON-LD text is not a date and starts_at is absent: the record
        # carries no usable session, so normalize drops it (R3-001).
        assert flashpass.normalize([flashpass.parse_detail(page)]) == []


class TestPrice:
    def test_aggregate_low_price_is_the_minimum(self):
        event = flashpass.normalize([flashpass.parse_detail(_read(MDP_FIXTURE))])[0]

        assert event.price_min == 15000.0
        assert event.is_free is False
        assert event.currency == "ARS"

    def test_zero_price_is_free(self):
        page = _detail_page(
            event=_rsc_event(),
            ld=_ld_event(
                offers={
                    "@type": "AggregateOffer",
                    "lowPrice": 0,
                    "highPrice": 0,
                    "priceCurrency": "ARS",
                    "url": EVENT_URL.format(slug="demo-1111"),
                }
            ),
        )

        event = flashpass.normalize([flashpass.parse_detail(page)])[0]

        assert event.price_min == 0.0
        assert event.is_free is True
        assert event.currency == "ARS"

    def test_missing_offers_leave_the_free_status_unknown(self):
        page = _detail_page(event=_rsc_event(), ld=_ld_event(offers=None))

        event = flashpass.normalize([flashpass.parse_detail(page)])[0]

        assert event.price_min is None
        assert event.is_free is None
        assert event.currency is None


class TestSkippedEvents:
    @pytest.mark.parametrize(
        ("estado", "event_status"),
        [
            ("Cancelado", "https://schema.org/EventScheduled"),
            ("Inactivo", "https://schema.org/EventScheduled"),
            ("Activo", "https://schema.org/EventCancelled"),
        ],
    )
    def test_cancelled_or_inactive_events_are_skipped(
        self, monkeypatch, estado, event_status
    ):
        url = EVENT_URL.format(slug="demo-1111")
        pages = {
            url: _detail_page(
                event=_rsc_event(estado=estado),
                ld=_ld_event(eventStatus=event_status),
            )
        }
        _install(monkeypatch, pages)

        assert flashpass.collect() == []

    def test_scheduled_events_are_not_skipped(self, monkeypatch):
        url = EVENT_URL.format(slug="demo-1111")
        pages = {url: _detail_page(event=_rsc_event(), ld=_ld_event())}
        _install(monkeypatch, pages)

        assert [record["slug"] for record in flashpass.collect()] == ["demo-1111"]


class TestCollectFailures:
    def test_detail_failure_is_logged_and_skipped(self, flashpass_source, monkeypatch, capsys):
        urls, _ = flashpass_source
        failing_url = urls[MDP_SLUG]
        real_fetch = flashpass._fetch_detail

        def fetch_detail(url):
            if url == failing_url:
                raise requests.RequestException("boom")
            return real_fetch(url)

        monkeypatch.setattr(flashpass, "_fetch_detail", fetch_detail)

        records = flashpass.collect()

        assert [record["slug"] for record in records] == [CALAMAR_SLUG]
        assert f"[flashpass] detail {failing_url} failed" in capsys.readouterr().err

    def test_sitemap_failure_propagates(self, monkeypatch):
        def failing_sitemap():
            raise requests.RequestException("boom")

        monkeypatch.setattr(flashpass, "_fetch_sitemap", failing_sitemap)
        monkeypatch.setattr(flashpass, "_fetch_detail", lambda url: None)

        with pytest.raises(requests.RequestException):
            flashpass.collect()

    def test_records_stay_json_serializable(self, flashpass_source):
        records = flashpass.collect()

        payload = json.loads(json.dumps(records))

        assert payload == records


class TestParseDetail:
    def test_event_block_is_found_among_other_blocks(self):
        page = (
            "<html><head>"
            '<script type="application/ld+json">'
            + json.dumps({"@type": "Organization", "name": "Flashpass"})
            + "</script>"
            '<script type="application/ld+json">'
            + json.dumps(_ld_event(name="El evento"))
            + "</script>"
            "</head></html>"
        )

        assert flashpass.parse_detail(page)["name"] == "El evento"

    def test_event_data_is_found_across_split_flight_chunks(self):
        flight = '1:{"eventData":{"event":' + json.dumps(_rsc_event()) + "}}"
        half = len(flight) // 2
        chunks = (
            "<script>self.__next_f.push([1," + json.dumps(flight[:half]) + "])</script>"
            "<script>self.__next_f.push([1," + json.dumps(flight[half:]) + "])</script>"
        )
        page = _detail_page(ld=_ld_event()).replace("<body>", "<body>" + chunks)

        record = flashpass.parse_detail(page)

        assert record["event_id"] == "1234"
        assert record["starts_at"] == "2026-12-27T02:55:00Z"

    def test_a_page_without_any_event_data_raises(self):
        with pytest.raises(ValueError):
            flashpass.parse_detail("<html><body>sin datos</body></html>")

    def test_real_mdp_detail_record(self):
        record = flashpass.parse_detail(_read(MDP_FIXTURE))

        assert record["source"] == "flashpass"
        assert record["event_id"] == "12111"
        assert record["slug"] == MDP_SLUG
        assert record["name"] == "26.12 WASABI FEST en MAR DEL PLATA"
        assert record["starts_at"] == "2026-12-27T02:55:00Z"
        assert record["timezone"] == "America/Argentina/Buenos_Aires"
        assert record["estado"] == "Activo"
        assert record["event_status"] == "https://schema.org/EventScheduled"
        assert record["venue_name"] == "La Carpa Mar del Plata"
        assert record["latitude"] == pytest.approx(-38.1029843)
        assert record["longitude"] == pytest.approx(-57.5561004)
        assert record["price"] == 15000
        assert record["currency"] == "ARS"
        assert record["image_url"] == MDP_IMAGE
        assert record["url"] == EVENT_URL.format(slug=MDP_SLUG)


class TestNormalize:
    def test_real_mdp_fixture_maps_every_event_field(self):
        event = flashpass.normalize([flashpass.parse_detail(_read(MDP_FIXTURE))])[0]

        assert event.source == "flashpass"
        assert event.source_event_id == "12111"
        assert event.title == "26.12 WASABI FEST en MAR DEL PLATA"
        assert event.venue_name == "La Carpa Mar del Plata"
        assert event.venue_raw == MDP_VENUE_RAW
        assert event.date_start == "2026-12-26"
        assert event.date_end == "2026-12-26"
        assert event.occurrences == ["2026-12-26"]
        assert event.recurrence_unknown is False
        assert event.multi_date_incomplete is False
        assert event.time == "23:55"
        assert event.is_free is False
        assert event.price_min == 15000.0
        assert event.price_text is None
        assert event.currency == "ARS"
        assert event.ticket_url == EVENT_URL.format(slug=MDP_SLUG)
        assert event.seller == "Flashpass"
        assert event.image_url == MDP_IMAGE
        assert event.city == "Mar del Plata"
        assert event.raw_url == EVENT_URL.format(slug=MDP_SLUG)

    def test_real_chapadmalal_fixture(self):
        event = flashpass.normalize([flashpass.parse_detail(_read(CALAMAR_FIXTURE))])[0]

        assert event.source_event_id == "11891"
        assert event.title == "EL CALAMAR LOCO: 7 ANIVERSARIO"
        assert event.venue_name == "El Calamar Loco - Casa Pampa Playa"
        assert event.price_min == 75000.0
        assert event.ticket_url == EVENT_URL.format(slug=CALAMAR_SLUG)

    def test_source_event_id_falls_back_to_the_slug(self):
        event = flashpass.normalize([_record(event_id=None)])[0]

        assert event.source_event_id == "demo-1111"

    def test_seller_is_always_flashpass(self):
        event = flashpass.normalize([_record(url=None)])[0]

        assert event.seller == "Flashpass"
        assert event.ticket_url is None
        assert event.raw_url is None

    def test_empty_input_returns_no_events(self):
        assert flashpass.normalize([]) == []


class TestRequestContract:
    class FakeResponse:
        def __init__(self, text=""):
            self.text = text
            self.status_checked = False

        def raise_for_status(self):
            self.status_checked = True

    def test_sitemap_request_contract(self, monkeypatch):
        seen = {}
        response = self.FakeResponse(text=_read(SITEMAP_FIXTURE))

        def fake_get(url, headers=None, timeout=None):
            seen.update(url=url, headers=headers, timeout=timeout)
            return response

        monkeypatch.setattr(flashpass.requests, "get", fake_get)

        xml = flashpass._fetch_sitemap()

        assert xml == response.text
        assert response.status_checked
        assert seen["url"] == SITEMAP_URL
        assert seen["headers"]["User-Agent"] == "cartelera-mdp-pipeline/0.2 (local research)"
        assert seen["timeout"] == 30

    def test_detail_request_contract(self, monkeypatch):
        seen = {}
        url = EVENT_URL.format(slug=MDP_SLUG)
        response = self.FakeResponse(text=_read(MDP_FIXTURE))

        def fake_get(url, headers=None, timeout=None):
            seen.update(url=url, headers=headers, timeout=timeout)
            return response

        monkeypatch.setattr(flashpass.requests, "get", fake_get)

        record = flashpass._fetch_detail(url)

        assert record["event_id"] == "12111"
        assert seen["url"] == url
        assert seen["headers"]["User-Agent"] == "cartelera-mdp-pipeline/0.2 (local research)"
        assert seen["timeout"] == 30


class TestIntegration:
    def test_flashpass_is_a_registered_seller_source(self):
        import build_site
        import run_pipeline
        from verify import rebuild

        assert ("flashpass", flashpass) in run_pipeline.MODULES
        assert rebuild.MODULE_SOURCES["flashpass"] == {"flashpass"}
        assert "flashpass" in build_site.SELLER_SOURCES
        assert build_site.SOURCE_LABELS["flashpass"] == "Flashpass"


class TestReviewFollowUps:
    """Informational findings from the native review that are worth closing."""

    def test_sitemap_entries_from_another_origin_are_ignored(self):
        xml = (
            "<urlset><url><loc>https://evil.example/eventos/x-1111</loc></url>"
            f"<url><loc>{flashpass.EVENT_URL.format(slug='demo-2222')}</loc></url></urlset>"
        )
        assert flashpass.parse_sitemap(xml) == [flashpass.EVENT_URL.format(slug="demo-2222")]

    def test_an_empty_sitemap_is_a_source_failure(self, monkeypatch):
        monkeypatch.setattr(flashpass, "REQUEST_DELAY", 0)
        monkeypatch.setattr(flashpass, "_fetch_sitemap", lambda: "<urlset></urlset>")
        with pytest.raises(ValueError):
            flashpass.collect()

    def test_every_detail_failing_is_a_source_failure(self, monkeypatch):
        def boom(url):
            raise requests.RequestException("boom")

        monkeypatch.setattr(flashpass, "REQUEST_DELAY", 0)
        monkeypatch.setattr(
            flashpass, "_fetch_sitemap", lambda: f"<urlset><url><loc>{flashpass.EVENT_URL.format(slug='a-1111')}</loc></url></urlset>"
        )
        monkeypatch.setattr(flashpass, "_fetch_detail", boom)
        with pytest.raises(requests.RequestException):
            flashpass.collect()

    def test_a_run_that_kept_no_event_is_not_an_error_when_details_were_read(self, monkeypatch):
        # A sweep that reads pages and finds no Mar del Plata event is valid.
        page = _detail_page(event=_rsc_event(venue_latitude=-34.6, venue_longitude=-58.4), ld=_ld_event(geo_latitude=-34.6, geo_longitude=-58.4))
        monkeypatch.setattr(flashpass, "REQUEST_DELAY", 0)
        monkeypatch.setattr(
            flashpass, "_fetch_sitemap", lambda: f"<urlset><url><loc>{flashpass.EVENT_URL.format(slug='a-1111')}</loc></url></urlset>"
        )
        monkeypatch.setattr(flashpass, "_fetch_detail", lambda url: flashpass.parse_detail(page))
        assert flashpass.collect() == []

    def test_normalize_skips_a_record_without_a_date(self):
        record = {
            "source": "flashpass",
            "id": "",
            "slug": "",
            "name": "Sin fecha",
            "starts_at": None,
            "url": None,
            "price": None,
        }
        assert flashpass.normalize([record]) == []
