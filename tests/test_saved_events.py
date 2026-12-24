"""Mis eventos (T3): shared saved-events module, page access points and view.

The pure saved-entry rules run in Node (same as calendar.js) so the page and
these tests exercise the same code. Build tests use the frozen snapshot.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import build_site

from tests.snapshot_fixture import ANCHOR, snapshot_data

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = snapshot_data()
SAVED_JS = REPO_ROOT / "site_assets" / "saved.js"
CALENDAR_JS = REPO_ROOT / "site_assets" / "calendar.js"
NODE = shutil.which("node")

SAVED_SCENARIO = r"""
const saved = require(process.argv[1]);
function memoryStorage(initial) {
  const data = Object.assign({}, initial || {});
  const calls = { get: 0, set: 0 };
  return {
    calls: calls,
    getItem: function (key) {
      calls.get += 1;
      return Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null;
    },
    setItem: function (key, value) {
      calls.set += 1;
      data[key] = String(value);
    },
    raw: function (key) {
      return Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null;
    }
  };
}
const result = (function () {
/*__BODY__*/
})();
process.stdout.write(JSON.stringify(result));
"""


def run_saved_js(body):
    if NODE is None:
        pytest.skip("node is not installed")
    driver = SAVED_SCENARIO.replace("/*__BODY__*/", body)
    result = subprocess.run(
        [NODE, "-e", driver, str(SAVED_JS)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def call_calendar_js(calls):
    if NODE is None:
        pytest.skip("node is not installed")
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


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("saved-site")
    stats = build_site.build(data_dir=DATA_DIR, out_dir=out, today=ANCHOR)
    return SimpleNamespace(
        out=out,
        stats=stats,
        home=(out / "index.html").read_text(encoding="utf-8"),
        calendar=(out / "calendario" / "index.html").read_text(encoding="utf-8"),
        style=(out / "assets" / "style.css").read_text(encoding="utf-8"),
        calendar_css=(out / "assets" / "calendar.css").read_text(encoding="utf-8"),
        app_js=(out / "assets" / "app.js").read_text(encoding="utf-8"),
        saved_js=(out / "assets" / "saved.js").read_text(encoding="utf-8"),
        calendar_js=(out / "assets" / "calendar.js").read_text(encoding="utf-8"),
    )


class TestSavedStore:
    def test_toggle_is_per_event_and_date_independent(self):
        result = run_saved_js(
            """
const storage = memoryStorage();
const store = saved.createStore(storage, saved.STORAGE_KEY);
store.load();
const entry20 = {
  id: "zambayonny", date: "2026-12-20", title: "Zambayonny",
  venue: "Arena", time: "21:00"
};
const entry27 = Object.assign({}, entry20, { date: "2026-12-27" });
const first = store.toggle(entry20);
const second = store.toggle(entry27);
const countTwo = store.count();
const has20 = store.has("2026-12-20", "zambayonny");
const has27 = store.has("2026-12-27", "zambayonny");
const removed = store.remove("2026-12-20", "zambayonny");
return {
  first: first, second: second, countTwo: countTwo,
  has20: has20, has27: has27,
  countAfter: store.count(),
  has20After: store.has("2026-12-20", "zambayonny"),
  has27After: store.has("2026-12-27", "zambayonny"),
  removedId: removed && removed.id,
  stored: JSON.parse(storage.raw(saved.STORAGE_KEY))
};
"""
        )
        assert result["first"] is True and result["second"] is True
        assert result["countTwo"] == 2
        assert result["has20"] is True and result["has27"] is True
        assert result["countAfter"] == 1
        assert result["has20After"] is False
        assert result["has27After"] is True
        assert result["removedId"] == "zambayonny"
        assert result["stored"] == [
            {
                "id": "zambayonny",
                "date": "2026-12-27",
                "title": "Zambayonny",
                "venue": "Arena",
                "time": "21:00",
            }
        ]

    def test_missing_event_falls_back_to_its_snapshot(self):
        result = run_saved_js(
            """
const entries = saved.parseStored(JSON.stringify([
  { id: "gone", date: "2026-12-20", title: "Show que ya no está",
    venue: "Club Viejo", time: "22:00" },
  { id: "live", date: "2026-12-20", title: "Título viejo",
    venue: "Sala vieja", time: "20:00" }
]));
const catalog = {
  live: { id: "live", title: "Show vivo", venue: "Sala Nueva",
          time: "21:00", dates: ["2026-12-20"] }
};
const items = saved.resolveEntries(entries, catalog);
const missing = items.filter((item) => item.id === "gone")[0];
const live = items.filter((item) => item.id === "live")[0];
return {
  missing: {
    missing: missing.missing, title: missing.title, venue: missing.venue,
    time: missing.time, event: missing.event
  },
  live: {
    missing: live.missing, title: live.title, venue: live.venue, time: live.time
  }
};
"""
        )
        assert result["missing"] == {
            "missing": True,
            "title": "Show que ya no está",
            "venue": "Club Viejo",
            "time": "22:00",
            "event": None,
        }
        assert result["live"] == {
            "missing": False,
            "title": "Show vivo",
            "venue": "Sala Nueva",
            "time": "21:00",
        }

    def test_a_saved_event_survives_a_catalogue_id_change(self):
        # Site slugs carry the first upcoming date, so a run gets a new id
        # after each night: the entry follows title + venue + date.
        result = run_saved_js(
            """
const stored = [
  { id: "zamba-2027-01-09", date: "2027-01-16", title: "Zambayonny", venue: "Ogham", time: "21:00" },
  { id: "otra-2027-01-09", date: "2027-01-16", title: "Zambayonny", venue: "Otra sala", time: "21:00" },
  { id: "gone", date: "2027-01-20", title: "Zambayonny", venue: "Ogham", time: null }
];
const storage = memoryStorage({ [saved.STORAGE_KEY]: JSON.stringify(stored) });
const store = saved.createStore(storage);
store.load();
const events = [
  { id: "zamba-2027-01-16", dates: ["2027-01-16", "2027-01-23"], title: "ZAMBAYONNY", venue: "Ogham" }
];
store.reconcile(events);
const writes = storage.calls.set;
store.reconcile(events);
return {
  ids: store.all().map((entry) => entry.id),
  persisted: JSON.parse(storage.getItem(saved.STORAGE_KEY)).map((entry) => entry.id),
  writes: [writes, storage.calls.set]
};
"""
        )
        assert result["ids"] == ["zamba-2027-01-16", "otra-2027-01-09", "gone"]
        assert result["persisted"] == result["ids"]
        assert result["writes"] == [1, 1]

    def test_corrupt_or_foreign_storage_is_not_overwritten_on_load(self):
        result = run_saved_js(
            """
const corrupt = '{"not": "an array"';
const storage = memoryStorage({ [saved.STORAGE_KEY]: corrupt });
const store = saved.createStore(storage, saved.STORAGE_KEY);
const loaded = store.load();
const setAfterLoad = storage.calls.set;
const rawAfterLoad = storage.raw(saved.STORAGE_KEY);
const toggled = store.toggle({
  id: "a", date: "2026-12-20", title: "A", venue: "Sala", time: "21:00"
});
return {
  loaded: loaded,
  setAfterLoad: setAfterLoad,
  rawAfterLoad: rawAfterLoad,
  toggled: toggled,
  setAfterSave: storage.calls.set,
  saved: saved.parseStored(storage.raw(saved.STORAGE_KEY)),
  foreign: saved.parseStored(JSON.stringify([
    { id: "a" }, "2026-12-20|a",
    { id: "b", date: "2026-12-20", title: "", venue: "Sala", time: null }
  ])),
  malformed: saved.parseStored("not json")
};
"""
        )
        assert result["loaded"] == []
        assert result["setAfterLoad"] == 0
        assert result["rawAfterLoad"] == '{"not": "an array"'
        assert result["toggled"] is True
        assert result["setAfterSave"] >= 1
        assert result["saved"] == [
            {
                "id": "a",
                "date": "2026-12-20",
                "title": "A",
                "venue": "Sala",
                "time": "21:00",
            }
        ]
        assert result["foreign"] == []
        assert result["malformed"] == []

    def test_storage_that_throws_falls_back_to_memory(self):
        result = run_saved_js(
            """
const locked = {
  getItem: function () { throw new Error("denied"); },
  setItem: function () { throw new Error("denied"); }
};
const store = saved.createStore(locked, saved.STORAGE_KEY);
const loaded = store.load();
const toggled = store.toggle({
  id: "a", date: "2026-12-20", title: "A", venue: "Sala", time: "21:00"
});
const count = store.count();
const has = store.has("2026-12-20", "a");
const removed = store.remove("2026-12-20", "a");
return {
  loaded: loaded, toggled: toggled, count: count, has: has,
  removedId: removed && removed.id, countAfter: store.count()
};
"""
        )
        assert result == {
            "loaded": [],
            "toggled": True,
            "count": 1,
            "has": True,
            "removedId": "a",
            "countAfter": 0,
        }

    def test_reload_from_storage_event_updates_without_writing(self):
        result = run_saved_js(
            """
const storage = memoryStorage();
const store = saved.createStore(storage, saved.STORAGE_KEY);
const seen = [];
store.onChange(function (info) { seen.push(info && info.type); });
store.load();
const raw = JSON.stringify([
  { id: "x", date: "2026-12-20", title: "X", venue: "Sala", time: "20:00" }
]);
store.reload(raw);
const countAfterAdd = store.count();
const hasAfterAdd = store.has("2026-12-20", "x");
const sets = storage.calls.set;
store.reload("");
return {
  seen: seen, countAfterAdd: countAfterAdd, hasAfterAdd: hasAfterAdd,
  sets: sets, countAfterClear: store.count()
};
"""
        )
        assert result["seen"] == ["storage", "storage"]
        assert result["countAfterAdd"] == 1
        assert result["hasAfterAdd"] is True
        assert result["sets"] == 0
        assert result["countAfterClear"] == 0

    def test_grouping_order_and_past_split_relative_to_today(self):
        result = run_saved_js(
            """
const entries = saved.parseStored(JSON.stringify([
  { id: "c", date: "2026-12-25", title: "Tarde", venue: "S", time: "22:00" },
  { id: "a", date: "2026-12-23", title: "Hoy", venue: "S", time: "21:00" },
  { id: "b", date: "2026-12-01", title: "Pasado", venue: "S", time: "20:00" },
  { id: "d", date: "2026-12-25", title: "Temprano", venue: "S", time: "19:00" }
]));
const catalog = {
  a: { id: "a", title: "Hoy", venue: "S", time: "21:00", dates: ["2026-12-23"] },
  b: { id: "b", title: "Pasado", venue: "S", time: "20:00", dates: ["2026-12-01"] },
  c: { id: "c", title: "Tarde", venue: "S", time: "22:00", dates: ["2026-12-25"] },
  d: { id: "d", title: "Temprano", venue: "S", time: "19:00", dates: ["2026-12-25"] }
};
const grouped = saved.groupSaved(entries, catalog, "2026-12-23");
return {
  total: grouped.total,
  upcoming: grouped.upcoming.map((g) => [g.date, g.items.map((i) => i.id)]),
  past: grouped.past.map((g) => [g.date, g.items.map((i) => i.id)])
};
"""
        )
        assert result["total"] == 4
        assert result["upcoming"] == [
            ["2026-12-23", ["a"]],
            ["2026-12-25", ["d", "c"]],
        ]
        assert result["past"] == [["2026-12-01", ["b"]]]

    def test_same_day_notice_only_from_two_events(self):
        result = run_saved_js(
            """
return [saved.dayNotice(0), saved.dayNotice(1), saved.dayNotice(2), saved.dayNotice(3)];
"""
        )
        assert result == [
            None,
            None,
            "Tenés 2 eventos este día",
            "Tenés 3 eventos este día",
        ]

    def test_saved_link_label_pluralises_count(self):
        result = run_saved_js(
            "return [saved.savedLinkLabel(0), saved.savedLinkLabel(1), saved.savedLinkLabel(3)];"
        )
        assert result == [
            "Mis eventos",
            "Mis eventos, 1 guardado",
            "Mis eventos, 3 guardados",
        ]

    def test_shared_module_tracks_cross_tab_storage_events(self):
        source = SAVED_JS.read_text(encoding="utf-8")
        assert 'addEventListener("storage"' in source
        assert "cartelera-mdp-mis-eventos-v1" in source
        bridge = run_saved_js("return saved.STORAGE_KEY;")
        assert bridge == "cartelera-mdp-mis-eventos-v1"


class TestSavedPagesAndView:
    def test_shared_module_loaded_by_both_pages(self, built):
        assert "assets/saved.js" in built.stats["files"]
        assert (built.out / "assets" / "saved.js").exists()
        assert '<script src="assets/saved.js"></script>' in built.home
        assert built.home.index("assets/saved.js") < built.home.index("assets/app.js")
        assert '<script src="../assets/saved.js"></script>' in built.calendar
        assert built.calendar.index("assets/saved.js") < built.calendar.index("assets/calendar.js")

    def test_access_points_on_both_pages(self, built):
        home_header = built.home.split("<header", 1)[1].split("</header>", 1)[0]
        cal_header = built.calendar.split("<header", 1)[1].split("</header>", 1)[0]
        home_link = re.search(r'<a[^>]*data-saved-link[^>]*>.*?</a>', home_header, re.S)
        cal_link = re.search(r'<a[^>]*data-saved-link[^>]*>.*?</a>', cal_header, re.S)
        assert home_link and cal_link
        assert 'href="calendario/#mis-eventos"' in home_link.group(0)
        assert 'href="#mis-eventos"' in cal_link.group(0)
        for link in (home_link.group(0), cal_link.group(0)):
            assert "<svg" in link and "Mis eventos" in link
            assert "data-saved-count" in link
            assert "hidden" in link
            assert 'aria-label="Mis eventos"' in link

        for page, hrefs in (
            (built.home, ["#top", "#agenda", "calendario/", "calendario/#mis-eventos"]),
            (built.calendar, ["../", "../#agenda", "../calendario/", "#mis-eventos"]),
        ):
            bar = page.split('class="bottom-bar"', 1)[1].split("</nav>", 1)[0]
            assert re.findall(r'<a\b[^>]*href="([^"]+)"', bar) == hrefs
            assert re.findall(r"<span>([^<>]+)</span>", bar) == [
                "Inicio",
                "Agenda",
                "Calendario",
                "Mis eventos",
            ]
            assert "data-saved-count" in bar
            assert "hidden" in bar
        mobile = built.style.split("@media (max-width: 980px)", 1)[1]
        assert "repeat(4, minmax(0, 1fr))" in mobile
        assert ".savedlink" in built.style
        assert ".savedlink__count" in built.style
        assert ".bottom-bar__count" in built.style

    def test_calendar_has_hearts_marks_legend_and_view_markup(self, built):
        calendar = built.calendar
        assert 'id="savedview"' in calendar and "savedview" in calendar
        assert 'id="saved-status"' in calendar and 'role="status"' in calendar
        assert 'id="detail-save"' in calendar
        assert 'id="detail-save-label"' in calendar
        assert 'aria-pressed="false"' in calendar
        assert "swatch--saved" in calendar and "Guardado" in calendar

        css = built.calendar_css
        heart_rule = css.split(".heart {", 1)[1].split("}", 1)[0]
        assert "width: 44px" in heart_rule and "height: 44px" in heart_rule
        assert ".calday__mark--saved" in css
        assert ".savedview" in css and ".savedgroup" in css and ".nightnotice" in css
        assert ".savedstatus" in css and ".savedgroup--past" in css

        saved_js = built.saved_js
        for token in (
            "Ya no figura en la cartelera",
            "Ya pasaron",
            "Se guardan en este navegador",
            "tocá el corazón",
            "Deshacer",
            "Ver día",
            "data-heart",
            "Guardar ",
            "Quitar ",
            "Mis eventos",
        ):
            assert token in saved_js or token in built.calendar_js, token
        assert "dayNotice" in saved_js
        assert "eventos este día" in saved_js

    def test_day_accessible_name_counts_saved_marks(self):
        result = call_calendar_js(
            [
                {"fn": "dayAriaLabel", "args": ["2027-01-16", 3, 0, False, False, False]},
                {"fn": "dayAriaLabel", "args": ["2027-01-16", 3, 1, False, False, False]},
                {"fn": "dayAriaLabel", "args": ["2027-01-16", 3, 2, True, True, False]},
            ]
        )
        assert "guardado" not in result[0]
        assert "1 guardado" in result[1] and "2 guardados" not in result[1]
        assert "2 guardados" in result[2]

    def test_hash_mis_eventos_and_dia_views(self):
        result = call_calendar_js(
            [
                {"fn": "parseHashView", "args": ["#mis-eventos"]},
                {"fn": "parseHashView", "args": ["#dia=2026-12-25"]},
                {"fn": "parseHashView", "args": [""]},
                {"fn": "parseHashView", "args": ["#nada"]},
            ]
        )
        assert result == ["saved", "calendar", "calendar", "calendar"]

    def test_nearest_day_buttons_respect_calendar_bounds(self):
        index = {
            "2026-11-30": [{"id": "before"}],
            "2026-12-05": [{"id": "first"}],
            "2026-12-20": [{"id": "last"}],
            "2027-03-01": [{"id": "after"}],
        }
        result = call_calendar_js(
            [
                {"fn": "nearestEventDay", "args": [index, "2026-12-10", -1, "2026-12-01", "2027-02-28"]},
                {"fn": "nearestEventDay", "args": [index, "2026-12-05", -1, "2026-12-01", "2027-02-28"]},
                {"fn": "nearestEventDay", "args": [index, "2026-12-10", 1, "2026-12-01", "2027-02-28"]},
                {"fn": "nearestEventDay", "args": [index, "2026-12-20", 1, "2026-12-01", "2027-02-28"]},
            ]
        )
        assert result == ["2026-12-05", None, "2026-12-20", None]

    def test_poster_error_ignores_event_no_longer_shown(self):
        result = call_calendar_js(
            [
                {"fn": "shouldApplyPosterFallback", "args": [2, 2, "a", "a"]},
                {"fn": "shouldApplyPosterFallback", "args": [1, 2, "a", "a"]},
                {"fn": "shouldApplyPosterFallback", "args": [2, 2, "a", "b"]},
            ]
        )
        assert result == [True, False, False]

    def test_new_calendar_classes_do_not_collide_with_home_styles(self, built):
        def classes(css):
            css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
            return set(re.findall(r"\.([a-zA-Z_][\w-]*)", css))

        shared_intentionally = {
            "btn", "btn--primary", "btn--ghost", "kicker", "search", "t1", "t2", "t3",
        }
        assert classes(built.calendar_css) & classes(built.style) <= shared_intentionally

    def test_saved_copy_has_no_season_or_city_words(self, built):
        body = built.calendar.split("</header>", 1)[1].split("<footer", 1)[0]
        visible = re.sub(r"<script.*?</script>", "", body, flags=re.S)
        visible = re.sub(r"<[^>]+>", " ", visible).lower()
        for word in ("verano", "temporada", "invierno", "otoño", "primavera"):
            assert word not in visible, word
        assert "mar del plata" not in visible
        for source in (built.saved_js.lower(), built.calendar_js.lower()):
            for word in ("verano", "temporada", "invierno", "otoño", "primavera", "mar del plata"):
                assert word not in source, word
