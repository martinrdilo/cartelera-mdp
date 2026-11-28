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


FLYER_TICKET = {
    "ticket": "1",
    "free": "0",
    "flyer": "1",
    "venue": "club-tri",
    "search": "gran show club tri",
    "date": "2026-12-05",
    "inWeekend": "0",
}
BARE_TICKET = {
    "ticket": "1",
    "free": "0",
    "flyer": "0",
    "venue": "bendu",
    "search": "sin afiche bendu",
    "date": "2026-12-05",
    "inWeekend": "0",
}


class TestFlyerFilter:
    """R3-002: the Verano rail only shows shows that have a flyer, so its
    "Ver todos" asks the agenda for exactly the same thing."""

    def test_a_flyer_condition_keeps_only_rows_with_a_poster(self):
        assert filtered([FLYER_TICKET, BARE_TICKET], flyer=True) == [True, False]

    def test_flyer_and_ticket_together_match_the_rail(self):
        # TICKET predates the flyer flag: no poster attribute means no flyer.
        assert filtered([FLYER_TICKET, BARE_TICKET, TICKET], flyer=True, ticket=True) == [
            True,
            False,
            False,
        ]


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
  element.focus = function () {};
  element.contains = function () { return false; };
  element.closest = function () { return null; };
  element.querySelector = function (selector) {
    const found = element.queries[selector];
    return found && found.length ? found[0] : null;
  };
  element.querySelectorAll = function (selector) { return (element.queries[selector] || []).slice(); };
  return element;
}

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

/* Three rows, one per day group, with the dataset build_site.render_row emits. */
const FIXTURE_ROWS = [
  { key: "ticket", dataset: { row: "", id: "rock-en-el-tri", date: "2026-11-21", inWeekend: "1", free: "0", venue: "club-tri", ticket: "1", flyer: "1", search: "rock en el tri club tri" } },
  { key: "free", dataset: { row: "", id: "coro-mardelcanto", date: "2026-11-22", inWeekend: "1", free: "1", venue: "teatro-colon", ticket: "0", flyer: "0", search: "coro mardelcanto teatro colon" } },
  { key: "plain", dataset: { row: "", id: "dillom-bendu", date: "2026-11-25", inWeekend: "0", free: "0", venue: "bendu", ticket: "0", flyer: "0", search: "dillom bendu" } },
];
const BARE_ROW = { key: "bare", dataset: { row: "", id: "sin-afiche", date: "2026-11-21", inWeekend: "1", free: "0", venue: "bendu", ticket: "1", flyer: "0", search: "sin afiche bendu" } };
/* The flyer suite adds a ticketed show without a poster, the case the Verano
   rail excludes and the plain ticket filter used to keep. */
if (flags.indexOf("flyer") !== -1) FIXTURE_ROWS.push(BARE_ROW);

const documentStub = makeElement("#document");
documentStub.documentElement = makeElement("html", {}, { lang: "es" });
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

const countLabel = makeElement("p", {}, { id: "filter-count" });
nodes["filter-count"] = countLabel;
const emptyState = makeElement("p", {}, { id: "empty-state" });
nodes["empty-state"] = emptyState;
const ticketButton = makeElement("button", {}, { id: "filter-ticket" });
nodes["filter-ticket"] = ticketButton;
const freeButton = makeElement("button", {}, { id: "filter-free" });
nodes["filter-free"] = freeButton;
const clearButton = makeElement("button", {}, { id: "clear-filters" });
nodes["clear-filters"] = clearButton;
const searchInput = makeElement("input", {}, { id: "search" });
nodes["search"] = searchInput;

/* S4/S5: the sections that step aside while a filter or a search is active. */
const featuredSection = makeElement("section", {}, { "data-featured": "1" });
const railsSection = makeElement("div", {}, { id: "rails" });
nodes["rails"] = railsSection;
documentStub.queries["[data-featured]"] = [featuredSection];

/* One rail with its track and arrows. Hidden sections measure 0px wide, so
   the steps below can emulate a resize while the rails are display:none. */
const railPrev = makeElement("button", {}, { "data-dir": "prev" });
const railNext = makeElement("button", {}, { "data-dir": "next" });
let railTrack = null;
if (flags.indexOf("rails") !== -1) {
  const rail = makeElement("section", { rail: "" }, { id: "r-gratis" });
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

/* "Ver todos" links: each carries the agenda state it stands for. */
const railFreeLink = makeElement("a", { railAll: "", railFree: "1" }, { href: "#agenda" });
const railVenueLink = makeElement("a", { railAll: "", railVenue: "club-tri" }, { href: "#agenda" });
const railDayLink = makeElement("a", { railAll: "", railView: "2026-11-22" }, { href: "#agenda" });
const railMissingLink = makeElement("a", { railAll: "", railView: "2026-11-25" }, { href: "#agenda" });
const railFromLink = makeElement("a", { railAll: "", railView: "from:2026-11-21", railTicket: "1" }, { href: "#agenda" });
const railFlyerLink = makeElement("a", { railAll: "", railView: "from:2026-11-21", railTicket: "1", railFlyer: "1" }, { href: "#agenda" });
documentStub.queries["[data-rail-all]"] = [railFreeLink, railVenueLink, railDayLink, railMissingLink, railFromLink, railFlyerLink];

/* The header's Gratis/Verano anchor: a plain anchor that also clears the
   filters hiding the rails, so the jump lands on a visible section. */
const railAnchorLink = makeElement("a", { railLink: "" }, { href: "#r-gratis" });
documentStub.queries["[data-rail-link]"] = [railAnchorLink];

/* Day nav: the page marks the weekend tab active when the snapshot has a weekend. */
const badges = {};
const dayButtons = ["weekend", "2026-11-21", "2026-11-22", "next-weekend", "all"].map(function (view) {
  const button = makeElement("button", { view: view }, { "data-view": view });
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
documentStub.queries[".day"] = dayButtons;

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
  if (name === "rail-flyer") return railFlyerLink;
  if (name === "rail-link") return railAnchorLink;
  if (name === "clear") return clearButton;
  if (name === "featured-next") return nodes["featured-next"];
  if (name === "featured-prev") return nodes["featured-prev"];
  return dayButtons.filter(function (button) { return button.dataset.view === name; })[0] || null;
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
    } else if (step.action === "search") {
      searchInput.value = step.value;
      (searchInput.listeners.input || []).forEach(function (handler) { handler({}); });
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
  badges: textMap(badges),
  labels: textMap(labels),
  rows_hidden: hiddenMap(rowByKey),
  groups_hidden: hiddenMap(groupByDate),
  sections_hidden: { featured: featuredSection.hidden, rails: railsSection.hidden },
  empty_hidden: emptyState.hidden,
  search_query: searchInput.value,
  status: featuredStatus ? featuredStatus.textContent : null,
  page_count: featuredPageCount ? featuredPageCount.textContent : null,
  arrows: { prev: railPrev.disabled, next: railNext.disabled },
  clicks: clickResults,
}));
"""


def run_app(with_filter, clicks=(), flyer=False, rails=False, carousel=False):
    """Run `app.js` under Node; return the page state it leaves behind.

    `clicks` holds click targets or step dicts (search, resize, track-hidden,
    track-wider, scroll-to); the flags append the fixtures a suite needs.
    """
    mode = "with-filter" if with_filter else "without-filter"
    for flag, enabled in (("flyer", flyer), ("rails", rails), ("carousel", carousel)):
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
        assert page["badges"]["weekend"] == "2"
        assert page["badges"]["all"] == "3"
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["groups_hidden"]["2026-11-25"] is True

    def test_the_ticket_toggle_keeps_only_the_ticketed_row(self):
        page = run_app(with_filter=True, clicks=["ticket"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["count"] == "1 evento"

    def test_the_hero_and_the_rails_hide_while_a_filter_is_active(self):
        page = run_app(with_filter=True)
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        filtered = run_app(with_filter=True, clicks=["free"])
        assert filtered["init_error"] is None
        assert filtered["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert filtered["sections_hidden"] == {"featured": True, "rails": True}

    def test_turning_the_filter_off_brings_the_hero_and_rails_back(self):
        page = run_app(with_filter=True, clicks=["free", "free"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["count"] == "2 eventos"

    def test_a_day_tab_alone_keeps_the_hero_and_rails(self):
        page = run_app(with_filter=True, clicks=["2026-11-21"])
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["count"] == "1 evento"

    def test_ver_todos_gratis_applies_the_free_filter(self):
        page = run_app(with_filter=True, clicks=["rail-free"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": True, "free": False, "plain": True}
        assert page["count"] == "1 evento"
        # The chip agrees with the rail and the sections make room for results.
        assert page["badges"]["all"] == "1"
        assert page["sections_hidden"] == {"featured": True, "rails": True}

    def test_ver_todos_por_sala_selects_that_venue(self):
        page = run_app(with_filter=True, clicks=["rail-venue"])
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["sections_hidden"] == {"featured": True, "rails": True}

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

    def test_ver_todos_verano_shows_ticketed_shows_from_its_first_date(self):
        page = run_app(with_filter=True, clicks=["2026-11-22", "rail-from"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        # The earlier day tab no longer narrows it, and only ticketed rows stay.
        assert page["rows_hidden"] == {"ticket": False, "free": True, "plain": True}
        assert page["count"] == "1 evento"


class TestRailAnchors:
    """R2-1: the header's Gratis/Verano links clear what hides the rails.

    The links are plain anchors to #r-gratis/#r-verano; the click handler only
    removes the filters that step the rails aside, then lets the jump happen.
    """

    def test_a_rail_anchor_clears_the_filters_that_hide_the_rails(self):
        page = run_app(with_filter=True, clicks=["free", "rail-link"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None, None]
        # The anchor is not swallowed: the default jump still runs.
        assert page["clicks"][1]["prevented"] is False
        assert page["sections_hidden"] == {"featured": False, "rails": False}
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["count"] == "2 eventos"

    def test_a_rail_anchor_keeps_the_chosen_day(self):
        # Sunday keeps its free row, so the earlier free chip does not trigger
        # the auto-switch to "Todo": the view the visitor chose still stands.
        page = run_app(with_filter=True, clicks=["2026-11-22", "free", "rail-link"])
        assert [click["error"] for click in page["clicks"]] == [None, None, None]
        assert page["groups_hidden"] == {
            "2026-11-21": True,
            "2026-11-22": False,
            "2026-11-25": True,
        }
        assert page["count"] == "1 evento"
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_a_rail_anchor_clears_the_search_query(self):
        page = run_app(
            with_filter=True,
            clicks=[{"action": "search", "value": "coro"}, "rail-link"],
        )
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["search_query"] == ""
        assert page["rows_hidden"] == {"ticket": False, "free": False, "plain": False}
        assert page["sections_hidden"] == {"featured": False, "rails": False}


class TestFlyerFilteredAgenda:
    """R3-002: "Ver todos" of Verano must show exactly what the rail shows.

    The rail picks shows with a flyer and a ticket; the agenda now carries the
    flyer flag, so the link can ask for both and leave nothing out.
    """

    def test_ver_todos_verano_hides_a_ticketed_show_without_a_flyer(self):
        page = run_app(with_filter=True, flyer=True, clicks=["rail-flyer"])
        assert page["init_error"] is None
        assert [click["error"] for click in page["clicks"]] == [None]
        assert page["rows_hidden"] == {
            "ticket": False,
            "free": True,
            "plain": True,
            "bare": True,
        }
        assert page["count"] == "1 evento"
        assert page["sections_hidden"] == {"featured": True, "rails": True}

    def test_clearing_the_filters_brings_the_flyer_less_show_back(self):
        filtered = run_app(with_filter=True, flyer=True, clicks=["rail-flyer"])
        assert filtered["rows_hidden"]["bare"] is True
        page = run_app(with_filter=True, flyer=True, clicks=["rail-flyer", "clear"])
        assert [click["error"] for click in page["clicks"]] == [None, None]
        assert page["rows_hidden"] == {
            "ticket": False,
            "free": False,
            "plain": False,
            "bare": False,
        }
        assert page["count"] == "4 eventos"
        assert page["sections_hidden"] == {"featured": False, "rails": False}

    def test_a_direct_filter_drops_the_flyer_condition(self):
        # Toggling the ticket chip after "Ver todos" must not leave an
        # invisible flyer filter behind.
        filtered = run_app(with_filter=True, flyer=True, clicks=["rail-flyer"])
        assert filtered["rows_hidden"]["bare"] is True
        page = run_app(with_filter=True, flyer=True, clicks=["rail-flyer", "ticket"])
        assert page["rows_hidden"] == {
            "ticket": False,
            "free": False,
            "plain": False,
            "bare": False,
        }
        assert page["sections_hidden"] == {"featured": False, "rails": False}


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


class TestRailArrowsAfterTheRailsReturn:
    """R3-004: a resize while the rails are display:none must not strand them.

    A hidden track measures 0px wide; the arrows keep their state and every
    hidden measurement is dropped until the rails come back into the flow.
    """

    def test_a_resize_while_hidden_does_not_disable_both_arrows(self):
        page = run_app(
            with_filter=True,
            rails=True,
            clicks=[{"action": "track-hidden"}, {"action": "resize"}],
        )
        assert page["init_error"] is None
        assert page["arrows"] == {"prev": True, "next": False}

    def test_the_arrows_resync_when_the_rails_come_back(self):
        page = run_app(
            with_filter=True,
            rails=True,
            clicks=[
                {"action": "scroll-to", "value": 900},
                {"action": "track-hidden"},
                "free",
                {"action": "resize"},
                {"action": "track-wider"},
                "free",
            ],
        )
        assert all(click["error"] is None for click in page["clicks"])
        # scrolled to the end: next was off; the track then grew while hidden,
        # so showing the rails again must recompute and enable it.
        assert page["arrows"] == {"prev": False, "next": False}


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
