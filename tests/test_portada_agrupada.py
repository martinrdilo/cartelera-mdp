"""Portada agrupada: one card per show in Featured and the rails (T1, S1-S2)."""

from __future__ import annotations

from datetime import date

import build_site
from tests.test_portada_relevancia import TODAY, event


def performance(day, venue="Teatro", title="ELLAS SON TANGO.", **overrides):
    """One function of a show, published by the source as its own event."""
    overrides.setdefault("image_url", "https://x/ellas.jpg")
    overrides.setdefault("ticket_url", "https://x/ellas")
    return event(venue, day, 1, title=title, **overrides)


def catalog(*events):
    items = list(events)
    build_site.annotate_runs(items)
    return items


def titles(items):
    return [item["display_title"] for item in items]


class TestOneCardPerShow:
    def test_featured_shows_one_card_for_two_functions(self):
        items = catalog(
            performance("2026-12-02"),
            performance("2026-12-04"),
            event("Bar", "2026-12-03", image_url="https://x/bar.jpg"),
        )
        featured = build_site.pick_featured(items, TODAY)
        ellas = [item for item in featured if item["display_title"] == "Ellas Son Tango."]
        assert len(ellas) == 1
        assert ellas[0]["dates"] == ["2026-12-02"]
        assert len(featured) == 2

    def test_grandes_rail_shows_one_card_for_two_functions(self):
        items = catalog(
            performance("2026-12-09", venue="Arena"),
            performance("2026-12-11", venue="Arena"),
            *(event("Arena", "2026-12-1" + str(i), i, image_url=f"https://x/{i}.jpg",
                    ticket_url=f"https://x/t{i}") for i in range(2, 5)),
        )
        rail = build_site._grandes_rail(items, TODAY, build_site.price_cutoffs(items), set())
        names = titles(rail["events"])
        assert names.count("Ellas Son Tango.") == 1
        assert rail["subtitle"].startswith("4 shows")

    def test_the_card_is_the_next_function_even_when_a_later_one_ranks_higher(self):
        items = catalog(
            performance("2026-12-09", venue="Arena"),
            performance("2026-12-11", venue="Arena", price_min=90000.0),
            *(event("Arena", "2026-12-1" + str(i), i, image_url=f"https://x/{i}.jpg",
                    ticket_url=f"https://x/t{i}", price_min=1000.0) for i in range(2, 5)),
        )
        rail = build_site._grandes_rail(items, TODAY, build_site.price_cutoffs(items), set())
        card = next(item for item in rail["events"] if item["display_title"] == "Ellas Son Tango.")
        assert rail["events"][0] is card
        assert card["dates"] == ["2026-12-09"]
        assert "+1 fecha" in build_site.render_rail_card(card)

    def test_featured_card_is_the_next_function(self):
        items = catalog(performance("2026-12-02"), performance("2026-12-04", price_min=90000.0))
        featured = build_site.pick_featured(items, TODAY)
        assert [item["dates"] for item in featured] == [["2026-12-02"]]

    def test_the_same_title_in_another_venue_is_another_show(self):
        items = catalog(performance("2026-12-02"), performance("2026-12-04", venue="Pub"))
        featured = build_site.pick_featured(items, TODAY)
        assert titles(featured).count("Ellas Son Tango.") == 2

    def test_the_agenda_keeps_each_function_on_its_day(self):
        items = catalog(performance("2026-12-02"), performance("2026-12-04"))
        days = [day for day, _rows in build_site.group_by_date(items)]
        assert days == ["2026-12-02", "2026-12-04"]


class TestMoreDatesOnCards:
    def test_rail_card_shows_the_next_date_and_one_more(self):
        items = catalog(performance("2026-12-09"), performance("2026-12-11"))
        html = build_site.render_rail_card(items[0])
        assert "Mié 9 · 21:00 · +1 fecha<" in html

    def test_rail_card_counts_every_later_function(self):
        items = catalog(*(performance(day) for day in ("2026-12-09", "2026-12-11", "2026-12-12")))
        assert "+2 fechas" in build_site.render_rail_card(items[0])

    def test_a_single_function_card_has_no_more_dates(self):
        html = build_site.render_rail_card(catalog(performance("2026-12-09"))[0])
        assert "fecha" not in html

    def test_featured_slide_shows_more_dates(self):
        items = catalog(performance("2026-12-02"), performance("2026-12-04"))
        assert "<li>+1 fecha</li>" in build_site.render_featured_slide(items[0])


class TestRunsInRelevance:
    CUTOFFS = (float("inf"),) * 3

    def test_every_function_of_a_run_earns_the_multi_date_points(self):
        items = catalog(performance("2026-12-02", venue="Bar"), performance("2026-12-04", venue="Bar"))
        assert [build_site.relevance(item, self.CUTOFFS) for item in items] == [8, 8]

    def test_a_lone_function_earns_none(self):
        items = catalog(performance("2026-12-02", venue="Bar"))
        assert build_site.relevance(items[0], self.CUTOFFS) == 0

    def test_annotate_runs_never_changes_the_event_dates(self):
        items = catalog(performance("2026-12-02"), performance("2026-12-04"))
        assert [item["dates"] for item in items] == [["2026-12-02"], ["2026-12-04"]]
        assert items[0]["run_dates"] == ["2026-12-02", "2026-12-04"]


def test_today_is_a_monday():
    assert TODAY == date(2026, 11, 30) and TODAY.weekday() == 0
