"""Portada por relevancia: venue tiers, relevance score, featured and editorial."""

from __future__ import annotations

import json
import re
from datetime import date

import build_site
from tests.snapshot_fixture import ANCHOR
from tests.test_build_site import DATA_DIR, make_member

# The unit fixtures below pick a Monday so the weekend window is fixed; the
# tests that build the frozen corpus use its ANCHOR instead.
TODAY = date(2026, 11, 30)  # A Monday: the weekend window is Dec 3-6.

REGISTRY = [
    {"id": "arena", "name": "Arena", "aliases": ["Arena"], "tier": "grande"},
    {"id": "teatro", "name": "Teatro", "aliases": ["Teatro"], "tier": "media"},
    {"id": "bar", "name": "Bar", "aliases": ["Bar"]},
    {"id": "pub", "name": "Pub", "aliases": ["Pub"]},
]


def event(venue="Bar", day="2026-12-04", index=1, sources=("articket",), **overrides):
    """One merged event; extra sources become extra cluster members."""
    members = []
    for position, source in enumerate(sources):
        fields = dict(
            source_event_id=f"{source}-{day}-{index}",
            title=f"Show {venue} {day} {index}",
            venue_name=venue,
            venue_raw=venue,
            occurrences=[day],
            date_start=day,
        )
        if position == 0:
            fields.update(overrides)
        members.append(make_member(source, **fields))
    return build_site.merge_members(members, build_site.venue_index(REGISTRY), TODAY)


class TestVenueTier:
    def test_the_event_carries_its_venue_tier(self):
        assert event("Arena")["venue_tier"] == "grande"
        assert event("Teatro")["venue_tier"] == "media"
        assert event("Bar")["venue_tier"] == "chica"

    def test_the_registry_only_uses_known_tiers(self):
        venues = json.loads((DATA_DIR / "venues.json").read_text(encoding="utf-8"))["venues"]
        tiers = {venue["id"]: venue.get("tier") for venue in venues}
        assert set(tiers.values()) <= {None, "grande", "media"}
        assert tiers["arena-mar-del-plata"] == "grande"
        assert tiers["radio-city"] == "grande"


class TestRelevance:
    CUTOFFS = (20000.0, 40000.0, 70000.0)

    def score(self, item):
        return build_site.relevance(item, self.CUTOFFS)

    def test_a_plain_event_in_a_small_venue_scores_zero(self):
        assert self.score(event("Bar")) == 0

    def test_venue_tier_weighs_the_most(self):
        assert self.score(event("Arena")) == 40
        assert self.score(event("Teatro")) == 15

    def test_each_extra_source_adds_eight_up_to_24(self):
        assert self.score(event(sources=("articket", "venti"))) == 8
        many = ("articket", "venti", "passline", "ticketek", "municipal", "colon")
        assert self.score(event(sources=many)) == 24

    def test_price_counts_by_catalog_percentile(self):
        assert self.score(event(price_min=19999.0)) == 0
        assert self.score(event(price_min=20000.0)) == 3
        assert self.score(event(price_min=40000.0)) == 6
        assert self.score(event(price_min=70000.0)) == 10

    def test_more_than_one_date_adds_eight(self):
        item = event(occurrences=["2026-12-04", "2026-12-05"], date_end="2026-12-05")
        assert self.score(item) == 8

    def test_flyer_and_ticket_add_no_points(self):
        item = event(image_url="https://x/p.jpg", ticket_url="https://x/t")
        assert self.score(item) == 0

    def test_price_cutoffs_are_the_catalog_percentiles(self):
        items = [event(index=i, price_min=float(i * 1000)) for i in range(1, 101)]
        items.append(event(index=200, is_free=True))
        assert build_site.price_cutoffs(items) == (51000.0, 76000.0, 91000.0)

    def test_price_cutoffs_without_prices_never_match(self):
        assert self.score_with(build_site.price_cutoffs([event()]), event(price_min=1.0)) == 0

    def score_with(self, cutoffs, item):
        return build_site.relevance(item, cutoffs)


def poster(venue, day="2026-12-04", index=1, **overrides):
    overrides.setdefault("image_url", f"https://x/{venue}-{index}.jpg")
    overrides.setdefault("ticket_url", f"https://x/{venue}-{index}")
    return event(venue, day, index, **overrides)


class TestBigShowPredicate:
    """S5: the gate the "Grandes shows" rail and the agenda row share."""

    CUTOFFS = TestRelevance.CUTOFFS

    def test_the_threshold_is_a_named_constant(self):
        assert build_site.BIG_RELEVANCE == 40

    def test_a_big_venue_paid_show_with_a_flyer_and_a_ticket_is_big(self):
        assert build_site.is_big(poster("Arena"), self.CUTOFFS) is True

    def test_a_small_venue_show_reaches_big_through_relevance(self):
        # +24 for five extra sources and +20 for the p90 price: 44.
        crowded = poster(
            "Bar",
            sources=("articket", "venti", "passline", "ticketek", "municipal"),
            price_min=70000.0,
            occurrences=["2026-12-04", "2026-12-05"],
            date_end="2026-12-05",
        )
        # 24 source points (four extra sources, at the cap) + 10 p90 price + 8 two functions.
        assert build_site.relevance(crowded, self.CUTOFFS) == 42
        assert build_site.is_big(crowded, self.CUTOFFS) is True

    def test_a_show_below_the_threshold_is_not_big(self):
        almost = poster(
            "Bar",
            sources=("articket", "venti", "passline", "ticketek", "municipal"),
            price_min=40000.0,
            occurrences=["2026-12-04", "2026-12-05"],
            date_end="2026-12-05",
        )
        assert build_site.relevance(almost, self.CUTOFFS) == 38
        assert build_site.is_big(almost, self.CUTOFFS) is False

    def test_a_free_show_is_never_big(self):
        assert build_site.is_big(poster("Arena", is_free=True), self.CUTOFFS) is False

    def test_a_show_without_a_flyer_is_never_big(self):
        assert build_site.is_big(poster("Arena", image_url=None), self.CUTOFFS) is False

    def test_a_show_without_a_ticket_link_is_never_big(self):
        assert build_site.is_big(poster("Arena", ticket_url=None), self.CUTOFFS) is False


class TestGrandesRail:
    """S5/S6: "Grandes shows de la temporada" replaces the Verano rail."""

    def rail(self, events, editorial=None):
        rails = build_site.select_rails(events, TODAY, editorial=editorial)
        return next((rail for rail in rails if rail["id"] == "r-grandes"), None)

    def test_the_rail_is_the_season_after_this_weekend(self):
        # The weekend window for TODAY is Thu 3..Sun 6 December.
        weekend = poster("Arena", "2026-12-05", 1)
        season = [
            poster("Arena", day, index)
            for index, day in enumerate(("2026-12-12", "2026-12-19", "2026-12-26"), start=2)
        ]
        rail = self.rail([weekend] + season)
        assert rail["title"] == "Grandes shows de la temporada"
        shown = [event["slug"] for event in rail["events"]]
        assert weekend["slug"] not in shown
        assert shown == [event["slug"] for event in season]

    def test_one_venue_takes_at_most_two_cards_before_the_rest(self):
        arena = [poster("Arena", f"2026-12-{10 + i}", i, price_min=70000.0) for i in range(5)]
        # media 15 + two extra sources 16 + p90 price 10 = 41: big, but below the arena's 50.
        teatro = [
            poster("Teatro", f"2026-12-{20 + i}", 10 + i, sources=("articket", "venti", "passline"), price_min=70000.0)
            for i in range(3)
        ]
        shown = [event["slug"] for event in self.rail(arena + teatro)["events"]]
        assert shown == (
            [event["slug"] for event in arena[:2]]
            + [event["slug"] for event in teatro[:2]]
            + [event["slug"] for event in arena[2:]]
            + [event["slug"] for event in teatro[2:]]
        )

    def test_the_rail_sorts_by_relevance_not_by_date(self):
        soon = poster("Arena", "2026-12-12", 1)  # a grande venue: 40
        far = poster("Arena", "2027-01-20", 2, price_min=70000.0)  # +20: 60
        middle = poster("Arena", "2026-12-26", 3)  # a grande venue: 40
        rail = self.rail([soon, far, middle])
        assert [event["slug"] for event in rail["events"]] == [
            far["slug"],
            soon["slug"],
            middle["slug"],
        ]

    def test_a_hidden_show_leaves_both_rails(self):
        tonight = [event("Bar", "2026-11-30", index) for index in range(1, 5)]
        season = [
            poster("Arena", day, index)
            for index, day in enumerate(
                ("2026-12-12", "2026-12-19", "2026-12-26", "2027-01-02"), start=5
            )
        ]
        hidden = [tonight[0]["slug"], season[0]["slug"]]
        rails = build_site.select_rails(
            tonight + season, TODAY, editorial={"pin": [], "hide": hidden}
        )
        assert [rail["id"] for rail in rails] == ["r-noche", "r-grandes"]
        for rail in rails:
            assert not {event["slug"] for event in rail["events"]} & set(hidden)

    def test_ver_todos_asks_for_big_shows_from_the_first_candidate(self):
        late = [
            poster("Arena", "2027-01-10", index, price_min=70000.0) for index in range(1, 25)
        ]
        early = poster("Arena", "2026-12-10", 99)  # the 25th candidate
        rail = self.rail(late + [early])
        assert len(rail["events"]) == build_site.GRANDES_LIMIT == 24
        assert early["slug"] not in [event["slug"] for event in rail["events"]]
        # The date comes from every candidate, not only from the capped cards.
        assert rail["filter"] == {"view": "from:2026-12-10", "big": True}
        assert rail["subtitle"] == "25 shows · desde Diciembre 2026 · entradas a la venta"
        html = build_site.render_rail(rail)
        assert 'data-rail-view="from:2026-12-10"' in html
        assert 'data-rail-big="1"' in html
        assert 'data-rail-flyer="1"' not in html

    def test_a_thin_grande_rail_is_not_rendered(self):
        two = [poster("Arena", "2026-12-12", 1), poster("Arena", "2026-12-13", 2)]
        assert self.rail(two) is None

    def test_free_shows_alone_never_make_a_rail(self):
        # S6: Gratis left the portada; its events are still in the agenda.
        free = [event("Bar", "2026-12-12", index, is_free=True) for index in range(1, 4)]
        assert self.rail(free) is None


class TestFeaturedByRelevance:
    def test_a_bigger_later_show_beats_a_smaller_sooner_one(self):
        # Destacados asks for a known price: these are paid shows, not unknown ones.
        small = poster("Bar", "2026-12-01", price_min=30000.0)
        big = poster("Arena", "2026-12-08", price_min=30000.0)
        picked = build_site.pick_featured([small, big], TODAY)
        assert [item["slug"] for item in picked] == [big["slug"], small["slug"]]

    def test_an_event_without_a_flyer_is_never_featured(self):
        bare = event("Arena", image_url=None, ticket_url="https://x/t")
        assert build_site.pick_featured([bare], TODAY) == []

    def test_ties_go_to_the_earlier_date(self):
        later = poster("Bar", "2026-12-05", price_min=30000.0)
        sooner = poster("Pub", "2026-12-02", price_min=30000.0)
        picked = build_site.pick_featured([later, sooner], TODAY)
        assert [item["slug"] for item in picked] == [sooner["slug"], later["slug"]]

    def test_the_horizon_and_one_per_venue_still_hold(self):
        far = poster("Arena", "2026-12-20", price_min=30000.0)
        first = poster("Teatro", "2026-12-04", 1, price_min=30000.0)
        second = poster("Teatro", "2026-12-05", 2, price_min=30000.0)
        picked = build_site.pick_featured([far, first, second], TODAY, limit=1)
        assert [item["slug"] for item in picked] == [first["slug"]]


class TestEditorial:
    def test_a_pinned_event_leads_even_outside_the_horizon(self):
        big = poster("Arena", "2026-12-04", price_min=30000.0)
        # A pin bypasses the gate, so it needs neither a price nor the horizon.
        pinned = poster("Bar", "2027-01-20")
        picked = build_site.pick_featured(
            [big, pinned], TODAY, editorial={"pin": [pinned["slug"]], "hide": []}
        )
        assert [item["slug"] for item in picked] == [pinned["slug"], big["slug"]]

    def test_a_hidden_event_is_never_featured(self):
        big = poster("Arena", "2026-12-04")
        other = poster("Bar", "2026-12-04", price_min=30000.0)
        picked = build_site.pick_featured(
            [big, other], TODAY, editorial={"pin": [], "hide": [big["slug"]]}
        )
        assert [item["slug"] for item in picked] == [other["slug"]]

    def test_a_missing_file_means_no_editorial(self, tmp_path):
        expected = {
            "pin": [],
            "hide": [],
            "exclude": [],
            "excludeVenues": [],
            "music": [],
            "excludeTitles": [],
        }
        assert build_site.EMPTY_EDITORIAL == expected
        assert build_site.load_editorial(tmp_path) == expected

    def test_the_file_is_read_from_the_data_dir(self, tmp_path):
        (tmp_path / "editorial.json").write_text(
            json.dumps(
                {
                    "pin": ["a"],
                    "hide": ["b", "c"],
                    "exclude": ["d"],
                    "excludeVenues": ["g"],
                    "music": ["e"],
                    "excludeTitles": ["f"],
                }
            ),
            encoding="utf-8",
        )
        assert build_site.load_editorial(tmp_path) == {
            "pin": ["a"],
            "hide": ["b", "c"],
            "exclude": ["d"],
            "excludeVenues": ["g"],
            "music": ["e"],
            "excludeTitles": ["f"],
        }

    def build_with(self, tmp_path, editorial):
        data = tmp_path / "data"
        data.mkdir()
        for name in ("events_normalized.json", "events_deduped.json", "venues.json", "last_run.json"):
            (data / name).write_bytes((DATA_DIR / name).read_bytes())
        (data / "editorial.json").write_text(json.dumps(editorial), encoding="utf-8")
        stats = build_site.build(data_dir=data, out_dir=tmp_path / "site", today=ANCHOR)
        return stats, (tmp_path / "site" / "index.html").read_text(encoding="utf-8")

    def test_pin_and_hide_reach_the_rendered_page(self, tmp_path):
        _stats, html = self.build_with(tmp_path, {"pin": [], "hide": []})
        featured = html[html.index("data-featured"):html.index('class="rail"')]
        rail = html[html.index('id="r-grandes"'):html.index('id="agenda"')]
        hidden = re.search(r'data-event-id="([^"]+)"', featured).group(1)
        hidden_card = re.search(r'data-rail-card data-id="([^"]+)"', rail).group(1)
        events, _registry, _run = build_site.collect_site_events(DATA_DIR, ANCHOR)
        events = [
            event
            for event in events
            if event.get("type") not in build_site.NON_MUSIC_TYPES
            and build_site.CATEGORY_TYPES.get(build_site.normalize_key(event.get("category"))) != "teatro"
        ]
        top_before = html[: html.index('id="agenda"')]
        pinned = next(
            event["slug"]
            for event in events
            if not event.get("image_url") and event["slug"] not in top_before
        )

        # A pinned event leads even without a flyer; hidden events leave the
        # hero and the rails but keep their agenda row.
        again = tmp_path / "again"
        again.mkdir()
        stats, html = self.build_with(again, {"pin": [pinned], "hide": [hidden, hidden_card]})
        top = html[: html.index('id="agenda"')]
        agenda = html[html.index('id="agenda"'):]
        assert stats["editorial_unmatched"] == []
        assert 'aria-label="1 de 12"' in top and f'data-event-id="{pinned}"' in top
        assert top.index(f'data-event-id="{pinned}"') < top.index('aria-label="2 de 12"')
        assert f'data-event-id="{hidden}"' not in top and f'data-id="{hidden}"' not in top
        assert f'data-id="{hidden_card}"' not in top
        assert f'data-id="{hidden}"' in agenda and f'data-id="{hidden_card}"' in agenda

    def test_the_build_reports_slugs_that_match_no_event(self, tmp_path):
        data = tmp_path / "data"
        data.mkdir()
        for name in ("events_normalized.json", "events_deduped.json", "venues.json", "last_run.json"):
            (data / name).write_bytes((DATA_DIR / name).read_bytes())
        (data / "editorial.json").write_text(
            json.dumps({"pin": ["no-existe-2026-12-01"], "hide": []}), encoding="utf-8"
        )
        stats = build_site.build(data_dir=data, out_dir=tmp_path / "site", today=ANCHOR)
        assert stats["editorial_unmatched"] == ["no-existe-2026-12-01"]
