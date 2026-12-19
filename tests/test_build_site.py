"""Tests for the static site generator: windows, merge rule, prices, build.

The integration tests build from the frozen corpus in tests/fixtures/snapshot
(pipeline run 2026-12-13) at ANCHOR, so the expected counts and dates are
fixed: nothing here depends on the unversioned data/ directory.
"""

import inspect
import json
import re
import subprocess
import sys
from html import escape as html_escape, unescape as html_unescape
from datetime import date
from pathlib import Path

import pytest

from lib.social_posts import verdict_key

from lib.social_posts import verdict_key

import build_site

from tests.snapshot_fixture import ANCHOR, REAL_DATA_DIR, snapshot_data

REPO_ROOT = Path(__file__).resolve().parents[1]
# The build's whole input: the frozen corpus plus the two tracked registries.
# Only the real-row guard below reads the pipeline's own output.
DATA_DIR = snapshot_data()
REAL_SNAPSHOT = REAL_DATA_DIR / "events_deduped.json"


SNAPSHOT_TODAY = date(2026, 10, 14)
BUILD_TODAY = ANCHOR
# The ticket-link test pins two build dates inside the real show's run: the
# frozen corpus lists MAR DEL ENCIENDE RECARGADO from 2027-01-21 to
# 2027-02-18, so the anchor and its first function both keep the row.
TICKET_TODAYS = (ANCHOR, date(2027, 1, 21))
JSON_LD_RE = re.compile(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', re.DOTALL)
DATA_RE = re.compile(r'<script id="events-data" type="application/json">(.*?)</script>', re.DOTALL)
COLON_PROGRAM_URL = "https://www.mardelplata.gob.ar/colonprogramacion"


def make_member(source, **overrides):
    """One normalized event dict as it comes out of the pipeline."""
    fields = dict(
        source=source,
        source_event_id=f"{source}-1",
        title=f"Evento {source}",
        venue_name="Club TRI",
        venue_raw="Club TRI, 20 de Septiembre 2650",
        date_start="2026-10-17",
        date_end="2026-10-17",
        occurrences=["2026-10-17"],
        recurrence_unknown=False,
        multi_date_incomplete=False,
        time="21:00",
        is_free=False,
        price_text=None,
        price_min=None,
        currency="ARS",
        ticket_url=None,
        seller=None,
        image_url=None,
        city="Mar del Plata",
        raw_url=None,
        collected_at="2026-10-14T00:14:10+00:00",
    )
    fields.update(overrides)
    return fields


def empty_index():
    return build_site.venue_index([])


def published_catalog(data_dir, today):
    """The catalog as build publishes it (no non-music types or Teatro category)."""
    events, registry, last_run = build_site.collect_site_events(data_dir, today)
    events = [
        event
        for event in events
        if event.get("type") not in build_site.NON_MUSIC_TYPES
        and build_site.CATEGORY_TYPES.get(build_site.normalize_key(event.get("category"))) != "teatro"
    ]
    return events, registry, last_run


class TestWeekendWindow:
    """Thursday..Sunday of the current week, or of the next one before Thursday."""

    CASES = [
        # (today, expected start, expected end)
        (date(2026, 10, 12), date(2026, 10, 15), date(2026, 10, 18)),  # Monday -> next weekend
        (date(2026, 10, 13), date(2026, 10, 15), date(2026, 10, 18)),  # Tuesday -> next weekend
        (date(2026, 10, 14), date(2026, 10, 15), date(2026, 10, 18)),  # Wednesday -> next weekend
        (date(2026, 10, 15), date(2026, 10, 15), date(2026, 10, 18)),  # Thursday -> today..Sunday
        (date(2026, 10, 16), date(2026, 10, 16), date(2026, 10, 18)),  # Friday -> today..Sunday
        (date(2026, 10, 17), date(2026, 10, 17), date(2026, 10, 18)),  # Saturday -> today..Sunday
        (date(2026, 10, 18), date(2026, 10, 18), date(2026, 10, 18)),  # Sunday -> Sunday only
    ]

    def test_every_weekday(self):
        for today, start, end in self.CASES:
            assert build_site.weekend_window(today) == (start, end), today.isoformat()

    def test_window_is_four_days_at_most(self):
        for today, start, end in self.CASES:
            assert 0 <= (end - start).days <= 3

    def test_window_never_starts_before_today(self):
        for today, start, _ in self.CASES:
            assert start >= today

    def test_next_weekend_keeps_saturday_on_sunday(self):
        # weekend_window clips Sunday to Sunday only; the next weekend must
        # still include the following Saturday.
        assert build_site.next_weekend_window(date(2026, 10, 18)) == (
            date(2026, 10, 24),
            date(2026, 10, 25),
        )
        assert build_site.next_weekend_window(date(2026, 10, 25)) == (
            date(2026, 10, 31),
            date(2026, 11, 1),
        )

    def test_next_weekend_on_other_days_is_the_following_window(self):
        assert build_site.next_weekend_window(date(2026, 10, 17)) == (
            date(2026, 10, 24),
            date(2026, 10, 25),
        )
        assert build_site.next_weekend_window(date(2026, 10, 22)) == (
            date(2026, 10, 29),
            date(2026, 11, 1),
        )


class TestWindowBounds:
    def test_seven_days_window(self):
        assert build_site.window_bounds("7days", SNAPSHOT_TODAY) == (
            date(2026, 10, 14),
            date(2026, 10, 20),
        )

    def test_all_is_unbounded(self):
        assert build_site.window_bounds("all", SNAPSHOT_TODAY) == (None, None)

    def test_unknown_window_raises(self):
        try:
            build_site.window_bounds("tomorrow", SNAPSHOT_TODAY)
        except ValueError:
            return
        raise AssertionError("unknown window must raise ValueError")

    def test_matches_window_edges(self):
        today = SNAPSHOT_TODAY
        assert build_site.matches_window(["2026-10-14"], "7days", today)
        assert build_site.matches_window(["2026-10-20"], "7days", today)
        assert not build_site.matches_window(["2026-10-21"], "7days", today)
        assert build_site.matches_window(["2026-10-15"], "weekend", today)
        assert not build_site.matches_window(["2026-10-22"], "weekend", today)
        assert build_site.matches_window(["2027-04-03"], "all", today)


class TestAddMonths:
    """R2-002: a month shift clamps to the target month's last day.

    The old branch answered the 28th for every invalid day, so 31 May + 1
    landed on 28 June instead of 30 June and the ±12-month horizon came out
    three days short whenever the build date was a month-end.
    """

    @pytest.mark.parametrize(
        ("start", "months", "expected"),
        (
            (date(2026, 5, 31), 1, date(2026, 6, 30)),  # June has 30 days
            (date(2026, 3, 31), 1, date(2026, 4, 30)),  # April has 30 days
            (date(2026, 1, 31), 1, date(2026, 2, 28)),  # non-leap February
            (date(2028, 2, 29), 12, date(2029, 2, 28)),  # leap day, non-leap target
            (date(2026, 12, 31), 1, date(2027, 1, 31)),  # January keeps the 31st
            (date(2026, 5, 15), 1, date(2026, 6, 15)),  # a valid day never moves
            (date(2026, 5, 31), -1, date(2026, 4, 30)),  # backwards past a short month
            (date(2026, 3, 31), -3, date(2025, 12, 31)),  # backwards across a year
        ),
    )
    def test_month_shift_clamps_to_the_target_months_last_day(self, start, months, expected):
        assert build_site.add_months(start, months) == expected


class TestBuildHorizon:
    """Events outside ±12 months of the build date never reach the site."""

    def test_bounds_are_twelve_months_each_way(self):
        assert build_site.horizon_bounds(SNAPSHOT_TODAY) == (
            date(2025, 10, 14),
            date(2027, 10, 14),
        )

    def test_bounds_clamp_february_29(self):
        assert build_site.horizon_bounds(date(2028, 2, 29)) == (
            date(2027, 2, 28),
            date(2029, 2, 28),
        )

    def test_a_month_end_build_date_does_not_shorten_the_horizon(self):
        # add_months(2026-05-31, 12) is 2027-05-31; clamping to the 28th
        # silently dropped the last three days of the year-long window.
        assert build_site.add_months(date(2026, 5, 31), 12) == date(2027, 5, 31)
        assert build_site.horizon_bounds(date(2026, 5, 31)) == (
            date(2025, 5, 31),
            date(2027, 5, 31),
        )
        assert build_site.in_build_horizon(["2027-05-31"], date(2026, 5, 31))

    def test_both_edges_are_inside_the_horizon(self):
        assert build_site.in_build_horizon(["2025-10-14"], SNAPSHOT_TODAY)
        assert build_site.in_build_horizon(["2027-10-14"], SNAPSHOT_TODAY)
        assert not build_site.in_build_horizon(["2027-10-15"], SNAPSHOT_TODAY)
        assert not build_site.in_build_horizon(["2029-01-29"], SNAPSHOT_TODAY)

    def test_any_occurrence_inside_the_horizon_keeps_the_event(self):
        assert build_site.in_build_horizon(["2026-10-17", "2029-01-29"], SNAPSHOT_TODAY)

    def test_event_without_dates_never_qualifies(self):
        assert not build_site.in_build_horizon([], SNAPSHOT_TODAY)

    def test_build_drops_the_events_beyond_the_horizon(self, tmp_path):
        # 2029-01-29 (municipal) and 2031-09-19 (Cual Pinta) are far past ±12
        # months from the pinned build date.
        today = date(2026, 11, 21)
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=today)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        assert "Recital de Violin" not in html
        assert "2029-01-29" not in html
        assert "Tu Ruta - Show en Vivo" not in html
        assert "2031-09-19" not in html
        events, _, _ = published_catalog(DATA_DIR, today)
        assert len(events) == stats["upcoming"]

    def test_near_events_survive_the_horizon(self):
        today = date(2026, 11, 21)
        events, _, _ = build_site.collect_site_events(DATA_DIR, today)
        titles = [event["title"] for event in events]
        assert "19º Encuentro Internacional de Coros Mardelcanto 2026" in titles


class TestPriceFormatting:
    def test_integer_amount_uses_thousands_separator(self):
        assert build_site.format_price(12000) == "$12.000"

    def test_decimal_amount_uses_comma(self):
        assert build_site.format_price(12500.5) == "$12.500,50"

    def test_none_amount(self):
        assert build_site.format_price(None) is None

    def test_clean_strips_ticketer_mentions(self):
        assert build_site.clean_price_text("$12000, en venta en articket.com.ar") == "$12.000"

    def test_clean_keeps_desde_qualifier(self):
        assert build_site.clean_price_text("Desde $14000; en venta en www.articket.com.ar") == "Desde $14.000"

    def test_free_text_becomes_gratis(self):
        assert build_site.clean_price_text("Libre y gratuita") == "Gratis"

    def test_placeholder_has_no_price(self):
        assert build_site.clean_price_text("Comprar") is None
        assert build_site.clean_price_text(None) is None

    def test_plain_note_survives_without_urls(self):
        assert build_site.clean_price_text("Sólo en puerta") == "Sólo en puerta"

    def test_label_prefers_free(self):
        event = {"is_free": True, "price_min": 12000, "price_text": "$12000"}
        assert build_site.price_label(event) == "Gratis"

    def test_label_prefers_price_min(self):
        event = {"is_free": False, "price_min": 12000, "price_text": "$12000, en venta en articket.com.ar"}
        assert build_site.price_label(event) == "$12.000"

    def test_label_keeps_desde_with_price_min(self):
        event = {"is_free": False, "price_min": 14000, "price_text": "Desde $14000; en venta en articket.com.ar"}
        assert build_site.price_label(event) == "Desde $14.000"

    def test_label_falls_back_to_text(self):
        event = {"is_free": False, "price_min": None, "price_text": "$5000 más una consumición obligatoria"}
        assert build_site.price_label(event) == "$5.000"

    def test_label_without_price_is_none(self):
        event = {"is_free": False, "price_min": None, "price_text": "Comprar"}
        assert build_site.price_label(event) is None

    def test_label_ignores_a_sale_note_without_a_price(self):
        event = {"is_free": False, "price_min": None, "price_text": "en venta desde App. Bombo"}
        assert build_site.price_label(event) is None

    def test_label_falls_back_to_a_lowercase_desde_price(self):
        event = {"is_free": False, "price_min": None, "price_text": "desde $12000"}
        assert build_site.price_label(event) == "Desde $12.000"

    def test_sale_name_reads_boleteria_and_en_puerta_notes(self):
        assert build_site.sale_label(
            {"seller": None, "ticket_url": None, "price_text": "En boletería"}
        ) == "En boletería"
        assert build_site.sale_label(
            {"seller": None, "ticket_url": None, "price_text": "Sólo en puerta"}
        ) == "En puerta"


class TestMergeRule:
    """Seller members win event fields; municipal wins the address; dates union."""

    def cluster(self):
        return [
            make_member(
                "municipal",
                title="An Espil",
                venue_name="Club TRI",
                price_text="$12000, en venta en articket.com.ar",
                occurrences=["2026-10-17"],
                image_url="https://www.turismomardelplata.gob.ar/foto.jpg",
            ),
            make_member(
                "articket",
                title="AN ESPIL EN CLUB TRI",
                ticket_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/",
                occurrences=["2026-10-17", "2026-10-24"],
                image_url="https://articket.com.ar/poster.jpg",
            ),
            make_member("clubtri", title="AN ESPIL EN CLUB TRI", price_text="Comprar"),
        ]

    def test_seller_title_and_ticket_win(self):
        event = build_site.merge_members(self.cluster(), empty_index(), SNAPSHOT_TODAY)
        assert event["title"] == "AN ESPIL EN CLUB TRI"
        assert event["ticket_url"] == "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/"

    def test_seller_image_wins(self):
        event = build_site.merge_members(self.cluster(), empty_index(), SNAPSHOT_TODAY)
        assert event["image_url"] == "https://articket.com.ar/poster.jpg"

    def test_placeholder_price_does_not_shadow_municipal_text(self):
        event = build_site.merge_members(self.cluster(), empty_index(), SNAPSHOT_TODAY)
        assert event["price_text"] == "$12000, en venta en articket.com.ar"
        assert event["price_label"] == "$12.000"

    def test_dates_are_the_union_of_member_occurrences(self):
        event = build_site.merge_members(self.cluster(), empty_index(), SNAPSHOT_TODAY)
        assert event["dates"] == ["2026-10-17", "2026-10-24"]

    def test_past_occurrences_are_dropped(self):
        members = [make_member("municipal", occurrences=["2026-10-13", "2026-11-20"])]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["dates"] == ["2026-11-20"]

    def test_positive_price_beats_a_stray_free_flag(self):
        members = [
            make_member(
                "articket",
                price_min=30000,
                price_text=None,
                is_free=False,
                ticket_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/",
            ),
            make_member("cualpinta", source_event_id="cualpinta-1", price_min=0, is_free=True),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["is_free"] is False
        assert event["price_label"] == "$30.000"

    def test_free_when_no_member_has_a_positive_price(self):
        members = [
            make_member("municipal", is_free=True, price_min=None),
            make_member("clubtri", source_event_id="clubtri-1", is_free=None, price_min=None),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["is_free"] is True
        assert event["price_label"] == "Gratis"

    def test_address_from_municipal_raw_when_registry_has_none(self):
        members = [
            make_member("municipal", venue_name="Galpón Nuevo", venue_raw="Galpón Nuevo, Calle Falsa 123"),
            make_member("articket", venue_name="Galpón Nuevo", source_event_id="articket-2"),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["address"] == "Calle Falsa 123"

    def test_registry_address_wins_for_known_venue(self):
        registry = [{"id": "club-tri", "name": "Club TRI", "aliases": ["ClubTri"], "address": "20 de Septiembre 2650"}]
        event = build_site.merge_members(self.cluster(), build_site.venue_index(registry), SNAPSHOT_TODAY)
        assert event["venue_id"] == "club-tri"
        assert event["venue_name"] == "Club TRI"
        assert event["address"] == "20 de Septiembre 2650"

    def test_single_member_fallback(self):
        event = build_site.merge_members([make_member("articket")], empty_index(), SNAPSHOT_TODAY)
        assert event["title"] == "Evento articket"
        assert event["venue_name"] == "Club TRI"
        assert event["dates"] == ["2026-10-17"]


class TestTicketLinkSelection:
    """The buy link must be the event page, never a ticketera homepage."""

    def test_homepage_does_not_beat_a_deep_link(self):
        members = [
            make_member(
                "cualpinta",
                ticket_url="https://alpogo.com",
                seller="Alpogo",
                raw_url="https://www.cualpinta.com/mar-del-plata/eventos/attack",
            ),
            make_member(
                "elevenflow",
                ticket_url="https://alpogo.com/evento/attack-28691",
                seller="Alpogo",
                raw_url="https://elevenflow.app/events/attack",
            ),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] == "https://alpogo.com/evento/attack-28691"
        assert event["seller"] == "Alpogo"
        # Both members are competitor agendas: the buy link survives, the
        # Fuente does not.
        assert event["source_url"] is None

    def test_homepage_only_is_not_a_cta(self):
        member = make_member(
            "cualpinta",
            ticket_url="https://alpogo.com",
            seller="Alpogo",
            price_min=50000.0,
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] is None
        assert event["seller"] == "Alpogo"
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        assert 'data-outbound="ticket"' not in row
        assert "Venta en Alpogo" in row

    def test_details_leave_the_source_unlinked_when_it_has_no_event_page(self):
        # The municipal agenda is paginated by date: the recorded page drifts
        # as events pass, so it never opens the event it claims to source.
        member = make_member(
            "municipal",
            price_text="$35000, en venta en www.plateanet.com",
            seller="Plateanet",
            raw_url="https://www.turismomardelplata.gob.ar/ASP/SP/resultados-eventos.asp?pagina=6&tipo=11",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Datos:" not in details
        assert "Venta:</b> Plateanet" in details
        assert "Fuente:</b> Municipal" in details
        assert "resultados-eventos.asp" not in details

    def test_source_link_is_rendered_as_a_button(self):
        # A bare anchor inherits the page color, so nothing marks it clickable.
        member = make_member("punto", raw_url="https://puntomardelplata.com/actividades/x-1")
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert 'class="btn btn--source"' in details
        assert "Ver en" in details

    def test_deep_link_seller_prefers_the_url_host(self):
        member = make_member(
            "cualpinta",
            ticket_url="https://wearebombo.com/evento/colyn",
            seller="nan",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["seller"] == "Bombo"

    def test_colon_program_page_is_the_source_link(self):
        # S2: the exception is what turns the Colón rows into linked rows; the
        # municipal member next to them keeps its paginated listing rejected.
        members = [
            make_member(
                "municipal",
                raw_url="https://www.turismomardelplata.gob.ar/ASP/SP/resultados-eventos.asp?pagina=4&tipo=11",
            ),
            make_member("colon", raw_url=COLON_PROGRAM_URL),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["source_name"] == "colon"
        assert event["source_url"] == COLON_PROGRAM_URL
        details = build_site.render_row_details(event)
        assert f'href="{COLON_PROGRAM_URL}"' in details
        assert "Ver en Teatro Colón" in details

    def test_source_link_falls_back_to_a_member_with_a_source_page(self):
        homepage = make_member(
            "cualpinta",
            ticket_url="https://alpogo.com",
            seller="Alpogo",
            raw_url=None,
        )
        source = make_member(
            "municipal",
            raw_url="https://www.turismomardelplata.gob.ar/evento",
        )
        event = build_site.merge_members([homepage, source], empty_index(), SNAPSHOT_TODAY)
        assert event["source_url"] == "https://www.turismomardelplata.gob.ar/evento"
        assert event["source_name"] == "municipal"

    def test_featured_card_shows_the_seller_not_the_raw_host(self):
        member = make_member(
            "articket",
            ticket_url="https://articket.com.ar/AN-ESPIL/",
            seller="Articket",
            occurrences=["2026-10-17"],
            date_start="2026-10-17",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        html = build_site.render_featured_slide(event)
        assert "Venta en Articket" in html

    def test_row_without_price_or_link_points_to_the_source(self):
        member = make_member(
            "municipal",
            raw_url="https://www.turismomardelplata.gob.ar/evento",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        # S2: no price is stated as such, never as "en puerta".
        assert "Sin info de precio" in row
        assert "según la fuente" in row

    def test_row_without_price_shows_the_sale_channel(self):
        member = make_member(
            "municipal",
            seller="Plateanet",
            raw_url="https://www.turismomardelplata.gob.ar/evento",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        assert "Venta en Plateanet" in row

    def test_search_query_is_not_a_deep_link(self):
        member = make_member(
            "cualpinta",
            ticket_url="https://articket.com.ar/?buscar=cumbia",
            seller="Articket",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] is None
        assert event["seller"] == "Articket"

    def test_details_without_a_source_url_keep_the_source_label(self):
        member = make_member("municipal", raw_url=None, seller="Plateanet")
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Fuente:</b> Municipal" in details

    def test_listing_endpoint_without_the_trailing_slash_is_not_a_source(self):
        # S3c: the marker pinned the trailing slash, so the same endpoint with
        # a query string read as a ficha and became a "Fuente" link.
        member = make_member(
            "articket",
            raw_url="https://articket.com.ar/obtener_eventos?cantidad_eventos=500",
            seller="Articket",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["source_url"] is None
        details = build_site.render_row_details(event)
        assert "Fuente:</b> Articket" in details
        assert "obtener_eventos" not in details
        assert 'class="btn btn--source"' not in details
        # PRESERVE: a real ficha is still the Fuente link.
        ficha = make_member(
            "articket",
            raw_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/",
            seller="Articket",
        )
        event = build_site.merge_members([ficha], empty_index(), SNAPSHOT_TODAY)
        assert event["source_url"] == "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/"
        assert 'class="btn btn--source"' in build_site.render_row_details(event)

    def test_source_falling_back_to_the_buy_page_is_plain_text(self):
        # D1: when no ficha exists the source falls back to the member's own
        # ticket link. Linking it again next to the buy CTA would render two
        # affordances that open the same URL.
        member = make_member(
            "articket",
            raw_url="https://articket.com.ar/obtener_eventos/?cantidad_eventos=500",
            ticket_url="https://articket.com.ar/AN-ESPIL/",
            seller="Articket",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["source_url"] == event["ticket_url"] == "https://articket.com.ar/AN-ESPIL/"
        details = build_site.render_row_details(event)
        assert "Fuente:</b> Articket" in details
        assert 'class="btn btn--source"' not in details
        assert details.count('href="https://articket.com.ar/AN-ESPIL/"') == 1
        # S1: the button names the seller, not the raw host.
        assert "Comprar en Articket ↗" in details

    def test_source_differing_from_the_buy_page_stays_a_link(self):
        # PRESERVE: two different URLs are two affordances, not a duplicate.
        member = make_member(
            "articket",
            raw_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/",
            ticket_url="https://articket.com.ar/AN-ESPIL/",
            seller="Articket",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["source_url"] != event["ticket_url"]
        details = build_site.render_row_details(event)
        assert 'class="btn btn--source"' in details
        assert "Ver en Articket" in details
        assert 'href="https://articket.com.ar/AN-ESPIL/"' in details


class TestVenueSite:
    """S6: the venue's own site gets its own detail line, never the Fuente link."""

    VENUE_URL = "http://www.centrodeartemdp.com"

    # The venue_url values a live run captured from the panels (2026-11-21): 23
    # rows over 10 distinct values. Seven rows are not a venue site: an address
    # in an http href, a handle, a scheme with no host, the municipality on the
    # .gov.ar spelling. The snapshot still carries them, so the site filters.
    BAD_VENUE_URLS = (
        "http://abbeyroadreservas@hotmail.com",
        "http://IG @feriadeartesanosdelbosque",
        "http://https:/abbeyroadmdp.com.ar/",
        "https:",
        "ig @feriadeartesanosdelbosque",
        "http://www.mardelplata.gov.ar",
        "www.mardelplata.gov.ar",
    )
    GOOD_VENUE_URLS = (
        "http://www.vorterixmdq.com.ar",
        "http://bendu.com.ar",
        "http://www.centrodeartemdp.com",
        "http://www.programacionauditorium.blogspot.com",
        "http://www.chauvin.com.ar",
        "http://www.sheratonmardelplatahotel.com",
    )

    def municipal_with_site(self, **overrides):
        fields = dict(
            venue_name="Centro de Arte Radio City",
            raw_url="https://www.turismomardelplata.gob.ar/ASP/SP/resultados-eventos.asp?pagina=1&tipo=11",
            venue_url=self.VENUE_URL,
        )
        fields.update(overrides)
        return make_member("municipal", **fields)

    def test_venue_site_is_merged_from_the_municipal_member(self):
        members = [self.municipal_with_site(), make_member("articket", source_event_id="articket-2")]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["venue_url"] == self.VENUE_URL

    def test_venue_site_renders_its_own_detail_line(self):
        event = build_site.merge_members([self.municipal_with_site()], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert (
            f'<p><b>Sala:</b> <a class="btn btn--source" href="{self.VENUE_URL}" '
            'target="_blank" rel="noopener">Ver sitio de la sala ↗</a></p>'
        ) in details

    def test_venue_site_is_never_the_fuente_link(self):
        # The panel page is a paginated listing: rejected as a source link, so
        # the venue site must not sneak in as one either.
        event = build_site.merge_members([self.municipal_with_site()], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Fuente:</b> Municipal" in details
        assert "Fuente:</b> <a" not in details
        assert details.count(f'href="{self.VENUE_URL}"') == 1

    def test_venue_site_does_not_replace_a_purchase_cta(self):
        members = [
            self.municipal_with_site(),
            make_member(
                "articket",
                source_event_id="articket-2",
                ticket_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/",
            ),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] == "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/"
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        assert f'href="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/"' in row
        assert 'data-outbound="ticket"' in row

    def test_venue_site_does_not_replace_a_real_event_page(self):
        members = [
            self.municipal_with_site(),
            make_member(
                "cualpinta",
                source_event_id="cualpinta-2",
                raw_url="https://puntomardelplata.com/actividades/fiesta-plop-20501",
            ),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        # A competitor agenda never becomes the Fuente, even next to a venue site.
        assert event["source_url"] is None
        details = build_site.render_row_details(event)
        assert f'href="{self.VENUE_URL}"' in details
        assert "Cual Pinta" not in details

    def test_unknown_venue_site_renders_nothing(self):
        event = build_site.merge_members([self.municipal_with_site(venue_url=None)], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Sala:" not in details
        assert "Ver sitio de la sala" not in details

    @pytest.mark.parametrize("venue_url", BAD_VENUE_URLS)
    def test_a_bad_venue_url_renders_no_sala_line(self, venue_url):
        event = build_site.merge_members(
            [self.municipal_with_site(venue_url=venue_url)], empty_index(), SNAPSHOT_TODAY
        )
        assert event["venue_url"] == venue_url  # the snapshot value stays as it is
        details = build_site.render_row_details(event)
        assert "Sala:" not in details
        assert "Ver sitio de la sala" not in details

    @pytest.mark.parametrize("venue_url", GOOD_VENUE_URLS)
    def test_a_good_venue_url_renders_its_sala_line(self, venue_url):
        event = build_site.merge_members(
            [self.municipal_with_site(venue_url=venue_url)], empty_index(), SNAPSHOT_TODAY
        )
        details = build_site.render_row_details(event)
        assert (
            f'<p><b>Sala:</b> <a class="btn btn--source" href="{venue_url}" '
            'target="_blank" rel="noopener">Ver sitio de la sala ↗</a></p>'
        ) in details

    def test_the_site_and_the_collector_share_one_venue_site_rule(self):
        # R2-001: the rule had a copy at each end, so a fix in one could leave
        # the other rejecting the same URLs. Now a single module owns it and
        # both callers import that same function -- no mirrored copy to drift.
        from collectors import municipal
        from lib import site_urls

        assert build_site.venue_site_url is site_urls.venue_site_url
        assert municipal.venue_site_url is site_urls.venue_site_url
        assert not hasattr(build_site, "MUNICIPAL_HOSTS")
        assert not hasattr(municipal, "MUNICIPAL_HOSTS")

    def test_build_site_imports_with_only_the_standard_library(self):
        # -S drops site-packages: bs4 and requests are invisible, so the site
        # build (and the module it shares with the collector) must be stdlib.
        result = subprocess.run(
            [sys.executable, "-S", "-c", "import build_site"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr

    def test_duplicate_merge_keeps_the_venue_site(self):
        site_event = build_site.merge_members([make_member("municipal")], empty_index(), SNAPSHOT_TODAY)
        other = dict(site_event)
        other["venue_url"] = self.VENUE_URL
        merged = build_site.merge_site_duplicates(site_event, other)
        assert merged["venue_url"] == self.VENUE_URL


class TestExactDuplicateGuard:
    """The site never renders the same venue+title+date twice."""

    @staticmethod
    def site_event(title, venue_id, dates, **overrides):
        event = {
            "title": title,
            "venue_id": venue_id,
            "venue_name": venue_id,
            "address": None,
            "dates": dates,
            "time": "21:00",
            "is_free": False,
            "price_min": None,
            "price_text": None,
            "ticket_url": None,
            "image_url": None,
            "sources": ["articket"],
            "price_label": None,
            "display_title": title,
            "slug": f"{build_site.slugify(title)}-{dates[0]}",
        }
        event.update(overrides)
        return event

    def test_exact_duplicate_is_merged(self):
        left = self.site_event("Dillom", "bendu", ["2027-01-30"], sources=["ticketek"])
        right = self.site_event(
            "DILLOM", "bendu", ["2027-01-30"], sources=["punto"],
            ticket_url="https://venti.live/evento/dillom", price_min=69000,
        )
        merged = build_site.collapse_exact_duplicates([left, right])
        assert len(merged) == 1
        assert merged[0]["ticket_url"] == "https://venti.live/evento/dillom"
        assert merged[0]["price_min"] == 69000
        assert merged[0]["sources"] == ["punto", "ticketek"]

    def test_site_duplicate_fills_the_ticket_group_together(self):
        left = self.site_event("Dillom", "bendu", ["2027-01-30"], sources=["ticketek"])
        right = self.site_event(
            "DILLOM", "bendu", ["2027-01-30"], sources=["punto"],
            ticket_url="https://venti.live/evento/dillom",
            seller="Venti",
            source_name="punto",
            source_url="https://puntomardelplata.com/actividades/dillom",
        )
        merged = build_site.collapse_exact_duplicates([left, right])[0]
        assert merged["ticket_url"] == "https://venti.live/evento/dillom"
        assert merged["seller"] == "Venti"
        assert merged["source_name"] == "punto"
        assert merged["source_url"] == "https://puntomardelplata.com/actividades/dillom"

    def test_same_title_different_session_stays_two_rows(self):
        left = self.site_event("Dillom", "bendu", ["2027-01-30"])
        right = self.site_event("Dillom", "bendu", ["2027-01-31"])
        assert len(build_site.collapse_exact_duplicates([left, right])) == 2

    def test_same_title_different_venue_stays_two_rows(self):
        left = self.site_event("Dillom", "bendu", ["2027-01-30"])
        right = self.site_event("Dillom", "arena", ["2027-01-30"])
        assert len(build_site.collapse_exact_duplicates([left, right])) == 2

    def test_spacing_variant_of_the_same_title_collapses(self):
        # Qué Hacemos listed the same show as "An Espil" and "AnEspil".
        left = self.site_event("An Espil", "club-tri", ["2026-11-20"], sources=["municipal"])
        right = self.site_event("AnEspil", "club-tri", ["2026-11-20"], sources=["quehacemos"])
        merged = build_site.collapse_exact_duplicates([left, right])
        assert len(merged) == 1
        assert merged[0]["sources"] == ["municipal", "quehacemos"]

    def test_shared_date_merges_multi_date_rows(self):
        left = self.site_event("Festival", "arena", ["2026-12-05", "2026-12-06"])
        right = self.site_event("Festival", "arena", ["2026-12-06", "2026-12-07"])
        merged = build_site.collapse_exact_duplicates([left, right])
        assert len(merged) == 1
        assert merged[0]["dates"] == ["2026-12-05", "2026-12-06", "2026-12-07"]

    def test_rows_that_disagree_across_midnight_keep_one_date(self):
        # Two rows of one show, each with the date its own page published:
        # 31/12 at 20:00 and 1/1 at 01:00 are one night, and the row keeps the
        # date that goes with the time it shows.
        left = self.site_event("Año Nuevo", "mute", ["2026-12-31", "2027-01-05"], time="20:00")
        right = self.site_event("Año Nuevo", "mute", ["2027-01-01", "2027-01-05"], time="01:00")
        merged = build_site.collapse_exact_duplicates([left, right])
        assert len(merged) == 1
        assert merged[0]["time"] == "20:00"
        assert merged[0]["dates"] == ["2026-12-31", "2027-01-05"]


class TestOneNightIsOneDate:
    """S1/S2 class A: one show across midnight keeps one date and a coherent pair.

    The card shows one time, so it must show the calendar date that goes with
    that time, and a single function must never say "+1 fecha".
    """

    TODAY = date(2026, 12, 13)

    def miss_monique(self):
        """The reported rail card: Cual Pinta writes 31/12 20:00, Bombo 1/1 01:00."""
        return [
            make_member(
                "bombo",
                source_event_id="6ac79220821e4edecab2305a",
                title="AÑO NUEVO EN MUTE MISS MONIQUE",
                venue_name="Mute Club de Mar",
                venue_raw="Ruta 11 Alfar, B7600 Mar del Plata",
                date_start="2027-01-01",
                date_end="2027-01-01",
                occurrences=["2027-01-01"],
                time="01:00",
                price_text="Desde $102000",
                price_min=102000,
                ticket_url=(
                    "https://wearebombo.com/evento/"
                    "ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a"
                ),
            ),
            make_member(
                "cualpinta",
                source_event_id="miss-monique-at-mute",
                title="MISS MONIQUE at MUTE",
                venue_name="Mute Club",
                venue_raw="Mute Club, RP11, Mar del Plata",
                date_start="2026-12-31",
                date_end="2026-12-31",
                occurrences=["2026-12-31"],
                time="20:00",
                price_min=92000,
            ),
            make_member(
                "municipal",
                source_event_id="49813",
                title="Miss Monique en Mute",
                venue_name="Mute",
                venue_raw="Mute, Paseo Costanero Sur Presidente Illia",
                date_start="2026-12-31",
                date_end="2026-12-31",
                occurrences=["2026-12-31"],
                time="23:59",
            ),
        ]

    def test_a_show_across_midnight_keeps_one_date(self):
        event = build_site.merge_members(self.miss_monique(), empty_index(), self.TODAY)
        assert event["dates"] == ["2027-01-01"]

    def test_the_card_pairs_its_date_with_the_time_it_shows(self):
        # Bombo owns the shown time, so the card reads "Vie 1 · 01:00": the
        # calendar date that goes with 01:00, not the previous night's 31/12.
        event = build_site.merge_members(self.miss_monique(), empty_index(), self.TODAY)
        assert event["time"] == "01:00"
        assert build_site.primary_date(event) == "2027-01-01"
        assert build_site.format_when(event["dates"], event["time"]) == "Vie 01/01 · 01:00"
        assert build_site.more_dates_label(event) is None

    def two_nights(self, first, second):
        """Two members of one show, one per night, as (source, date, time)."""
        return [
            make_member(
                source,
                source_event_id=f"{source}-{day}",
                title="Festival de Verano",
                date_start=day,
                date_end=day,
                occurrences=[day],
                time=time,
            )
            for source, day, time in (first, second)
        ]

    def test_a_real_two_night_run_keeps_both_dates(self):
        # Two consecutive nights are two functions: the crossing rule must not
        # eat an evening start, so the card still says "+1 fecha".
        event = build_site.merge_members(
            self.two_nights(
                ("articket", "2027-01-05", "21:00"),
                ("municipal", "2027-01-06", "21:00"),
            ),
            empty_index(),
            self.TODAY,
        )
        assert event["dates"] == ["2027-01-05", "2027-01-06"]
        assert build_site.more_dates_label(event) == "+1 fecha"

    def test_a_start_at_0559_belongs_to_the_previous_night(self):
        event = build_site.merge_members(
            self.two_nights(
                ("municipal", "2027-01-05", "23:30"),
                ("articket", "2027-01-06", "05:59"),
            ),
            empty_index(),
            self.TODAY,
        )
        assert event["dates"] == ["2027-01-06"]
        assert build_site.format_when(event["dates"], event["time"]) == "Mié 06/01 · 05:59"
        assert build_site.more_dates_label(event) is None

    def test_a_start_at_0600_is_a_morning_function_of_its_own_date(self):
        event = build_site.merge_members(
            self.two_nights(
                ("municipal", "2027-01-05", "23:30"),
                ("articket", "2027-01-06", "06:00"),
            ),
            empty_index(),
            self.TODAY,
        )
        assert event["dates"] == ["2027-01-05", "2027-01-06"]
        assert build_site.more_dates_label(event) == "+1 fecha"

    @pytest.mark.parametrize("time", [None, "00:00", "05:59", "06:00", "19:00", "23:59"])
    def test_the_site_reads_the_night_exactly_as_the_pipeline_rule(self, time):
        # The site keeps its own stdlib-only reading of the rule (`import
        # build_site` must survive `python -S`, while lib/dedupe loads the
        # fuzzy matcher), so the two must not drift apart.
        from lib.dedupe import night_date

        for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)):
            assert build_site.operating_night(day, time) == night_date(day, time)


class TestEscaping:
    def test_quotes_and_accents_are_escaped(self):
        member = make_member(
            "articket",
            title='Rock & Roll "en vivo" <script>alert(1)</script>',
            venue_name="Café Sábado",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        assert "&amp;" in row
        assert "&quot;" in row
        assert "<script>alert(1)</script>" not in row
        assert "Café Sábado" in row

    def test_format_when_shortens_long_date_lists(self):
        label = build_site.format_when(["2026-10-15", "2026-10-16", "2026-10-17", "2026-10-18", "2026-10-19"], "21:00")
        assert label == "Jue 15/10, Vie 16/10, Sáb 17/10 · 21:00 · +2 fechas"

    def test_format_when_single_date(self):
        assert build_site.format_when(["2026-10-15"], "21:00") == "Jue 15/10 · 21:00"


class TestDisplayHelpers:
    """The agenda shows readable titles; the raw seller title stays in the data."""

    def test_uppercase_title_gets_sentence_case(self):
        assert build_site.title_case("THE BEATLES SINFONICO") == "The Beatles Sinfonico"

    def test_small_words_stay_lowercase(self):
        assert build_site.title_case("FALSO CASAMIENTO EN MAR DEL PLATA") == "Falso Casamiento en Mar del Plata"

    def test_known_acronyms_keep_caps(self):
        assert build_site.title_case("POST PUNK JUNK") == "Post Punk Junk"
        assert build_site.title_case("DJ SET EN VIVO") == "DJ Set en Vivo"

    def test_trailing_date_is_stripped(self):
        assert build_site.clean_title("SANTO PECADO EN ABBEY ROAD 16-10") == "SANTO PECADO EN ABBEY ROAD"

    def test_spanish_date_phrase_is_stripped(self):
        assert build_site.clean_title("Colyn 21 noviembre 2026") == "Colyn"
        assert build_site.clean_title("Solomun 2 de enero de 2027") == "Solomun"

    def test_leading_weekday_date_is_stripped(self):
        assert build_site.clean_title("SAB 17-10 LUCHO SSJ") == "LUCHO SSJ"

    def test_well_cased_member_title_wins(self):
        members = [
            make_member("articket", title="SANTO PECADO EN ABBEY ROAD 16-10"),
            make_member("municipal", title="Santo Pecado", source_event_id="municipal-2"),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["title"] == "SANTO PECADO EN ABBEY ROAD 16-10"
        assert event["display_title"] == "Santo Pecado"

    def test_display_title_falls_back_to_case_fix(self):
        members = [make_member("clubtri", title="GEORGIE BOY EN WOLFGANG")]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["display_title"] == "Georgie Boy en Wolfgang"

    def test_quoted_word_is_capitalized(self):
        # S5: the opening quote used to eat the capital ('‘norma Fontenla’).
        assert build_site.title_case(
            "CICLO ANUAL BALLET DE CÁMARA DE LA ESCUELA MUNICIPAL DE DANZAS ‘NORMA FONTENLA’"
        ) == "Ciclo Anual Ballet de Cámara de la Escuela Municipal de Danzas ‘Norma Fontenla’"

    def test_already_mixed_case_words_are_preserved(self):
        # Sentence-casing must not lowercase proper nouns into nonsense.
        assert build_site.title_case("HOMENAJE A McCartney EN VIVO") == "Homenaje a McCartney en Vivo"

    def test_uppercase_municipal_title_gets_a_readable_display_title(self):
        raw = "CICLO ANUAL BALLET DE CÁMARA DE LA ESCUELA MUNICIPAL DE DANZAS ‘NORMA FONTENLA’"
        event = build_site.merge_members([make_member("municipal", title=raw)], empty_index(), SNAPSHOT_TODAY)
        assert event["title"] == raw
        assert event["display_title"] == (
            "Ciclo Anual Ballet de Cámara de la Escuela Municipal de Danzas ‘Norma Fontenla’"
        )

    def test_uppercase_colon_title_keeps_the_raw_title(self):
        raw = "ORQUESTA SINFÓNICA MUNICIPAL"
        event = build_site.merge_members(
            [make_member("colon", title=raw, raw_url=COLON_PROGRAM_URL)], empty_index(), SNAPSHOT_TODAY
        )
        assert event["title"] == raw
        assert event["display_title"] == "Orquesta Sinfónica Municipal"

    def test_thumb_variant_is_stable(self):
        # S3: the typographic tile shows the title, not initials; only the
        # per-venue colour bucket survives.
        assert build_site.thumb_variant("club-tri") == build_site.thumb_variant("club-tri")
        assert 0 <= build_site.thumb_variant("club-tri") < 4
        assert not hasattr(build_site, "initials")

    def test_price_parts_splits_the_desde_note(self):
        assert build_site.price_parts({"price_label": "Desde $20.000"}) == ("$20.000", "desde")
        assert build_site.price_parts({"price_label": "$20.000"}) == ("$20.000", "entrada")
        assert build_site.price_parts({"price_label": "Gratis"}) == ("Gratis", "")
        assert build_site.price_parts({"price_label": None}) is None

    def test_group_by_date_uses_the_primary_date(self):
        first = build_site.merge_members(
            [make_member("articket", occurrences=["2026-10-16", "2026-10-17"])], empty_index(), SNAPSHOT_TODAY
        )
        second = build_site.merge_members(
            [make_member("municipal", occurrences=["2026-10-17"], source_event_id="m2")], empty_index(), SNAPSHOT_TODAY
        )
        groups = build_site.group_by_date([first, second])
        assert [iso for iso, _ in groups] == ["2026-10-16", "2026-10-17"]
        assert len(groups[1][1]) == 1
        assert build_site.in_weekend("2026-10-17", SNAPSHOT_TODAY)
        assert not build_site.in_weekend("2026-10-22", SNAPSHOT_TODAY)


def day_groups(html):
    """[(iso, in_weekend, row_count)] straight from the rendered page."""
    blocks = re.split(r'<section class="daygroup"', html)[1:]
    groups = []
    for block in blocks:
        match = re.match(r' data-date="([\d-]+)" data-in-weekend="([01])"', block)
        assert match, "day group without date attributes"
        groups.append((match.group(1), match.group(2) == "1", block.count("<article class=\"row\"")))
    return groups


def test_is_event_page_rejects_listings_and_endpoints():
    assert build_site.is_event_page("https://puntomardelplata.com/actividades/fiesta-plop-20501")
    assert not build_site.is_event_page(
        "https://www.turismomardelplata.gob.ar/ASP/SP/resultados-eventos.asp?pagina=4&tipo=11"
    )
    assert not build_site.is_event_page("https://articket.com.ar/obtener_eventos/?cantidad_eventos=500")
    assert not build_site.is_event_page("https://api.venti.live/api/home/events?limit=100&page=1")
    assert not build_site.is_event_page("https://clubtri.com/")
    assert not build_site.is_event_page(None)


def test_articket_endpoint_is_rejected_without_the_trailing_slash():
    # S3c: "/obtener_eventos/" pinned the trailing slash, so the same endpoint
    # with no slash, a query string or a fragment read as a ficha and could be
    # published as "Fuente".
    for spelling in (
        "https://articket.com.ar/obtener_eventos",
        "https://articket.com.ar/obtener_eventos?cantidad_eventos=500",
        "https://articket.com.ar/obtener_eventos#cartelera",
        "https://articket.com.ar/obtener_eventos/?cantidad_eventos=500",
    ):
        assert not build_site.is_event_page(spelling), spelling
    # PRESERVE: Articket publishes each ficha under its own path segment.
    assert build_site.is_event_page("https://articket.com.ar/AN-ESPIL/")
    assert build_site.is_event_page("https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/")


def test_listing_marker_in_the_query_keeps_the_ficha_linkable():
    # R3-003: listing-ness is decided from the path, so a ficha whose query
    # string or fragment merely carries the marker (a redirect or ref
    # parameter) is still an event page and keeps its "Fuente" link. The
    # previous guard searched the whole URL and dropped these.
    for url in (
        "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/?ref=/obtener_eventos",
        "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/?next=https://articket.com.ar/obtener_eventos/?cantidad_eventos=500",
        "https://puntomardelplata.com/actividades/fiesta-plop-20501?volver=/colonprogramacion",
        "https://puntomardelplata.com/actividades/fiesta-plop-20501?origen=resultados-eventos.asp",
        "https://puntomardelplata.com/actividades/fiesta-plop-20501?fallback=api.venti.live",
        "https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI/#/obtener_eventos",
    ):
        assert build_site.is_event_page(url), url


@pytest.mark.parametrize("marker", build_site.LISTING_URL_PATTERNS)
def test_every_listing_marker_rejects_its_trailing_slash_spellings(marker):
    # S3c: the guard drops the marker's trailing slash before comparing, so
    # every entry -- this one and any added later -- rejects the page with no
    # slash, with the slash, with a query string and with a fragment.
    segment = "/" + marker.strip("/")
    for suffix in ("", "/", "?limit=100", "#eventos"):
        url = f"https://example.com.ar{segment}{suffix}"
        assert not build_site.is_event_page(url), url


def test_a_story_is_not_an_event_page():
    # A story lives 24 hours and then reads "story unavailable", whatever the
    # club meant to publish, so it is never a ficha.
    for url in (
        "https://www.instagram.com/stories/club.tri/3141592653/",
        "https://instagram.com/stories/club.tri/3141592653?utm_source=ig_story_item_share",
    ):
        assert not build_site.is_event_page(url), url
    # PRESERVE: a post permalink opens the event the club announced -- the
    # verified-unavailable verdicts, not the URL shape, decide the rest -- and
    # so do the account page and every real ficha.
    for url in (
        "https://www.instagram.com/p/Dfpe3r7ghri/",
        "https://www.instagram.com/reel/Cabc123/",
        "https://www.instagram.com/club.tri/",
        "https://puntomardelplata.com/actividades/fiesta-plop-20501",
    ):
        assert build_site.is_event_page(url), url


def test_a_social_link_becomes_the_source_only_with_a_recorded_available_verdict():
    # Shape is not evidence. Without a check that opened it, no social URL is a
    # "Fuente", whatever its shape: a short link, a reels tab or a story would
    # otherwise be published unverified, and a post the club restricted reads
    # "Post isn't available" to every logged-out visitor.
    for raw_url in (
        "https://www.instagram.com/p/Dfpe3r7ghri/",
        "https://www.instagram.com/s/abc/",
        "https://www.instagram.com/reels/audio/123/",
    ):
        member = make_member("clubtri", raw_url=raw_url, is_free=True)
        for verdicts in ({}, {verdict_key(raw_url): "unknown"}, {verdict_key(raw_url): "unavailable"}):
            event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY, None, verdicts)
            assert event["source_url"] is None, (raw_url, verdicts)
            assert event["source_name"] is None, (raw_url, verdicts)
    url = "https://www.instagram.com/p/DgNcIAMB8LP/"
    verified = build_site.merge_members(
        [make_member("clubtri", raw_url=url, is_free=True)],
        empty_index(),
        SNAPSHOT_TODAY,
        None,
        {verdict_key(url): "available"},
    )
    assert verified["source_url"] == url


def test_an_instagram_post_is_never_the_buy_link():
    member = make_member("clubtri", ticket_url="https://www.instagram.com/p/DgNcIAMB8LP/")
    event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
    assert event["ticket_url"] is None


def test_is_event_page_requires_an_http_scheme_and_a_real_path():
    # D3: the scheme was never checked and an empty path with a query passed.
    assert not build_site.is_event_page("ftp://host/colonprogramacion")
    assert not build_site.is_event_page("ftp://www.mardelplata.gob.ar/colonprogramacion")
    assert not build_site.is_event_page("https://host/?p=1")
    assert not build_site.is_event_page("https://puntomardelplata.com/?p=1")
    # PRESERVE: both accepted schemes, and a real path is still a ficha.
    assert build_site.is_event_page("http://example.com.ar/evento/123")
    assert build_site.is_event_page("https://puntomardelplata.com/actividades/fiesta-plop-20501")
    assert build_site.is_event_page("https://clubtri.com/fuego-sagrado")
    assert not build_site.is_event_page("https://articket.com.ar/obtener_eventos/")
    assert not build_site.is_event_page("https://api.venti.live/api/home/events")
    assert not build_site.is_event_page("https://clubtri.com")
    assert not build_site.is_event_page("https://clubtri.com/")
    # PRESERVE: the Colón exception tolerates www and a trailing slash.
    assert build_site.is_event_page(COLON_PROGRAM_URL)
    assert build_site.is_event_page("https://mardelplata.gob.ar/colonprogramacion/")
    assert not build_site.is_event_page(COLON_PROGRAM_URL + "?pagina=2")


def test_colon_program_page_qualifies_as_a_source_link():
    # S2: Colón publishes the whole temporada on one page that is not
    # paginated by date, so the recorded URL still opens the events it lists.
    assert build_site.is_event_page(COLON_PROGRAM_URL)
    assert build_site.is_event_page(COLON_PROGRAM_URL + "/")


def test_colon_exception_is_only_that_host_and_path():
    assert not build_site.is_event_page("https://www.mardelplata.gob.ar/colonprogramacion-old")
    assert not build_site.is_event_page(COLON_PROGRAM_URL + "?pagina=2")
    assert not build_site.is_event_page("https://otro-sitio.com.ar/colonprogramacion")
    assert not build_site.is_event_page(
        "https://www.turismomardelplata.gob.ar/ASP/SP/resultados-eventos.asp?pagina=4&tipo=11"
    )


class TestDeterministicBuild:
    """Full build from the committed snapshot into a tmp dir."""

    def build(self, tmp_path, today=BUILD_TODAY):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=today)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        return stats, html

    def test_files_written(self, tmp_path):
        stats, _ = self.build(tmp_path)
        assert (tmp_path / "index.html").exists()
        assert (tmp_path / "assets" / "style.css").exists()
        assert (tmp_path / "assets" / "filter.js").exists()
        assert (tmp_path / "assets" / "app.js").exists()
        assert (tmp_path / "favicon.svg").exists()
        assert stats["files"] == [
            "index.html",
            "assets/style.css",
            "assets/filter.js",
            "assets/app.js",
            "favicon.svg",
        ]

    def test_filter_module_loads_before_the_script_that_uses_it(self, tmp_path):
        # app.js reads the predicate from that module at parse time, so the
        # tag order is part of the contract.
        _, html = self.build(tmp_path)
        assert '<script src="assets/filter.js"></script>' in html
        assert html.index("assets/filter.js") < html.index("assets/app.js")

    def test_counts_match_the_snapshot(self, tmp_path):
        stats, html = self.build(tmp_path)
        rows = html.count("<article class=\"row\"")
        assert stats["today"] == BUILD_TODAY.isoformat()
        assert stats["upcoming"] == rows
        assert stats["weekend"] == sum(rows for _, weekend, rows in day_groups(html) if weekend)
        assert rows > 0

    def test_each_event_is_listed_once_under_its_first_date(self, tmp_path):
        _, html = self.build(tmp_path)
        ids = re.findall(r'<article class="row" data-row data-id="([^"]+)"', html)
        assert ids
        assert len(set(ids)) == len(ids)

    @pytest.mark.skipif(
        not REAL_SNAPSHOT.exists(),
        reason="data/ is pipeline output, not versioned: the real-row guard needs a local run",
    )
    def test_snapshot_has_no_duplicate_rows(self):
        """S4(b): the verifier's site-row invariant over the real pipeline output.

        Same check the offline verifier runs (`duplicates.site_rows`), so the
        run that is on disk is held to the rule the build would fail on; the
        assertion lists every pair it finds. The build date is the day the run
        finished, which is inside the corpus by construction.
        """
        from verify import duplicates as verify_duplicates

        last_run = json.loads((REAL_DATA_DIR / "last_run.json").read_text(encoding="utf-8"))
        today = date.fromisoformat(last_run["finished_at"][:10])
        findings = verify_duplicates.site_row_findings(REAL_DATA_DIR, today)
        pairs = [
            (
                finding.evidence["a"]["title"],
                finding.evidence["a"]["dates"],
                finding.evidence["b"]["title"],
                finding.evidence["b"]["dates"],
                [reason["rule"] for reason in finding.evidence["reasons"]],
            )
            for finding in findings
        ]
        assert pairs == []

    def test_day_groups_are_sorted_and_dated(self, tmp_path):
        _, html = self.build(tmp_path)
        groups = day_groups(html)
        assert groups
        assert [iso for iso, _, _ in groups] == sorted(iso for iso, _, _ in groups)
        for iso, weekend, rows in groups:
            assert rows >= 1
            assert weekend == build_site.in_weekend(iso, BUILD_TODAY)

    def test_hero_and_footer_copy(self, tmp_path):
        _, html = self.build(tmp_path)
        assert "Qué hay este finde" in html
        assert build_site.format_weekend_kicker(BUILD_TODAY) in html
        for label in ("agenda municipal", "Articket", "CultuTickets", "Club TRI", "Venti", "Ticketek", "Bombo"):
            assert label in html
        last_run = json.loads((DATA_DIR / "last_run.json").read_text(encoding="utf-8"))
        assert f"Actualizado {build_site.format_updated(last_run)}" in html

    def test_past_event_is_dropped(self, tmp_path):
        # 2026-12-11, two days before the anchor: the corpus lists it, the
        # build must not.
        _, html = self.build(tmp_path)
        assert "19º Encuentro Internacional de Coros Mardelcanto 2026" not in html

    def test_singles_from_normalized_are_included(self, tmp_path):
        # The deduped file only exports clusters; singles must come from normalized.
        # "Gente de mi País" is a municipal single on the anchor night, so it is
        # not a cluster member and only events_normalized.json can carry it.
        _, html = self.build(tmp_path)
        assert "Gente de mi País" in html

    @pytest.mark.parametrize("today", TICKET_TODAYS)
    def test_known_ticket_url_is_linked(self, tmp_path, today):
        # Two pinned build dates, both inside the show's lifetime, so the row
        # is linked no matter what the calendar says the day the suite runs;
        # the fixture event rolls with the snapshot.
        _, html = self.build(tmp_path, today=today)
        assert 'href="https://articket.com.ar/MAR-DEL-ENCIENDE-RECARGADO/"' in html
        assert html.count('data-outbound="ticket"') > 0
        assert html.count('target="_blank" rel="noopener"') >= html.count('data-outbound="ticket"')

    def test_source_links_point_at_events_not_listings(self, tmp_path):
        # The municipal agenda is paginated by date, so the recorded page
        # drifts; the ticketeras expose a JSON endpoint instead of a ficha.
        _, html = self.build(tmp_path)
        assert "resultados-eventos.asp" not in html
        assert "obtener_eventos" not in html
        assert "api.venti.live" not in html

    def test_colon_program_page_links_every_colon_row(self, tmp_path):
        # S2: every row that carries a Colón event links to the program page.
        # Rows are the Colón events that stand alone plus the clusters that
        # hold one, so the expectation follows the snapshot instead of pinning
        # a month of the agenda.
        build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=date(2026, 11, 30))
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        events, _, _ = published_catalog(DATA_DIR, date(2026, 11, 30))
        rows = sum(1 for event in events if "colon" in (event.get("sources") or []))
        assert rows > 0
        assert html.count(f'href="{COLON_PROGRAM_URL}"') == rows

    def test_event_page_source_link_survives(self, tmp_path):
        _, html = self.build(tmp_path)
        assert re.search(r'class="btn btn--source" href="https://[^"]+/[^"]+"', html)

    def test_json_ld_is_parseable_and_lists_the_weekend(self, tmp_path):
        stats, html = self.build(tmp_path)
        match = JSON_LD_RE.search(html)
        assert match, "JSON-LD script not found"
        payload = json.loads(match.group(1))
        assert payload[0]["@type"] == "WebSite"
        assert payload[1]["@type"] == "ItemList"
        items = payload[1]["itemListElement"]
        assert len(items) == stats["weekend"]
        first = items[0]["item"]
        assert first["@type"] == "Event"
        assert first["name"]
        payload = json.loads(DATA_RE.search(html).group(1))
        weekend_start = payload["windows"]["weekend"]["start"]
        assert first["startDate"][:7] == weekend_start[:7]
        assert first["location"]["name"]


class TestMusicOnlyCatalog:
    """S1/S2: only music is published, curated via editorial and source category."""

    def build(self, tmp_path, editorial=None, today=BUILD_TODAY):
        data = DATA_DIR
        if editorial is not None:
            data = tmp_path / "data"
            data.mkdir()
            for source in DATA_DIR.iterdir():
                if source.is_file():
                    (data / source.name).write_bytes(source.read_bytes())
            (data / "editorial.json").write_text(json.dumps(editorial), encoding="utf-8")
        out = tmp_path / "site"
        stats = build_site.build(data_dir=data, out_dir=out, today=today)
        html = (out / "index.html").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, payload

    def test_editorial_exclude_removes_the_event_from_every_surface(self, tmp_path):
        baseline_stats, baseline_html, baseline_payload = self.build(tmp_path)
        weekend = baseline_payload["windows"]["weekend"]
        chosen = next(
            event
            for event in baseline_payload["events"]
            if weekend["start"] <= event["dates"][0] <= weekend["end"]
            and all(other["title"] != event["title"] or other["id"] == event["id"] for other in baseline_payload["events"])
            and all(event["title"] not in other["title"] or other["id"] == event["id"] for other in baseline_payload["events"])
            and all(event["id"] not in other["id"] or other["id"] == event["id"] for other in baseline_payload["events"])
        )
        slug, title = chosen["id"], chosen["title"]
        assert f'data-id="{slug}"' in baseline_html

        stats, html, payload = self.build(
            tmp_path, editorial={"pin": [], "hide": [], "exclude": [slug]}
        )
        assert slug not in {event["id"] for event in payload["events"]}
        assert slug not in html
        assert title not in html and html_escape(title) not in html
        assert stats["editorial_unmatched"] == []
        assert stats["upcoming"] == baseline_stats["upcoming"] - 1
        assert stats["weekend"] == baseline_stats["weekend"] - 1
        day = chosen["dates"][0]
        before_days = {iso: rows for iso, _, rows in day_groups(baseline_html)}
        after_days = {iso: rows for iso, _, rows in day_groups(html)}
        assert after_days.get(day, 0) == before_days[day] - 1

    def test_non_music_types_are_excluded_automatically(self, tmp_path):
        before, _, _ = build_site.collect_site_events(DATA_DIR, BUILD_TODAY)
        non_music = [
            event
            for event in before
            if event.get("type") in build_site.NON_MUSIC_TYPES
            or build_site.CATEGORY_TYPES.get(build_site.normalize_key(event.get("category"))) == "teatro"
        ]
        assert non_music
        assert {event.get("type") for event in non_music} & build_site.NON_MUSIC_TYPES
        music = next(event for event in before if event.get("type") == "musica" and event["slug"] not in {e["slug"] for e in non_music})
        _stats, html, payload = self.build(tmp_path)
        ids = {event["id"] for event in payload["events"]}
        for event in non_music:
            assert event["slug"] not in ids
            assert event["slug"] not in html
        assert music["slug"] in ids
        assert f'data-id="{music["slug"]}"' in html

    def build_rows(self, tmp_path, rows, editorial=None, today=SNAPSHOT_TODAY):
        data = tmp_path / "data"
        data.mkdir(parents=True)
        (data / "events_normalized.json").write_text(json.dumps(rows), encoding="utf-8")
        (data / "events_deduped.json").write_text(json.dumps({"clusters": []}), encoding="utf-8")
        (data / "venues.json").write_text(json.dumps({"venues": []}), encoding="utf-8")
        if editorial is not None:
            (data / "editorial.json").write_text(json.dumps(editorial), encoding="utf-8")
        out = tmp_path / "site"
        stats = build_site.build(data_dir=data, out_dir=out, today=today)
        html = (out / "index.html").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, payload

    def row(self, title, **overrides):
        fields = dict(
            source_event_id=f"articket-{build_site.slugify(title)}",
            title=title,
        )
        fields.update(overrides)
        return make_member("articket", **fields)

    def slug(self, title):
        return f"{build_site.slugify(title)}-2026-10-17"

    def test_prebuilt_non_music_events_are_dropped_by_type(self, tmp_path):
        titles = {
            "Recital de jazz": None,
            "Obra de teatro": "teatro",
            "Noche de stand up": "humor",
            "Noche de danza": "danza",
            "Show infantil de títeres": "infantil",
        }
        rows = [self.row(title) for title in titles]
        rows.append(self.row("Función especial", category="Teatro"))
        _stats, html, payload = self.build_rows(tmp_path, rows)
        ids = {event["id"] for event in payload["events"]}
        assert ids == {self.slug("Recital de jazz")}
        assert self.slug("Obra de teatro") not in html
        assert self.slug("Noche de stand up") not in ids
        assert self.slug("Noche de danza") not in ids
        assert self.slug("Show infantil de títeres") not in ids
        assert self.slug("Función especial") not in ids
        assert {event["type"] for event in payload["events"]} == {"musica"}

    def test_music_override_keeps_reviewed_music_with_non_music_type(self, tmp_path):
        musical = "El musical de los 80"
        category_teatro = "Función especial"
        rows = [self.row("Recital de jazz"), self.row(musical), self.row(category_teatro, category="Teatro")]
        _stats, _html, payload = self.build_rows(tmp_path, rows)
        ids = {event["id"] for event in payload["events"]}
        assert ids == {self.slug("Recital de jazz")}

        stats, html, payload = self.build_rows(
            tmp_path / "second",
            rows,
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [],
                "music": [self.slug(musical), self.slug(category_teatro)],
                "excludeTitles": [],
            },
        )
        ids = {event["id"] for event in payload["events"]}
        assert ids == {self.slug("Recital de jazz"), self.slug(musical), self.slug(category_teatro)}
        assert {event["type"] for event in payload["events"]} == {"musica"}
        assert f'data-id="{self.slug(musical)}"' in html
        assert f'data-id="{self.slug(category_teatro)}"' in html
        assert stats["editorial_unmatched"] == []

    def test_exclude_titles_matches_normalized_substring(self, tmp_path):
        rows = [
            self.row("Recital de jazz"),
            self.row("“El Conventillo de la Paloma” regresa en enero"),
            self.row("Pasajero en Tránsito"),
            self.row("Bla Bla & Cía. presentan Modelo vivo muerto"),
        ]
        stats, html, payload = self.build_rows(
            tmp_path,
            rows,
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [],
                "music": [],
                "excludeTitles": [
                    "conventillo de la paloma",
                    "pasajero en transito",
                    "modelo vivo muerto",
                ],
            },
        )
        ids = {event["id"] for event in payload["events"]}
        assert ids == {self.slug("Recital de jazz")}
        assert self.slug("“El Conventillo de la Paloma” regresa en enero") not in ids
        assert self.slug("Pasajero en Tránsito") not in ids
        assert self.slug("Bla Bla & Cía. presentan Modelo vivo muerto") not in ids
        assert self.slug("“El Conventillo de la Paloma” regresa en enero") not in html
        assert stats["editorial_unmatched"] == []

    def test_exclude_by_slug_still_works(self, tmp_path):
        title = "Recital excluido"
        stats, html, payload = self.build_rows(
            tmp_path,
            [self.row(title), self.row("Recital de jazz")],
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [self.slug(title)],
                "music": [],
                "excludeTitles": [],
            },
        )
        assert {event["id"] for event in payload["events"]} == {self.slug("Recital de jazz")}
        assert self.slug(title) not in html
        assert stats["editorial_unmatched"] == []

    def test_exclude_venues_matches_normalized_name_and_drops_event_everywhere(self, tmp_path):
        excluded = self.row("Recital en Café Central", venue_name="CAFE CENTRAL")
        partial = self.row("Recital en Café Central Norte", venue_name="Café Central Norte")
        other = self.row("Recital de jazz")
        stats, html, payload = self.build_rows(
            tmp_path,
            [excluded, partial, other],
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [],
                "excludeVenues": ["Café Central"],
                "music": [],
                "excludeTitles": [],
            },
        )
        ids = {event["id"] for event in payload["events"]}
        assert ids == {self.slug("Recital en Café Central Norte"), self.slug("Recital de jazz")}
        assert self.slug("Recital en Café Central") not in html
        assert stats["upcoming"] == 2
        assert stats["weekend"] == 2
        assert {event["type"] for event in payload["events"]} == {"musica"}
        assert stats["editorial_unmatched"] == []

    def test_editorial_unmatched_reports_venue_without_events_using_original_text(self, tmp_path):
        stats, _, _ = self.build_rows(
            tmp_path,
            [self.row("Recital de jazz")],
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [],
                "excludeVenues": ["Sede Fantasma Ñandú", "Club TRI"],
                "music": [],
                "excludeTitles": [],
            },
        )
        assert stats["editorial_unmatched"] == ["Sede Fantasma Ñandú"]

    def test_editorial_unmatched_reports_missing_music_slug_and_title_pattern(self, tmp_path):
        stats, _, _ = self.build_rows(
            tmp_path,
            [self.row("Obra de teatro"), self.row("Recital de jazz")],
            editorial={
                "pin": [],
                "hide": [],
                "exclude": [],
                "music": ["no-existe-2026-10-17"],
                "excludeTitles": ["obra de teatro", "patron que no aparece"],
            },
        )
        assert stats["editorial_unmatched"] == [
            "no-existe-2026-10-17",
            "patron que no aparece",
        ]

    def test_built_catalog_is_music_only(self, tmp_path):
        before, _, _ = build_site.collect_site_events(DATA_DIR, BUILD_TODAY)
        assert {event.get("type") for event in before} - {"musica"}
        stats, html, payload = self.build(tmp_path)
        assert payload["events"]
        assert {event["type"] for event in payload["events"]} == {"musica"}
        rows = re.findall(r'<article class="row" ([^>]*)>', html)
        assert len(rows) == stats["upcoming"]
        assert all('data-type="musica"' in attrs for attrs in rows)

    def test_type_selector_is_rendered_only_with_more_than_one_type(self):
        music = build_site.merge_members(
            [make_member("articket", title="Recital de jazz")],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        theatre = build_site.merge_members(
            [make_member("articket", title="Obra de teatro", source_event_id="articket-2")],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        music["type"] = "musica"
        theatre["type"] = "teatro"
        single = build_site.render_index([music], {}, SNAPSHOT_TODAY)
        assert 'id="type-trigger"' not in single
        assert 'id="type-pop"' not in single
        assert 'id="sheet-type"' not in single
        multiple = build_site.render_index([music, theatre], {}, SNAPSHOT_TODAY)
        assert 'id="type-trigger"' in multiple
        assert 'id="type-pop"' in multiple
        assert 'id="sheet-type"' in multiple
        assert 'data-type="musica"' in multiple
        assert 'data-type="teatro"' in multiple
        assert '<option value="musica">Música (1)</option>' in multiple
        assert '<option value="teatro">Teatro (1)</option>' in multiple

    def test_editorial_unmatched_reports_missing_exclude_slug(self, tmp_path):
        stats, _, _ = self.build(
            tmp_path, editorial={"pin": [], "hide": [], "exclude": ["no-existe-2026-12-01"]}
        )
        assert stats["editorial_unmatched"] == ["no-existe-2026-12-01"]


class TestRedesignMarkup:
    """Agenda, day navigation, themes and the expandable detail row."""

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def test_day_navigation_markup(self, tmp_path):
        stats, html, _, _, payload = self.build(tmp_path)
        window = payload["windows"]["weekend"]
        days = (date.fromisoformat(window["end"]) - date.fromisoformat(window["start"])).days + 1
        assert 'class="daynav"' in html
        day_nav = html.split('aria-label="Filtrar por día">', 1)[1].split("</nav>", 1)[0]
        assert 'data-view="weekend"' in day_nav
        assert f'data-view="{window["start"]}"' in day_nav
        assert f'data-view="{window["end"]}"' in day_nav
        assert 'data-view="next-weekend"' in day_nav
        assert 'data-view="all"' in day_nav
        assert day_nav.count("data-view=") == days + 3
        # The finde view is the default when the weekend has events.
        assert stats["weekend"] > 0
        assert re.search(r'class="day is-on" data-view="weekend"', html)

    def test_day_and_month_controls_jump_back_to_the_agenda(self, tmp_path):
        # S2: a day, month or filter change lands on the agenda start instead
        # of leaving the visitor half-way down a filtered list.
        _, _, _, app_js, _ = self.build(tmp_path)
        assert "function scrollToAgenda" in app_js
        assert "scrollIntoView" in app_js.split("function scrollToAgenda", 1)[1].split("\n  }", 1)[0]
        assert 'state.view === view && view !== "all" ? "all" : view' in app_js
        day_handler = app_js.split('button.addEventListener("click", function () {', 1)[1]
        day_handler = day_handler.split("\n    });", 1)[0]
        assert "scrollToAgenda()" in day_handler

    def test_hero_and_rails_are_never_hidden(self, tmp_path):
        # S2: filters only narrow the agenda. Nothing in the page steps the
        # hero or the intent rails aside any more.
        _, _, _, app_js, _ = self.build(tmp_path)
        assert "featuredSection" not in app_js
        assert "railsSection" not in app_js
        assert "featuredSection.hidden" not in app_js
        assert "railsSection.hidden" not in app_js
        assert "function syncSections" not in app_js

    def test_the_sticky_bar_replaces_the_unsticky_day_nav(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        daynav = css.split(".daynav {", 1)[1].split("}", 1)[0]
        assert "position: sticky" not in daynav
        bar = css.split(".agenda-bar {", 1)[1].split("}", 1)[0]
        assert "position: sticky" in bar
        assert "top: var(--topbar-h)" in bar
        assert ".featured__foot" in css

    def test_month_navigation_is_a_dropdown_in_the_when_control(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        assert 'aria-label="Filtrar por mes"' not in html
        months = html.split('id="month-pop"', 1)[1].split("</div>", 1)[0]
        keys = re.findall(r'data-month="(\d{4}-\d{2})"', months)
        expected = sorted({event["dates"][0][:7] for event in payload["events"]})[: build_site.MONTH_NAV_LIMIT]
        assert keys == expected
        # The labels are the formatter's, not a month name that only exists
        # while the committed corpus is fresh: "Noviembre" went red the moment
        # the calendar passed the snapshot, because the build anchors on the
        # next Thursday with events.
        labels = re.findall(r'data-label="([^"]+)" aria-pressed="false"><span>[^<]+</span>', months)
        assert labels == [build_site.format_month_tab(key, BUILD_TODAY) for key in keys]
        # The trigger that opens the menu lives in the segmented control.
        when = html.split('aria-label="Filtrar por día">', 1)[1].split("</nav>", 1)[0]
        assert 'id="month-trigger"' in when
        assert 'aria-controls="month-pop"' in when
        assert 'aria-expanded="false"' in when
    def test_month_tab_label_carries_the_year_only_outside_the_current_one(self):
        today = date(2026, 11, 28)
        assert build_site.format_month_tab("2026-11", today) == "Noviembre"
        assert build_site.format_month_tab("2027-01", today) == "Enero 2027"

    def test_day_tab_counts_match_their_groups(self, tmp_path):
        stats, html, _, _, payload = self.build(tmp_path)
        tabs = dict(re.findall(r'data-view="([^"]+)"[^>]*>.*?<i>(\d+)</i>', html, re.DOTALL))
        groups = day_groups(html)
        for iso, _weekend, rows in groups:
            if iso in tabs:
                assert int(tabs[iso]) == rows
        assert int(tabs["weekend"]) == stats["weekend"]
        assert int(tabs["all"]) == stats["upcoming"]

        next_window = payload["windows"]["next_weekend"]
        expected_next = sum(
            1
            for event in payload["events"]
            if next_window["start"] <= event["dates"][0] <= next_window["end"]
        )
        if expected_next:
            assert int(tabs["next-weekend"]) == expected_next
        else:
            assert "next-weekend" not in tabs

        for key in re.findall(r'data-month="(\d{4}-\d{2})"', html):
            expected_month = sum(1 for event in payload["events"] if event["dates"][0].startswith(key))
            option = re.search(
                rf'data-month="{re.escape(key)}"[^>]*><span>[^<]+</span><em>(\d+)</em>', html
            )
            assert int(option.group(1)) == expected_month

    def test_rows_carry_filter_attributes(self, tmp_path):
        stats, html, _, _, _ = self.build(tmp_path)
        rows = re.findall(r'<article class="row" ([^>]*)>', html)
        assert len(rows) == stats["upcoming"]
        for attrs in rows:
            for attribute in ("data-row", "data-id=", "data-date=", "data-in-weekend=",
                              "data-free=", "data-venue=", "data-search=",
                              "data-title=", "data-when="):
                assert attribute in attrs
            assert "data-initials=" not in attrs

    def test_rows_have_an_expandable_detail(self, tmp_path):
        stats, html, _, _, _ = self.build(tmp_path)
        assert html.count('class="row__more js-disclose" aria-expanded="false"') == stats["upcoming"]
        controls = re.findall(r'aria-controls="(detail-[^"]+)"', html)
        details = re.findall(r'class="row__details" id="(detail-[^"]+)" hidden', html)
        assert len(controls) == stats["upcoming"]
        assert sorted(controls) == sorted(details)

    def test_every_row_has_a_share_action(self, tmp_path):
        stats, html, _, _, _ = self.build(tmp_path)
        featured_cards = html.count('data-feature="1"')
        assert featured_cards == build_site.FEATURED_LIMIT
        assert html.count('js-share') == stats["upcoming"] + featured_cards
        assert "Compartir" in html

    def test_outbound_links_match_the_payload(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        with_ticket = [event for event in payload["events"] if event["ticket_url"]]
        pattern = re.compile(
            r'<a class="row__cta row__cta--buy" href="[^"]+" target="_blank" rel="noopener" '
            r'data-outbound="ticket" data-event-id="[^"]+">Entradas</a>'
        )
        assert len(pattern.findall(html)) == len(with_ticket)
        assert "Entradas" in html

    def test_events_without_poster_get_a_typographic_thumb(self, tmp_path):
        # S3: the fallback tile spells the event title, not its initials.
        _, html, _, _, payload = self.build(tmp_path)
        assert "row__thumb--type" in html
        assert "feature__fallback" in html or "feature__poster" in html
        assert "data-initials" not in html
        titles = [event["title"] for event in payload["events"] if not event["image_url"]]
        assert titles, "the snapshot should have events without a flyer"
        tiles = re.findall(
            r'class="row__thumb row__thumb--type t\d" aria-hidden="true"><b>([^<]*)</b>', html
        )
        assert tiles
        for title in titles:
            assert html_unescape(title) in [html_unescape(tile) for tile in tiles]

    def test_multi_date_events_show_the_extra_dates_tag(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        multi = [event for event in payload["events"] if len(event["dates"]) > 1]
        assert multi, "the snapshot should contain multi-date events"
        assert re.search(r'class="tag tag--more">\+\d+ fechas</span>', html)

    def test_single_mar_de_noche_theme_and_tokens(self, tmp_path):
        # S1: one dark theme. The light theme, its boot script and the
        # header toggle are gone, so no stored preference can repaint the page.
        _, html, css, app_js, _ = self.build(tmp_path)
        assert 'name="color-scheme" content="dark"' in html
        assert 'name="theme-color" content="#040b1c"' in html
        assert 'id="theme-toggle"' not in html
        assert "cartelera-theme" not in html + app_js
        assert "prefers-color-scheme" not in html + app_js
        assert '[data-theme' not in css
        assert "--bg: #080d12" not in css and "--bg: #f4f1e9" not in css
        assert "theme_change" not in app_js

    def test_palette_is_the_mar_de_noche_token_set(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        for token in (
            "--bg: #040b1c;",
            "--bg-2: #030816;",
            "--surface: #091530;",
            "--surface-2: #0e2045;",
            "--surface-3: #132853;",
            "--text: #eef4ff;",
            "--muted: #a7b9d8;",
            "--dim: #8fa3c6;",
            "--coral: #ff7a59;",
            "--coral-strong: #ff9678;",
            "--coral-ink: #040b1c;",
            "--foam: #7fe3d4;",
            "--line: rgba(127, 227, 212, 0.14);",
            "--line-2: rgba(238, 244, 255, 0.22);",
        ):
            assert token in css, token
        # The old amber/sea palette must not survive behind the new tokens.
        assert "#e7b27c" not in css and "#46a79b" not in css

    def test_every_interface_font_size_meets_the_floor(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        sizes = [float(value) for value in re.findall(r"font-size:\s*([\d.]+)rem", css)]
        assert sizes
        assert min(sizes) >= 0.68

    def test_design_assets_stay_local_and_accessible(self, tmp_path):
        _, _, css, app_js, _ = self.build(tmp_path)
        assert "@import" not in css
        assert "@font-face" not in css
        assert not re.search(r"url\(\s*['\"]?https?:", css)
        assert "fonts.googleapis" not in css
        assert ":focus-visible" in css
        assert "prefers-reduced-motion: reduce" in css
        assert "scroll-behavior" in css

    def test_header_brand_nav_and_search(self, tmp_path):
        _, html, _, app_js, _ = self.build(tmp_path)
        header = html.split("<header", 1)[1].split("</header>", 1)[0]
        brand = header.split('class="brand"', 1)[1].split("</a>", 1)[0]
        assert 'class="brand__mark"' in brand and "<svg" in brand and "<img" not in brand
        assert "Cartelera" in brand and "Mar del Plata" in brand
        nav = header.split('class="topnav"', 1)[1].split("</nav>", 1)[0]
        assert re.findall(r'href="([^"]+)"', nav) == [
            "#agenda",
            "#sala-trigger",
            "#r-grandes",
        ]
        assert re.findall(r">([^<>]+)</a>", nav) == ["Agenda", "Salas", "Grandes"]
        # Agenda and Salas already resolve; Grandes waits for its rail (T4).
        assert 'id="agenda"' in html
        assert 'id="sala-trigger"' in html
        assert 'id="r-grandes"' in html
        # S6: Gratis is an agenda chip, never a header anchor.
        assert 'href="#r-gratis"' not in nav
        assert 'id="search"' in header
        assert 'placeholder="Banda, sala o dirección"' in header
        assert re.search(r'<kbd[^>]*aria-hidden="true">/</kbd>', header)
        # "Salas" opens the agenda's sala picker, the only one left.
        assert "data-sala-link" in header
        assert 'querySelectorAll("[data-sala-link]")' in app_js

    def test_slash_focuses_the_search_box(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        # The shortcut lives in the keydown handler that focuses the box and
        # swallows the key, so typing "/" never lands in the page.
        handler = app_js.split("searchInput.focus()", 1)[0].rsplit(
            'document.addEventListener("keydown"', 1
        )[1]
        assert '"/"' in handler
        assert "preventDefault" in handler
        assert "isContentEditable" in handler

    def test_intro_stats_are_the_real_catalog(self, tmp_path):
        stats, html, _, _, _ = self.build(tmp_path)
        events, registry, _ = published_catalog(DATA_DIR, BUILD_TODAY)
        intro = html.split('class="intro"', 1)[1].split("</section>", 1)[0]
        assert build_site.format_weekend_kicker(BUILD_TODAY) in intro
        assert re.search(r"<h1[^>]*>.*<em>Mar del Plata</em>", intro, re.DOTALL)
        rows = re.findall(r"<li><b>(\d+)</b><span>([^<]+)</span></li>", intro)
        sellers = {event["seller"] for event in events if event.get("seller")}
        assert rows == [
            (str(len(events)), "shows"),
            (str(stats["venues"]), "salas"),
            (str(sum(1 for event in events if event["is_free"])), "gratis"),
            (str(len(sellers)), "ticketeras"),
        ]

    def test_footer_keeps_sources_and_the_updated_stamp(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        footer = html.split("<footer", 1)[1].split("</footer>", 1)[0]
        assert 'class="foot__mark"' in footer and "Cartelera" in footer
        assert "Mar del Plata · Argentina" in footer
        assert "agenda municipal" in footer and "Articket" in footer
        last_run = json.loads((DATA_DIR / "last_run.json").read_text(encoding="utf-8"))
        assert f"Actualizado {build_site.format_updated(last_run)}" in footer

    def test_shell_uses_more_of_wide_screens(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        assert "--shell: 1440px" in css
        assert "@media (min-width: 1680px)" in css
        assert "--shell: 1560px" in css

    def test_filter_and_carousel_css_replaces_the_modal(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        assert ".agenda-bar" in css
        assert ".agenda-bar__pop" in css
        assert ".sala-option" in css
        assert ".featured__slides" in css
        assert ".filters-panel" not in css
        assert ".filters-overlay" not in css

    def test_agenda_bar_keeps_every_filter_hook(self, tmp_path):
        _, html, _, app_js, _ = self.build(tmp_path)
        assert 'class="agenda-bar"' in html
        assert 'id="filter-free"' in html
        assert 'id="sala-trigger"' in html
        assert 'aria-controls="sala-pop"' in html
        assert re.search(r'id="sala-pop"[^>]*hidden', html)
        assert 'id="filters-panel"' not in html
        assert 'filters-overlay' not in html
        assert 'id="filters-days"' not in html
        assert 'id="sala-search"' in html
        assert 'id="month-pop"' in html
        assert 'id="agenda-search"' in html
        assert 'id="filter-count"' in html
        assert 'id="filter-summary"' in html
        assert 'id="clear-filters"' in html
        assert 'id="empty-state"' in html
        assert "No hay eventos con esos filtros" in html
        for hook in (
            "filter_change",
            "auto-todo",
            "outbound_ticket",
            "share_whatsapp",
            "showFeaturedSlide",
            "scrollToAgenda",
            "bindPop",
        ):
            assert hook in app_js

    def test_sala_dropdown_lists_every_registered_venue_by_count(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        events, registry, _ = published_catalog(DATA_DIR, BUILD_TODAY)
        expected = build_site.venue_options(events, registry)
        assert 'id="sala-drawer"' not in html
        assert 'id="sala-toggle"' not in html
        picker = html.split('id="sala-pop"', 1)[1].split("</div>", 1)[0]
        tags = re.findall(
            r'<button type="button" class="sala-option[^"]*" data-venue="[^"]*"[^>]*>',
            picker,
        )
        assert len(tags) == len(expected)
        venue_ids = re.findall(r'data-venue="([^"]+)"', picker)
        assert venue_ids == [venue_id for _, venue_id, _ in expected]
        assert f'data-search="' in picker
        assert 'id="sala-search"' in picker

    def test_intro_venue_stat_uses_the_registered_catalog(self, tmp_path):
        stats, html, _, _, _ = self.build(tmp_path)
        events, registry, _ = published_catalog(DATA_DIR, BUILD_TODAY)
        assert stats["venues"] == len(build_site.venue_options(events, registry))
        assert f'<li><b>{stats["venues"]}</b><span>salas</span></li>' in html

    def test_hero_renders_one_slide_per_featured_event(self, tmp_path):
        _, html, _, app_js, payload = self.build(tmp_path)
        venue_names = re.findall(
            r'<article class="slide"[^>]*data-feature="1"[^>]*data-venue-name="([^"]+)"',
            html,
        )
        assert len(venue_names) == build_site.FEATURED_LIMIT == 12
        # Up to two cards per venue, like the Grandes rail: a third never
        # appears while another room still has an eligible show.
        assert max(venue_names.count(name) for name in set(venue_names)) <= 2
        # One slide at a time: the old three-card pages are gone.
        assert "featured__page" not in html
        assert 'id="featured-prev"' in html and 'id="featured-next"' in html
        assert 'id="featured-page-count"' in html
        assert "showFeaturedSlide" in app_js
        assert 'id="featured-title">Destacados<' in html
        assert html.index('class="featured__foot"') > html.index('class="featured__slides"')
        known = {event["venue_name"] for event in payload["events"]}
        assert set(venue_names) <= known

    def test_featured_single_event_has_no_controls(self):
        event = build_site.merge_members(
            [make_member("articket", occurrences=["2026-10-18"], date_start="2026-10-18")],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        html = build_site.render_featured([event])
        assert 'aria-label="1 de 1"' in html
        assert "featured__foot" not in html
        assert "featured-page-count" not in html
        assert "dots" not in html

    def test_featured_prefers_the_bigger_show_when_both_qualify(self):
        plain = build_site.merge_members(
            [
                make_member(
                    "articket",
                    occurrences=["2026-10-17"],
                    date_start="2026-10-17",
                    image_url="https://x/p.jpg",
                    ticket_url="https://x/t-plain",
                    price_min=10000.0,
                )
            ],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        strong = build_site.merge_members(
            [
                make_member(
                    "articket",
                    source_event_id="articket-2",
                    occurrences=["2026-10-17"],
                    date_start="2026-10-17",
                    image_url="https://x/p.jpg",
                    ticket_url="https://x/t",
                    price_min=60000.0,
                )
            ],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        picked = build_site.pick_featured([plain, strong], SNAPSHOT_TODAY)
        assert picked[0]["slug"] == strong["slug"]

    def test_featured_keeps_up_to_two_events_per_venue(self):
        def show(index, venue):
            return build_site.merge_members(
                [
                    make_member(
                        "articket",
                        source_event_id=f"articket-{index}",
                        title=f"Show {index}",
                        venue_name=venue,
                        image_url=f"https://x/{index}.jpg",
                        ticket_url=f"https://x/t{index}",
                        price_min=20000.0,
                    )
                ],
                empty_index(),
                SNAPSHOT_TODAY,
            )

        events = [
            show(1, "Club TRI"),
            show(2, "Club TRI"),
            show(3, "Club TRI"),
            show(4, "Teatro Colón"),
        ]
        picked = build_site.pick_featured(events, SNAPSHOT_TODAY, limit=3)
        assert len(picked) == 3
        assert sum(1 for event in picked if event["venue_name"] == "Club TRI") == 2

    def test_featured_is_absent_when_the_weekend_is_empty(self):
        event = build_site.merge_members(
            [make_member("articket", occurrences=["2026-11-20"], date_start="2026-11-20")],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        assert build_site.pick_featured([event], SNAPSHOT_TODAY) == []
        assert build_site.render_featured([]) == ""

    def test_featured_ignores_events_outside_the_horizon(self):
        near = build_site.merge_members(
            [
                make_member(
                    "articket",
                    occurrences=["2026-10-18"],
                    date_start="2026-10-18",
                    image_url="https://x/near.jpg",
                    ticket_url="https://x/t-near",
                    price_min=20000.0,
                )
            ],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        far = build_site.merge_members(
            [
                make_member(
                    "articket",
                    source_event_id="articket-far",
                    occurrences=["2026-12-18"],
                    date_start="2026-12-18",
                    image_url="https://x/far.jpg",
                    ticket_url="https://x/t-far",
                    price_min=20000.0,
                )
            ],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        assert [event["slug"] for event in build_site.pick_featured([near, far], SNAPSHOT_TODAY)] == [near["slug"]]

    def test_intro_adapts_when_the_weekend_is_empty(self):
        empty_intro = build_site.render_intro([], SNAPSHOT_TODAY)
        assert "Próximos eventos" in empty_intro
        assert "este finde" not in empty_intro

        event = build_site.merge_members(
            [make_member("articket", occurrences=["2026-10-16"], date_start="2026-10-16")],
            empty_index(),
            SNAPSHOT_TODAY,
        )
        weekend_intro = build_site.render_intro([event], SNAPSHOT_TODAY)
        assert "este finde" in weekend_intro

    def test_empty_dataset_still_explains_the_page(self):
        page = build_site.render_index([], {}, SNAPSHOT_TODAY)
        assert "No hay eventos cargados todavía." in page
        assert 'id="empty-state">' in page

    def test_hidden_rows_have_a_display_rule(self, tmp_path):
        # .row sets display:grid, which would override the hidden attribute.
        _, _, css, _, _ = self.build(tmp_path)
        assert ".row[hidden]" in css
        assert ".daygroup[hidden]" in css
        assert ".slide[hidden]" in css
        assert ".agenda-bar__pop[hidden]" in css
        assert ".sala-option[hidden]" in css
        assert ".sheet[hidden]" in css

    def test_inlined_payload_is_parseable(self, tmp_path):
        stats, _, _, _, payload = self.build(tmp_path)
        assert payload["today"] == BUILD_TODAY.isoformat()
        assert payload["site"]["name"] == "Cartelera MDP"
        start, end = build_site.weekend_window(BUILD_TODAY)
        assert payload["windows"]["weekend"] == {"start": start.isoformat(), "end": end.isoformat()}
        assert len(payload["events"]) == stats["upcoming"]
        first = payload["events"][0]
        for field in ("id", "title", "venue_id", "dates", "is_free", "price_label"):
            assert field in first


FEATURED_QUALITY_VENUES = [
    {"id": "arena", "name": "Arena", "aliases": ["Arena"], "tier": "grande"}
]


def merged_event(sources):
    """One show, published by each of `sources` with the same paid price."""
    members = [
        make_member(source, source_event_id=f"{source}-1", price_min=20000.0)
        for source in sources
    ]
    return build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)


def showcase_event(index=1, venue="Club TRI", **overrides):
    """A featured-grade event: flyer, purchase link, paid ticket, not minor."""
    fields = dict(
        source_event_id=f"articket-{index}",
        title=f"Show {index}",
        venue_name=venue,
        venue_raw=venue,
        occurrences=["2026-10-17"],
        date_start="2026-10-17",
        image_url=f"https://x/{index}.jpg",
        ticket_url=f"https://x/t{index}",
        price_min=20000.0,
    )
    fields.update(overrides)
    return build_site.merge_members(
        [make_member("articket", **fields)],
        build_site.venue_index(FEATURED_QUALITY_VENUES),
        SNAPSHOT_TODAY,
    )


class TestFeaturedQualityGate:
    """Destacados and the Grandes rail: two gates over one shared base.

    Both need a flyer, a purchase link and a show that is not minor, and both
    refuse a free show and a $0 show. Destacados is the strict one: `is_free`
    exactly False *and* a known price above $0, so a show whose price no source
    publishes never enters the hero. The Grandes rail accepts that unknown
    price: a ticketed show in a big room is a season show before the price
    lands. The first pass keeps at most two cards per venue —a pinned card
    counts against its venue— and the fill-up pass completes a thin catalog
    without ever relaxing the gate.
    """

    def pick(self, events, limit=None, editorial=None):
        kwargs = {} if limit is None else {"limit": limit}
        return build_site.pick_featured(events, SNAPSHOT_TODAY, editorial=editorial, **kwargs)

    def test_a_free_show_is_never_a_showcase(self):
        cutoffs = build_site.price_cutoffs([])
        free = showcase_event(1, venue="Arena", is_free=True, price_min=0.0)
        paid = showcase_event(2, title="Pago")
        assert [event["slug"] for event in self.pick([free, paid])] == [paid["slug"]]
        assert build_site.is_big(free, cutoffs) is False

    def test_a_zero_priced_show_is_never_a_showcase(self):
        # «El sueño de los elefantes» arrives as is_free=False with price_min 0;
        # the agenda already prints it as "Gratis", so it is in neither strip.
        cutoffs = build_site.price_cutoffs([])
        zero = showcase_event(1, venue="Arena", price_min=0.0)
        assert self.pick([zero]) == []
        assert build_site.is_big(zero, cutoffs) is False

    def test_a_show_with_an_unknown_price_never_enters_the_hero(self):
        # «Las Pastillas del Abuelo en Arena» comes ticketed, with is_free False
        # and no price at all: a season show for Grandes, never a hero card.
        cutoffs = build_site.price_cutoffs([])
        no_price = showcase_event(1, venue="Arena", is_free=False, price_min=None)
        assert self.pick([no_price]) == []
        assert build_site.is_big(no_price, cutoffs) is True

    def test_a_show_without_a_price_flag_never_enters_the_hero(self):
        # «Don Osvaldo - MDQ»: the sources say neither free nor paid.
        cutoffs = build_site.price_cutoffs([])
        unknown = showcase_event(1, venue="Arena", is_free=None, price_min=None)
        assert self.pick([unknown]) == []
        assert build_site.is_big(unknown, cutoffs) is True

    def test_a_show_without_a_purchase_link_never_enters_the_hero(self):
        assert self.pick([showcase_event(1, ticket_url=None)]) == []

    def test_a_show_without_a_poster_never_enters_the_hero(self):
        assert self.pick([showcase_event(1, image_url=None)]) == []

    def test_a_minor_show_never_enters_the_hero(self):
        assert self.pick([showcase_event(1, title="Tributo a Queen")]) == []

    def test_the_fill_up_pass_keeps_the_gate(self):
        # A third Club TRI card completes a thin catalog; a free show never does.
        venue = [showcase_event(index) for index in range(1, 4)]
        free = showcase_event(
            9, title="Gratis", venue="Teatro Colón", is_free=True, price_min=0.0
        )
        picked = self.pick(venue + [free])
        assert [event["title"] for event in picked] == ["Show 1", "Show 2", "Show 3"]

    def test_a_pin_still_leads_even_when_it_does_not_qualify(self):
        pinned = showcase_event(1, title="Gratis pinneado", is_free=True, price_min=0.0)
        paid = showcase_event(2, title="Pago")
        picked = self.pick([pinned, paid], editorial={"pin": [pinned["slug"]], "hide": []})
        assert picked[0]["slug"] == pinned["slug"]

    def test_a_pin_counts_against_its_venue(self):
        pinned = showcase_event(1, title="Pinneado", is_free=True, price_min=0.0)
        venue = [showcase_event(index) for index in (2, 3)]
        other = showcase_event(4, title="Otra sala", venue="Teatro Colón")
        picked = self.pick(
            [pinned, *venue, other],
            limit=3,
            editorial={"pin": [pinned["slug"]], "hide": []},
        )
        # The pin fills one of its venue's two slots: only one Club TRI show
        # follows it, and the third slot still goes to another venue.
        titles = [event["title"] for event in picked]
        assert titles[0] == "Pinneado"
        assert sorted(titles[1:]) == ["Otra sala", "Show 2"]

    def test_a_hidden_show_never_enters_the_hero(self):
        hidden = showcase_event(1, title="Oculto")
        paid = showcase_event(2, title="Pago")
        picked = self.pick([hidden, paid], editorial={"pin": [], "hide": [hidden["slug"]]})
        assert [event["slug"] for event in picked] == [paid["slug"]]

    def test_competitor_agendas_do_not_add_relevance(self):
        seller = merged_event(["articket"])
        with_agendas = merged_event(["articket", "cualpinta", "elevenflow", "quehacemos", "dogma"])
        cutoffs = build_site.price_cutoffs([seller, with_agendas])
        assert with_agendas["sources"] == [
            "articket",
            "cualpinta",
            "dogma",
            "elevenflow",
            "quehacemos",
        ]
        assert build_site.relevance(with_agendas, cutoffs) == build_site.relevance(seller, cutoffs)

    def test_a_second_real_source_still_adds_relevance(self):
        one = merged_event(["articket"])
        two = merged_event(["articket", "ticketek"])
        cutoffs = build_site.price_cutoffs([one, two])
        assert (
            build_site.relevance(two, cutoffs) - build_site.relevance(one, cutoffs)
            == build_site.SOURCE_POINTS
        )

    def test_the_municipal_agenda_adds_no_relevance(self):
        # It is one agenda more: discovery, not evidence the city cares. Only
        # sellers and primary sources count, the way the competitor agendas
        # already did, and municipal keeps being shown as the «Fuente».
        seller = merged_event(["articket"])
        with_municipal = merged_event(["articket", "municipal"])
        cutoffs = build_site.price_cutoffs([seller, with_municipal])
        assert with_municipal["sources"] == ["articket", "municipal"]
        assert build_site.relevance(with_municipal, cutoffs) == build_site.relevance(seller, cutoffs)


TICKET_ONLINE_LABEL = "Con entrada online"
TICKET_STORAGE_KEY = "cartelera-ticket-only"


class TestMarDeNocheT2:
    """S3: segmented day control, foam/coral chips and the sala picker."""

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        return stats, html, css, app_js

    def test_day_nav_is_a_segmented_control(self, tmp_path):
        _, _, css, _ = self.build(tmp_path)
        daynav = css.split(".daynav {", 1)[1].split("}", 1)[0]
        assert "border-radius: 999px" in daynav
        assert "position: sticky" not in daynav
        # The horizontal scroll lives on the inner list so the month popup is
        # not clipped by the control's overflow.
        scroller = css.split(".daynav__scroll {", 1)[1].split("}", 1)[0]
        assert "overflow-x: auto" in scroller
        active = re.search(r"\.day\.is-on[^{]*\{([^}]*)\}", css)
        assert active, "the active day tab needs a rule"
        # The segmented control fills with the light text color and dark ink.
        assert "background: var(--text)" in active.group(1)
        assert "var(--coral-ink)" in active.group(1)

    def test_day_tabs_keep_their_counts_and_toggle_hooks(self, tmp_path):
        _, html, _, app_js = self.build(tmp_path)
        assert re.search(
            r'<button type="button" class="day is-on" data-view="weekend" data-label="Este finde" '
            r'aria-pressed="true"><b>Finde</b><i>\d+</i></button>',
            html,
        )
        assert re.search(r'data-view="all"[^>]*><b>Todo</b><i>\d+</i></button>', html)
        assert re.search(r'data-month="\d{4}-\d{2}"[^>]*><span>[^<]+</span><em>\d+</em>', html)
        # The tab click still toggles back to Todo through the same state.
        assert 'state.view === view && view !== "all" ? "all" : view' in app_js
        assert 'button.classList.toggle("is-on", state.view === view)' in app_js

    def test_gratis_chip_fills_with_foam_and_online_with_coral(self, tmp_path):
        _, _, css, _ = self.build(tmp_path)
        free = re.search(r"\.fchip--free\.is-on[^{]*\{([^}]*)\}", css)
        assert free
        assert "var(--foam-soft)" in free.group(1)
        assert "var(--foam-line)" in free.group(1)
        assert "var(--foam)" in free.group(1)
        ticket = re.search(r"\.fchip--ticket\.is-on[^{]*\{([^}]*)\}", css)
        assert ticket
        assert "var(--coral-soft)" in ticket.group(1)
        assert "var(--coral-line)" in ticket.group(1)
        assert "var(--coral-strong)" in ticket.group(1)

    def test_online_chip_uses_the_artboard_copy(self, tmp_path):
        _, html, _, _ = self.build(tmp_path)
        assert TICKET_ONLINE_LABEL in html
        assert "Solo con entrada online" not in html

    def test_dropdown_and_result_count_keep_their_hooks(self, tmp_path):
        _, html, _, app_js = self.build(tmp_path)
        assert '.agenda-bar__pop {' in (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        assert 'class="agenda-bar__pop agenda-bar__pop--sala" id="sala-pop"' in html
        assert 'id="sala-trigger"' in html and 'id="filter-count"' in html
        assert 'countLabel.textContent = visible + (visible === 1 ? " evento" : " eventos")' in app_js


class TestAgendaFilterBarT2:
    """T2 (S2-S6): the filters live in a sticky bar under "La agenda".

    The intro keeps only shortcuts that lead to the agenda already filtered;
    months and salas become dropdowns inside the bar; nothing on the page
    hides the hero or the intent rails any more.
    """

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def bar(self, html):
        return html.split('class="agenda-bar"', 1)[1].split('class="agenda__list"', 1)[0]

    def test_the_intro_replaces_the_bar_with_ir_directo_shortcuts(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        intro = html.split('class="intro"', 1)[1].split("</section>", 1)[0]
        assert "Ir directo" in intro
        shortcuts = re.findall(
            r'<a [^>]*href="#agenda"[^>]*data-shortcut="([^"]+)"[^>]*>([^<]+) <em>(\d+)</em></a>',
            intro,
        )
        assert [name for name, _, _ in shortcuts] == ["weekend", "next-weekend", "free"]
        assert [label for _, label, _ in shortcuts] == ["Este finde", "Próximo finde", "Gratis"]
        # The filters themselves no longer sit in the intro.
        assert 'id="filter-free"' not in intro
        assert 'class="daynav"' not in intro

    def test_shortcuts_carry_the_real_counts(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        intro = html.split('class="intro"', 1)[1].split("</section>", 1)[0]
        pairs = re.findall(r'data-shortcut="([^"]+)"[^>]*>[^<]+ <em>(\d+)</em>', intro)
        weekend = payload["windows"]["weekend"]
        following = payload["windows"]["next_weekend"]
        first_date = {event["id"]: event["dates"][0] for event in payload["events"]}
        expected = {
            "weekend": sum(1 for day in first_date.values() if weekend["start"] <= day <= weekend["end"]),
            "next-weekend": sum(
                1 for day in first_date.values() if following["start"] <= day <= following["end"]
            ),
            "free": sum(1 for event in payload["events"] if event["is_free"]),
        }
        assert dict(pairs) == {name: str(count) for name, count in expected.items()}

    def test_the_bar_sits_between_the_agenda_title_and_the_first_day(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        agenda = html.split('<section class="agenda"', 1)[1]
        title = agenda.index('id="agenda-title"')
        bar = agenda.index('class="agenda-bar"')
        first_day = agenda.index('<section class="daygroup"')
        assert title < bar < first_day
        assert 'role="group" aria-label="Filtros de la agenda"' in agenda

    def test_the_when_row_carries_the_day_tabs_months_and_the_agenda_search(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        bar = self.bar(html)
        row = bar.split("agenda-bar__row--when", 1)[1].split("agenda-bar__row--filters", 1)[0]
        assert "Cuándo" in row
        assert 'class="daynav"' in row
        assert 'data-view="weekend"' in row
        assert 'data-view="all"' in row
        assert 'id="month-trigger"' in row
        assert 'aria-controls="month-pop"' in row
        assert 'id="agenda-search"' in row
        assert 'placeholder="Buscar artista, show o sala"' in row
        # A search input inside the bar: both boxes share the same query.
        assert 'data-agenda-search' in row

    def test_the_filter_row_carries_the_chips_the_sala_picker_and_the_count(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        bar = self.bar(html)
        row = bar.split("agenda-bar__row--filters", 1)[1].split("agenda-bar__row--mobile", 1)[0]
        assert "Filtrar" in row
        assert 'id="filter-free"' in row
        assert 'id="filter-ticket"' in row
        assert 'id="sala-trigger"' in row
        assert 'Sala: todas' in row
        assert 'id="sala-pop"' in row
        assert 'id="filter-count"' in row
        assert 'id="filter-summary"' in row
        assert re.search(r'id="clear-filters"[^>]*hidden', row)

    def test_the_month_menu_lists_every_month_with_its_count(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        menu = html.split('id="month-pop"', 1)[1].split("</div>", 1)[0]
        counts = dict(
            (key, int(count))
            for key, count in re.findall(r'data-month="(\d{4}-\d{2})"[^>]*><span>[^<]+</span><em>(\d+)</em>', menu)
        )
        expected = {}
        for event in payload["events"]:
            key = event["dates"][0][:7]
            expected[key] = expected.get(key, 0) + 1
        assert counts == dict(sorted(expected.items())[: build_site.MONTH_NAV_LIMIT])

    def test_the_sala_picker_searches_the_whole_registry(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        picker = html.split('id="sala-pop"', 1)[1].split("</div>", 1)[0]
        assert 'placeholder="Buscar sala' in picker
        assert picker.count('class="sala-option"') >= 1
        assert 'ordenadas por cantidad' in picker.lower()
        assert 'id="venue-empty"' in picker
        assert 'role="dialog"' not in picker

    def test_the_phone_gets_a_filters_button_and_a_bottom_sheet(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        bar = self.bar(html)
        assert 'id="mobile-filters"' in bar
        assert 'aria-controls="filter-sheet"' in bar
        assert 'aria-expanded="false"' in bar
        assert re.search(r'id="mobile-filter-count"[^>]*hidden', bar)
        # The phone's search collapses to an icon next to Filtros: it focuses
        # the always-visible header box.
        assert 'id="agenda-search-toggle"' in bar
        assert 'aria-controls="search"' in bar
        sheet = html.split('id="filter-sheet"', 1)[1]
        assert 'role="dialog"' in sheet.split(">", 1)[0]
        assert 'aria-modal="true"' in sheet.split(">", 1)[0]
        assert re.search(r'id="filter-sheet"[^>]*hidden', html)
        for control in ('id="sheet-free"', 'id="sheet-ticket"', 'id="sheet-sala"', 'id="sheet-apply"'):
            assert control in sheet
        assert "Con entrada online" in sheet
        assert re.search(r'id="sheet-apply"[^>]*>Ver \d+ eventos<', sheet)

    def test_filters_scroll_to_the_agenda_start_with_motion_respect(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        scroll = app_js.split("function scrollToAgenda", 1)[1].split("\n  }", 1)[0]
        assert "motionBehavior()" in scroll
        assert '"start"' in scroll.replace("'", '"')
        assert "prefers-reduced-motion: reduce" in app_js
        # Keyboard reachability of the dropdowns.
        assert "Escape" in app_js
        assert "focus()" in app_js

    def test_the_bar_is_sticky_and_the_day_heads_wait_below_it(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        bar = css.split(".agenda-bar {", 1)[1].split("}", 1)[0]
        assert "position: sticky" in bar
        assert "top: var(--topbar-h)" in bar
        assert "backdrop-filter" in bar
        assert "border-block" in bar
        assert "--agenda-bar-h" in css
        head = css.split(".daygroup__head {", 1)[1].split("}", 1)[0]
        assert "top: calc(var(--topbar-h) + var(--agenda-bar-h))" in head

    def test_the_phone_layout_never_scrolls_sideways_and_keeps_44px_targets(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        mobile = css.split("@media (max-width: 760px)", 1)[1]
        assert ".agenda-bar__row--filters { display: none; }" in mobile
        assert ".agenda-bar__row--mobile { display: flex; }" in mobile
        assert "overflow-x: auto" in mobile
        assert "min-height: 44px" in mobile
        assert ".sheet {" in css
        assert "left: 0" in css.split(".sheet {", 1)[1].split("}", 1)[0]
        assert "position: fixed" in css.split(".sheet {", 1)[1].split("}", 1)[0]

    def test_no_component_hides_the_hero_or_the_rails(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        assert ".featured[hidden]" not in css
        assert ".rails[hidden]" not in css


class TestMarDeNocheT5Agenda:
    """S6: the full agenda below the rails dressed as the rest of the page.

    The rails and the hero carry the new language; the agenda used to keep the
    old thin list. These tests fix the pieces the restyle promised: a heading
    with the existing anchor, serif day heads that stick under the header,
    4:5 poster thumbs, mono time badges, the coral buy CTA, an expandable
    panel as a surface and the empty state.
    """

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        return stats, html, css, app_js

    def rule(self, css, selector):
        marker = f"\n{selector} {{"
        assert marker in css, f"missing rule for {selector}"
        return css.split(marker, 1)[1].split("}", 1)[0]

    def test_agenda_has_a_heading_that_keeps_its_anchor(self, tmp_path):
        _, html, _, _ = self.build(tmp_path)
        agenda = html.split('<section class="agenda"', 1)[1]
        heading = re.search(r'<h2 class="agenda__title" id="agenda-title">(.*?)</h2>', agenda, re.DOTALL)
        assert heading, "the agenda needs its own heading"
        assert re.sub(r"<[^>]+>", "", heading.group(1)).strip() == "La agenda"
        assert 'class="agenda" id="agenda" aria-labelledby="agenda-title"' in html
        # The heading opens the section: it lands above the first day group.
        assert html.index('id="agenda-title"') < html.index('<section class="daygroup"')

    def test_the_month_dropdown_sits_in_the_agenda_bar(self, tmp_path):
        _, html, _, _ = self.build(tmp_path)
        head = html.split('<section class="agenda"', 1)[1].split('class="agenda__list"', 1)[0]
        assert 'aria-label="Filtrar por mes"' not in head
        assert 'id="month-pop"' in head
        # They are still the month toggles the filter reads.
        assert re.search(r'data-month="\d{4}-\d{2}"', head)

    def test_day_heads_show_the_serif_number_weekday_and_count(self, tmp_path):
        _, html, css, _ = self.build(tmp_path)
        groups = day_groups(html)
        heads = re.findall(
            r'<h2 class="daygroup__title"><b class="daygroup__num">(\d{1,2})</b>'
            r'<span class="daygroup__weekday">([^<]+)</span>'
            r'<em class="daygroup__month">([^<]+)</em></h2>'
            r'<span class="daygroup__count">([^<]+)</span>',
            html,
        )
        assert len(heads) == len(groups)
        iso, _, rows = groups[0]
        parsed = date.fromisoformat(iso)
        number, weekday, month, count = heads[0]
        assert number == str(parsed.day)
        assert weekday == build_site.WEEKDAY_FULL[parsed.weekday()]
        assert month == build_site.MONTHS_ES[parsed.month - 1]
        assert count == f"{rows} evento" + ("s" if rows != 1 else "")
        # The day number is the big serif italic accent of the group.
        numeral = self.rule(css, ".daygroup__num")
        assert "font-family: var(--font-display)" in numeral
        assert "font-style: italic" in numeral
        assert "color: var(--foam)" in numeral
        assert float(re.search(r"font-size: ([\d.]+)rem", numeral).group(1)) >= 1.8

    def test_day_heads_stick_under_the_header_and_the_bar(self, tmp_path):
        _, _, css, _ = self.build(tmp_path)
        head = self.rule(css, ".daygroup__head")
        assert "position: sticky" in head
        # The sticky agenda bar picks its own height at runtime, so the day
        # heads park below both the header and that measured bar.
        assert "top: calc(var(--topbar-h) + var(--agenda-bar-h))" in head
        assert "var(--bg)" in head or "rgba(4, 11, 28" in head
        mobile = css.split("@media (max-width: 760px)", 1)[1].split("@media", 1)[0]
        assert "--topbar-h: 59px" in mobile

    def test_day_count_is_updated_through_the_new_class(self, tmp_path):
        _, html, _, app_js = self.build(tmp_path)
        assert 'class="daygroup__count"' in html
        assert 'group.querySelector(".daygroup__count")' in app_js

    def test_rows_are_surfaces_with_a_4x5_thumb_and_a_mono_time_badge(self, tmp_path):
        stats, html, css, _ = self.build(tmp_path)
        assert html.count('<div class="row__time">') == stats["upcoming"]
        assert re.search(r'<div class="row__time"><b>\d{2}:\d{2}</b><small>hs</small></div>', html)
        thumb = self.rule(css, ".row__thumb")
        assert "width: 64px" in thumb
        assert "height: 80px" in thumb
        assert "aspect-ratio: 4 / 5" in thumb
        assert "border-radius: 10px" in thumb
        # Each row is its own rounded surface, not a hairline list item.
        row = self.rule(css, ".row")
        assert "border-radius: 14px" in row
        assert "border-bottom" not in row
        assert "background:" in row

    def test_row_meta_names_the_venue_and_the_seller(self, tmp_path):
        _, html, _, _ = self.build(tmp_path)
        meta = re.search(r'<p class="row__meta">(.*?)</p>', html, re.DOTALL).group(1)
        assert 'class="row__venue"' in meta
        assert re.search(r'class="row__sale">Venta en [^<]+</span>', html)

    def test_buy_cta_is_coral_soft_until_the_hover(self, tmp_path):
        _, html, css, _ = self.build(tmp_path)
        assert re.search(
            r'<a class="row__cta row__cta--buy" href="[^"]+" target="_blank" rel="noopener" '
            r'data-outbound="ticket" data-event-id="[^"]+">Entradas</a>',
            html,
        )
        cta = self.rule(css, ".row__cta--buy")
        assert "background: var(--coral-soft)" in cta
        assert "border-color: var(--coral-line)" in cta
        hover = self.rule(css, ".row__cta--buy:hover")
        assert "background: var(--coral)" in hover
        assert "color: var(--coral-ink)" in hover

    def test_free_price_is_foam_and_the_alias_is_gone(self, tmp_path):
        _, html, css, _ = self.build(tmp_path)
        assert '<span class="row__price row__price--free">Gratis<small>sin entrada</small></span>' in html
        assert "color: var(--foam)" in self.rule(css, ".row__price--free")
        assert "--sea-text" not in css

    def test_rows_lift_on_hover_but_not_with_reduced_motion(self, tmp_path):
        _, _, css, _ = self.build(tmp_path)
        row = self.rule(css, ".row")
        assert "transition:" in row and "transform" in row
        assert "translateY(-2px)" in self.rule(css, ".row:hover")
        reduced = css.split("@media (prefers-reduced-motion: reduce)", 1)[1]
        assert ".row:hover { transform: none; }" in reduced

    def test_details_panel_and_empty_state_are_rounded_surfaces(self, tmp_path):
        _, html, css, _ = self.build(tmp_path)
        details = self.rule(css, ".row__details")
        assert "border-radius: 14px" in details
        assert "var(--surface-2)" in details
        assert 'class="empty-state" id="empty-state" hidden' in html
        empty = self.rule(css, ".empty-state")
        assert "border-radius: 14px" in empty
        assert "var(--surface)" in empty
        assert "color: var(--foam)" in self.rule(css, ".empty-state button")

    def test_rows_keep_their_filter_and_disclosure_contract(self, tmp_path):
        # PRESERVE: the restyle changes the skin, not the hooks app.js and
        # filter.js read.
        stats, html, _, _ = self.build(tmp_path)
        rows = re.findall(r'<article class="row" ([^>]*)>', html)
        assert len(rows) == stats["upcoming"]
        for attribute in ("data-row", "data-id=", "data-date=", "data-free=",
                          "data-venue=", "data-ticket=", "data-search="):
            assert all(attribute in attrs for attrs in rows), attribute
        assert html.count('class="row__more js-disclose" aria-expanded="false"') == stats["upcoming"]
        controls = re.findall(r'aria-controls="(detail-[^"]+)"', html)
        details = re.findall(r'class="row__details" id="(detail-[^"]+)" hidden', html)
        assert sorted(controls) == sorted(details)

    def test_legacy_theme_leftovers_are_gone(self, tmp_path):
        _, _, css, _ = self.build(tmp_path)
        for legacy in (".feature ", ".feature__body", ".featured__grid", ".featured__page",
                       "--sea-text", "--radius-lg", "[data-theme"):
            assert legacy not in css, legacy
        # The tokens that only had their own definition left are gone too.
        assert "--radius-lg:" not in css


class TestTicketOnlyFilter:
    """S3: a chip isolates the events that have a purchase link.

    Filtering stays client-side like the rest of the bar, so the build keeps
    every row and only marks it; the browser decides whether to show it.
    """

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def agenda_bar(self, html):
        return html.split('class="agenda-bar"', 1)[1].split('id="filter-count"', 1)[0]

    def test_ticket_chip_is_a_chip_in_the_agenda_bar(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        bar = self.agenda_bar(html)
        chip = re.search(
            r'<button type="button" class="fchip fchip--ticket" id="filter-ticket" '
            r'data-filter="ticket" aria-pressed="false">(.*?)</button>',
            bar,
        )
        assert chip, "the ticket toggle must reuse the fchip button pattern"
        assert TICKET_ONLINE_LABEL in chip.group(1)
        # Sits with gratis and the sala picker, not in a separate panel.
        assert bar.index('id="filter-free"') < bar.index('id="filter-ticket"')
        assert bar.index('id="filter-ticket"') < bar.index('id="sala-trigger"')

    def test_ticket_chip_counts_the_events_with_a_purchase_link(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        with_ticket = [event for event in payload["events"] if event["ticket_url"]]
        assert with_ticket
        assert len(with_ticket) < len(payload["events"])
        chip = self.agenda_bar(html).split('id="filter-ticket"', 1)[1]
        assert re.search(r"<em>(\d+)</em>", chip).group(1) == str(len(with_ticket))

    def test_payload_carries_no_unused_ticket_flag(self, tmp_path):
        # D2: the toggle reads the row's data-ticket, so a payload boolean
        # nobody read was dead weight in every build.
        _, _, _, _, payload = self.build(tmp_path)
        filter_js = (tmp_path / "assets" / "filter.js").read_text(encoding="utf-8")
        for event in payload["events"]:
            assert "has_ticket" not in event
        assert "row.dataset.ticket" in filter_js

    def test_every_row_carries_the_ticket_flag_of_its_event(self, tmp_path):
        _, html, _, _, payload = self.build(tmp_path)
        flags = {event["id"]: bool(event["ticket_url"]) for event in payload["events"]}
        rows = re.findall(r'<article class="row" data-row data-id="([^"]+)"([^>]*)>', html)
        assert rows
        for event_id, attrs in rows:
            flag = re.search(r'data-ticket="([01])"', attrs)
            assert flag, f"row {event_id} has no ticket flag"
            assert flag.group(1) == ("1" if flags[event_id] else "0")
        assert any(flags.values()) and not all(flags.values())

    def test_toggle_extends_the_single_filter_path(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        filter_js = (tmp_path / "assets" / "filter.js").read_text(encoding="utf-8")
        assert 'getElementById("filter-ticket")' in app_js
        # The predicate lives in the shared module -- which the page loads and
        # Node can require -- and is not duplicated in the script.
        assert "row.dataset.ticket" in filter_js
        assert "row.dataset.ticket" not in app_js
        assert "function matchesFilters" not in app_js
        assert "CarteleraFilter" in app_js
        assert "module.exports" in filter_js
        # The day badges and the count recalculate through the same predicate.
        tab_counts = app_js.split("function updateTabCounts", 1)[1].split("\n  }", 1)[0]
        assert "matches(row)" in tab_counts
        assert "inView(row, view)" in tab_counts
        # The toggle counts as a filter, so the existing auto-switch/empty
        # state logic engages instead of leaving a dead day tab.
        assert "state.ticket" in app_js.split("function activeFilters", 1)[1].split("\n  }", 1)[0]

    def test_toggle_is_remembered_and_announced(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        assert f'var TICKET_KEY = "{TICKET_STORAGE_KEY}"' in app_js
        assert "localStorage.getItem(TICKET_KEY)" in app_js
        assert "localStorage.setItem(TICKET_KEY" in app_js
        assert "ticket: storedTicketOnly()" in app_js
        sync = app_js.split("function syncControls", 1)[1].split("\n  }", 1)[0]
        assert 'ticketButton.setAttribute("aria-pressed", String(state.ticket))' in sync
        assert 'ticketButton.classList.toggle("is-on", state.ticket)' in sync

    def test_ticket_chip_styles_reuse_the_chip_variant(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        assert ".fchip--ticket" in css
        assert ".fchip--ticket.is-on" in css

    def test_clear_filters_turns_the_toggle_off(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        reset = app_js.split("function resetFilters", 1)[1].split("\n  }", 1)[0]
        assert "state.ticket = false" in reset
        assert "persistTicketOnly(false)" in reset
        # The empty state is the one filters already use.
        assert "emptyState.hidden = visible !== 0" in app_js

    def test_existing_chips_still_share_the_bar_with_the_new_toggle(self, tmp_path):
        # PRESERVE: gratis and the sala picker keep their place in the bar.
        _, html, _, _, _ = self.build(tmp_path)
        bar = self.agenda_bar(html)
        assert re.search(
            r'class="fchip fchip--free" id="filter-free" data-filter="free" '
            r'aria-pressed="false">Gratis <em>\d+</em>',
            bar,
        )
        assert 'id="sala-trigger"' in bar
        assert 'Sala: todas' in bar


RAIL_TODAY = ANCHOR  # The frozen run's own Sunday: the weekend window is that day.


def rail_event(day, index=1, today=RAIL_TODAY, **overrides):
    """One merged event for the intent-rail selection tests."""
    fields = dict(
        source_event_id=f"articket-{day}-{index}",
        title=f"Show {day} {index}",
        occurrences=[day],
        date_start=day,
    )
    fields.update(overrides)
    return build_site.merge_members([make_member("articket", **fields)], empty_index(), today)


RAIL_VENUES = [{"id": "arena", "name": "Arena", "aliases": ["Arena"], "tier": "grande"}]


def grandes_event(day, index=1, **overrides):
    """One paid show with a poster and a ticket in a big venue."""
    fields = dict(
        source_event_id=f"articket-{day}-{index}",
        title=f"Grande {day} {index}",
        venue_name="Arena",
        venue_raw="Arena",
        occurrences=[day],
        date_start=day,
        image_url=f"https://x/{day}-{index}.jpg",
        ticket_url=f"https://x/{day}-{index}",
    )
    fields.update(overrides)
    return build_site.merge_members(
        [make_member("articket", **fields)], build_site.venue_index(RAIL_VENUES), RAIL_TODAY
    )


class TestMarDeNocheT3:
    """S4: one featured event at a time, with a flyer and a blurred backdrop."""

    TODAY = ANCHOR

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=self.TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def hero(self, html):
        return html.split('class="featured"', 1)[1].split("</section>", 1)[0]

    def test_hero_is_one_slide_per_featured_event(self, tmp_path):
        _, html, _, app_js, payload = self.build(tmp_path)
        hero = self.hero(html)
        slides = re.findall(r'<article class="slide" data-slide data-feature="1"', hero)
        assert len(slides) == build_site.FEATURED_LIMIT == 12
        # Same selection rule and data as before: every featured slug is a real event.
        ids = re.findall(r'data-slide data-feature="1"[^>]*data-event-id="([^"]+)"', hero)
        known = {event["id"] for event in payload["events"]}
        assert len(ids) == 12 and set(ids) <= known
        assert "featured__page" not in hero
        assert 'id="featured-title">Destacados<' in hero

    def test_hero_kicker_counts_the_slides(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        hero = self.hero(html)
        for position in range(1, 9):
            assert f"Destacado · {position} de 12" in hero

    def test_hero_has_dots_arrows_and_a_live_position(self, tmp_path):
        _, html, _, app_js, _ = self.build(tmp_path)
        hero = self.hero(html)
        assert hero.count('class="dots__dot"') == 12
        assert 'aria-current="true"' in hero
        assert 'aria-label="Destacado 1:' in hero
        assert 'id="featured-prev"' in hero and 'id="featured-next"' in hero
        assert 'id="featured-page-count"' in hero
        assert 'id="featured-status" aria-live="polite"' in hero
        assert 'aria-roledescription="diapositiva"' in hero
        assert 'role="group"' in hero
        assert "showFeaturedSlide" in app_js
        assert "ArrowRight" in app_js and "ArrowLeft" in app_js

    def test_hero_has_no_autoplay(self, tmp_path):
        _, html, _, app_js, _ = self.build(tmp_path)
        assert "autoplay" not in html.lower()
        assert "setInterval" not in app_js
        assert "setTimeout" not in app_js

    def test_only_the_first_slide_starts_visible(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        hero = self.hero(html)
        assert len(re.findall(r'<article class="slide"[^>]* hidden>', hero)) == 11

    def test_hero_poster_is_a_4_by_5_flyer_with_a_blurred_backdrop(self, tmp_path):
        _, html, css, _, _ = self.build(tmp_path)
        hero = self.hero(html)
        poster = css.split(".slide .feature__poster {", 1)[1].split("}", 1)[0]
        assert "aspect-ratio: 4 / 5" in poster
        assert "transform: rotate(-1.2deg)" in poster
        backs = re.findall(r'<div class="slide__back slide__back--t\d" aria-hidden="true">', hero)
        assert len(backs) == 12
        image = re.search(r'<img class="slide__bg" src="([^"]+)"', hero)
        assert image, "the blurred backdrop is derived from the poster"
        assert f'<img src="{image.group(1)}" alt="" loading="lazy"' in hero

    def test_hero_falls_back_to_a_typographic_poster_and_gradient(self):
        event = build_site.merge_members(
            [make_member("articket", occurrences=["2026-12-13"], date_start="2026-12-13")],
            empty_index(),
            self.TODAY,
        )
        html = build_site.render_featured([event])
        assert "feature__fallback" in html
        assert 'class="slide__bg"' not in html
        assert re.search(r'class="slide__back slide__back--t\d"', html)
        # S3: the tile carries the event title, not initials.
        assert (
            f'<div class="feature__fallback t{build_site.thumb_variant(event["venue_id"])}" '
            f'aria-hidden="true"><b>{html_escape(event["display_title"])}</b></div>'
        ) in html
        assert "data-initials" not in html

    def test_hero_cta_keeps_the_outbound_and_share_hooks(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        hero = self.hero(html)
        cta = re.findall(
            r'<a class="btn btn--primary" href="[^"]+" target="_blank" rel="noopener" '
            r'data-outbound="ticket" data-event-id="[^"]+">Sacar entrada</a>',
            hero,
        )
        assert cta, "the coral CTA is the existing outbound ticket link"
        assert hero.count("js-share") == 12
        assert "Compartir" in hero

    def test_hero_meta_lists_the_date_time_venue_and_seller(self):
        member = make_member(
            "articket",
            ticket_url="https://articket.com.ar/AN-ESPIL/",
            seller="Articket",
            occurrences=["2026-12-13"],
            date_start="2026-12-13",
        )
        event = build_site.merge_members([member], empty_index(), self.TODAY)
        html = build_site.render_featured_slide(event)
        assert 'class="slide__meta"' in html
        assert "Domingo 13 de diciembre" in html
        assert "21:00" in html
        assert "Club TRI" in html
        assert "Venta en Articket" in html
        assert "Domingo 13 de diciembre" in build_site.render_featured([event])

    def test_single_featured_event_has_no_controls(self):
        event = build_site.merge_members(
            [make_member("articket", occurrences=["2026-12-13"], date_start="2026-12-13")],
            empty_index(),
            self.TODAY,
        )
        html = build_site.render_featured([event])
        assert 'aria-label="1 de 1"' in html
        assert "featured__foot" not in html
        assert "featured-page-count" not in html


class TestMarDeNocheT4:
    """S5: intent rails built from the same upcoming events."""

    TODAY = RAIL_TODAY

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=self.TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def rail(self, rails, rail_id):
        return next((rail for rail in rails if rail["id"] == rail_id), None)

    def rail_html(self, html, rail_id):
        return html.split(f'id="{rail_id}"', 1)[1].split("</section>", 1)[0]

    def test_noche_lists_todays_events(self):
        events = [rail_event("2026-12-13", index) for index in range(1, 4)]
        events.append(rail_event("2026-12-14", 9))
        noche = self.rail(build_site.select_rails(events, self.TODAY), "r-noche")
        assert noche["title"] == "Esta noche"
        assert len(noche["events"]) == 3
        assert {event["dates"][0] for event in noche["events"]} == {"2026-12-13"}
        assert noche["filter"] == {"view": "2026-12-13"}

    def test_noche_falls_back_to_the_next_day_with_events(self):
        events = [rail_event("2026-12-15", index) for index in range(1, 4)]
        noche = self.rail(build_site.select_rails(events, self.TODAY), "r-noche")
        assert noche["title"] == "Martes 15"
        assert {event["dates"][0] for event in noche["events"]} == {"2026-12-15"}
        assert noche["filter"] == {"view": "2026-12-15"}

    def test_noche_calls_tomorrow_manana(self):
        events = [rail_event("2026-12-14", index) for index in range(1, 4)]
        noche = self.rail(build_site.select_rails(events, self.TODAY), "r-noche")
        assert noche["title"] == "Mañana"

    def test_rails_key_each_event_by_its_agenda_row_date(self):
        # Its row sits under Monday 14, so a Saturday 19 rail must not show it:
        # "Ver todos" on that day would hide it.
        later_session = rail_event(
            "2026-12-14", 9, occurrences=["2026-12-14", "2026-12-19"]
        )
        saturday = rail_event("2026-12-19", 1)
        picked = build_site.rail_sessions(
            [later_session, saturday], date(2026, 12, 18), date(2026, 12, 20)
        )
        assert picked == [saturday]
        assert build_site.rail_sessions(
            [later_session], date(2026, 12, 14), date(2026, 12, 14)
        ) == [later_session]

    def test_only_two_intent_rails_are_built(self):
        # S1: "Este finde" repeated the agenda's default view and the venue
        # rail was arbitrary; both are gone. S6: Gratis left the portada.
        tonight = [rail_event("2026-12-13", index) for index in range(1, 4)]
        free = [rail_event("2026-12-16", index, is_free=True) for index in range(4, 7)]
        season = [
            grandes_event(day, index)
            for index, day in enumerate(("2026-12-19", "2026-12-26", "2027-01-02"), start=7)
        ]
        rails = build_site.select_rails(tonight + free + season, self.TODAY)
        assert [rail["id"] for rail in rails] == ["r-noche", "r-grandes"]
        for name in ("_finde_rail", "_sala_rail", "_gratis_rail", "_verano_rail"):
            assert not hasattr(build_site, name)

    def test_a_rail_with_fewer_than_three_events_is_hidden(self):
        events = [rail_event("2026-12-13", index) for index in range(1, 3)]
        assert build_site.select_rails(events, self.TODAY) == []
        assert build_site.render_rails([]) == ""

    def test_a_rail_is_capped_at_twelve_cards(self):
        events = [rail_event("2026-12-13", index) for index in range(1, 16)]
        noche = self.rail(build_site.select_rails(events, self.TODAY), "r-noche")
        assert len(noche["events"]) == build_site.RAIL_LIMIT == 12
        html = build_site.render_rail(noche)
        assert html.count('class="rail-card"') == 12

    def test_rails_use_the_header_anchor_ids(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        for rail_id in ("r-noche", "r-grandes"):
            assert f'id="{rail_id}"' in html
        for gone in ("r-finde", "r-sala", "r-gratis", "r-verano"):
            assert f'id="{gone}"' not in html
        assert 'href="#r-grandes"' in html
        # S6: the Gratis anchor and the Verano rail are gone.
        assert 'href="#r-gratis"' not in html and 'href="#r-verano"' not in html
        # The header's Salas link and the intro shortcuts are not rails.
        assert 'href="#sala-trigger" data-sala-link' in html
        assert 'data-shortcut="weekend"' in html

    def test_rail_cards_are_six_per_view_at_desktop(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        card = css.split(".rail-card {", 1)[1].split("}", 1)[0]
        assert "flex: 0 0 calc((100% - 5rem) / 6)" in card
        assert "scroll-snap-align: start" in card
        phone = css.split("@media (max-width: 760px)", 1)[1]
        assert ".rail-card { flex-basis: 74%; }" in phone
        tablet = css.split("@media (max-width: 980px)", 1)[1]
        assert ".rail-card { flex-basis: calc((100% - 3rem) / 4); }" in tablet

    def test_rail_header_has_title_subtitle_ver_todos_and_arrows(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        rail = self.rail_html(html, "r-noche")
        assert '<h2 id="r-noche-h">Esta noche</h2>' in rail
        assert 'class="rail__sub"' in rail
        assert 'class="rail__all" href="#agenda"' in rail
        assert 'data-dir="prev"' in rail and 'data-dir="next"' in rail
        assert 'class="rail__list" role="group"' in rail
        assert 'tabindex="0"' in rail
        assert "raíl desplazable" in rail

    def test_rail_cards_show_a_poster_and_the_meta(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        rail = self.rail_html(html, "r-noche")
        cards = rail.split('<article class="rail-card"')[1:]
        assert 3 <= len(cards) <= build_site.RAIL_LIMIT
        for card in cards:
            assert 'class="rail-card__poster' in card
            assert 'class="rail-card__title"' in card
            assert 'class="rail-card__when"' in card
            assert 'class="rail-card__venue"' in card
            assert 'class="rail-card__price' in card
            assert "loading=\"lazy\"" in card or "rail-card__poster--type" in card

    def test_grandes_cards_all_carry_a_poster_and_a_ticket(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        rail = self.rail_html(html, "r-grandes")
        assert '<h2 id="r-grandes-h">Grandes shows de la temporada</h2>' in rail
        assert "entradas a la venta" in rail
        cards = rail.split('<article class="rail-card"')[1:]
        assert cards
        for card in cards:
            assert 'data-outbound="ticket"' in card
            assert 'class="slide__bg"' not in card
            assert 'class="rail-card__poster' in card
            assert "data-thumb" in card

    def test_ver_todos_maps_to_the_agenda_filter(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        assert 'data-rail-big="1"' in html
        assert re.search(r'data-rail-view="from:\d{4}-\d{2}-\d{2}"', html)
        assert re.search(r'data-rail-view="\d{4}-\d{2}-\d{2}"', html)
        assert 'data-rail-view="weekend"' not in html
        # No rail stands for a free, ticketed or venue filter any more.
        assert 'data-rail-free="1"' not in html
        assert 'data-rail-ticket="1"' not in html
        assert "data-rail-venue=" not in html

    def test_rails_stay_visible_when_a_filter_or_search_is_active(self, tmp_path):
        # S2: the rails and the hero never hide; the agenda is the only thing
        # a filter narrows.
        _, html, css, app_js, _ = self.build(tmp_path)
        assert 'id="rails"' in html
        assert "railsSection.hidden" not in app_js
        assert "featuredSection.hidden" not in app_js
        assert ".rails[hidden]" not in css

    def test_rail_track_scrolls_instead_of_the_page(self, tmp_path):
        _, _, css, app_js, _ = self.build(tmp_path)
        track = css.split(".rail__list {", 1)[1].split("}", 1)[0]
        assert "overflow-x: auto" in track
        assert "scroll-snap-type: x mandatory" in track
        assert "scroll-behavior: smooth" in track
        card = css.split(".rail-card {", 1)[1].split("}", 1)[0]
        assert "scroll-snap-align: start" in card
        assert "flex: 0 0" in card
        assert "prefers-reduced-motion" in css
        assert "scroll-behavior: auto" in css
        assert "matchMedia" in app_js
        assert "prefers-reduced-motion: reduce" in app_js
        assert 'rail.querySelector(".rail__list")' in app_js
        assert "clientWidth" in app_js and "scrollBy" in app_js

    def test_rail_card_title_clamps_to_two_lines(self, tmp_path):
        _, _, css, _, _ = self.build(tmp_path)
        title = css.split(".rail-card__title {", 1)[1].split("}", 1)[0]
        assert "-webkit-line-clamp: 2" in title
        assert "overflow: hidden" in title

    def test_ver_todos_is_an_anchor_without_javascript(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        for rail_id in ("r-noche", "r-grandes"):
            rail = self.rail_html(html, rail_id)
            assert '<a class="rail__all" href="#agenda"' in rail


class TestWave2Sources:
    def test_new_sources_have_labels(self):
        assert build_site.SOURCE_LABELS["auditorium"] == "Auditorium"
        assert build_site.SOURCE_LABELS["colon"] == "Teatro Colón"
        assert build_site.SOURCE_LABELS["tuentrada"] == "TuEntrada"

    def test_new_source_priority(self):
        order = build_site.SOURCE_ORDER
        assert order.index("tuentrada") < order.index("auditorium")
        assert order.index("auditorium") < order.index("cualpinta")
        assert order.index("colon") < order.index("cualpinta")
        assert order.index("cualpinta") < order.index("municipal")


class TestCompetitorAggregators:
    """Competitor agendas feed discovery only: never the visible Fuente."""

    CUALPINTA_FICHA = "https://www.cualpinta.com/mar-del-plata/eventos/los-bonys-en-mar-del-plata"
    CULTU_BUY = "https://cultutickets.com/LOS-BONYS-MAREA--TORNADO/"

    def test_competitor_set_is_the_three_agendas_plus_dogma(self):
        assert set(build_site.AGGREGATOR_SOURCES) == {
            "cualpinta",
            "elevenflow",
            "quehacemos",
            # A pointer source: never a seller, never a Fuente.
            "dogma",
        }
        assert set(build_site.AGGREGATOR_SOURCES) <= set(build_site.SOURCE_ORDER)
        # Fanz/Chauvin is the venue's own box office, not a competitor.
        assert "chauvin" in build_site.SELLER_SOURCES

    def test_seller_wins_the_fuente_over_a_competitor_with_the_same_buy_link(self):
        cualpinta = make_member(
            "cualpinta", raw_url=self.CUALPINTA_FICHA, ticket_url=self.CULTU_BUY, seller="CultuTickets"
        )
        cultu = make_member(
            "cultutickets", raw_url=self.CULTU_BUY, ticket_url=self.CULTU_BUY, seller="CultuTickets"
        )
        event = build_site.merge_members([cualpinta, cultu], empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] == self.CULTU_BUY
        assert event["source_name"] == "cultutickets"
        details = build_site.render_row_details(event)
        assert "Cual Pinta" not in details
        assert "cualpinta.com" not in details
        assert "Comprar en CultuTickets" in details

    def test_competitor_only_event_keeps_the_buy_link_but_never_names_the_competitor(self):
        member = make_member(
            "cualpinta", raw_url=self.CUALPINTA_FICHA, ticket_url=self.CULTU_BUY, seller="CultuTickets"
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] == self.CULTU_BUY
        assert event["source_name"] is None
        assert event["source_url"] is None
        details = build_site.render_row_details(event)
        assert "Cual Pinta" not in details
        assert "cualpinta.com" not in details
        assert "Fuente:" not in details
        assert "Comprar en CultuTickets" in details

    def test_competitor_page_pointing_at_a_seller_is_not_the_fuente(self):
        # quehacemos stores the seller page as raw_url: still its listing.
        member = make_member(
            "quehacemos", raw_url=self.CULTU_BUY, ticket_url=self.CULTU_BUY, seller="CultuTickets"
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["source_name"] is None
        details = build_site.render_row_details(event)
        assert "Qué Hacemos" not in details
        assert "Comprar en CultuTickets" in details

    def test_competitor_only_event_without_a_link_names_no_source(self):
        member = make_member(
            "elevenflow", raw_url="https://elevenflow.com/events/x", ticket_url=None, seller=None
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Eleven Flow" not in details
        assert "elevenflow.com" not in details
        assert "Fuente:" not in details

    def test_mixed_sources_label_lists_only_non_competitors(self):
        municipal = make_member("municipal", raw_url=None, ticket_url=None, seller=None)
        quehacemos = make_member("quehacemos", raw_url=None, ticket_url=None, seller=None)
        event = build_site.merge_members([municipal, quehacemos], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Qué Hacemos" not in details
        assert build_site.SOURCE_LABELS["municipal"] in details


class TestMarDeNocheT7:
    """S1-S7: the non-blocking findings native review left on the redesign.

    F1 header anchors follow the rails that render (and now stay plain links,
    because nothing hides a rail); F2 one live region, silent on load; F3 a
    truthful persistence comment; F4 no unused `today` in the hero/rail
    renderers; F5 the Grandes "Ver todos" asks for exactly the rows its rail
    shows; F6 the rail arrows recover after a resize (the rails never leave
    the flow).
    """

    TODAY = ANCHOR

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=self.TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, css, app_js, payload

    def header(self, html):
        return html.split("<header", 1)[1].split("</header>", 1)[0]

    def nav(self, html):
        return self.header(html).split('class="topnav"', 1)[1].split("</nav>", 1)[0]

    # F1 -------------------------------------------------------------------

    def test_header_offers_only_the_rails_that_render(self):
        with_grandes = self.nav(build_site.render_header([{"id": "r-noche"}, {"id": "r-grandes"}]))
        assert 'href="#r-grandes"' in with_grandes
        assert re.findall(r'>([^<>]+)</a>', with_grandes) == ["Agenda", "Salas", "Grandes"]
        # An absent rail leaves no anchor behind.
        without_grandes = self.nav(build_site.render_header([{"id": "r-noche"}]))
        assert 'href="#r-grandes"' not in without_grandes
        # S6: Gratis lives in the agenda chips; it never returns to the header.
        assert 'href="#r-gratis"' not in with_grandes
        assert 'href="#r-verano"' not in with_grandes
        bare = self.nav(build_site.render_header([]))
        assert re.findall(r'href="([^"]+)"', bare) == ["#agenda", "#sala-trigger"]

    def test_the_header_comment_no_longer_promises_the_rails(self):
        source = (REPO_ROOT / "build_site.py").read_text(encoding="utf-8")
        assert "The intention rails anchor these two sections." not in source

    def test_rail_anchors_are_plain_links_now_that_the_rails_never_hide(self, tmp_path):
        _, html, _, app_js, _ = self.build(tmp_path)
        nav = self.nav(html)
        assert re.findall(r'<a href="#r-([a-z]+)"[^>]*>', nav) == ["grandes"]
        # Nothing hides the rail, so the anchor has nothing to clear first.
        assert "data-rail-link" not in html
        assert 'querySelectorAll("[data-rail-link]")' not in app_js
        # The rail section keeps the id the header points at, and the plain
        # anchor still jumps without JavaScript.
        assert 'id="r-grandes"' in html

    # F2 -------------------------------------------------------------------

    def test_the_hero_keeps_one_live_region_on_the_hidden_status(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        hero = html.split('class="featured"', 1)[1].split("</section>", 1)[0]
        assert hero.count("aria-live=") == 1
        assert 'id="featured-status" aria-live="polite"' in hero
        counter = re.search(r'<p class="featured__count"[^>]*>', hero).group(0)
        assert "aria-live" not in counter
        assert 'id="featured-page-count"' in counter

    # F3 -------------------------------------------------------------------

    def test_the_ticket_comment_claims_only_the_storage_that_exists(self, tmp_path):
        _, _, _, app_js, _ = self.build(tmp_path)
        assert "Remembered like the selected day" not in app_js
        comment = app_js.split("/* The ticket-only choice", 1)[1].split("*/", 1)[0]
        assert "localStorage" in comment and "reloads" in comment
        assert "day view" in comment and "not persisted" in comment

    # F4 -------------------------------------------------------------------

    def test_the_hero_and_rail_renderers_do_not_take_an_unused_today(self):
        for name in (
            "render_featured_slide",
            "render_featured",
            "render_rail_card",
            "render_rail",
            "render_rails",
        ):
            parameters = inspect.signature(getattr(build_site, name)).parameters
            assert "today" not in parameters, name
        # The agenda still needs the date: it marks the weekend rows.
        assert "today" in inspect.signature(build_site.render_row).parameters
        assert "today" in inspect.signature(build_site.render_agenda).parameters

    # F5 -------------------------------------------------------------------

    def test_every_agenda_row_publishes_its_big_flag(self, tmp_path):
        _, html, _, _, _ = self.build(tmp_path)
        events, _, _ = published_catalog(DATA_DIR, self.TODAY)
        cutoffs = build_site.price_cutoffs(events)
        is_big = {event["slug"]: build_site.is_big(event, cutoffs) for event in events}
        rows = re.findall(r'<article class="row" data-row data-id="([^"]+)"([^>]*)>', html)
        assert rows
        for event_id, attrs in rows:
            flag = re.search(r'data-big="([01])"', attrs)
            assert flag, f"row {event_id} has no big flag"
            assert flag.group(1) == ("1" if is_big[event_id] else "0")
        assert any(is_big.values()) and not all(is_big.values())

    def test_grandes_ver_todos_asks_for_big_from_the_first_date(self):
        events = [
            grandes_event(day, index)
            for index, day in enumerate(("2026-12-19", "2026-12-26", "2027-01-02"), start=1)
        ]
        grandes = next(
            rail for rail in build_site.select_rails(events, self.TODAY) if rail["id"] == "r-grandes"
        )
        assert grandes["filter"] == {"view": "from:2026-12-19", "big": True}
        html = build_site.render_rail(grandes)
        assert 'data-rail-view="from:2026-12-19"' in html
        assert 'data-rail-big="1"' in html
        # The flyer and ticket conditions the Verano rail asked for are gone.
        assert 'data-rail-flyer="1"' not in html
        assert 'data-rail-ticket="1"' not in html


class TestAgendaLiviana:
    """S1-S3: three rails, flyers that load and titles on the fallback tiles."""

    TODAY = RAIL_TODAY

    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=self.TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        app_js = (tmp_path / "assets" / "app.js").read_text(encoding="utf-8")
        return stats, html, css, app_js

    def test_every_event_image_asks_for_no_referrer(self, tmp_path):
        # S2: puntomardelplata.com answers 403 when the browser sends a
        # foreign Referer, so every generated flyer opts out of one.
        _, html, _, _ = self.build(tmp_path)
        images = re.findall(r"<img\b[^>]*>", html)
        assert images
        assert html.count('referrerpolicy="no-referrer"') == len(images)
        assert len(re.findall(r"<img\b[^>]*data-thumb[^>]*>", html)) == len(images)

    def test_app_js_creates_no_event_images(self, tmp_path):
        # S2: the error fallback decorates the generator's <img> (which
        # already carries the policy); it must not mint images of its own.
        _, _, _, app_js = self.build(tmp_path)
        assert 'createElement("img")' not in app_js
        assert "createElement('img')" not in app_js

    def test_the_tiles_show_the_event_title_not_initials(self):
        # S3: the fallback tile spells the event out so it is recognisable.
        event = rail_event("2026-12-20", 1, title="Luciano Pereyra Tour Te Sigo Amando")
        title = html_escape(event["display_title"])
        variant = build_site.thumb_variant(event["venue_id"])
        card = build_site.render_rail_card(event)
        assert (
            f'class="rail-card__poster rail-card__poster--type t{variant}" '
            f'aria-hidden="true"><b>{title}</b></div>'
        ) in card
        assert f'data-thumb-variant="{variant}"' in card
        assert "data-initials" not in card
        thumb = build_site.render_thumb(event)
        assert (
            f'class="row__thumb row__thumb--type t{variant}" aria-hidden="true">'
            f"<b>{title}</b></div>"
        ) in thumb
        assert "data-initials" not in thumb

    def test_tile_text_wraps_clamps_and_never_overflows(self, tmp_path):
        # S3: a long title wraps, ellipsizes and stays inside the 64x80 tile,
        # and no tile text drops below the 0.68rem floor.
        _, _, css, _ = self.build(tmp_path)
        for selector in (".row__thumb--type b {", ".rail-card__poster--type b {"):
            block = css.split(selector, 1)[1].split("}", 1)[0]
            assert "-webkit-box-orient: vertical" in block
            assert "-webkit-line-clamp:" in block
            assert "overflow: hidden" in block
            assert "overflow-wrap: anywhere" in block
            assert "font-weight: 700" in block
        agenda = css.split(".row__thumb--type b {", 1)[1].split("}", 1)[0]
        assert "font-size: 0.68rem" in agenda
        assert "-webkit-line-clamp: 5" in agenda
        hero = css.split(".feature__fallback b {", 1)[1].split("}", 1)[0]
        assert "-webkit-line-clamp:" in hero
        assert "overflow-wrap: anywhere" in hero
        rail = css.split(".rail-card__poster--type b {", 1)[1].split("}", 1)[0]
        assert "font-size: 1.02rem" in rail

    def test_the_tile_gradients_survive(self, tmp_path):
        # S3/S4: the per-venue colour buckets stay on every fallback type.
        _, html, css, _ = self.build(tmp_path)
        for index in range(4):
            assert f".row__thumb--type.t{index} " in css or index == 0
            assert f".rail-card__poster--type.t{index} " in css or index == 0
            assert f".feature__fallback.t{index} " in css or index == 0
        assert re.search(r'class="row__thumb row__thumb--type t\d"', html)


class TestPointerOnlyHosts:
    """A pointer source never becomes the buy link: another member's real link wins."""

    DOGMA_FICHA = "https://getdogma.app/web/event/V52KVWGuKKEc"
    VENTI_EVENT = "https://venti.live/evento/mub-x-wax-s-bado-05-dic"

    def test_a_pointer_ficha_does_not_beat_the_real_seller_link(self):
        members = [
            make_member("quehacemos", ticket_url=self.DOGMA_FICHA, raw_url=None, seller="Dogma"),
            make_member("dogma", ticket_url=self.VENTI_EVENT, raw_url=self.DOGMA_FICHA, seller="Venti"),
        ]
        event = build_site.merge_members(members, empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] == self.VENTI_EVENT
        assert event["seller"] == "Venti"
        details = build_site.render_row_details(event)
        assert "getdogma.app" not in details

    def test_a_pointer_ficha_alone_is_not_a_buy_link(self):
        member = make_member("quehacemos", ticket_url=self.DOGMA_FICHA, raw_url=None, seller="Dogma")
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["ticket_url"] is None
        details = build_site.render_row_details(event)
        assert "getdogma.app" not in details


def test_a_pointer_source_never_names_the_seller():
    member = make_member(
        "quehacemos", ticket_url="https://getdogma.app/web/event/x", raw_url=None, seller="Dogma"
    )
    event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
    assert event["seller"] is None
    assert "Dogma" not in build_site.render_row_details(event)


class TestHonestPriceAndDirectCta:
    """S1/S2: a known buy link is the CTA on every surface, and an unknown
    price never invents a sale channel ("en puerta") nor says "Consultar"."""

    BOMBO = "https://wearebombo.app.link/phcIE59e47b"

    def massano(self):
        # The reported case: MASSANO & KEVIN DE VRIES at MUTE, 23/01, Bombo.
        member = make_member(
            "bombo",
            title="MASSANO & KEVIN DE VRIES at MUTE",
            venue_name="Mute Club de Mar",
            ticket_url=self.BOMBO,
            seller="Bombo",
            price_text="en venta en aplicación Bombo",
        )
        return build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)

    def thin(self):
        # No price, no seller and no link: the row has nothing to claim.
        member = make_member("municipal", raw_url=None, price_text=None, seller=None)
        return build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)

    def test_row_with_a_ticket_link_never_says_consultar(self):
        row = build_site.render_row(self.massano(), SNAPSHOT_TODAY)
        assert "Consultar" not in row
        assert 'class="row__price row__price--link"' in row
        assert "Ver precio" in row
        assert "<small>en Bombo</small>" in row
        # The price cell and the Entradas CTA open the same ticket page.
        assert f'<a class="row__price row__price--link" href="{self.BOMBO}"' in row
        assert f'<a class="row__cta row__cta--buy" href="{self.BOMBO}"' in row

    def test_rail_card_with_a_ticket_link_never_says_consultar(self):
        card = build_site.render_rail_card(self.massano())
        assert "Consultar" not in card
        assert 'class="rail-card__price rail-card__price--link"' in card
        assert "Ver precio" in card
        assert "<small>en Bombo</small>" in card
        assert card.count(f'href="{self.BOMBO}"') == 2

    def test_hero_with_a_ticket_link_never_says_consultar(self):
        slide = build_site.render_featured_slide(self.massano())
        assert "Consultar" not in slide
        assert 'class="feature__price feature__price--link"' in slide
        assert "Ver precio" in slide
        assert "<small>en Bombo</small>" in slide
        assert slide.count(f'href="{self.BOMBO}"') == 2

    def test_detail_buy_button_names_the_seller_not_the_host(self):
        details = build_site.render_row_details(self.massano())
        assert "Comprar en Bombo ↗" in details
        assert "Comprar en wearebombo.app.link" not in details
        # PRESERVE: without a known seller the raw host is still named.
        member = make_member(
            "articket",
            ticket_url="https://publico.alternativateatral.com/entradas93748-pasajero-en-transito",
            seller=None,
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["seller"] is None
        assert "Comprar en publico.alternativateatral.com ↗" in build_site.render_row_details(event)

    def test_a_known_price_is_still_a_price_on_every_surface(self):
        # PRESERVE: only the unknown-price cell changes.
        member = make_member(
            "articket",
            ticket_url="https://articket.com.ar/AN-ESPIL/",
            seller="Articket",
            price_min=12000,
            price_text="$12000",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        for html in (
            build_site.render_row(event, SNAPSHOT_TODAY),
            build_site.render_rail_card(event),
            build_site.render_featured_slide(event),
        ):
            assert "$12.000" in html
            assert "Ver precio" not in html
            assert "Sin info de precio" not in html

    def test_row_without_price_seller_or_link_says_no_price_info(self):
        row = build_site.render_row(self.thin(), SNAPSHOT_TODAY)
        assert "Sin info de precio" in row
        assert "Consultar" not in row
        assert "puerta" not in row.casefold()

    def test_rail_card_without_price_says_no_price_info(self):
        card = build_site.render_rail_card(self.thin())
        assert "Sin info de precio" in card
        assert "Consultar" not in card
        assert "puerta" not in card.casefold()

    def test_hero_without_price_says_no_price_info(self):
        slide = build_site.render_featured_slide(self.thin())
        assert "Sin info de precio" in slide
        assert "Consultar" not in slide
        assert "puerta" not in slide.casefold()

    def test_en_puerta_survives_only_when_the_source_says_it(self):
        member = make_member("municipal", raw_url=None, seller=None, price_text="Sólo en puerta")
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        row = build_site.render_row(event, SNAPSHOT_TODAY)
        assert "Sin info de precio" in row
        assert "<small>En puerta</small>" in row


class TestPrimarySourceLink:
    """S3(b): a competitor's upstream listing is a link for the thin events.

    Qué Hacemos stores the primary page in `raw_url`; the site only links it
    («Ver en Bandsintown»), never reads it, and never names the competitor.
    """

    VICTOR = "https://www.bandsintown.com/e/109135616-victor-ruiz-at-el-destino"
    SANTIAGO = "https://www.bandsintown.com/e/109218742-santiago-molina-at-casa-chasqui"

    @pytest.mark.parametrize("raw_url", [VICTOR, SANTIAGO])
    def test_a_thin_quehacemos_event_links_its_primary_source(self, raw_url):
        member = make_member(
            "quehacemos", title="Victor Ruiz", venue_name="El destino", raw_url=raw_url
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["primary_url"] == raw_url
        details = build_site.render_row_details(event)
        assert f'href="{raw_url}"' in details
        assert "Ver en Bandsintown ↗" in details
        assert "Qué Hacemos" not in details
        assert "Fuente:" not in details
        assert "Comprar" not in details

    def test_an_unmapped_primary_host_prints_its_host(self):
        member = make_member("quehacemos", raw_url="https://www.example.com/evento/x")
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        details = build_site.render_row_details(event)
        assert "Ver en example.com ↗" in details

    def test_a_ticket_link_keeps_the_buy_cta_and_drops_the_extra_link(self):
        member = make_member(
            "quehacemos",
            raw_url=self.VICTOR,
            ticket_url="https://cultutickets.com/LOS-BONYS/",
            seller="CultuTickets",
        )
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["primary_url"] is None
        details = build_site.render_row_details(event)
        assert "Ver en Bandsintown" not in details
        assert "Comprar en CultuTickets" in details

    @pytest.mark.parametrize(
        "source,raw_url",
        [
            # Each competitor's own ficha is not a primary source of the show.
            ("cualpinta", "https://www.cualpinta.com/mar-del-plata/eventos/victor-ruiz"),
            ("elevenflow", "https://elevenflow.app/recitales-en-mar-del-plata/victor-ruiz"),
            ("quehacemos", "https://api.quehacemos.com.ar/api/v1/events/78266"),
            # A pointer agenda's ficha only reveals the seller page.
            ("dogma", "https://getdogma.app/web/event/HzaWnuRsdyzB"),
        ],
    )
    def test_a_competitors_own_page_is_never_a_primary_link(self, source, raw_url):
        member = make_member(source, raw_url=raw_url)
        event = build_site.merge_members([member], empty_index(), SNAPSHOT_TODAY)
        assert event["primary_url"] is None
        assert "Ver en" not in build_site.render_row_details(event)
