"""Tests for the Arena Mar del Plata collector (Venti organizer API)."""

import copy
import json
from pathlib import Path

import pytest

import build_site
from collectors import arena
from run_pipeline import MODULES
from verify import rebuild

FIXTURE = Path(__file__).parent / "fixtures" / "arena_events.json"


def load_payload():
    with FIXTURE.open(encoding="utf-8") as handle:
        return json.load(handle)


def install_api(monkeypatch, payload):
    calls = {"pages": [], "details": []}

    def fake_producer():
        return payload["producer"]["id"]

    def fake_page(producer_id, page):
        calls["pages"].append((producer_id, page))
        return copy.deepcopy(payload["pages"][page - 1])

    def fake_detail(url_name):
        calls["details"].append(url_name)
        return copy.deepcopy(payload["details"][url_name]["event"])

    monkeypatch.setattr(arena, "_fetch_producer", fake_producer)
    monkeypatch.setattr(arena, "_fetch_page", fake_page)
    monkeypatch.setattr(arena, "_fetch_detail", fake_detail)
    monkeypatch.setattr(arena, "REQUEST_DELAY", 0)
    return calls


class TestCollect:
    def test_skips_non_music_category_and_returns_json_ready_records(self, monkeypatch):
        install_api(monkeypatch, load_payload())

        records = arena.collect()

        assert [record["source_event_id"] for record in records] == ["12597", "10635", "12589"]
        assert {record["category"] for record in records} == {"concert"}
        assert all(record["source"] == "arena" for record in records)
        json.dumps(records)

    def test_paginates_and_dedupes_by_event_id(self, monkeypatch):
        payload = load_payload()
        first_page_events = payload["pages"][0]["events"]
        payload["pages"] = [
            {
                "status": "ok",
                "events": [first_page_events[1], first_page_events[2]],
                "totalItems": 4,
                "totalPages": 2,
                "currentPage": 1,
            },
            {
                "status": "ok",
                "events": [first_page_events[2], first_page_events[3]],
                "totalItems": 4,
                "totalPages": 2,
                "currentPage": 2,
            },
        ]
        calls = install_api(monkeypatch, payload)

        events = arena.normalize(arena.collect())

        assert [call[1] for call in calls["pages"]] == [1, 2]
        assert [event.source_event_id for event in events] == ["12597", "10635", "12589"]

    def test_detail_failure_is_logged_and_skipped_without_dropping_the_rest(
        self, monkeypatch, capsys
    ):
        payload = load_payload()
        calls = install_api(monkeypatch, payload)
        original_detail = arena._fetch_detail

        def failing_detail(url_name):
            calls["details"].append(url_name)
            if url_name == payload["pages"][0]["events"][1]["urlName"]:
                raise RuntimeError("boom")
            return original_detail(url_name)

        monkeypatch.setattr(arena, "_fetch_detail", failing_detail)

        records = arena.collect()

        assert [record["source_event_id"] for record in records] == ["10635", "12589"]
        assert "detail" in capsys.readouterr().err

    def test_listing_failure_propagates(self, monkeypatch):
        install_api(monkeypatch, load_payload())

        def failing_page(producer_id, page):
            raise RuntimeError("listing down")

        monkeypatch.setattr(arena, "_fetch_page", failing_page)
        with pytest.raises(RuntimeError, match="listing down"):
            arena.collect()


class TestNormalize:
    def test_utc_start_date_becomes_buenos_aires_local_date_and_time(self, monkeypatch):
        install_api(monkeypatch, load_payload())
        events = arena.normalize(arena.collect())

        ivan = next(event for event in events if event.source_event_id == "12597")
        assert ivan.date_start == "2027-01-14"
        assert ivan.date_end == "2027-01-14"
        assert ivan.occurrences == ["2027-01-14"]
        assert ivan.time == "22:30"

        ntv = next(event for event in events if event.source_event_id == "10635")
        assert ntv.date_start == "2027-04-03"
        assert ntv.time == "22:00"

    def test_price_uses_cheapest_active_sellable_ticket_and_ticket_url(self, monkeypatch):
        install_api(monkeypatch, load_payload())
        events = arena.normalize(arena.collect())
        ntv = next(event for event in events if event.source_event_id == "10635")

        # Preventa ($70.000) is inactive; the active Tanda 2 is $100.000.
        assert ntv.price_min == 100000.0
        assert ntv.price_text == "Desde $100000"
        assert ntv.currency == "ARS"
        assert ntv.is_free is False
        assert ntv.seller == "Venti"
        assert ntv.ticket_url == "https://venti.live/evento/no-te-va-gustar-en-arena-mardel-plata"
        assert ntv.raw_url == (
            "https://www.arenamardel.com.ar/evento/no-te-va-gustar-en-arena-mardel-plata"
        )
        assert build_site.is_event_page(ntv.raw_url)
        assert ntv.image_url.startswith("https://images.venti.live/")
        assert ntv.venue_name == "Arena Mardel Plata"
        assert ntv.category == "concert"
        assert ntv.city == "Mar del Plata"

    def test_sala_amp_venue_and_raw_record_fields(self, monkeypatch):
        install_api(monkeypatch, load_payload())
        events = arena.normalize(arena.collect())
        ivan = next(event for event in events if event.source_event_id == "12597")

        assert ivan.title == "Iván Ramirez en Sala AMP del Arena Mardel Plata"
        assert ivan.venue_name == "Sala AMP del Arena Mardel Plata"
        assert ivan.venue_raw.startswith("Sala AMP del Arena Mardel Plata")
        assert ivan.price_min == 35000.0
        assert ivan.price_text == "Desde $35000"

    def test_missing_place_name_falls_back_to_arena(self, monkeypatch):
        payload = load_payload()
        item = payload["pages"][0]["events"][2]
        item["placeName"] = ""
        item["venue"] = None
        detail = payload["details"][item["urlName"]]["event"]
        detail["placeName"] = ""
        detail["venue"] = None
        install_api(monkeypatch, payload)

        events = arena.normalize(arena.collect())

        cuarteto = next(event for event in events if event.source_event_id == "10635")
        assert cuarteto.venue_name == "Arena Mar del Plata"
        assert cuarteto.venue_raw == "Arena Mar del Plata"

    def test_normalize_also_skips_arts_records(self):
        records = [
            {
                "source_event_id": "1",
                "title": "Teatro",
                "category": "arts",
                "local_date": "2027-01-01",
            }
        ]
        assert arena.normalize(records) == []


class TestRegistration:
    def test_pipeline_and_site_register_the_arena_source(self):
        names = {name for name, _module in MODULES}
        assert "arena" in names
        assert rebuild.MODULE_SOURCES["arena"] == {"arena"}
        assert build_site.SOURCE_LABELS["arena"] == "Arena Mar del Plata"
        assert "arena" in build_site.SOURCE_ORDER
        assert "arena" not in build_site.SELLER_SOURCES
        assert "arena" not in build_site.AGGREGATOR_SOURCES
        assert "arena" not in build_site.NO_RELEVANCE_SOURCES
        assert build_site.SOURCE_ORDER.index("venti") < build_site.SOURCE_ORDER.index("arena")
        assert build_site.SOURCE_ORDER.index("arena") < build_site.SOURCE_ORDER.index("cualpinta")
