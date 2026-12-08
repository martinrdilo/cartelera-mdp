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
        # Destacados asks for a known price, so the fixture is a paid show.
        items = catalog(
            performance("2026-12-02", price_min=30000.0),
            performance("2026-12-04", price_min=30000.0),
            event(
                "Bar",
                "2026-12-03",
                image_url="https://x/bar.jpg",
                ticket_url="https://x/bar",
                price_min=30000.0,
            ),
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
        items = catalog(
            performance("2026-12-02", price_min=30000.0),
            performance("2026-12-04", price_min=90000.0),
        )
        featured = build_site.pick_featured(items, TODAY)
        assert [item["dates"] for item in featured] == [["2026-12-02"]]

    def test_the_same_title_in_another_venue_is_another_show(self):
        items = catalog(
            performance("2026-12-02", price_min=30000.0),
            performance("2026-12-04", venue="Pub", price_min=30000.0),
        )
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


class TestMinorShows:
    """T2, S3: tributes, workshops and residencies rank low and are never big."""

    CUTOFFS = (20000.0, 40000.0, 70000.0)

    def score(self, item):
        return build_site.relevance(item, self.CUTOFFS)

    def test_a_tribute_gets_the_minor_penalty(self):
        assert self.score(event("Arena", title="Tributo a Soda Stereo")) == 40 - 30

    def test_every_minor_keyword_counts(self):
        for title in (
            "Homenaje a Sandro",
            "Noche de covers",
            "Abba Tribute Show",
            "Candlelight: Clásicos de Navidad",
            "Taller de percusión",
            "Workshop de DJ",
            "Masterclass de guitarra",
            "Seminario de tango",
            "Curso de canto",
            "Karaoke en la terraza",
            "Open mic de humor",
            "Tributos del rock",
            "Tributes of the 80s",
            "Masterclasses de piano",
            "Open mics de humor",
            "Talleres de verano",
        ):
            assert build_site.is_minor(event(title=title)), title

    def test_keywords_match_whole_words_only(self):
        for title in ("Discover Night", "Contributo Jazz", "Recursos Humanos"):
            assert not build_site.is_minor(event(title=title)), title

    def test_a_plain_show_is_not_minor(self):
        assert not build_site.is_minor(event("Arena", title="No Te Va Gustar"))
        assert self.score(event("Arena", title="No Te Va Gustar")) == 40

    def test_a_long_run_in_a_small_venue_is_a_residency(self):
        days = ("2026-12-02", "2026-12-09", "2026-12-16", "2026-12-23")
        items = catalog(*(performance(day, venue="Bar", title="Jazz de los jueves") for day in days))
        assert build_site.is_minor(items[0])
        assert self.score(items[0]) == -30

    def test_three_functions_in_a_small_venue_are_not_a_residency(self):
        days = ("2026-12-02", "2026-12-09", "2026-12-16")
        items = catalog(*(performance(day, venue="Bar", title="Jazz de los jueves") for day in days))
        assert not build_site.is_minor(items[0])
        assert self.score(items[0]) == 8

    def test_a_long_run_in_a_big_venue_is_a_season(self):
        days = ("2026-12-02", "2026-12-09", "2026-12-16", "2026-12-23")
        items = catalog(*(performance(day, venue="Teatro", title="Hairspray") for day in days))
        assert not build_site.is_minor(items[0])
        assert self.score(items[0]) == 15 + 8

    def test_a_minor_show_is_never_big_even_in_a_big_venue(self):
        item = performance("2026-12-09", venue="Arena", title="The Police Men: tributo a The Police")
        assert not build_site.is_big(item, self.CUTOFFS)
        assert build_site.is_big(performance("2026-12-09", venue="Arena"), self.CUTOFFS)

    def test_a_minor_show_never_enters_featured(self):
        items = catalog(
            performance("2026-12-02", venue="Arena", title="Tributo a Queen"),
            performance("2026-12-03", venue="Bar", title="Banda local", price_min=30000.0),
        )
        assert titles(build_site.pick_featured(items, TODAY)) == ["Banda local"]
