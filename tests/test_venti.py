"""Tests for the Venti collector: MDP filtering, UTC conversion and pagination."""

import copy
import json
from pathlib import Path

import pytest

from collectors import venti

FIXTURE = Path(__file__).parent / "fixtures" / "venti_events.json"


def load_payload():
    with FIXTURE.open(encoding="utf-8") as handle:
        return json.load(handle)


def page_payload(events, total_pages=1, current_page=1):
    return {
        "status": "ok",
        "events": events,
        "totalItems": len(events),
        "totalPages": total_pages,
        "currentPage": current_page,
    }


def use_pages(monkeypatch, pages):
    """Install fake API pages; returns the list of requested page numbers."""
    calls = []

    def fake_fetch_page(page):
        calls.append(page)
        return copy.deepcopy(pages[page - 1])

    monkeypatch.setattr(venti, "_fetch_page", fake_fetch_page)
    monkeypatch.setattr(venti, "REQUEST_DELAY", 0)
    return calls


def collect_one_page(monkeypatch):
    use_pages(monkeypatch, [load_payload()])
    return venti.collect()


class TestCollectFilter:
    def test_coordinate_filter_excludes_non_mdp_event(self, monkeypatch):
        records = collect_one_page(monkeypatch)
        ids = [record["source_event_id"] for record in records]
        assert ids == ["11783", "11347", "11023"]
        assert "10546" not in ids


class TestNormalizeConversion:
    def test_utc_start_date_becomes_buenos_aires_local_date_and_time(self, monkeypatch):
        events = venti.normalize(collect_one_page(monkeypatch))
        quba = next(event for event in events if event.source_event_id == "11783")
        assert quba.date_start == "2026-10-22"
        assert quba.date_end == "2026-10-22"
        assert quba.occurrences == ["2026-10-22"]
        assert quba.time == "23:00"


class TestNormalizeFields:
    def test_ticket_url_seller_image_venue_occurrences_and_source_id(self, monkeypatch):
        records = collect_one_page(monkeypatch)
        # Raw records must stay JSON-ready for data/raw/<source>.json.
        json.dumps(records)
        event = venti.normalize(records)[2]

        assert event.source == "venti"
        assert event.source_event_id == "11023"
        assert event.title == "LA VIN - LOS TOTORA TOUR"
        assert event.ticket_url == "https://venti.live/evento/vinmusic-mdq-la-vin-tour"
        assert event.seller == "Venti"
        assert event.image_url == "https://images.venti.live/user-images/1788782986347-lg.jpg"
        assert event.venue_name == "Sheraton Mar del Plata Hotel"
        assert (
            event.venue_raw
            == "Sheraton Mar del Plata Hotel, Leandro N. Alem 4221, Mar del Plata"
        )
        assert event.occurrences == ["2026-10-24"]
        assert event.city == "Mar del Plata"
        assert event.raw_url == "https://api.venti.live/api/home/events?limit=100&page=1"
        assert event.is_free is None
        assert event.price_text is None
        assert event.price_min is None
        assert event.currency is None


class TestPagination:
    def test_uses_total_pages_and_dedupes_by_id(self, monkeypatch):
        fixture_events = load_payload()["events"]
        pages = [
            page_payload([fixture_events[0], fixture_events[1]], total_pages=2, current_page=1),
            page_payload([fixture_events[1], fixture_events[2]], total_pages=2, current_page=2),
        ]
        calls = use_pages(monkeypatch, pages)

        events = venti.normalize(venti.collect())

        assert calls == [1, 2]
        assert [event.source_event_id for event in events] == ["11783", "11347", "11023"]


class TestEventsWithoutVenue:
    """Some events carry `venue: null` and the room in a top-level placeName."""

    def event(self, **overrides):
        event = {
            "id": 12143,
            "name": "7 Auras - Flavio Mendoza | 25-12 - Arena Mardel Plata",
            "placeName": "Arena Mardel Plata",
            "startDate": "2026-12-26T00:30:00.000Z",
            "bannerImg": "https://images.venti.live/user-images/banner-lg.jpg",
            "promoImg": "https://images.venti.live/user-images/promo-lg.jpg",
            "urlName": "s7-auras-25-12-arena-mardel-plata",
            "venue": None,
        }
        event.update(overrides)
        return event

    def test_top_level_place_name_keeps_and_names_the_event(self, monkeypatch):
        use_pages(monkeypatch, [page_payload([self.event()])])
        events = venti.normalize(venti.collect())
        assert len(events) == 1
        assert events[0].venue_name == "Arena Mardel Plata"
        assert events[0].venue_raw == "Arena Mardel Plata"
        assert events[0].ticket_url == "https://venti.live/evento/s7-auras-25-12-arena-mardel-plata"
        assert events[0].date_start == "2026-12-25"

    def test_city_written_after_the_room_is_recognized(self, monkeypatch):
        event = self.event(
            id=12047,
            name="FIESTOM FESTIVAL | DOMINGO 20.12",
            placeName="Microdestileria Restinga Gin - Faro Norte, Mar del Plata",
            urlName="fiestom-festival-domingo-20-12",
        )
        use_pages(monkeypatch, [page_payload([event])])
        assert [record["urlName"] for record in venti.collect()] == ["fiestom-festival-domingo-20-12"]

    def test_place_name_in_another_city_is_still_excluded(self, monkeypatch):
        event = self.event(id=1, name="Show", placeName="Teatro Ópera, Buenos Aires", urlName="show")
        use_pages(monkeypatch, [page_payload([event])])
        assert venti.collect() == []
