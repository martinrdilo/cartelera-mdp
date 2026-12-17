"""Portada agrupada T3 (S4/L6): show type, its merge and the «Tipo» picker."""

from __future__ import annotations

import json
import re

import pytest

import build_site
from lib.dedupe import cluster_events
from lib.schema import Event
from tests.test_build_site import BUILD_TODAY, DATA_DIR, DATA_RE, SNAPSHOT_TODAY, make_member
from tests.test_portada_relevancia import TODAY, event

TYPE_LABELS = ("Música", "Teatro", "Humor", "Danza", "Infantil")


class TestShowType:
    """L6 order: title keywords first, then the source category, else none."""

    @pytest.mark.parametrize(
        "title,kind",
        (
            # Infantil wins over the other families ("obra para niños").
            ("Show infantil de títeres", "infantil"),
            ("Una obra para niños", "infantil"),
            ("Festival para niñas", "infantil"),
            ("La tarde de los chicos", "infantil"),
            ("Peques al teatro", "infantil"),
            ("Plan para toda la familia", "infantil"),
            ("Show familiar de vacaciones", "infantil"),
            ("Papá Noel en el Colón", "infantil"),
            ("TÍTERES EN EL AUDITORIUM", "infantil"),
            # Humor.
            ("Noche de stand up", "humor"),
            ("Standup de barrio", "humor"),
            ("Festival de humor", "humor"),
            ("Una humorista en escena", "humor"),
            ("Comedia romántica", "humor"),
            ("Impro en el sótano", "humor"),
            # Danza.
            ("Noche de danza", "danza"),
            ("Ballet de fin de año", "danza"),
            ("Baile de salón", "danza"),
            # Teatro.
            ("La obra del año", "teatro"),
            ("Teatro en la plaza", "teatro"),
            ("El musical de los 80", "teatro"),
            ("Monólogo de cierre", "teatro"),
            ("Unipersonal: historias", "teatro"),
        ),
    )
    def test_title_keywords_classify_the_show(self, title, kind):
        assert build_site.show_type({"title": title}) == kind

    @pytest.mark.parametrize(
        "title",
        ("Improvisación libre", "Familiaridad", "Obrar distinto", "Contratapa"),
    )
    def test_keywords_match_whole_words_only(self, title):
        assert build_site.show_type({"title": title}) is None

    @pytest.mark.parametrize(
        "category,kind",
        (
            ("Teatro", "teatro"),  # ticketek category.parent
            ("Musica", "musica"),  # ticketek category.parent
            ("musica", "musica"),  # municipal agenda section
            ("festivales", "musica"),  # municipal agenda section
            ("cena_show_pena", None),  # municipal section with no matching type
            ("Música", "musica"),  # cualpinta chips
            ("Recital", "musica"),
            ("Sesión de DJ", "musica"),
            ("Concierto clásico", "musica"),
            ("Rave", "musica"),
        ),
    )
    def test_source_categories_map_to_a_type(self, category, kind):
        assert build_site.show_type({"title": "Dillom", "category": category}) == kind

    def test_a_show_without_keywords_or_category_has_no_type(self):
        assert build_site.show_type({"title": "Dillom"}) is None

    @pytest.mark.parametrize(
        "title,category,kind",
        (
            ("Comedia en el Tronador", "Teatro", "humor"),
            ("Noche de danza", "musica", "danza"),
            ("La obra del año", "Recital", "teatro"),
        ),
    )
    def test_the_title_wins_over_the_source_category(self, title, category, kind):
        assert build_site.show_type({"title": title, "category": category}) == kind

    def test_the_visible_title_is_classified_too(self):
        show = {"title": "SHOW 16-12", "display_title": "La obra de Nora"}
        assert build_site.show_type(show) == "teatro"


def member(source, category=None, **overrides):
    fields = dict(
        source_event_id=f"{source}-1",
        title="Show",
        venue_name="Club TRI",
        venue_raw="Club TRI, 20 de Septiembre 2650",
        occurrences=["2026-12-04"],
        date_start="2026-12-04",
        category=category,
    )
    fields.update(overrides)
    return make_member(source, **fields)


class TestMergeCarriesCategory:
    def test_the_first_usable_category_in_source_order_is_kept(self):
        merged = build_site.merge_members(
            [member("municipal", "musica"), member("articket", None)],
            build_site.venue_index([]),
            TODAY,
        )
        assert merged["category"] == "musica"

    def test_a_seller_category_outranks_the_municipal_section(self):
        merged = build_site.merge_members(
            [member("municipal", "musica"), member("cualpinta", "Recital")],
            build_site.venue_index([]),
            TODAY,
        )
        assert merged["category"] == "Recital"

    def test_a_cluster_without_categories_carries_none(self):
        merged = build_site.merge_members(
            [member("articket"), member("municipal")],
            build_site.venue_index([]),
            TODAY,
        )
        assert merged["category"] is None

    def test_the_site_event_gets_the_type_of_its_merged_category(self):
        merged = build_site.merge_members(
            [member("cualpinta", "Recital")],
            build_site.venue_index([]),
            TODAY,
        )
        assert merged["type"] == "musica"

    def test_an_exact_duplicate_gains_the_category_of_the_other_row(self):
        without = build_site.merge_members(
            [member("cualpinta", None, title="Dillom")],
            build_site.venue_index([]),
            TODAY,
        )
        with_category = build_site.merge_members(
            [member("cualpinta", "Musica", title="Dillom")],
            build_site.venue_index([]),
            TODAY,
        )
        merged = build_site.merge_site_duplicates(without, with_category)
        assert merged["category"] == "Musica"
        assert merged["type"] == "musica"


class TestCategoryRoundTrip:
    def test_the_event_serializes_and_restores_its_category(self):
        payload = member("cualpinta", "Recital")
        restored = Event(**payload).to_dict()
        assert restored["category"] == "Recital"
        assert Event(**restored).category == "Recital"

    def test_an_old_row_without_category_restores_to_none(self):
        payload = member("municipal")
        payload.pop("category")
        assert Event(**payload).category is None

    def test_dedupe_clusters_keep_the_category_of_each_member(self):
        first = Event(**member("cualpinta", "Recital", title="Tan Biónica"))
        second = Event(
            **member(
                "articket",
                "musica",
                title="TAN BIONICA",
                source_event_id="articket-2",
            )
        )
        cluster = cluster_events([first, second])[0]
        assert sorted(entry["category"] for entry in cluster["events"]) == ["Recital", "musica"]


class TestTypePickerMarkup:
    def test_types_without_events_are_hidden(self):
        types = build_site.type_options(
            [{"type": "musica"}, {"type": "teatro"}, {"type": None}]
        )
        html = build_site.render_type_picker(types)
        assert 'data-type="musica"' in html
        assert 'data-type="teatro"' in html
        for hidden in ("humor", "danza", "infantil"):
            assert f'data-type="{hidden}"' not in html
        assert "Tipo: todos" in html

    def test_the_options_follow_the_fixed_label_order(self):
        types = build_site.type_options(
            [{"type": "infantil"}, {"type": "musica"}, {"type": "danza"}]
        )
        html = build_site.render_type_picker(types)
        labels = re.findall(r'data-label="([^"]+)"', html)
        assert labels == ["Música", "Danza", "Infantil"]

    def test_no_typed_event_or_only_one_type_renders_no_picker(self):
        assert build_site.type_options([{"type": None}]) == []
        assert build_site.render_type_picker([]) == ""
        single = build_site.type_options([{"type": "musica"}])
        assert single == [("Música", "musica", 1)]
        assert build_site.render_type_picker(single) == ""


class TestTypeInTheBuiltSite:
    def build(self, tmp_path):
        stats = build_site.build(data_dir=DATA_DIR, out_dir=tmp_path, today=BUILD_TODAY)
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        payload = json.loads(DATA_RE.search(html).group(1))
        return stats, html, payload

    def test_every_payload_entry_carries_a_type(self, tmp_path):
        _, _, payload = self.build(tmp_path)
        assert payload["events"]
        assert all(entry["type"] == "musica" for entry in payload["events"])

    def test_every_row_publishes_its_type(self, tmp_path):
        _, html, payload = self.build(tmp_path)
        kinds = {entry["id"]: entry["type"] for entry in payload["events"]}
        rows = re.findall(r'<article class="row" data-row data-id="([^"]+)"([^>]*)>', html)
        assert rows
        for event_id, attrs in rows:
            found = re.search(r'data-type="([^"]*)"', attrs)
            assert found, f"row {event_id} has no data-type"
            assert found.group(1) == (kinds[event_id] or "")

    def test_the_snapshot_publishes_only_music(self, tmp_path):
        _, _, payload = self.build(tmp_path)
        assert {entry["type"] for entry in payload["events"]} == {"musica"}

    def test_the_built_site_omits_the_type_selector_with_a_single_type(self, tmp_path):
        _, html, payload = self.build(tmp_path)
        assert {entry["type"] for entry in payload["events"]} == {"musica"}
        assert 'id="type-trigger"' not in html
        assert 'id="type-pop"' not in html
        assert 'id="sheet-type"' not in html
        assert "Todos los tipos" not in html

    def render_types(self, kinds):
        events = []
        for index, kind in enumerate(kinds, start=1):
            item = build_site.merge_members(
                [make_member("articket", source_event_id=f"articket-{index}", title=f"Show {index}")],
                build_site.venue_index([]),
                SNAPSHOT_TODAY,
            )
            item["type"] = kind
            events.append(item)
        return build_site.render_index(events, {}, SNAPSHOT_TODAY)

    def test_the_type_picker_lists_each_type_with_events_and_its_count(self):
        html = self.render_types(("musica", "musica", "teatro"))
        picker = html.split('id="type-pop"', 1)[1].split("</div>", 1)[0]
        assert 'id="type-trigger"' in html
        assert '<span id="type-label" data-type-label>Tipo: todos</span>' in html
        options = re.findall(
            r'class="sala-option" data-type="([^"]+)" data-label="([^"]+)" '
            r'aria-pressed="false"><span class="sala-option__name">[^<]+</span><em>(\d+)</em>',
            picker,
        )
        assert options == [
            ("musica", "Música", "2"),
            ("teatro", "Teatro", "1"),
        ]
        labels = [label for _kind, label, _count in options]
        assert labels == [label for label in TYPE_LABELS if label in labels]
        for kind in {"humor", "danza", "infantil"}:
            assert f'data-type="{kind}"' not in picker

    def test_the_phone_sheet_carries_the_type_select(self):
        html = self.render_types(("musica", "teatro"))
        sheet = html.split('id="filter-sheet"', 1)[1]
        assert 'id="sheet-type"' in sheet
        assert "Todos los tipos" in sheet
        assert '<option value="musica">Música (1)</option>' in sheet
        assert '<option value="teatro">Teatro (1)</option>' in sheet
