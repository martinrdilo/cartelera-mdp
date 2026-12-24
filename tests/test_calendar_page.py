"""Calendario page (T2): build output, payload, pure JS and shared shell.

The page is rendered by `lib/calendar_page.py`; the browser script is
`site_assets/calendar.js`. Pure date/filter helpers are required in Node so
the page and these tests run the same code.
"""

import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

import build_site

from tests.snapshot_fixture import ANCHOR, snapshot_data

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = snapshot_data()
CALENDAR_JS = REPO_ROOT / "site_assets" / "calendar.js"
NODE = shutil.which("node")

CALENDAR_URL = "https://martinrdilo.github.io/cartelera-mdp/calendario/"
PAYLOAD_RE = re.compile(
    r'<script id="events-data" type="application/json">(.*?)</script>', re.DOTALL
)
PAYLOAD_KEYS = {
    "id",
    "title",
    "venue",
    "address",
    "dates",
    "time",
    "is_free",
    "price_label",
    "seller",
    "ticket_url",
    "primary_url",
    "primary_label",
    "source_url",
    "source_label",
    "image_url",
    "big",
}


def build(tmp_path, today=ANCHOR, data_dir=DATA_DIR):
    stats = build_site.build(data_dir=data_dir, out_dir=tmp_path, today=today)
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    calendar = (tmp_path / "calendario" / "index.html").read_text(encoding="utf-8")
    payload = json.loads(PAYLOAD_RE.search(calendar).group(1))
    return stats, home, calendar, payload


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def call_calendar_js(calls):
    """Run `site_assets/calendar.js` under Node; one result per call."""
    driver = """
const cal = require(process.argv[1]);
let raw = "";
process.stdin.on("data", (chunk) => (raw += chunk));
process.stdin.on("end", () => {
  const calls = JSON.parse(raw);
  const answers = calls.map((call) => cal[call.fn](...(call.args || [])));
  process.stdout.write(JSON.stringify(answers));
});
"""
    result = subprocess.run(
        [NODE, "-e", driver, str(CALENDAR_JS)],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def copy_data_with_editorial(tmp_path, editorial):
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    for source in DATA_DIR.iterdir():
        if source.is_file():
            (data / source.name).write_bytes(source.read_bytes())
    (data / "editorial.json").write_text(json.dumps(editorial), encoding="utf-8")
    return data


class TestCalendarPageBuild:
    """S2: calendario/index.html with relative assets and its own metadata."""

    def test_page_is_written_with_relative_assets_and_own_metadata(self, tmp_path):
        stats, home, calendar, _ = build(tmp_path)
        page = tmp_path / "calendario" / "index.html"
        assert page.exists()
        assert "calendario/index.html" in stats["files"]
        assert "assets/calendar.css" in stats["files"]
        assert "assets/calendar.js" in stats["files"]
        assert (tmp_path / "assets" / "calendar.css").exists()
        assert (tmp_path / "assets" / "calendar.js").exists()

        assert '<link rel="stylesheet" href="../assets/style.css">' in calendar
        assert '<link rel="stylesheet" href="../assets/calendar.css">' in calendar
        assert '<script src="../assets/calendar.js"></script>' in calendar
        assert 'href="../favicon.svg"' in calendar
        assert "assets/app.js" not in calendar
        assert "assets/filter.js" not in calendar

        assert f'<link rel="canonical" href="{CALENDAR_URL}">' in calendar
        assert f'<meta property="og:url" content="{CALENDAR_URL}">' in calendar
        assert "<title>Calendario de eventos" in calendar
        assert '<meta name="description" content="' in calendar
        assert '<meta property="og:title" content="' in calendar
        assert '<meta property="og:description" content="' in calendar

        # The home keeps its own root-relative asset URLs and canonical.
        assert '<link rel="stylesheet" href="assets/style.css">' in home
        assert '<script src="assets/app.js"></script>' in home
        assert '<link rel="canonical" href="https://martinrdilo.github.io/cartelera-mdp/">' in home
        assert 'href="calendario/"' in home

        # The calendar links back to the home agenda and control.
        assert 'href="../#agenda"' in calendar
        assert 'href="../#sala-trigger"' in calendar
        assert 'id="sala-trigger"' in home
        # No Lista view was ported: it is a link to the home agenda.
        assert "listview" not in calendar
        assert "savedview" not in calendar


class TestCalendarPayload:
    """S2/S4/S6: payload contents, filtering, strict big venues and links."""

    def test_payload_lists_every_date_and_only_calendar_fields(self, tmp_path):
        _, _, _, payload = build(tmp_path)
        events = payload["events"]
        assert events
        for event in events:
            assert set(event) == PAYLOAD_KEYS
        multi = [event for event in events if len(event["dates"]) > 1]
        assert multi
        # Riddim plays three dates in the frozen corpus: every one is present.
        riddim = next((event for event in events if event["title"].casefold() == "riddim"), None)
        if riddim:
            assert riddim["dates"] == ["2026-12-14", "2026-12-21", "2026-12-28"]
        else:
            assert any(event["dates"] == ["2026-12-14", "2026-12-21", "2026-12-28"] for event in events)

    def test_filtered_out_events_are_not_in_the_payload(self, tmp_path):
        _, _, _, catalog_payload = build(tmp_path / "plain")
        first = catalog_payload["events"][0]
        data = copy_data_with_editorial(
            tmp_path / "excluded",
            {"exclude": [first["id"]], "excludeVenues": [first["venue"]]},
        )
        _, _, _, payload = build(tmp_path / "out", data_dir=data)
        ids = {event["id"] for event in payload["events"]}
        assert first["id"] not in ids
        assert all(event["venue"] != first["venue"] for event in payload["events"])

    def test_the_star_needs_a_big_venue_a_top_price_and_no_minor_show(self):
        cutoffs = (20000.0, 30000.0, 60000.0)

        def show(**changes):
            base = {
                "title": "Banda", "display_title": "Banda", "venue_tier": "grande",
                "price_min": 30000.0, "dates": ["2026-12-20"], "run_dates": ["2026-12-20"],
            }
            return build_site.is_headline_show({**base, **changes}, cutoffs)

        assert show()
        assert show(price_min=None)
        assert not show(price_min=29999.0)
        assert not show(venue_tier="media")
        assert not show(venue_tier=None)
        assert not show(title="Tributo a Queen", display_title="Tributo a Queen")

    def test_the_payload_stars_only_the_given_slugs(self):
        from lib import calendar_page

        events = [{"slug": "a", "dates": []}, {"slug": "b", "dates": []}]
        payload = calendar_page.calendar_payload(events, big_slugs=frozenset({"b"}))["events"]
        assert [event["big"] for event in payload] == [False, True]

    def test_the_built_page_carries_the_star_rule(self, tmp_path, monkeypatch):
        monkeypatch.setattr(build_site, "is_headline_show", lambda event, cutoffs: True)
        _, _, calendar, _ = build(tmp_path)
        assert '"big":true' in calendar
        assert '"big":false' not in calendar

    def test_payload_links_are_only_http_or_https(self, tmp_path):
        from lib import calendar_page

        event = {
            "slug": "show-peligroso",
            "display_title": "Show </script> peligroso",
            "venue_name": "Club TRI",
            "address": "20 de Septiembre 2650",
            "dates": ["2026-12-20"],
            "time": "21:00",
            "is_free": False,
            "price_label": "$10.000",
            "seller": "Bombo",
            "ticket_url": "javascript:alert(1)",
            "primary_url": "ftp://example.com/show",
            "primary_label": "Ejemplo",
            "source_url": "data:text/html,hola",
            "source_name": "articket",
            "sources": ["articket"],
            "image_url": "javascript:alert(2)",
            "venue_tier": "media",
        }
        payload = calendar_page.calendar_payload([event])
        item = payload["events"][0]
        assert item["ticket_url"] is None
        assert item["primary_url"] is None
        assert item["source_url"] is None
        assert item["image_url"] is None
        assert item["source_label"] == "Articket"
        # `</` is escaped inside the inline JSON, exactly like the home build.
        html = calendar_page.render_calendar_page(
            {"events": [{"id": "x", "title": "Show </script>"}]},
            today=date(2026, 12, 13),
            header="<header></header>",
            footer="<footer></footer>",
            bottom_bar="",
            site_name=build_site.SITE_NAME,
            site_url=build_site.SITE_URL,
        )
        script = PAYLOAD_RE.search(html).group(1)
        assert "</script>" not in script
        assert "<\\/" in script

    def test_source_fallback_matches_row_details(self, tmp_path):
        from lib import calendar_page

        base = {
            "slug": "show",
            "display_title": "Show",
            "venue_name": "Club TRI",
            "address": None,
            "dates": ["2026-12-20"],
            "time": "21:00",
            "is_free": False,
            "price_label": None,
            "seller": None,
            "ticket_url": None,
            "primary_url": None,
            "primary_label": None,
            "source_url": None,
            "source_name": None,
            "sources": ["municipal", "cualpinta"],
            "image_url": None,
            "venue_tier": "media",
        }
        plain = calendar_page.calendar_payload([base])["events"][0]
        assert plain["source_label"] == "Municipal"
        linked = dict(
            base,
            source_url="https://articket.com.ar/SHOW/",
            source_name="articket",
            sources=["articket", "cualpinta"],
        )
        item = calendar_page.calendar_payload([linked])["events"][0]
        assert item["source_url"] == "https://articket.com.ar/SHOW/"
        assert item["source_label"] == "Articket"


class TestCalendarJsPureLogic:
    """S3/S4/S5/S7: date, filter, grid and hash rules run in Node."""

    EVENTS = [
        {
            "id": "a",
            "title": "Música en el Club",
            "venue": "Club TRI",
            "dates": ["2026-12-20", "2026-12-27"],
            "time": "21:00",
            "is_free": True,
            "big": False,
        },
        {
            "id": "b",
            "title": "Gran Show",
            "venue": "Arena",
            "dates": ["2026-12-20"],
            "time": "20:00",
            "is_free": False,
            "big": True,
        },
        {
            "id": "c",
            "title": "Noche de Jazz",
            "venue": "Teatro Colón",
            "dates": ["2026-12-25"],
            "time": "22:00",
            "is_free": False,
            "big": False,
        },
    ]

    def test_index_by_date_lists_an_event_on_every_date(self):
        [index] = call_calendar_js(
            [{"fn": "eventsByDate", "args": [self.EVENTS, {"free": False, "big": False, "q": ""}]}]
        )
        assert [event["id"] for event in index["2026-12-20"]] == ["b", "a"]
        assert [event["id"] for event in index["2026-12-27"]] == ["a"]
        assert [event["id"] for event in index["2026-12-25"]] == ["c"]

    def test_counts_follow_free_big_and_normalized_search(self):
        free, big, query, venue_query = call_calendar_js(
            [
                {"fn": "countByDate", "args": [self.EVENTS, {"free": True, "big": False, "q": ""}]},
                {"fn": "countByDate", "args": [self.EVENTS, {"free": False, "big": True, "q": ""}]},
                {"fn": "countByDate", "args": [self.EVENTS, {"free": False, "big": False, "q": "MUSICA"}]},
                {"fn": "countByDate", "args": [self.EVENTS, {"free": False, "big": False, "q": "colon"}]},
            ]
        )
        assert free == {"2026-12-20": 1, "2026-12-27": 1}
        assert big == {"2026-12-20": 1}
        assert query == {"2026-12-20": 1, "2026-12-27": 1}
        assert venue_query == {"2026-12-25": 1}

    def test_month_grid_starts_monday_and_handles_leap_february(self):
        leap, plain, leap2024 = call_calendar_js(
            [
                {"fn": "monthGrid", "args": ["2024-02"]},
                {"fn": "monthGrid", "args": ["2023-02"]},
                {"fn": "daysInMonth", "args": ["2024-02"]},
            ]
        )
        # 2024-02-01 is a Thursday: Mon/Tue/Wed blank first.
        assert leap[:3] == [None, None, None]
        assert leap[3] == "2024-02-01"
        assert leap[-1] == "2024-02-29"
        assert len(leap) == 3 + 29
        assert leap2024 == 29
        # 2023-02-01 is a Wednesday: two blanks and 28 days.
        assert plain[:2] == [None, None]
        assert plain[2] == "2023-02-01"
        assert plain[-1] == "2023-02-28"
        assert len(plain) == 2 + 28

    def test_month_range_includes_empty_months_between_events(self):
        [range_] = call_calendar_js(
            [
                {
                    "fn": "monthRange",
                    "args": [
                        "2026-12-13",
                        [
                            {"dates": ["2026-12-14"]},
                            {"dates": ["2027-03-01"]},
                        ],
                    ],
                }
            ]
        )
        assert range_ == {
            "minMonth": "2026-12",
            "maxMonth": "2027-03",
            "months": ["2026-12", "2027-01", "2027-02", "2027-03"],
        }

    def test_today_is_computed_in_buenos_aires_near_midnight_utc(self):
        before, midnight, july = call_calendar_js(
            [
                {"fn": "todayInBuenosAires", "args": ["2026-01-01T02:30:00Z"]},
                {"fn": "todayInBuenosAires", "args": ["2026-01-01T03:00:00Z"]},
                {"fn": "todayInBuenosAires", "args": ["2026-07-01T02:30:00Z"]},
            ]
        )
        assert before == "2025-12-31"
        assert midnight == "2026-01-01"
        assert july == "2026-06-30"

    def test_hash_parses_valid_days_and_falls_back_to_today(self):
        results = call_calendar_js(
            [
                {"fn": "parseHashDay", "args": ["#dia=2026-12-25", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=2026-12-01", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=2026-02-30", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=25-12-2026", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=2027-03-01", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=2026-11-30", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#nada", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["#dia=%E0%A4%A", "2026-12", "2027-02", "2026-12-13"]},
                {"fn": "parseHashDay", "args": ["", "2026-12", "2027-02", "2026-12-13"]},
            ]
        )
        assert results == [
            "2026-12-25",
            "2026-12-01",
            "2026-12-13",
            "2026-12-13",
            "2026-12-13",
            "2026-12-13",
            "2026-12-13",
            "2026-12-13",
            "2026-12-13",
        ]

    def test_nearest_day_with_events_goes_before_and_after(self):
        events = [
            {"id": "a", "title": "A", "venue": "Uno", "dates": ["2026-12-01"]},
            {"id": "b", "title": "B", "venue": "Dos", "dates": ["2026-12-05"]},
            {"id": "c", "title": "C", "venue": "Tres", "dates": ["2026-12-20"]},
        ]
        results = call_calendar_js(
            [
                {"fn": "nearestEventDay", "args": [{"2026-12-01": [events[0]], "2026-12-05": [events[1]], "2026-12-10": [], "2026-12-20": [events[2]]}, "2026-12-10", -1]},
                {"fn": "nearestEventDay", "args": [{"2026-12-01": [events[0]], "2026-12-05": [events[1]], "2026-12-10": [], "2026-12-20": [events[2]]}, "2026-12-10", 1]},
                {"fn": "nearestEventDay", "args": [{"2026-12-05": [events[1]]}, "2026-12-05", -1]},
                {"fn": "nearestEventDay", "args": [{"2026-12-05": [events[1]]}, "2026-12-05", 1]},
            ]
        )
        assert results == ["2026-12-05", "2026-12-20", None, None]

    def test_day_label_is_complete_for_screen_readers(self):
        [label] = call_calendar_js(
            [{"fn": "dayLabel", "args": ["2027-01-16"]}]
        )
        assert label == "Sábado 16 de enero"


class TestCalendarShellAndCopy:
    """S8/S10/S11: shared header, shortcut, toggle, bottom bar and copy."""

    def test_header_has_three_sections_and_marks_the_active_page(self, tmp_path):
        _, home, calendar, _ = build(tmp_path)
        home_nav = home.split('class="topnav"', 1)[1].split("</nav>", 1)[0]
        cal_nav = calendar.split('class="topnav"', 1)[1].split("</nav>", 1)[0]
        assert re.findall(r">([^<>]+)</a>", home_nav) == ["Agenda", "Calendario", "Salas"]
        assert re.findall(r">([^<>]+)</a>", cal_nav) == ["Agenda", "Calendario", "Salas"]
        assert re.findall(r'href="([^"]+)"', home_nav) == [
            "#agenda",
            "calendario/",
            "#sala-trigger",
        ]
        assert re.findall(r'href="([^"]+)"', cal_nav) == [
            "../#agenda",
            "../calendario/",
            "../#sala-trigger",
        ]
        assert re.search(r'<a href="#agenda" aria-current="page">Agenda</a>', home_nav)
        assert re.search(r'<a href="../calendario/" aria-current="page">Calendario</a>', cal_nav)
        assert "data-sala-link" in home_nav
        assert "data-sala-link" not in cal_nav
        assert 'id="sala-trigger"' in home

    def test_home_shortcut_is_first_emphasised_and_a_real_calendar_link(self, tmp_path):
        _, home, _, _ = build(tmp_path)
        intro = home.split('class="intro"', 1)[1].split("</section>", 1)[0]
        shortcuts = intro.split('class="shortcuts"', 1)[1].split("</nav>", 1)[0]
        links = re.findall(r"<a\b[^>]*>.*?</a>", shortcuts)
        assert links
        assert 'href="calendario/"' in links[0]
        assert "Elegí un día" in links[0]
        assert "data-shortcut=" not in links[0]
        assert links[0].index("Elegí un día") < shortcuts.index('data-shortcut="weekend"')
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        rule = css.split(".shortcuts a.shortcuts__calendar", 1)[1].split("}", 1)[0]
        assert "var(--coral)" in rule and "var(--coral-ink)" in rule

    def test_lista_calendario_toggle_on_both_pages(self, tmp_path):
        _, home, calendar, _ = build(tmp_path)
        agenda_head = home.split('class="agenda__head"', 1)[1].split("</div>", 1)[0]
        assert 'href="#agenda" aria-current="page">Lista</a>' in agenda_head
        assert 'href="calendario/">Calendario</a>' in agenda_head
        cal_head = calendar.split('class="pagehead"', 1)[1].split("</section>", 1)[0]
        assert 'href="../#agenda">Lista</a>' in cal_head
        assert 'href="../calendario/" aria-current="page">Calendario</a>' in cal_head

    def test_bottom_bar_is_on_both_pages_with_three_targets(self, tmp_path):
        _, home, calendar, _ = build(tmp_path)
        for page, links in (
            (home, ["#top", "#agenda", "calendario/"]),
            (calendar, ["../", "../#agenda", "../calendario/"]),
        ):
            assert 'class="bottom-bar"' in page
            # It shares the main stacking context with the filter sheet, so
            # the bar's lower z-index actually keeps it below the sheet.
            assert page.index('class="bottom-bar"') < page.index("</main>")
            bar = page.split('class="bottom-bar"', 1)[1].split("</nav>", 1)[0]
            assert re.findall(r'<a\b[^>]*href="([^"]+)"', bar) == links
            assert re.findall(r'<span[^>]*>([^<>]+)</span>', bar) == [
                "Inicio",
                "Agenda",
                "Calendario",
            ]
        css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8")
        assert ".bottom-bar {" in css
        assert "@media (max-width: 980px)" in css
        bar_rule = css.split(".bottom-bar {", 1)[1].split("}", 1)[0]
        assert "display: none" in bar_rule
        mobile = css.split("@media (max-width: 980px)", 1)[1].split("@media (max-width: 760px)", 1)[0]
        assert ".bottom-bar" in mobile
        assert "position: fixed" in mobile
        assert "env(safe-area-inset-bottom)" in mobile
        assert "z-index:" in mobile
        stack = re.search(r"\.bottom-bar\s*\{[^}]*z-index:\s*(\d+)", mobile)
        assert stack, mobile
        assert int(stack.group(1)) < 45  # below the filter sheet scrim/panel
        assert "min-height: 44px" in mobile or "min-height: 56px" in mobile
        assert "padding-bottom: calc(" in css and "env(safe-area-inset-bottom)" in css
        # The home sticky day heads keep reading the measured bar height.
        head = css.split(".daygroup__head {", 1)[1].split("}", 1)[0]
        assert "top: calc(var(--topbar-h) + var(--agenda-bar-h))" in head

    def test_calendar_copy_has_no_season_or_city_words(self, tmp_path):
        _, _, calendar, _ = build(tmp_path)
        # Brand, title/meta, header and footer are allowed to name the city.
        body = calendar.split("</header>", 1)[1].split("<footer", 1)[0]
        visible = re.sub(r"<script.*?</script>", "", body, flags=re.DOTALL)
        visible = re.sub(r"<[^>]+>", " ", visible).lower()
        for word in ("verano", "temporada", "invierno", "otoño", "primavera"):
            assert word not in visible, word
        assert "mar del plata" not in visible
        js = CALENDAR_JS.read_text(encoding="utf-8").lower()
        for word in ("verano", "temporada", "invierno", "otoño", "primavera", "mar del plata"):
            assert word not in js, word

    def test_no_saved_events_or_placeholder_in_this_task(self, tmp_path):
        _, _, calendar, _ = build(tmp_path)
        js = CALENDAR_JS.read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "calendar.css").read_text(encoding="utf-8")
        combined = calendar + js + css
        for marker in (
            "Mis eventos",
            "saved-btn",
            "detail-save",
            "data-heart",
            "STORAGE_KEY",
            "localStorage",
            "savedview",
            "listview",
        ):
            assert marker not in combined, marker

    def test_no_javascript_offers_the_agenda_and_accessibility_hooks(self, tmp_path):
        _, _, calendar, _ = build(tmp_path)
        assert "<noscript>" in calendar
        noscript = calendar.split("<noscript>", 1)[1].split("</noscript>", 1)[0]
        assert 'href="../#agenda"' in noscript
        assert "agenda" in noscript.lower()
        assert '<dialog class="detail" id="detail-dialog"' in calendar
        assert 'id="detail-dialog"' in calendar
        assert 'id="daypanel-title"' in calendar and 'tabindex="-1"' in calendar
        assert 'id="day-grid" role="group"' in calendar
        assert 'id="detail-share"' in calendar
        assert 'id="detail-prev"' in calendar and 'id="detail-next"' in calendar
        assert 'id="detail-dates"' in calendar
        assert 'aria-label="Días del mes"' in calendar or 'id="day-grid"' in calendar
        js = CALENDAR_JS.read_text(encoding="utf-8")
        css = (tmp_path / "assets" / "calendar.css").read_text(encoding="utf-8")
        combined_css = (tmp_path / "assets" / "style.css").read_text(encoding="utf-8") + css
        for token in ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Escape", "focus()", "popstate"):
            assert token in js, token
        assert ":focus-visible" in combined_css
        assert "prefers-reduced-motion: reduce" in combined_css
        assert "body.dialog-open" in css
        # Every calendar font size keeps the 0.68rem floor.
        sizes = [float(value) for value in re.findall(r"font-size:\s*([\d.]+)rem", css)]
        assert sizes and min(sizes) >= 0.68
