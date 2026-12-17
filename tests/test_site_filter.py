"""The site's filter predicate, driven as code instead of read as text.

R3-001: the ticket-only toggle used to be verified by asserting on app.js as a
string. The predicate now lives in `site_assets/filter.js` -- the file the page
loads -- and these tests require that same file in a real Node process, so the
browser behaviour is checked by running it.

The fixtures are plain objects with a `dataset` map, the accessor shape a DOM
row exposes (attribute `data-in-weekend` reads as `dataset.inWeekend`).

R4-001: `app.js` used to dereference that module with no fallback, so a deploy
without `filter.js` threw on first paint. These tests also run `app.js` itself
under Node against a bounded DOM stub -- once with the module and once without
-- and assert on the rendered rows, the tab badges and the count label.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FILTER_JS = REPO_ROOT / "site_assets" / "filter.js"
APP_JS = REPO_ROOT / "site_assets" / "app.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

# Requires the module under test and answers one verdict per case, in order.
DRIVER = """
const Filter = require(process.argv[1]);
let raw = "";
process.stdin.on("data", (chunk) => (raw += chunk));
process.stdin.on("end", () => {
  const answers = JSON.parse(raw).map((item) =>
    item.kind === "view"
      ? Filter.inView({ dataset: item.row }, item.view, item.windows)
      : Filter.matchesFilters({ dataset: item.row }, item.state)
  );
  process.stdout.write(JSON.stringify(answers));
});
"""

BASE_STATE = {"view": "all", "free": False, "ticket": False, "venue": None, "query": ""}
WINDOWS = {
    "next_weekend": {"start": "2026-11-26", "end": "2026-11-29"},
    "weekend": {"start": "2026-11-19", "end": "2026-11-22"},
}

TICKET = {
    "ticket": "1",
    "free": "0",
    "venue": "club-tri",
    "search": "rock en el tri club tri",
    "date": "2026-11-21",
    "inWeekend": "1",
}
FREE = {
    "ticket": "0",
    "free": "1",
    "venue": "teatro-colon",
    "search": "coro mardelcanto teatro colon",
    "date": "2026-11-22",
    "inWeekend": "1",
}
PLAIN = {
    "ticket": "0",
    "free": "0",
    "venue": "bendu",
    "search": "dillom bendu",
    "date": "2026-11-25",
    "inWeekend": "0",
}
ROWS = [TICKET, FREE, PLAIN]


def ask(cases):
    """Run the real predicate under Node; one answer per case, in order."""
    result = subprocess.run(
        [NODE, "-e", DRIVER, str(FILTER_JS)],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def filtered(rows, **state):
    """`matchesFilters` verdict for every row under one filter state."""
    items = [
        {"kind": "filter", "row": row, "state": {**BASE_STATE, **state}} for row in rows
    ]
    return ask(items)


def view(rows, name):
    """`inView` verdict for every row under one day/period tab."""
    items = [{"kind": "view", "row": row, "view": name, "windows": WINDOWS} for row in rows]
    return ask(items)


class TestTicketOnly:
    def test_toggle_off_keeps_every_row(self):
        assert filtered(ROWS) == [True, True, True]

    def test_toggle_on_keeps_only_rows_with_a_purchase_link(self):
        assert filtered(ROWS, ticket=True) == [True, False, False]


class TestExistingFilters:
    def test_gratis_keeps_only_free_rows(self):
        assert filtered(ROWS, free=True) == [False, True, False]

    def test_venue_chip_keeps_only_the_chosen_venue(self):
        assert filtered(ROWS, venue="bendu") == [False, False, True]

    def test_search_text_matches_the_row_search_blob(self):
        assert filtered(ROWS, query="coro") == [False, True, False]
        assert filtered(ROWS, query="zzz") == [False, False, False]


MUSIC_ROW = {
    "ticket": "1",
    "free": "0",
    "venue": "club-tri",
    "search": "rock en el tri club tri",
    "date": "2026-11-21",
    "inWeekend": "1",
    "type": "musica",
}
THEATRE_ROW = {
    "ticket": "0",
    "free": "0",
    "venue": "teatro-colon",
    "search": "obra de teatro colon",
    "date": "2026-11-22",
    "inWeekend": "1",
    "type": "teatro",
}
UNTYPED_ROW = {
    "ticket": "0",
    "free": "0",
    "venue": "bendu",
    "search": "dillom bendu",
    "date": "2026-11-25",
    "inWeekend": "0",
}


class TestTypeFilter:
    """S4/L6: the «Tipo» picker keeps one show type and hides untyped rows."""

    def test_no_type_selected_keeps_every_row(self):
        assert filtered([MUSIC_ROW, THEATRE_ROW, UNTYPED_ROW]) == [True, True, True]

    def test_a_selected_type_keeps_only_matching_rows(self):
        assert filtered([MUSIC_ROW, THEATRE_ROW, UNTYPED_ROW], type="musica") == [
            True,
            False,
            False,
        ]
        assert filtered([MUSIC_ROW, THEATRE_ROW, UNTYPED_ROW], type="teatro") == [
            False,
            True,
            False,
        ]

    def test_a_row_without_a_type_is_hidden_when_a_type_is_set(self):
        assert filtered([UNTYPED_ROW], type="musica") == [False]

    def test_a_type_with_no_matching_row_leaves_nothing(self):
        assert filtered([MUSIC_ROW, THEATRE_ROW], type="infantil") == [False, False]


BIG_SHOW = {
    "big": "1",
    "ticket": "1",
    "free": "0",
    "venue": "arena",
    "search": "luciano pereyra arena",
    "date": "2026-12-05",
    "inWeekend": "0",
}
SMALL_SHOW = {
    "big": "0",
    "ticket": "1",
    "free": "0",
    "venue": "bendu",
    "search": "dillom bendu",
    "date": "2026-12-05",
    "inWeekend": "0",
}


class TestBigFilter:
    """S5: the Grandes rail only lists big shows, so its "Ver todos" asks the
    agenda for exactly the same set."""

    def test_a_big_condition_keeps_only_big_rows(self):
        assert filtered([BIG_SHOW, SMALL_SHOW], big=True) == [True, False]

    def test_a_row_without_the_flag_is_never_big(self):
        # TICKET predates the big flag: no attribute means not big.
        assert filtered([SMALL_SHOW, TICKET], big=True) == [False, False]


class TestDayTabs:
    def test_a_day_tab_shows_only_that_day(self):
        assert view(ROWS, "2026-11-21") == [True, False, False]

    def test_the_weekend_tab_reads_the_row_marker(self):
        assert view(ROWS, "weekend") == [True, True, False]

    def test_the_todo_tab_shows_every_row(self):
        assert view(ROWS, "all") == [True, True, True]

    def test_a_month_tab_matches_the_date_prefix(self):
        assert view(ROWS, "month:2026-11") == [True, True, True]


class TestCombinedFilters:
    def test_ticket_only_with_gratis_leaves_nothing(self):
        # The two chips cannot both hold: a ticketed row is not a free row.
        assert filtered(ROWS, ticket=True, free=True) == [False, False, False]

    def test_ticket_only_with_a_venue_keeps_the_ticketed_row_of_that_venue(self):
        assert filtered(ROWS, ticket=True, venue="club-tri") == [True, False, False]
        assert filtered(ROWS, ticket=True, venue="teatro-colon") == [False, False, False]

    def test_ticket_only_with_search_text(self):
        assert filtered(ROWS, ticket=True, query="rock") == [True, False, False]
        assert filtered(ROWS, ticket=True, query="coro") == [False, False, False]


# ---------------------------------------------------------------------------
# app.js itself: the page script, run against a bounded DOM stub
# ---------------------------------------------------------------------------

# Loads `filter.js` the way the browser does (no CommonJS module present, so it
# publishes `globalThis.CarteleraFilter`), wires up the nodes `app.js` reads,
# runs it, then replays the requested clicks and reports what the page shows.
# The stub answers only the selectors registered on each node; anything the page
# asks for beyond that stays empty, which is what the real markup would do for
# the panels this harness does not build.
APP_DRIVER = r"""
const fs = require("fs");
const vm = require("vm");

const filterPath = process.argv[1];
const appPath = process.argv[2];
const mode = process.argv[3];
const flags = mode.split("+");
const steps = JSON.parse(process.argv[4] || "[]");

function makeClassList() {
  const names = new Set();
  return {
    add: function (name) { names.add(name); },
    remove: function (name) { names.delete(name); },
    contains: function (name) { return names.has(name); },
    list: function () { return Array.from(names); },
    toggle: function (name, force) {
      const on = force === undefined ? !names.has(name) : Boolean(force);
      if (on) names.add(name); else names.delete(name);
      return on;
    },
  };
}

function makeElement(tag, dataset, attributes) {
  const element = {
    tagName: tag,
    dataset: dataset || {},
    attributes: Object.assign({}, attributes),
    classList: makeClassList(),
    hidden: false,
    value: "",
    disabled: false,
    parentElement: null,
    children: [],
    queries: {},
    listeners: {},
  };
  element.getAttribute = function (name) {
    return Object.prototype.hasOwnProperty.call(element.attributes, name) ? element.attributes[name] : null;
  };
  /* textContent is a string on a real node even when a number is assigned. */
  let text = "";
  Object.defineProperty(element, "textContent", {
    get: function () { return text; },
    set: function (value) { text = String(value); },
  });
  element.setAttribute = function (name, value) { element.attributes[name] = String(value); };
  /* className is how app.js builds the hero fallback block; keep the stub
     faithful so the tile classes are observable. */
  Object.defineProperty(element, "className", {
    get: function () { return element.classList.list().join(" "); },
    set: function (value) {
      element.classList.list().forEach(function (name) { element.classList.remove(name); });
      String(value).split(/\s+/).filter(Boolean).forEach(function (name) {
        element.classList.add(name);
      });
    },
  });
  element.addEventListener = function (type, handler) {
    (element.listeners[type] = element.listeners[type] || []).push(handler);
  };
  element.appendChild = function (child) {
    child.parentElement = element;
    element.children.push(child);
    return child;
  };
  element.insertBefore = function (child, before) {
    const at = element.children.indexOf(before);
    child.parentElement = element;
    if (at === -1) element.children.push(child); else element.children.splice(at, 0, child);
    return child;
  };
  element.remove = function () {
    if (!element.parentElement) return;
    const at = element.parentElement.children.indexOf(element);
    if (at !== -1) element.parentElement.children.splice(at, 1);
    element.parentElement = null;
  };
  element.focus = function () { focused.push(element.key || element.attributes.id || element.tagName || ""); };
  element.contains = function () { return false; };
  element.closest = function () { return null; };
  element.querySelector = function (selector) {
    const found = element.queries[selector];
    return found && found.length ? found[0] : null;
  };
  element.querySelectorAll = function (selector) { return (element.queries[selector] || []).slice(); };
  return element;
}

const focused = [];
const scrolls = [];

/* The inline #events-data payload, cut down to the windows the tabs read. */
const PAYLOAD = {
  site: { name: "Cartelera MDP", url: "https://carteleramdp.com.ar" },
  today: "2026-11-19",
  windows: {
    weekend: { start: "2026-11-19", end: "2026-11-22" },
    next_weekend: { start: "2026-11-26", end: "2026-11-29" },
    "7days": { start: "2026-11-19", end: "2026-11-25" },
  },
  events: [],
};

/* One row per day group, with the dataset build_site.render_row emits. */
const FIXTURE_ROWS = [
  { key: "ticket", dataset: { row: "", id: "rock-en-el-tri", date: "2026-11-21", inWeekend: "1", free: "0", venue: "club-tri", ticket: "1", type: "musica", search: "rock en el tri club tri" } },
  { key: "free", dataset: { row: "", id: "coro-mardelcanto", date: "2026-11-22", inWeekend: "1", free: "1", venue: "teatro-colon", ticket: "0", big: "0", type: "teatro", search: "coro mardelcanto teatro colon" } },
  { key: "plain", dataset: { row: "", id: "dillom-bendu", date: "2026-11-25", inWeekend: "0", free: "0", venue: "bendu", ticket: "0", big: "0", search: "dillom bendu" } },
];
/* The big suite adds one show the Grandes rail would list and a ticketed show
   from a later date it leaves out: the date alone is not the condition. */
const BIG_ROW = { key: "big", dataset: { row: "", id: "luciano-pereyra", date: "2026-11-26", inWeekend: "0", free: "0", venue: "arena", ticket: "1", big: "1", search: "luciano pereyra arena" } };
const LATE_ROW = { key: "late", dataset: { row: "", id: "no-tan-grande", date: "2026-11-27", inWeekend: "0", free: "0", venue: "bendu", ticket: "1", big: "0", search: "no tan grande bendu" } };
if (flags.indexOf("big") !== -1) FIXTURE_ROWS.push(BIG_ROW, LATE_ROW);

const documentStub = makeElement("#document");
documentStub.documentElement = makeElement("html", {}, { lang: "es" });
/* app.js publishes the measured sticky-bar height as a CSS variable. */
const rootStyle = {};
documentStub.documentElement.style = {
  setProperty: function (name, value) { rootStyle[name] = value; },
  removeProperty: function (name) { delete rootStyle[name]; },
};
documentStub.head = makeElement("head");
documentStub.body = makeElement("body");
const nodes = {};
documentStub.getElementById = function (id) {
  return Object.prototype.hasOwnProperty.call(nodes, id) ? nodes[id] : null;
};
documentStub.createElement = function (tag) { return makeElement(tag); };

const payloadScript = makeElement("script", {}, { id: "events-data", type: "application/json" });
payloadScript.textContent = JSON.stringify(PAYLOAD);
nodes["events-data"] = payloadScript;

/* The agenda section every filter control scrolls back to. */
const agendaSection = makeElement("section", {}, { id: "agenda" });
agendaSection.scrollIntoView = function (options) { scrolls.push(options || {}); };
nodes["agenda"] = agendaSection;
const agendaBar = makeElement("div", {}, { id: "agenda-bar" });
agendaBar.offsetHeight = 108;
nodes["agenda-bar"] = agendaBar;

const countLabel = makeElement("b", {}, { id: "filter-count" });
nodes["filter-count"] = countLabel;
const summaryLabel = makeElement("span", {}, { id: "filter-summary" });
summaryLabel.textContent = "Este finde";
nodes["filter-summary"] = summaryLabel;
const clearButton = makeElement("button", {}, { id: "clear-filters" });
clearButton.hidden = true;
nodes["clear-filters"] = clearButton;
const emptyState = makeElement("p", {}, { id: "empty-state" });
nodes["empty-state"] = emptyState;
const emptyClear = makeElement("button", {}, {});
const ticketButton = makeElement("button", {}, { id: "filter-ticket" });
nodes["filter-ticket"] = ticketButton;
const freeButton = makeElement("button", {}, { id: "filter-free" });
nodes["filter-free"] = freeButton;
const searchInput = makeElement("input", {}, { id: "search" });
nodes["search"] = searchInput;
const agendaSearch = makeElement("input", { agendaSearch: "" }, { id: "agenda-search" });
nodes["agenda-search"] = agendaSearch;

/* Popovers: the month menu and the sala picker replace the old inline tabs
   and drawer. Both start closed and expose aria-expanded on their trigger. */
const monthLabel = makeElement("b");
monthLabel.textContent = "Mes";
const monthTrigger = makeElement("button", {}, {
  id: "month-trigger",
  "aria-controls": "month-pop",
  "aria-expanded": "false",
  "aria-pressed": "false",
});
monthTrigger.key = "month-trigger";
monthTrigger.appendChild(monthLabel);
nodes["month-trigger"] = monthTrigger;
nodes["month-label"] = monthLabel;
const monthPop = makeElement("div", {}, { id: "month-pop" });
monthPop.hidden = true;
nodes["month-pop"] = monthPop;
const monthOptions = [
  makeElement("button", { month: "2026-11", label: "Noviembre" }),
  makeElement("button", { month: "2026-12", label: "Diciembre" }),
];
monthOptions.forEach(function (option) {
  const badge = makeElement("em");
  badge.textContent = "99";
  option.queries["em"] = [badge];
});
documentStub.queries["[data-month]"] = monthOptions;
/* The header "Salas" anchor opens the sala picker too. */
const salaLink = makeElement("a", { salaLink: "" });
salaLink.key = "sala-link";
documentStub.queries["[data-sala-link]"] = [salaLink];

const salaLabel = makeElement("span");
salaLabel.textContent = "Sala: todas";
const salaTrigger = makeElement("button", {}, {
  id: "sala-trigger",
  "aria-controls": "sala-pop",
  "aria-expanded": "false",
  "aria-pressed": "false",
});
salaTrigger.key = "sala-trigger";
salaTrigger.appendChild(salaLabel);
nodes["sala-trigger"] = salaTrigger;
nodes["sala-label"] = salaLabel;
const salaPop = makeElement("div", {}, { id: "sala-pop" });
salaPop.hidden = true;
nodes["sala-pop"] = salaPop;
const salaSearch = makeElement("input", { salaSearch: "" }, { id: "sala-search" });
nodes["sala-search"] = salaSearch;
const venueEmpty = makeElement("p", {}, { id: "venue-empty" });
venueEmpty.hidden = true;
nodes["venue-empty"] = venueEmpty;
const salaOptions = [
  makeElement("button", { venue: "club-tri", search: "club tri", label: "Club TRI" }),
  makeElement("button", { venue: "bendu", search: "bendu", label: "Bendu" }),
];
documentStub.queries[".sala-option[data-venue]"] = salaOptions;

/* S4/L6: the «Tipo» picker shares the sala option look but not its dataset:
   one option per show type present in the agenda. The music-only catalog
   omits it entirely, so the no-type fixture checks app.js tolerates absence. */
let typeLabel = null;
let typeTrigger = null;
let typePop = null;
let typeOptions = [];
if (flags.indexOf("no-type") === -1) {
  typeLabel = makeElement("span");
  typeLabel.textContent = "Tipo: todos";
  typeTrigger = makeElement("button", {}, {
    id: "type-trigger",
    "aria-controls": "type-pop",
    "aria-expanded": "false",
    "aria-pressed": "false",
  });
  typeTrigger.key = "type-trigger";
  typeTrigger.appendChild(typeLabel);
  nodes["type-trigger"] = typeTrigger;
  nodes["type-label"] = typeLabel;
  typePop = makeElement("div", {}, { id: "type-pop" });
  typePop.hidden = true;
  nodes["type-pop"] = typePop;
  typeOptions = [
    makeElement("button", { type: "musica", label: "Música" }),
    makeElement("button", { type: "teatro", label: "Teatro" }),
  ];
  documentStub.queries[".sala-option[data-type]"] = typeOptions;
}

/* S4: the intro shortcuts land on the agenda already filtered. */
const shortcutWeekend = makeElement("a", { shortcut: "weekend" }, { href: "#agenda" });
const shortcutNext = makeElement("a", { shortcut: "next-weekend" }, { href: "#agenda" });
const shortcutFree = makeElement("a", { shortcut: "free" }, { href: "#agenda" });
documentStub.queries["[data-shortcut]"] = [shortcutWeekend, shortcutNext, shortcutFree];

/* S5: the phone's Filtros button and the bottom sheet behind it. */
const mobileFilters = makeElement("button", {}, {
  id: "mobile-filters",
  "aria-controls": "filter-sheet",
  "aria-expanded": "false",
});
mobileFilters.key = "mobile-filters";
nodes["mobile-filters"] = mobileFilters;
const mobileBadge = makeElement("span");
mobileBadge.hidden = true;
nodes["mobile-filter-count"] = mobileBadge;
const sheet = makeElement("div", {}, { id: "filter-sheet", role: "dialog" });
sheet.hidden = true;
nodes["filter-sheet"] = sheet;
const sheetScrim = makeElement("div", {}, { id: "filter-sheet-scrim" });
sheetScrim.hidden = true;
nodes["filter-sheet-scrim"] = sheetScrim;
const sheetFree = makeElement("button", {}, { id: "sheet-free" });
nodes["sheet-free"] = sheetFree;
const sheetTicket = makeElement("button", {}, { id: "sheet-ticket" });
nodes["sheet-ticket"] = sheetTicket;
const sheetSala = makeElement("select", {}, { id: "sheet-sala" });
nodes["sheet-sala"] = sheetSala;
let sheetType = null;
if (flags.indexOf("no-type") === -1) {
  sheetType = makeElement("select", {}, { id: "sheet-type" });
  nodes["sheet-type"] = sheetType;
}
const sheetApply = makeElement("button", {}, { id: "sheet-apply" });
sheetApply.textContent = "Ver 3 eventos";
nodes["sheet-apply"] = sheetApply;
const sheetClear = makeElement("button", { clearFilters: "" }, { id: "sheet-clear" });
nodes["sheet-clear"] = sheetClear;
documentStub.queries["[data-clear-filters]"] = [clearButton, emptyClear, sheetClear];

/* The sections that used to step aside: they must stay in the flow. */
const featuredSection = makeElement("section", {}, { "data-featured": "1" });
const railsSection = makeElement("div", {}, { id: "rails" });
nodes["rails"] = railsSection;

/* One rail with its track and arrows. Hidden sections measure 0px wide, so
   the steps below can emulate a resize while the rails are display:none. */
const railPrev = makeElement("button", {}, { "data-dir": "prev" });
const railNext = makeElement("button", {}, { "data-dir": "next" });
let railTrack = null;
if (flags.indexOf("rails") !== -1) {
  const rail = makeElement("section", { rail: "" }, { id: "r-grandes" });
  railTrack = makeElement("div", {}, {});
  railTrack.clientWidth = 300;
  railTrack.scrollWidth = 1200;
  railTrack.scrollLeft = 0;
  railTrack.scrollBy = function () {};
  rail.queries[".rail__list"] = [railTrack];
  rail.queries['[data-dir="prev"]'] = [railPrev];
  rail.queries['[data-dir="next"]'] = [railNext];
  documentStub.queries["[data-rail]"] = [rail];
}

/* Hero carousel: two slides, dots and the hidden live status. */
let featuredStatus = null;
let featuredPageCount = null;
if (flags.indexOf("carousel") !== -1) {
  const slides = [
    makeElement("article", { slide: "", title: "Uno" }),
    makeElement("article", { slide: "", title: "Dos" }),
  ];
  documentStub.queries["[data-slide]"] = slides;
  documentStub.queries["[data-slide-to]"] = [
    makeElement("button", { slideTo: "0" }),
    makeElement("button", { slideTo: "1" }),
  ];
  documentStub.queries[".featured .dots"] = [makeElement("div", {}, {})];
  featuredPageCount = makeElement("p", {}, { id: "featured-page-count" });
  nodes["featured-page-count"] = featuredPageCount;
  featuredStatus = makeElement("p", {}, { id: "featured-status" });
  nodes["featured-status"] = featuredStatus;
  nodes["featured-prev"] = makeElement("button", {}, { id: "featured-prev" });
  nodes["featured-next"] = makeElement("button", {}, { id: "featured-next" });
}

/* S3: image-error fallback. Every fixture pairs the <img> the generator
   emits with the card that holds its data-title. */
const thumbFixtures = {};
if (flags.indexOf("thumbs") !== -1) {
  function thumbFixture(key, cardTag, cardDataset, holderClass, complete) {
    const card = makeElement(cardTag, cardDataset);
    const holder = makeElement("div", {}, {});
    if (holderClass) holder.classList.add(holderClass);
    const image = makeElement("img", {}, {});
    /* One image already failed before the script ran: the init path. */
    image.complete = Boolean(complete);
    image.naturalWidth = 0;
    image.closest = function () { return card; };
    holder.appendChild(image);
    thumbFixtures[key] = { card: card, holder: holder, image: image };
  }
  thumbFixture("rail", "article", { railCard: "", id: "koino-yokan", title: "Koino Yokan en Club TRI", thumbVariant: "2" }, "rail-card__poster");
  thumbFixture("row", "article", { row: "", id: "luciano-pereyra", title: "Luciano Pereyra Tour Te Sigo Amando", thumbVariant: "1" }, null);
  thumbFixture("hero", "article", { feature: "1", title: "Noche de Jazz en el Colón", thumbVariant: "3" }, "feature__poster");
  thumbFixture("prerow", "article", { row: "", id: "sin-afiche", title: "Coro Mardelcanto", thumbVariant: "0" }, null, true);
  documentStub.queries["[data-thumb]"] = Object.keys(thumbFixtures).map(function (key) {
    return thumbFixtures[key].image;
  });
}

/* "Ver todos" links: each carries the agenda state it stands for. */
const railFreeLink = makeElement("a", { railAll: "", railFree: "1" }, { href: "#agenda" });
const railVenueLink = makeElement("a", { railAll: "", railVenue: "club-tri" }, { href: "#agenda" });
const railDayLink = makeElement("a", { railAll: "", railView: "2026-11-22" }, { href: "#agenda" });
const railMissingLink = makeElement("a", { railAll: "", railView: "2026-11-25" }, { href: "#agenda" });
const railFromLink = makeElement("a", { railAll: "", railView: "from:2026-11-21", railTicket: "1" }, { href: "#agenda" });
const railBigLink = makeElement("a", { railAll: "", railView: "from:2026-11-26", railBig: "1" }, { href: "#agenda" });
documentStub.queries["[data-rail-all]"] = [railFreeLink, railVenueLink, railDayLink, railMissingLink, railFromLink, railBigLink];

/* The header's Grandes anchor is a plain link: nothing hides a rail. */

/* Day nav: the page marks the weekend tab active when the snapshot has a weekend. */
const badges = {};
const DAY_LABELS = {
  weekend: "Este finde",
  "2026-11-21": "Sábado 21",
  "2026-11-22": "Domingo 22",
  "next-weekend": "Próximo finde",
  all: "Toda la agenda",
};
const dayButtons = ["weekend", "2026-11-21", "2026-11-22", "next-weekend", "all"].map(function (view) {
  const button = makeElement("button", { view: view }, { "data-view": view });
  button.dataset.label = DAY_LABELS[view];
  if (view === "weekend") button.classList.add("is-on");
  const badge = makeElement("i");
  button.appendChild(badge);
  button.queries["i"] = [badge];
  badges[view] = badge;
  return button;
});

const rowByKey = {};
const groupByDate = {};
const labels = {};
const groups = FIXTURE_ROWS.map(function (entry) {
  const row = makeElement("article", entry.dataset);
  rowByKey[entry.key] = row;
  const group = makeElement("section", { date: entry.dataset.date, inWeekend: entry.dataset.inWeekend });
  const label = makeElement("span");
  labels[entry.dataset.date] = label;
  group.appendChild(label);
  group.queries[".daygroup__count"] = [label];
  group.appendChild(row);
  group.queries["[data-row]"] = [row];
  groupByDate[entry.dataset.date] = group;
  return group;
});

documentStub.queries["[data-row]"] = FIXTURE_ROWS.map(function (entry) { return rowByKey[entry.key]; });
documentStub.queries[".daygroup"] = groups;
documentStub.queries["[data-view]"] = dayButtons;

const store = {};
const localStorageStub = {
  getItem: function (key) { return Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null; },
  setItem: function (key, value) { store[key] = String(value); },
};
const windowStub = { open: function () {} };
windowStub.listeners = {};
windowStub.addEventListener = function (type, handler) {
  (windowStub.listeners[type] = windowStub.listeners[type] || []).push(handler);
};

/* The reduced-motion flag drives the scroll behavior the page asks for; the
   width query stays false so the desktop controls are the ones under test. */
if (flags.indexOf("reduce") !== -1) {
  windowStub.matchMedia = function (query) {
    return { matches: query.indexOf("max-width") === -1, addEventListener: function () {} };
  };
}

if (flags.indexOf("with-filter") !== -1) {
  const context = { console: console };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(filterPath, "utf8"), context, { filename: filterPath });
  windowStub.CarteleraFilter = context.CarteleraFilter;
}

const sandbox = {
  console: console,
  document: documentStub,
  window: windowStub,
  localStorage: localStorageStub,
  location: { href: "https://carteleramdp.com.ar/" },
};
vm.createContext(sandbox);

let initError = null;
try {
  vm.runInContext(fs.readFileSync(appPath, "utf8"), sandbox, { filename: appPath });
} catch (error) {
  initError = String(error && error.message ? error.message : error);
}

function clickTarget(name) {
  if (name === "ticket") return ticketButton;
  if (name === "free") return freeButton;
  if (name === "rail-free") return railFreeLink;
  if (name === "rail-venue") return railVenueLink;
  if (name === "rail-day") return railDayLink;
  if (name === "rail-missing") return railMissingLink;
  if (name === "rail-from") return railFromLink;
  if (name === "rail-big") return railBigLink;
  if (name === "clear") return clearButton;
  if (name === "month-trigger") return monthTrigger;
  if (name === "month-2026-11") return monthOptions[0];
  if (name === "month-2026-12") return monthOptions[1];
  if (name === "sala-trigger") return salaTrigger;
  if (name === "sala-link") return salaLink;
  if (name === "sala-club-tri") return salaOptions[0];
  if (name === "sala-bendu") return salaOptions[1];
  if (name === "type-trigger") return typeTrigger;
  if (name === "type-musica") return typeOptions[0];
  if (name === "type-teatro") return typeOptions[1];
  if (name === "shortcut-weekend") return shortcutWeekend;
  if (name === "shortcut-next") return shortcutNext;
  if (name === "shortcut-free") return shortcutFree;
  if (name === "mobile-filters") return mobileFilters;
  if (name === "sheet-free") return sheetFree;
  if (name === "sheet-ticket") return sheetTicket;
  if (name === "sheet-apply") return sheetApply;
  if (name === "sheet-clear") return sheetClear;
  if (name === "featured-next") return nodes["featured-next"];
  if (name === "featured-prev") return nodes["featured-prev"];
  return dayButtons.filter(function (button) { return button.dataset.view === name; })[0] || null;
}

function fire(element, type, extra) {
  (element.listeners[type] || []).forEach(function (handler) {
    handler(Object.assign({ target: element }, extra || {}));
  });
}

function runStep(step) {
  let error = null;
  let prevented = false;
  try {
    if (typeof step === "string") {
      const element = clickTarget(step);
      (element.listeners.click || []).forEach(function (handler) {
        handler({ target: element, preventDefault: function () { prevented = true; } });
      });
    } else if (step.action === "click-bubble") {
      /* A real click bubbles from the target up to the document unless a
         handler stops it; the document listener is the popovers' click-away. */
      const element = clickTarget(step.target);
      let stopped = false;
      const event = {
        target: element,
        preventDefault: function () { prevented = true; },
        stopPropagation: function () { stopped = true; },
      };
      (element.listeners.click || []).forEach(function (handler) { handler(event); });
      if (!stopped) {
        (documentStub.listeners.click || []).forEach(function (handler) { handler(event); });
      }
    } else if (step.action === "bar-height") {
      agendaBar.offsetHeight = step.value;
    } else if (step.action === "search") {
      searchInput.value = step.value;
      fire(searchInput, "input");
    } else if (step.action === "search-change") {
      searchInput.value = step.value;
      fire(searchInput, "input");
      fire(searchInput, "change");
    } else if (step.action === "agenda-search") {
      agendaSearch.value = step.value;
      fire(agendaSearch, "input");
    } else if (step.action === "sala-search") {
      salaSearch.value = step.value;
      fire(salaSearch, "input");
    } else if (step.action === "sheet-venue") {
      sheetSala.value = step.value;
      fire(sheetSala, "change");
    } else if (step.action === "sheet-type") {
      sheetType.value = step.value;
      fire(sheetType, "change");
    } else if (step.action === "key") {
      (documentStub.listeners.keydown || []).forEach(function (handler) {
        handler({ key: step.key, target: {} });
      });
    } else if (step.action === "resize") {
      (windowStub.listeners.resize || []).forEach(function (handler) { handler({}); });
    } else if (step.action === "track-hidden") {
      railTrack.clientWidth = 0;
      railTrack.scrollWidth = 0;
    } else if (step.action === "track-wider") {
      railTrack.clientWidth = 300;
      railTrack.scrollWidth = 2000;
    } else if (step.action === "scroll-to") {
      railTrack.scrollLeft = step.value;
      (railTrack.listeners.scroll || []).forEach(function (handler) { handler({}); });
    } else if (step.action === "img-error") {
      fire(thumbFixtures[step.target].image, "error");
    }
  } catch (caught) {
    error = String(caught && caught.message ? caught.message : caught);
  }
  return { action: typeof step === "string" ? step : step.action, error: error, prevented: prevented };
}

const clickResults = steps.map(runStep);

function hiddenMap(source) {
  const out = {};
  Object.keys(source).forEach(function (key) { out[key] = source[key].hidden; });
  return out;
}

function textMap(source) {
  const out = {};
  Object.keys(source).forEach(function (key) { out[key] = source[key].textContent; });
  return out;
}

process.stdout.write(JSON.stringify({
  init_error: initError,
  count: countLabel.textContent,
  summary: summaryLabel.textContent,
  clear_hidden: clearButton.hidden,
  badges: textMap(badges),
  labels: textMap(labels),
  rows_hidden: hiddenMap(rowByKey),
  groups_hidden: hiddenMap(groupByDate),
  sections_hidden: { featured: featuredSection.hidden, rails: railsSection.hidden },
  bar_height: rootStyle["--agenda-bar-h"] || null,
  empty_hidden: emptyState.hidden,
  search_query: searchInput.value,
  agenda_search_query: agendaSearch.value,
  month: {
    label: monthLabel.textContent,
    pressed: monthTrigger.attributes["aria-pressed"],
    expanded: monthTrigger.attributes["aria-expanded"],
    hidden: monthPop.hidden,
    options: monthOptions.map(function (option) { return option.attributes["aria-pressed"]; }),
    counts: monthOptions.map(function (option) { return option.queries["em"][0].textContent; }),
  },
  sala: {
    label: salaLabel.textContent,
    pressed: salaTrigger.attributes["aria-pressed"],
    expanded: salaTrigger.attributes["aria-expanded"],
    hidden: salaPop.hidden,
    search: salaSearch.value,
    options_hidden: salaOptions.map(function (option) { return option.hidden; }),
    empty_hidden: venueEmpty.hidden,
  },
  type: typeTrigger ? {
    label: typeLabel.textContent,
    pressed: typeTrigger.attributes["aria-pressed"],
    expanded: typeTrigger.attributes["aria-expanded"],
    hidden: typePop.hidden,
    options: typeOptions.map(function (option) { return option.attributes["aria-pressed"]; }),
  } : null,
  sheet: {
    hidden: sheet.hidden,
    scrim_hidden: sheetScrim.hidden,
    expanded: mobileFilters.attributes["aria-expanded"],
    badge: mobileBadge.textContent,
    badge_hidden: mobileBadge.hidden,
    apply: sheetApply.textContent,
    free_pressed: sheetFree.attributes["aria-pressed"],
    ticket_pressed: sheetTicket.attributes["aria-pressed"],
    venue: sheetSala.value,
    type: sheetType ? sheetType.value : null,
  },
  scrolls: scrolls,
  focused: focused,
  status: featuredStatus ? featuredStatus.textContent : null,
  page_count: featuredPageCount ? featuredPageCount.textContent : null,
  arrows: { prev: railPrev.disabled, next: railNext.disabled },
  thumbs: thumbState(),
  clicks: clickResults,
}));

function thumbState() {
  const out = {};
  Object.keys(thumbFixtures).forEach(function (key) {
    const fixture = thumbFixtures[key];
    out[key] = {
      holder_classes: fixture.holder.classList.list(),
      aria_hidden: fixture.holder.getAttribute("aria-hidden"),
      children: fixture.holder.children.map(function (child) {
        return {
          tag: child.tagName,
          classes: child.classList.list(),
          aria_hidden: child.getAttribute("aria-hidden"),
          text: child.textContent,
          children: child.children.map(function (grandchild) {
            return { tag: grandchild.tagName, text: grandchild.textContent };
          }),
        };
      }),
      image_attached: fixture.image.parentElement === fixture.holder,
    };
  });
  return out;
}
"""


def run_app(with_filter, clicks=(), big=False, rails=False, carousel=False, reduce_motion=False, thumbs=False, no_type=False):
    """Run `app.js` under Node; return the page state it leaves behind.

    `clicks` holds click targets or step dicts (search, agenda-search,
    search-change, sala-search, sheet-venue, key, resize, track-hidden,
    track-wider, scroll-to); the flags append the fixtures a suite needs.
    """
    mode = "with-filter" if with_filter else "without-filter"
    for flag, enabled in (
        ("big", big),
        ("rails", rails),
        ("carousel", carousel),
        ("reduce", reduce_motion),
        ("thumbs", thumbs),
        ("no-type", no_type),
    ):
        if enabled:
            mode += "+" + flag
    result = subprocess.run(
        [
            NODE,
            "-e",
            APP_DRIVER,
            str(FILTER_JS),
            str(APP_JS),
            mode,
            json.dumps(list(clicks)),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


class TestPageWithTheFilterModule:
    """The normal deploy: filter.js loads first and the page filters as before."""

    def test_init_renders_the_default_weekend_view(self):
        page = run_app(with_filter=True)
        assert page["init_error"] is None
        assert page["count"] == "2 eventos"
        assert page["summary"] == "Este finde"
        assert page["badges"]["weekend"] == "2"
        assert page["badges"]["all"] == "3"
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["groups_hidden"]["2026-11-25"] is True
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["clear_hidden"] is True
        assert page["month"] == {
            "label": "Mes",
            "pressed": "false",
            "expanded": "false",
            "hidden": True,
            "options": ["false", "false"],
            "counts": ["3", "0"],
        }
        assert page["sala"]["label"] == "Sala: todas"
        assert page["sala"]["pressed"] == "false"
        assert page["sala"]["hidden"] is True
        assert page["sheet"]["hidden"] is True

    def test_the_ticket_toggle_keeps_only_the_ticketed_row(self):
        page = run_app(with_filter=True, clicks=["ticket"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["count"] == "1 evento"
        assert page["summary"] == "Este finde · Con entrada online"

    def test_a_filter_never_hides_the_hero_or_the_rails(self):
        # S2: gratis, online, sala and search only narrow the agenda; the
        # featured hero and the intent rails stay exactly where they are.
        page = run_app(with_filter=True, clicks=["free"])
        assert page["init_error"] is None
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["summary"] == "Este finde · Gratis"

    def test_turning_the_filter_off_brings_the_rows_back(self):
        page = run_app(with_filter=True, clicks=["free", "free"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["count"] == "2 eventos"

    def test_a_day_tab_scrolls_back_to_the_agenda_start(self):
        page = run_app(with_filter=True, clicks=["2026-11-21"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["count"] == "1 evento"
        assert page["summary"] == "Sábado 21"
        assert page["scrolls"] == [{"behavior": "smooth", "block": "start"}]

    def test_the_scroll_respects_prefers_reduced_motion(self):
        page = run_app(with_filter=True, reduce_motion=True, clicks=["free"])
        assert page["init_error"] is None
        assert page["scrolls"][-1]["behavior"] == "auto"

    def test_ver_todos_gratis_applies_the_free_filter(self):
        page = run_app(with_filter=True, clicks=["rail-free"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert page["count"] == "1 evento"
        # The chip agrees with the rail and the sections stay in place.
        assert page["badges"]["all"] == "1"
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["scrolls"][-1] == {"behavior": "smooth", "block": "start"}

    def test_ver_todos_por_sala_selects_that_venue(self):
        page = run_app(with_filter=True, clicks=["rail-venue"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_ver_todos_a_day_scrolls_into_an_existing_day_tab(self):
        page = run_app(with_filter=True, clicks=["rail-day"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["groups_hidden"] == {
            "2026-11-21": True,
            "2026-11-22": False,
            "2026-11-25": True,
        }
        assert page["count"] == "1 evento"
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_ver_todos_a_day_without_a_tab_shows_only_that_day(self):
        page = run_app(with_filter=True, clicks=["rail-missing"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["groups_hidden"] == {
            "2026-11-21": True,
            "2026-11-22": True,
            "2026-11-25": False,
        }

    @pytest.mark.parametrize("day", ["2026-11-21", "2026-11-22", "2026-11-25"])
    def test_ver_todos_gratis_ignores_an_earlier_day_tab(self, day):
        alone = run_app(with_filter=True, clicks=["rail-free"])
        after_tab = run_app(with_filter=True, clicks=[day, "rail-free"])
        assert after_tab["rows_hidden"] == alone["rows_hidden"]
        assert after_tab["count"] == alone["count"]

    @pytest.mark.parametrize("day", ["2026-11-21", "2026-11-22", "2026-11-25"])
    def test_ver_todos_por_sala_ignores_an_earlier_day_tab(self, day):
        alone = run_app(with_filter=True, clicks=["rail-venue"])
        after_tab = run_app(with_filter=True, clicks=[day, "rail-venue"])
        assert after_tab["rows_hidden"] == alone["rows_hidden"]

    def test_ver_todos_gratis_replaces_an_earlier_venue(self):
        page = run_app(with_filter=True, clicks=["rail-venue", "rail-free"])
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}

    def test_ver_todos_with_a_ticket_condition_hides_unticketed_rows(self):
        page = run_app(with_filter=True, clicks=["2026-11-22", "rail-from"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        # The earlier day tab no longer narrows it, and only ticketed rows stay.
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["count"] == "1 evento"


class TestAgendaFilterControls:
    """T2 (S2-S6): the sticky bar's month/sala dropdowns, the intro
    shortcuts, the phone sheet and the shared search."""

    def test_the_month_menu_filters_and_closes_itself(self):
        page = run_app(with_filter=True, clicks=["month-trigger", "month-2026-11"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["month"]["label"] == "Noviembre"
        assert page["month"]["pressed"] == "true"
        assert page["month"]["expanded"] == "false"
        assert page["month"]["hidden"] is True
        assert page["month"]["options"] == ["true", "false"]
        assert page["summary"] == "Noviembre"
        assert page["count"] == "3 eventos"
        assert page["scrolls"][-1] == {"behavior": "smooth", "block": "start"}

    def test_month_counts_follow_the_active_filters(self):
        # The month menu reports the same filtered totals as the day tabs.
        page = run_app(with_filter=True)
        assert page["month"]["counts"] == ["3", "0"]
        filtered = run_app(with_filter=True, clicks=["free"])
        assert [click["error"] for click in filtered["clicks"]] == [None]
        assert filtered["month"]["counts"] == ["1", "0"]
        assert filtered["badges"]["all"] == "1"

    def test_the_header_salas_link_opens_the_sala_picker(self):
        # The click bubbles to the document; the click-away must not close
        # the picker that the same click just opened.
        page = run_app(with_filter=True, clicks=[{"action": "click-bubble", "target": "sala-link"}])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["sala"]["hidden"] is False
        assert page["sala"]["expanded"] == "true"
        assert page["month"]["hidden"] is True

    def test_a_bubbling_click_elsewhere_still_closes_the_picker(self):
        page = run_app(
            with_filter=True,
            clicks=[{"action": "click-bubble", "target": "sala-trigger"}, {"action": "click-bubble", "target": "free"}],
        )
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["sala"]["hidden"] is True
        assert page["sala"]["expanded"] == "false"

    def test_choosing_a_sala_returns_focus_to_its_trigger(self):
        page = run_app(with_filter=True, clicks=["sala-trigger", "sala-club-tri"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["sala"]["hidden"] is True
        assert page["focused"][-1] == "sala-trigger"

    def test_choosing_a_month_returns_focus_to_its_trigger(self):
        page = run_app(with_filter=True, clicks=["month-trigger", "month-2026-11"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["month"]["hidden"] is True
        assert page["focused"][-1] == "month-trigger"

    def test_a_resize_republishes_the_bar_height(self):
        # Crossing the mobile breakpoint changes the bar's height; the sticky
        # day heads read it from --agenda-bar-h.
        page = run_app(with_filter=True)
        assert page["bar_height"] == "108px"
        resized = run_app(with_filter=True, clicks=[{"action": "bar-height", "value": 137}, {"action": "resize"}])
        assert [click["error"] for click in resized["clicks"]] == [None, None]
        assert resized["bar_height"] == "137px"

    def test_the_month_trigger_opens_and_closes_the_menu(self):
        page = run_app(with_filter=True, clicks=["month-trigger"])
        assert page["month"]["hidden"] is False
        assert page["month"]["expanded"] == "true"
        closed = run_app(with_filter=True, clicks=["month-trigger", "month-trigger"])
        assert closed["month"]["hidden"] is True
        assert closed["month"]["expanded"] == "false"

    def test_escape_closes_the_month_menu_and_returns_focus(self):
        page = run_app(with_filter=True, clicks=["month-trigger", {"action": "key", "key": "Escape"}])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["month"]["hidden"] is True
        assert page["month"]["expanded"] == "false"
        assert page["focused"][-1] == "month-trigger"

    def test_the_sala_picker_searches_the_list(self):
        page = run_app(
            with_filter=True,
            clicks=["sala-trigger", {"action": "sala-search", "value": "ben"}],
        )
        assert page["init_error"] is None
        assert page["sala"]["hidden"] is False
        assert page["sala"]["expanded"] == "true"
        assert page["sala"]["options_hidden"] == [True, False]
        assert page["sala"]["empty_hidden"] is True
        assert "sala-search" in page["focused"]

    def test_an_unknown_sala_search_shows_the_empty_message(self):
        page = run_app(
            with_filter=True,
            clicks=["sala-trigger", {"action": "sala-search", "value": "zzz"}],
        )
        assert page["sala"]["options_hidden"] == [True, True]
        assert page["sala"]["empty_hidden"] is False

    def test_choosing_a_sala_shows_it_on_the_trigger_and_filters(self):
        page = run_app(with_filter=True, clicks=["sala-trigger", "sala-bendu"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["sala"]["label"] == "Sala: Bendu"
        assert page["sala"]["pressed"] == "true"
        assert page["sala"]["hidden"] is True
        # The weekend has no Bendu show, so the auto-switch lands on Todo.
        assert page["summary"] == "Toda la agenda · Bendu"
        assert page["rows_hidden"] == {"ticket": True, "free": True, "plain": False}
        assert page["scrolls"][-1] == {"behavior": "smooth", "block": "start"}

    def test_the_intro_shortcuts_apply_their_filter_and_scroll(self):
        free = run_app(with_filter=True, clicks=["shortcut-free"])
        assert [click["error"] for click in free["clicks"]] == [None]
        assert free["clicks"][0]["prevented"] is True
        assert free["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert free["summary"] == "Toda la agenda · Gratis"
        assert free["scrolls"][-1] == {"behavior": "smooth", "block": "start"}
        weekend = run_app(with_filter=True, clicks=["shortcut-free", "shortcut-weekend"])
        assert weekend["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert weekend["summary"] == "Este finde"
        assert weekend["count"] == "2 eventos"

    def test_the_phone_sheet_filters_and_confirms_with_the_count(self):
        opened = run_app(with_filter=True, clicks=["mobile-filters"])
        assert opened["init_error"] is None
        assert opened["sheet"]["hidden"] is False
        assert opened["sheet"]["scrim_hidden"] is False
        assert opened["sheet"]["expanded"] == "true"
        assert opened["scrolls"] == []

        filtered = run_app(with_filter=True, clicks=["mobile-filters", "sheet-free"])
        assert filtered["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        # The sheet stays open: the visitor confirms when the count is right.
        assert filtered["sheet"]["hidden"] is False
        assert filtered["sheet"]["free_pressed"] == "true"
        assert filtered["sheet"]["badge"] == "1"
        assert filtered["sheet"]["badge_hidden"] is False
        assert filtered["sheet"]["apply"] == "Ver 1 evento"
        assert filtered["scrolls"] == []

        applied = run_app(with_filter=True, clicks=["mobile-filters", "sheet-free", "sheet-apply"])
        assert applied["sheet"]["hidden"] is True
        assert applied["sheet"]["scrim_hidden"] is True
        assert applied["sheet"]["expanded"] == "false"
        assert applied["scrolls"][-1] == {"behavior": "smooth", "block": "start"}

    def test_the_phone_sheet_keeps_every_filter_in_sync(self):
        page = run_app(
            with_filter=True,
            clicks=["mobile-filters", "sheet-ticket", {"action": "sheet-venue", "value": "club-tri"}],
        )
        assert page["sheet"]["ticket_pressed"] == "true"
        assert page["sheet"]["badge"] == "2"
        assert page["sala"]["label"] == "Sala: Club TRI"
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}

    def test_escape_closes_the_phone_sheet_and_returns_focus(self):
        page = run_app(with_filter=True, clicks=["mobile-filters", {"action": "key", "key": "Escape"}])
        assert page["sheet"]["hidden"] is True
        assert page["sheet"]["scrim_hidden"] is True
        assert page["sheet"]["expanded"] == "false"
        assert page["focused"][-1] == "mobile-filters"

    def test_the_header_and_agenda_search_share_the_query(self):
        page = run_app(with_filter=True, clicks=[{"action": "agenda-search", "value": "coro"}])
        assert page["agenda_search_query"] == "coro"
        assert page["search_query"] == "coro"
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert page["count"] == "1 evento"
        # The first character is an applied control: it lands on the agenda.
        assert page["scrolls"] == [{"behavior": "smooth", "block": "start"}]
        # More typing narrows in place instead of replaying the jump.
        typed = run_app(
            with_filter=True,
            clicks=[
                {"action": "agenda-search", "value": "c"},
                {"action": "agenda-search", "value": "co"},
                {"action": "agenda-search", "value": "coro"},
            ],
        )
        assert len(typed["scrolls"]) == 1
        confirmed = run_app(with_filter=True, clicks=[{"action": "search-change", "value": "coro"}])
        assert confirmed["agenda_search_query"] == "coro"
        # Confirming (Enter or blur) is always worth a jump.
        assert confirmed["scrolls"][-1] == {"behavior": "smooth", "block": "start"}

    def test_clear_filters_resets_the_controls_and_the_count(self):
        page = run_app(with_filter=True, clicks=["free", "clear"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["count"] == "2 eventos"
        assert page["summary"] == "Este finde"
        assert page["clear_hidden"] is True
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}

    def test_clear_filters_appears_as_soon_as_a_day_tab_changes(self):
        page = run_app(with_filter=True, clicks=["2026-11-21"])
        assert page["clear_hidden"] is False


class TestPageWithoutTypeControls:
    """S2: a music-only catalog omits the type picker; app.js still runs."""

    def test_init_and_a_filter_work_without_the_type_controls(self):
        page = run_app(with_filter=True, no_type=True)
        assert page["init_error"] is None
        assert page["type"] is None
        assert page["sheet"]["type"] is None
        assert page["count"] == "2 eventos"
        clicked = run_app(with_filter=True, no_type=True, clicks=["free"])
        assert clicked["clicks"][0]["error"] is None
        assert clicked["rows_hidden"] == {"ticket": True, "free": False, "plain": True}


class TestTypeFilterControls:
    """S4/L6: the «Tipo» picker narrows the agenda, in the bar and the sheet."""

    def test_choosing_a_type_filters_the_agenda_and_labels_the_trigger(self):
        page = run_app(with_filter=True, clicks=["type-trigger", "type-musica"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["type"] == {
            "label": "Tipo: Música",
            "pressed": "true",
            "expanded": "false",
            "hidden": True,
            "options": ["true", "false"],
        }
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["count"] == "1 evento"
        assert page["summary"] == "Este finde · Música"
        assert page["scrolls"][-1] == {"behavior": "smooth", "block": "start"}
        assert page["focused"][-1] == "type-trigger"

    def test_a_row_without_a_type_is_hidden_when_a_type_is_set(self):
        page = run_app(with_filter=True, clicks=["type-teatro"])
        assert page["init_error"] is None
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}

    def test_choosing_the_same_type_again_clears_it(self):
        page = run_app(with_filter=True, clicks=["type-musica", "type-musica"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["type"]["label"] == "Tipo: todos"
        assert page["type"]["pressed"] == "false"
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}

    def test_clear_filters_resets_the_type(self):
        page = run_app(with_filter=True, clicks=["type-musica", "clear"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["type"]["label"] == "Tipo: todos"
        assert page["type"]["options"] == ["false", "false"]
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["count"] == "2 eventos"

    def test_the_phone_sheet_select_syncs_the_type(self):
        page = run_app(
            with_filter=True,
            clicks=["mobile-filters", {"action": "sheet-type", "value": "musica"}],
        )
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["type"]["label"] == "Tipo: Música"
        assert page["sheet"]["type"] == "musica"
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["sheet"]["badge"] == "1"
        assert page["sheet"]["badge_hidden"] is False
        assert page["sheet"]["hidden"] is False

    def test_a_type_and_a_sala_filter_together(self):
        # PRESERVE: choosing a sala still filters by venue with the type on.
        page = run_app(
            with_filter=True, clicks=["type-musica", "sala-trigger", "sala-club-tri"]
        )
        assert all(click["error"] is None for click in page["clicks"])
        assert page["type"]["label"] == "Tipo: Música"
        assert page["sala"]["label"] == "Sala: Club TRI"
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["summary"] == "Este finde · Música · Club TRI"

    def test_ver_todos_gratis_replaces_an_earlier_type(self):
        page = run_app(with_filter=True, clicks=["type-musica", "rail-free"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["type"]["label"] == "Tipo: todos"
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert page["summary"] == "Toda la agenda · Gratis"


class TestBigFilteredAgenda:
    """S5: "Ver todos" of Grandes must show exactly what the rail shows.

    The rail lists big shows; the agenda row now publishes its big flag, so
    the link can ask for that condition and leave nothing out.
    """

    def test_ver_todos_grandes_shows_only_big_rows_from_its_date(self):
        page = run_app(with_filter=True, big=True, clicks=["rail-big"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {
            "ticket": True,
            "free": True,
            "plain": True,
            "big": False,
            "late": True,
        }
        assert page["count"] == "1 evento"
        assert page["summary"] == "Desde el 26/11 · Grandes shows"
        # Like the flyer condition it replaces, it is not a visible chip.
        assert page["sheet"]["badge_hidden"] is True
        assert page["clear_hidden"] is False
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_clearing_the_filters_brings_every_row_back(self):
        filtered = run_app(with_filter=True, big=True, clicks=["rail-big"])
        assert filtered["rows_hidden"]["late"] is True
        page = run_app(with_filter=True, big=True, clicks=["rail-big", "clear"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["rows_hidden"] == {
            "ticket": False,
            "free": False,
            "plain": False,
            "big": False,
            "late": False,
        }
        # Limpiar filtros returns to the page's default view (the weekend).
        assert page["groups_hidden"]["2026-11-25"] is True
        assert page["count"] == "2 eventos"
        assert page["summary"] == "Este finde"
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_a_direct_filter_drops_the_big_condition(self):
        # Toggling the ticket chip after "Ver todos" must not leave an
        # invisible big filter behind.
        filtered = run_app(with_filter=True, big=True, clicks=["rail-big"])
        assert filtered["rows_hidden"]["big"] is False
        page = run_app(with_filter=True, big=True, clicks=["rail-big", "ticket"])
        assert page["rows_hidden"] == {
            "ticket": False,
            "free": True,
            "plain": True,
            "big": False,
            "late": False,
        }
        assert page["summary"] == "Desde el 26/11 · Con entrada online"


class TestFeaturedLiveRegion:
    """R2-2: one live region, and no announcement on the initial render."""

    def test_the_initial_render_does_not_announce(self):
        page = run_app(with_filter=True, carousel=True)
        assert page["init_error"] is None
        assert page["status"] == ""
        assert page["page_count"] == "1 / 2"

    def test_a_slide_change_announces_through_the_status(self):
        page = run_app(with_filter=True, carousel=True, clicks=["featured-next"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["status"] == "Destacado 2 de 2: Dos"
        assert page["page_count"] == "2 / 2"


class TestRailArrowsOnAVisibleRail:
    """The rails never leave the flow any more, so the arrows resync on a
    resize against the real track width instead of replaying a hidden one."""

    def test_a_resize_updates_the_arrows_from_the_visible_track(self):
        page = run_app(
            with_filter=True,
            rails=True,
            clicks=[{"action": "resize"}],
        )
        assert page["init_error"] is None
        assert page["arrows"] == {"prev": True, "next": False}

    def test_a_filter_keeps_the_rail_measurable(self):
        # S2: filtering the agenda leaves the rails visible, so their arrows
        # still measure the real scroll width after a resize.
        page = run_app(
            with_filter=True,
            rails=True,
            clicks=["free", {"action": "resize"}],
        )
        assert all(click["error"] is None for click in page["clicks"])
        assert page["arrows"] == {"prev": True, "next": False}
        assert page["sections_hidden"] == {"featured": False, "rails": False}


class TestPageWithoutTheFilterModule:
    """filter.js missing from a deploy (R4-001): the page degrades to no
    client-side filtering instead of throwing on first paint."""

    def test_init_does_not_throw_and_renders_every_row(self):
        page = run_app(with_filter=False)
        assert page["init_error"] is None
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["groups_hidden"] == {
            "2026-11-21": False,
            "2026-11-22": False,
            "2026-11-25": False,
        }
        assert page["labels"] == {
            "2026-11-21": "1 evento",
            "2026-11-22": "1 evento",
            "2026-11-25": "1 evento",
        }
        assert page["count"] == "3 eventos"
        assert page["empty_hidden"] is True

    def test_every_tab_badge_counts_the_rows_it_shows(self):
        page = run_app(with_filter=False)
        assert page["badges"] == {
            "weekend": "3",
            "2026-11-21": "3",
            "2026-11-22": "3",
            "next-weekend": "3",
            "all": "3",
        }

    def test_the_ticket_and_gratis_toggles_do_not_break_the_page(self):
        page = run_app(with_filter=False, clicks=["ticket", "free"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["count"] == "3 eventos"


class TestFallbackTiles:
    """S3: a flyer that fails in the browser becomes the event title.

    The generator renders the same tile for events without a flyer. The
    browser fallback must match it: full title, venue colour bucket, clamped
    by CSS and hidden from the accessibility tree (the title is beside it).
    """

    def test_a_failed_rail_poster_shows_the_title(self):
        page = run_app(
            with_filter=True,
            thumbs=True,
            clicks=[{"action": "img-error", "target": "rail"}],
        )
        assert page["init_error"] is None
        tile = page["thumbs"]["rail"]
        assert "rail-card__poster--type" in tile["holder_classes"]
        assert "t2" in tile["holder_classes"]
        assert tile["aria_hidden"] == "true"
        assert [(child["tag"], child["text"]) for child in tile["children"]] == [
            ("b", "Koino Yokan en Club TRI")
        ]
        assert tile["image_attached"] is False

    def test_a_failed_agenda_thumb_shows_the_title(self):
        page = run_app(
            with_filter=True,
            thumbs=True,
            clicks=[{"action": "img-error", "target": "row"}],
        )
        assert page["init_error"] is None
        tile = page["thumbs"]["row"]
        assert "row__thumb--type" in tile["holder_classes"]
        assert "t1" in tile["holder_classes"]
        assert tile["aria_hidden"] == "true"
        assert [child["text"] for child in tile["children"]] == [
            "Luciano Pereyra Tour Te Sigo Amando"
        ]

    def test_a_failed_hero_poster_shows_the_title_in_a_fallback_block(self):
        page = run_app(
            with_filter=True,
            thumbs=True,
            clicks=[{"action": "img-error", "target": "hero"}],
        )
        assert page["init_error"] is None
        tile = page["thumbs"]["hero"]
        assert [child["classes"] for child in tile["children"]] == [
            ["feature__fallback", "t3"]
        ]
        assert tile["children"][0]["aria_hidden"] == "true"
        assert [
            (child["tag"], child["text"]) for child in tile["children"][0]["children"]
        ] == [("b", "Noche de Jazz en el Colón")]

    def test_an_image_that_already_failed_falls_back_at_init(self):
        page = run_app(with_filter=True, thumbs=True)
        assert page["init_error"] is None
        tile = page["thumbs"]["prerow"]
        assert "row__thumb--type" in tile["holder_classes"]
        assert tile["aria_hidden"] == "true"
        assert [child["text"] for child in tile["children"]] == ["Coro Mardelcanto"]

    def test_a_loaded_flyer_keeps_its_image(self):
        page = run_app(with_filter=True, thumbs=True)
        assert page["init_error"] is None
        for key in ("rail", "row", "hero"):
            tile = page["thumbs"][key]
            assert tile["image_attached"] is True
            assert tile["aria_hidden"] is None
            assert [child["tag"] for child in tile["children"]] == ["img"]
