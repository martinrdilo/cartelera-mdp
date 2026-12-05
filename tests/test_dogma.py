"""Tests for the Dogma collector (sitemap + JSON-LD/RSC ficha + persisted index).

Dogma is an agenda, not a ticketera: it is a discovery pointer to the seller
that really sells the event. So a Mar del Plata ficha is kept when its
`ticketsUrl` points outside getdogma.app (Passline, Venti, Bombo, the venue's
own page) and the event is still upcoming; a ficha only Dogma sells in the app
carries no outbound link and is dropped. The sitemap lists ~718 fichas, so the
collector never sweeps them all: it keeps an index of what each ficha is and
refreshes only the ones it needs.

Every test is offline. `_fetch`/`_fetch_detail` are replaced, and the index
and snapshot paths point at `tmp_path`, so nothing touches the network or
`data/`. `_today` is pinned to the day the fixtures were captured.
"""

import json
from pathlib import Path

import pytest
import requests

import collectors.dogma as dogma

FIXTURES = Path(__file__).resolve().parent / "fixtures"
EVENT = "https://getdogma.app/web/event/{}"
# The day the live fixtures were captured: 2026-12-05 (America/Argentina/Buenos_Aires).
TODAY = "2026-12-05"

OTHER_SELLER = EVENT.format("wKuaVUuUttd2")
# The seller behind that ficha's `ticketsUrl`: the real place the tickets are sold.
OTHER_SELLER_TICKETS = "https://venti.live/evento/mub-x-wax-s-bado-05-dic"
NON_MDP = EVENT.format("YSgyuoxFPnXD")
# A ficha Dogma sells itself, so it has no outbound link. On 2026-12-05 the
# live events sitemap held 46 Mar del Plata fichas and not one was sold in-app
# (they all link to Passline, Venti or Bombo), so the in-app-only path is
# covered by this real ficha from another city plus built pages.
IN_APP = EVENT.format("eExt9eCI4DgZ")

OTHER_SELLER_IMAGE = (
    "https://gppfuletdjrldbxoakqb.supabase.co/storage/v1/object/public/"
    "event_photos/1795464539768-"
)


def _load(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No network and no repo data: the index and snapshot live in tmp_path."""
    monkeypatch.setattr(dogma, "REQUEST_DELAY", 0)
    monkeypatch.setattr(dogma, "INDEX_PATH", tmp_path / "dogma_index.json")
    monkeypatch.setattr(dogma, "SNAPSHOT_PATH", tmp_path / "events_normalized.json")
    monkeypatch.setattr(dogma, "_today", lambda: TODAY)


def _json_ld(**overrides):
    payload = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": "Demo",
        "startDate": "2027-01-03T02:00:00.000Z",
        "endDate": "2027-01-03T08:00:00.000Z",
        "eventStatus": "https://schema.org/EventScheduled",
        "image": ["https://cdn.example.test/demo.jpg"],
        "url": EVENT.format("demo"),
        "location": {
            "@type": "Place",
            "name": "Mute",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "Mar del Plata",
                "addressCountry": "AR",
            },
            "geo": {
                "@type": "GeoCoordinates",
                "latitude": -38.0958669,
                "longitude": -57.551368,
            },
        },
    }
    payload.update(overrides)
    return payload


def _initial(**overrides):
    payload = {
        "id": 7507,
        "slug": "demo",
        "name": "Demo",
        "startDate": "2027-01-03T02:00:00.000Z",
        "endDate": "2027-01-03T08:00:00.000Z",
        "free": False,
        "lat": -38.0958669,
        "lng": -57.551368,
        # A real Mar del Plata ficha links out to the ticketera that sells it.
        "ticketsUrl": "https://venti.live/evento/demo",
        "inAppTicketing": False,
        "city": {"name": "Mar del Plata", "countryStateId": 26},
        "occurrences": [
            {
                "id": 7398,
                "startDate": "2027-01-03T02:00:00.000Z",
                "endDate": "2027-01-03T08:00:00.000Z",
                "status": "SCHEDULED",
                "soldOut": False,
                "salesClosed": False,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _page(event=None, initial=None, past=False):
    """A ficha: the ld+json Event block plus the RSC payload holding initialData."""
    event = _json_ld() if event is None else event
    initial = _initial() if initial is None else initial
    props = {
        "eventId": 7507,
        "identifier": "demo",
        "initialData": initial,
        "listing": None,
        "summary": "",
        "nextEvents": [],
        "past": past,
        "renderedAt": 1796467258277,
    }
    script = f"self.__next_f.push([1,{json.dumps(json.dumps(props))}])"
    return (
        "<html><head>"
        f'<script type="application/ld+json">{json.dumps(event)}</script>'
        f"</head><body><script>{script}</script></body></html>"
    )


def _sitemap(entries):
    """Build an events sitemap from (url, lastmod) pairs."""
    body = "".join(
        f"<url>\n<loc>{url}</loc>\n<lastmod>{lastmod}</lastmod>\n</url>\n"
        for url, lastmod in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}</urlset>\n"
    )


def _serve(monkeypatch, pages, entries=None):
    """Serve a sitemap and a set of fichas; returns the list of fetched URLs."""
    entries = entries if entries is not None else [
        (url, "2026-12-01T00:00:00.000Z") for url in pages
    ]
    calls = []

    def fetch_detail(url):
        calls.append(url)
        page = pages[url]
        if isinstance(page, Exception):
            raise page
        return dogma.parse_detail(page, url)

    monkeypatch.setattr(dogma, "_fetch_sitemap", lambda: _sitemap(entries))
    monkeypatch.setattr(dogma, "_fetch_detail", fetch_detail)
    return calls


def _write_snapshot(path, events):
    path.write_text(json.dumps(events), encoding="utf-8")


def _snapshot_event(**overrides):
    event = {
        "source": "quehacemos",
        "source_event_id": "1",
        "title": "Seed",
        "date_start": "2027-01-09",
        "ticket_url": EVENT.format("seeded1"),
        "raw_url": "https://www.quehacemos.com.ar/evento/seed",
    }
    event.update(overrides)
    return event


class TestParseSitemap:
    def test_keeps_every_event_url_with_its_lastmod(self):
        entries = dogma.parse_sitemap(_load("dogma_sitemap_events.xml"))

        assert entries == [
            {"url": EVENT.format("cWJKM8JR2o6F"), "lastmod": "2026-10-17T22:08:13.807Z"},
            {"url": EVENT.format("eExt9eCI4DgZ"), "lastmod": "2026-12-04T20:44:44.389Z"},
            {"url": EVENT.format("YSgyuoxFPnXD"), "lastmod": "2026-11-01T22:08:21.725Z"},
            {"url": EVENT.format("hgGIEFGD86tU"), "lastmod": "2026-11-13T20:19:00.448Z"},
            {"url": EVENT.format("wKuaVUuUttd2"), "lastmod": "2026-11-23T20:12:19.733Z"},
            {"url": EVENT.format("CGxhVIZxv5b1"), "lastmod": "2026-12-04T15:19:47.017Z"},
            {"url": EVENT.format("sHwzT5w1EhwC"), "lastmod": "2026-12-04T15:28:33.160Z"},
            {"url": EVENT.format("S8PXxDsOploO"), "lastmod": "2026-12-04T15:32:48.969Z"},
            {"url": EVENT.format("FL3nhcrTIEYe"), "lastmod": "2026-12-04T15:42:23.708Z"},
        ]

    def test_ignores_urls_that_are_not_event_fichas(self):
        xml = _sitemap(
            [
                ("https://getdogma.app/web/events", "2026-12-01T00:00:00.000Z"),
                ("https://getdogma.app/web/artist/solomun.arg", "2026-12-01T00:00:00.000Z"),
                (EVENT.format("demo"), "2026-12-01T00:00:00.000Z"),
            ]
        )

        assert dogma.parse_sitemap(xml) == [
            {"url": EVENT.format("demo"), "lastmod": "2026-12-01T00:00:00.000Z"}
        ]

    def test_a_ficha_without_lastmod_is_kept(self):
        xml = (
            '<?xml version="1.0"?><urlset><url><loc>'
            + EVENT.format("demo")
            + "</loc></url></urlset>"
        )

        assert dogma.parse_sitemap(xml) == [{"url": EVENT.format("demo"), "lastmod": None}]

    def test_empty_input_returns_no_entries(self):
        assert dogma.parse_sitemap("") == []

    def test_index_lists_every_child_sitemap(self):
        assert dogma.parse_sitemap_index(_load("dogma_sitemap.xml")) == [
            "https://getdogma.app/sitemap/static.xml",
            "https://getdogma.app/sitemap/events.xml",
            "https://getdogma.app/sitemap/organizations.xml",
            "https://getdogma.app/sitemap/artists.xml",
            "https://getdogma.app/sitemap/trips.xml",
            "https://getdogma.app/sitemap/changelog.xml",
        ]

    def test_a_failing_events_sitemap_falls_back_to_the_index(self, monkeypatch):
        calls = []

        def fetch(url):
            calls.append(url)
            # The real index points at the same events sitemap: a transient
            # failure on the direct request is retried through the index.
            if url == dogma.SITEMAP_URL and len(calls) == 1:
                raise requests.RequestException("boom")
            if url == dogma.SITEMAP_INDEX_URL:
                return _load("dogma_sitemap.xml")
            return _load("dogma_sitemap_events.xml")

        monkeypatch.setattr(dogma, "_fetch", fetch)

        xml = dogma._fetch_sitemap()

        assert calls == [dogma.SITEMAP_URL, dogma.SITEMAP_INDEX_URL, dogma.SITEMAP_URL]
        assert dogma.parse_sitemap(xml) == dogma.parse_sitemap(
            _load("dogma_sitemap_events.xml")
        )

    def test_sitemap_failure_propagates(self, monkeypatch):
        def fetch(url):
            raise requests.RequestException("boom")

        monkeypatch.setattr(dogma, "_fetch", fetch)

        with pytest.raises(requests.RequestException):
            dogma.collect()


class TestMdpFilter:
    def test_mar_del_plata_locality_is_kept_even_outside_the_bbox(self):
        record = dogma.parse_detail(
            _page(
                event=_json_ld(
                    location={
                        "@type": "Place",
                        "name": "Arena",
                        "address": {
                            "@type": "PostalAddress",
                            "addressLocality": "Mar del Plata",
                        },
                        "geo": {
                            "@type": "GeoCoordinates",
                            "latitude": -36.0,
                            "longitude": -60.0,
                        },
                    }
                )
            )
        )

        assert dogma.in_mdp(record) is True

    @pytest.mark.parametrize("locality", ["mar del plata", "MAR DEL PLATA", "Mardel Plata"])
    def test_the_city_spelling_variants_are_recognized(self, locality):
        record = dogma.parse_detail(
            _page(
                event=_json_ld(
                    location={
                        "@type": "Place",
                        "name": "Arena",
                        "address": {
                            "@type": "PostalAddress",
                            "addressLocality": locality,
                        },
                    }
                )
            )
        )

        assert dogma.in_mdp(record) is True

    def test_coordinates_inside_the_bbox_are_the_fallback(self):
        record = dogma.parse_detail(
            _page(
                event=_json_ld(
                    location={
                        "@type": "Place",
                        "name": "El Calamar Loco",
                        "address": {
                            "@type": "PostalAddress",
                            "addressLocality": "Chapadmalal",
                        },
                        "geo": {
                            "@type": "GeoCoordinates",
                            "latitude": -38.1768,
                            "longitude": -57.6462,
                        },
                    }
                ),
                initial=_initial(city={"name": "Chapadmalal", "countryStateId": 26}),
            )
        )

        assert dogma.in_mdp(record) is True

    def test_the_payload_city_is_used_when_json_ld_has_no_locality(self):
        record = dogma.parse_detail(
            _page(
                event=_json_ld(
                    location={
                        "@type": "Place",
                        "name": "Mute",
                        "address": {"@type": "PostalAddress"},
                    }
                ),
                initial=_initial(city={"name": "Mar del Plata", "countryStateId": 26}),
            )
        )

        assert dogma.in_mdp(record) is True

    def test_an_event_elsewhere_is_dropped_by_the_coordinate_filter(self):
        record = dogma.parse_detail(
            _page(
                event=_json_ld(
                    location={
                        "@type": "Place",
                        "name": "Little Ranch",
                        "address": {
                            "@type": "PostalAddress",
                            "addressLocality": "Manuel Alberti",
                        },
                        "geo": {
                            "@type": "GeoCoordinates",
                            "latitude": -34.4403102,
                            "longitude": -58.77494489999999,
                        },
                    }
                ),
                initial=_initial(city={"name": "Manuel Alberti", "countryStateId": 26}),
            )
        )

        assert dogma.in_mdp(record) is False

    def test_real_mar_del_plata_ficha(self):
        record = dogma.parse_detail(_load("dogma_detail_mdp_other_seller.html"))

        assert record["locality"] == "Mar del Plata"
        assert dogma.in_mdp(record) is True

    def test_real_ficha_from_another_city_is_not_collected(self, monkeypatch, capsys):
        calls = _serve(monkeypatch, {NON_MDP: _load("dogma_detail_non_mdp.html")})

        records = dogma.collect()

        assert calls == [NON_MDP]
        assert records == []
        assert capsys.readouterr().err == ""


class TestPointerFilter:
    def test_a_pointer_to_another_seller_is_kept(self, monkeypatch):
        calls = _serve(monkeypatch, {OTHER_SELLER: _load("dogma_detail_mdp_other_seller.html")})

        records = dogma.collect()

        assert calls == [OTHER_SELLER]
        assert [record["source_event_id"] for record in records] == ["wKuaVUuUttd2"]
        assert records[0]["tickets_url"] == OTHER_SELLER_TICKETS
        # Informational only: Dogma is the pointer, Venti the seller.
        assert records[0]["in_app"] is False

    def test_in_app_alone_is_not_enough(self, monkeypatch):
        # Dogma sells it itself, so the ficha holds no link to another ticketera.
        initial = _initial(inAppTicketing=True, ticketsUrl=None)
        _serve(
            monkeypatch,
            {"https://getdogma.app/web/event/demo": _page(initial=initial)},
        )

        assert dogma.collect() == []

    def test_a_link_back_into_the_app_is_not_a_pointer(self, monkeypatch):
        initial = _initial(inAppTicketing=True, ticketsUrl=EVENT.format("demo") + "/tickets")
        _serve(
            monkeypatch,
            {"https://getdogma.app/web/event/demo": _page(initial=initial)},
        )

        assert dogma.collect() == []

    def test_a_pointer_to_a_host_without_a_known_seller_still_counts(self, monkeypatch):
        # The agenda may be the only source for this ficha and the link still
        # opens the real sale, so it is kept; `seller` stays empty because no
        # map names that host.
        initial = _initial(ticketsUrl="https://www.democlub.test/entradas")
        _serve(
            monkeypatch,
            {"https://getdogma.app/web/event/demo": _page(initial=initial)},
        )

        records = dogma.collect()

        event = dogma.normalize(records)[0]
        assert event.ticket_url == "https://www.democlub.test/entradas"
        assert event.seller is None
        assert event.raw_url == "https://getdogma.app/web/event/demo"

    def test_an_unusable_link_is_not_a_pointer(self, monkeypatch):
        initial = _initial(ticketsUrl="javascript:void(0)")
        _serve(
            monkeypatch,
            {"https://getdogma.app/web/event/demo": _page(initial=initial)},
        )

        assert dogma.collect() == []

    def test_the_other_sellers_ticket_url_is_kept_in_the_record(self):
        record = dogma.parse_detail(_load("dogma_detail_mdp_other_seller.html"))

        assert record["in_app"] is False
        assert record["tickets_url"] == OTHER_SELLER_TICKETS

    def test_a_real_ficha_sold_in_app_has_no_outbound_ticket_url(self):
        record = dogma.parse_detail(_load("dogma_detail_in_app.html"))

        assert record["in_app"] is True
        assert record["tickets_url"] is None
        # No pointer, and this one is in Tolosa anyway.
        assert dogma.in_mdp(record) is False
        assert dogma.keeps(record) is False


class TestPastAndCancelled:
    def test_a_past_page_is_skipped(self, monkeypatch):
        _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page(past=True)})

        assert dogma.collect() == []

    def test_an_event_whose_dates_passed_is_skipped(self, monkeypatch):
        # `past` is false on the page, but every date is behind: nobody sells it.
        initial = _initial(
            startDate="2026-11-09T15:00:00.000Z",
            occurrences=[{"startDate": "2026-11-09T15:00:00.000Z", "status": "SCHEDULED"}],
        )
        _serve(
            monkeypatch,
            {
                "https://getdogma.app/web/event/demo": _page(
                    event=_json_ld(startDate="2026-11-09T15:00:00.000Z"), initial=initial
                )
            },
        )

        assert dogma.collect() == []

    def test_a_cancelled_event_is_skipped(self, monkeypatch):
        _serve(
            monkeypatch,
            {
                "https://getdogma.app/web/event/demo": _page(
                    event=_json_ld(eventStatus="https://schema.org/EventCancelled")
                )
            },
        )

        assert dogma.collect() == []

    def test_a_cancelled_occurrence_is_dropped_from_the_record(self, monkeypatch):
        initial = _initial(
            occurrences=[
                {"startDate": "2027-01-03T02:00:00.000Z", "status": "CANCELLED"},
                {"startDate": "2027-01-10T02:00:00.000Z", "status": "SCHEDULED"},
            ]
        )
        _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page(initial=initial)})

        records = dogma.collect()

        assert [occurrence["start_date"] for occurrence in records[0]["occurrences"]] == [
            "2027-01-10T02:00:00.000Z"
        ]

    def test_past_occurrences_are_dropped_and_future_ones_kept(self, monkeypatch):
        initial = _initial(
            occurrences=[
                {"startDate": "2026-12-01T02:00:00.000Z", "status": "SCHEDULED"},
                {"startDate": "2027-01-10T02:00:00.000Z", "status": "SCHEDULED"},
            ]
        )
        _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page(initial=initial)})

        records = dogma.collect()

        assert [occurrence["start_date"] for occurrence in records[0]["occurrences"]] == [
            "2027-01-10T02:00:00.000Z"
        ]
        event = dogma.normalize(records)[0]
        assert event.occurrences == ["2027-01-09"]
        assert event.date_start == "2027-01-09"
        assert event.date_end == "2027-01-09"


class TestLocalConversion:
    def test_utc_start_becomes_the_local_date_and_time_across_midnight(self):
        record = dogma.parse_detail(_page())

        assert record["start_date"] == "2027-01-03T02:00:00.000Z"
        assert record["end_date"] == "2027-01-03T08:00:00.000Z"
        event = dogma.normalize([record])[0]
        # 02:00 UTC on the 3rd is 23:00 on the 2nd in Buenos Aires.
        assert event.date_start == "2027-01-02"
        assert event.time == "23:00"
        assert event.occurrences == ["2027-01-02"]

    def test_the_json_ld_end_of_a_night_does_not_stretch_the_range(self):
        # The event ends at 05:59 the next morning; it is still a one-night show.
        record = dogma.parse_detail(_load("dogma_detail_mdp_other_seller.html"))

        event = dogma.normalize([record])[0]

        assert event.date_start == "2026-12-05"
        assert event.date_end == "2026-12-05"
        assert event.time == "23:59"
        assert record["end_date"] == "2026-12-06T08:59:00.000Z"

    def test_a_missing_start_date_leaves_date_and_time_empty(self):
        initial = _initial(startDate=None, endDate=None, occurrences=[])
        record = dogma.parse_detail(_page(event=_json_ld(startDate=None), initial=initial))

        event = dogma.normalize([record])[0]

        assert event.date_start is None
        assert event.date_end is None
        assert event.occurrences == []
        assert event.time is None


class TestOccurrences:
    def test_every_upcoming_occurrence_is_listed(self):
        initial = _initial(
            occurrences=[
                {"startDate": "2027-01-03T02:00:00.000Z", "status": "SCHEDULED"},
                {"startDate": "2027-01-10T02:00:00.000Z", "status": "SCHEDULED"},
                {"startDate": "2027-01-17T02:00:00.000Z", "status": "SCHEDULED"},
            ]
        )
        record = dogma.parse_detail(_page(initial=initial))

        event = dogma.normalize([record])[0]

        assert event.occurrences == ["2027-01-02", "2027-01-09", "2027-01-16"]
        assert event.date_start == "2027-01-02"
        assert event.date_end == "2027-01-16"
        assert event.time == "23:00"
        assert event.recurrence_unknown is False

    def test_a_repeated_occurrence_date_is_listed_once(self):
        initial = _initial(
            occurrences=[
                {"startDate": "2027-01-03T02:00:00.000Z", "status": "SCHEDULED"},
                {"startDate": "2027-01-03T02:30:00.000Z", "status": "SCHEDULED"},
            ]
        )
        record = dogma.parse_detail(_page(initial=initial))

        assert dogma.occurrence_dates(record) == ["2027-01-02"]

    def test_without_occurrences_the_start_date_is_the_single_date(self):
        record = dogma.parse_detail(_page(initial=_initial(occurrences=[])))

        assert dogma.occurrence_dates(record) == ["2027-01-02"]


class TestIncrementalSelection:
    def test_only_new_changed_or_known_events_are_fetched(self, monkeypatch):
        known_non_mdp = EVENT.format("old")
        known_pointerless = EVENT.format("pointerless")
        changed_non_mdp = EVENT.format("changed")
        new_ficha = EVENT.format("new")
        entries = [
            (known_non_mdp, "2026-11-01T00:00:00.000Z"),
            (known_pointerless, "2026-11-02T00:00:00.000Z"),
            (changed_non_mdp, "2026-12-04T00:00:00.000Z"),
            (new_ficha, "2026-12-03T00:00:00.000Z"),
        ]
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    known_non_mdp: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": False,
                        "in_app": False,
                        "pointer": True,
                        "past": False,
                        "last_date": "2026-10-01",
                    },
                    known_pointerless: {
                        "lastmod": "2026-11-02T00:00:00.000Z",
                        "mdp": True,
                        "in_app": True,
                        "pointer": False,
                        "past": False,
                        "last_date": "2027-02-01",
                    },
                    changed_non_mdp: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": False,
                        "in_app": False,
                        "pointer": False,
                        "past": False,
                        "last_date": "2026-10-01",
                    },
                }
            ),
            encoding="utf-8",
        )
        calls = _serve(
            monkeypatch,
            {
                changed_non_mdp: _page(event=_json_ld(url=changed_non_mdp)),
                new_ficha: _page(event=_json_ld(url=new_ficha)),
            },
            entries,
        )

        dogma.collect()

        # Known and unchanged: neither a non-MDP ficha nor a pointer-less one is
        # refetched. Newest lastmod first.
        assert calls == [changed_non_mdp, new_ficha]

    def test_known_upcoming_events_with_a_pointer_are_refreshed_first(self, monkeypatch):
        refreshed = EVENT.format("refreshed")
        changed = EVENT.format("changed")
        entries = [
            (refreshed, "2026-11-01T00:00:00.000Z"),
            (changed, "2026-12-04T00:00:00.000Z"),
        ]
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    refreshed: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": True,
                        "in_app": False,
                        "pointer": True,
                        "past": False,
                        "last_date": "2027-02-01",
                    }
                }
            ),
            encoding="utf-8",
        )
        calls = _serve(
            monkeypatch,
            {
                refreshed: _page(event=_json_ld(url=refreshed)),
                changed: _page(event=_json_ld(url=changed)),
            },
            entries,
        )

        dogma.collect()

        assert calls == [refreshed, changed]

    def test_an_event_with_a_pointer_whose_dates_passed_is_not_refreshed(self, monkeypatch):
        old = EVENT.format("old")
        entries = [(old, "2026-11-01T00:00:00.000Z")]
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    old: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": True,
                        "in_app": False,
                        "pointer": True,
                        "past": False,
                        "last_date": "2026-11-02",
                    }
                }
            ),
            encoding="utf-8",
        )
        calls = _serve(monkeypatch, {old: _page(event=_json_ld(url=old))}, entries)

        dogma.collect()

        assert calls == []

    def test_the_cap_is_honoured_with_the_priority_order(self, monkeypatch):
        refreshed = [EVENT.format("kept1"), EVENT.format("kept2")]
        new = [EVENT.format("new1"), EVENT.format("new2")]
        entries = [
            (refreshed[0], "2026-11-01T00:00:00.000Z"),
            (new[0], "2026-12-04T00:00:00.000Z"),
            (refreshed[1], "2026-11-02T00:00:00.000Z"),
            (new[1], "2026-12-03T00:00:00.000Z"),
        ]
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    url: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": True,
                        "in_app": False,
                        "pointer": True,
                        "past": False,
                        "last_date": "2027-02-01",
                    }
                    for url in refreshed
                }
            ),
            encoding="utf-8",
        )
        pages = {url: _page(event=_json_ld(url=url)) for url in refreshed + new}
        calls = _serve(monkeypatch, pages, entries)
        monkeypatch.setattr(dogma, "MAX_DETAILS", 3)

        dogma.collect()

        # Always-refreshed events first (newest lastmod first), then the newest new one.
        assert calls == [refreshed[1], refreshed[0], new[0]]

    def test_a_snapshot_seed_the_index_does_not_know_is_fetched(self, monkeypatch):
        seeded = EVENT.format("seeded1")
        _write_snapshot(
            dogma.SNAPSHOT_PATH,
            [
                _snapshot_event(),
                _snapshot_event(
                    source_event_id="2", date_start="2026-11-01", ticket_url=EVENT.format("gone")
                ),
                _snapshot_event(
                    source_event_id="3",
                    ticket_url="https://www.passline.com/eventos/otro",
                ),
            ],
        )
        calls = _serve(monkeypatch, {seeded: _page(event=_json_ld(url=seeded))}, [])

        records = dogma.collect()

        # Only the upcoming getdogma.app URL: the past one and the Passline one are ignored.
        assert calls == [seeded]
        assert [record["source_event_id"] for record in records] == ["seeded1"]

    def test_a_seed_the_index_already_knows_is_not_fetched_again(self, monkeypatch):
        seeded = EVENT.format("seeded1")
        _write_snapshot(dogma.SNAPSHOT_PATH, [_snapshot_event()])
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    seeded: {
                        "lastmod": None,
                        "mdp": True,
                        "in_app": True,
                        "pointer": False,
                        "past": False,
                        "last_date": "2027-01-09",
                    }
                }
            ),
            encoding="utf-8",
        )
        calls = _serve(monkeypatch, {seeded: _page(event=_json_ld(url=seeded))}, [])

        dogma.collect()

        assert calls == []


class TestIndexPersistence:
    def test_the_index_records_what_each_fetched_ficha_is(self, monkeypatch):
        ficha = EVENT.format("demo")
        _serve(monkeypatch, {ficha: _page(event=_json_ld(url=ficha))})

        dogma.collect()

        index = json.loads(dogma.INDEX_PATH.read_text(encoding="utf-8"))
        assert index[ficha] == {
            "lastmod": "2026-12-01T00:00:00.000Z",
            "mdp": True,
            "in_app": False,
            "pointer": True,
            "past": False,
            "last_date": "2027-01-03",
        }
        # Written atomically: no temporary file is left behind.
        assert sorted(path.name for path in dogma.INDEX_PATH.parent.iterdir()) == [
            "dogma_index.json"
        ]

    def test_a_non_mar_del_plata_ficha_is_remembered_as_such(self, monkeypatch):
        other = EVENT.format("other")
        _serve(monkeypatch, {other: _load("dogma_detail_non_mdp.html")})

        dogma.collect()

        index = json.loads(dogma.INDEX_PATH.read_text(encoding="utf-8"))
        assert index[other] == {
            "lastmod": "2026-12-01T00:00:00.000Z",
            "mdp": False,
            "in_app": False,
            "pointer": True,
            "past": True,
            "last_date": "2026-11-09",
        }

    def test_a_corrupt_index_degrades_to_a_cold_run(self, monkeypatch, capsys):
        dogma.INDEX_PATH.write_text("{not json", encoding="utf-8")
        calls = _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page()})

        records = dogma.collect()

        assert calls == ["https://getdogma.app/web/event/demo"]
        assert len(records) == 1
        assert json.loads(dogma.INDEX_PATH.read_text(encoding="utf-8")).keys() == {
            "https://getdogma.app/web/event/demo"
        }
        assert capsys.readouterr().err == ""

    def test_a_missing_index_is_a_cold_run(self, monkeypatch):
        calls = _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page()})

        assert len(dogma.collect()) == 1
        assert calls == ["https://getdogma.app/web/event/demo"]
        assert dogma.INDEX_PATH.exists()

    def test_fichas_that_left_the_sitemap_are_pruned(self, monkeypatch):
        stale = EVENT.format("stale")
        present = EVENT.format("present")
        dogma.INDEX_PATH.write_text(
            json.dumps(
                {
                    stale: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": False,
                        "in_app": False,
                        "pointer": False,
                        "past": False,
                        "last_date": None,
                    },
                    present: {
                        "lastmod": "2026-11-01T00:00:00.000Z",
                        "mdp": False,
                        "in_app": False,
                        "pointer": False,
                        "past": False,
                        "last_date": None,
                    },
                }
            ),
            encoding="utf-8",
        )
        _serve(monkeypatch, {}, [(present, "2026-11-01T00:00:00.000Z")])

        dogma.collect()

        index = json.loads(dogma.INDEX_PATH.read_text(encoding="utf-8"))
        assert list(index) == [present]


class TestFailures:
    def test_a_failing_ficha_is_logged_and_skipped(self, monkeypatch, capsys):
        broken = EVENT.format("broken")
        ok = EVENT.format("ok")
        calls = _serve(
            monkeypatch,
            {broken: requests.RequestException("boom"), ok: _page(event=_json_ld(url=ok))},
            [
                (broken, "2026-12-02T00:00:00.000Z"),
                (ok, "2026-12-01T00:00:00.000Z"),
            ],
        )

        records = dogma.collect()

        assert calls == [broken, ok]
        assert [record["source_event_id"] for record in records] == ["ok"]
        assert f"[dogma] detail {broken} failed" in capsys.readouterr().err

    def test_a_ficha_without_an_event_block_fails_alone(self, monkeypatch, capsys):
        broken = EVENT.format("broken")
        ok = EVENT.format("ok")

        def fetch(url):
            if url == broken:
                raise ValueError("Event JSON-LD block not found")
            return dogma.parse_detail(_page(event=_json_ld(url=ok)), url)

        monkeypatch.setattr(
            dogma,
            "_fetch_sitemap",
            lambda: _sitemap([(broken, "2026-12-02T00:00:00.000Z"), (ok, "2026-12-01T00:00:00.000Z")]),
        )
        monkeypatch.setattr(dogma, "_fetch_detail", fetch)

        records = dogma.collect()

        assert [record["source_event_id"] for record in records] == ["ok"]
        assert "[dogma] detail" in capsys.readouterr().err

    def test_records_stay_json_serializable(self, monkeypatch):
        _serve(monkeypatch, {"https://getdogma.app/web/event/demo": _page()})

        records = dogma.collect()

        assert json.loads(json.dumps(records))[0]["source"] == "dogma"


class TestNormalize:
    def test_real_mdp_event_becomes_the_sellers_event(self):
        record = dogma.parse_detail(_load("dogma_detail_mdp_other_seller.html"))

        event = dogma.normalize([record])[0]

        assert event.source == "dogma"
        assert event.source_event_id == "wKuaVUuUttd2"
        assert event.title == "DON BELLANTON MARVOLO"
        assert event.venue_name == "Quba"
        assert event.venue_raw == "Quba, Mar del Plata"
        assert event.date_start == "2026-12-05"
        assert event.date_end == "2026-12-05"
        assert event.occurrences == ["2026-12-05"]
        assert event.time == "23:59"
        assert event.is_free is False
        assert event.price_text is None
        assert event.price_min is None
        assert event.currency is None
        assert event.ticket_url == OTHER_SELLER_TICKETS
        assert event.seller == "Venti"
        assert event.image_url == OTHER_SELLER_IMAGE
        assert event.city == "Mar del Plata"
        # The lineage stays on the Dogma ficha, which the site never shows.
        assert event.raw_url == OTHER_SELLER

    def test_a_ficha_without_a_pointer_has_no_buy_link_nor_seller(self):
        record = dogma.parse_detail(_load("dogma_detail_in_app.html"))

        event = dogma.normalize([record])[0]

        assert event.source == "dogma"
        assert event.source_event_id == "eExt9eCI4DgZ"
        assert event.title == "999 @ ULTIMA DEL AÑO"
        assert event.venue_name == "COMUNIDAD FERROVIARIA"
        assert event.venue_raw == "COMUNIDAD FERROVIARIA, Tolosa"
        assert event.date_start == "2026-12-19"
        assert event.date_end == "2026-12-19"
        assert event.occurrences == ["2026-12-19"]
        assert event.time == "23:55"
        assert event.is_free is False
        assert event.price_min is None
        assert event.ticket_url is None
        assert event.seller is None
        assert event.image_url == (
            "https://gppfuletdjrldbxoakqb.supabase.co/storage/v1/object/public/"
            "event_photos/1794841406942"
        )
        assert event.city == "Mar del Plata"
        assert event.raw_url == IN_APP

    def test_a_free_event_is_flagged(self):
        record = dogma.parse_detail(_page(initial=_initial(free=True)))

        event = dogma.normalize([record])[0]

        assert event.is_free is True
        assert event.price_min is None

    def test_an_unknown_free_flag_stays_none(self):
        initial = _initial()
        del initial["free"]
        record = dogma.parse_detail(_page(initial=initial))

        assert dogma.normalize([record])[0].is_free is None

    def test_the_event_id_comes_from_the_canonical_url(self):
        record = dogma.parse_detail(_page(event=_json_ld(url=None)), EVENT.format("fallback"))

        assert record["url"] == EVENT.format("fallback")
        assert record["source_event_id"] == "fallback"

    def test_empty_input_returns_no_events(self):
        assert dogma.normalize([]) == []


class TestIntegration:
    def test_dogma_is_a_hidden_discovery_source(self):
        import build_site
        import run_pipeline
        from verify import rebuild

        assert ("dogma", dogma) in run_pipeline.MODULES
        assert rebuild.MODULE_SOURCES["dogma"] == {"dogma"}
        # Never a seller: its fichas only point at the real seller.
        assert "dogma" not in build_site.SELLER_SOURCES
        assert "dogma" in build_site.AGGREGATOR_SOURCES
        assert "dogma" in build_site.SOURCE_ORDER
