/* Cartelera MDP — agenda por día, filtros, búsqueda y detalle.
   Sin dependencias: lee el DOM generado y el payload inline (#events-data). */
(function () {
  "use strict";

  var payloadElement = document.getElementById("events-data");
  var data = payloadElement ? JSON.parse(payloadElement.textContent) : { site: { name: "Cartelera MDP" } };

  /* -------------------------------------------------------- ticket filter */

  /* The ticket-only choice lives in localStorage under this key and survives
     reloads, so a visitor who only cares about events they can buy for does
     not re-enable the toggle on every visit. The day view is not persisted and
     the other filters start fresh on every load. */
  var TICKET_KEY = "cartelera-ticket-only";

  function storedTicketOnly() {
    try {
      return localStorage.getItem(TICKET_KEY) === "1";
    } catch (error) {
      return false;
    }
  }

  function persistTicketOnly(value) {
    try {
      localStorage.setItem(TICKET_KEY, value ? "1" : "0");
    } catch (error) {
      /* private mode: the choice lasts for this visit only */
    }
  }

  /* ---------------------------------------------------------------- state */

  function slice(list) {
    return Array.prototype.slice.call(list);
  }

  var rows = slice(document.querySelectorAll("[data-row]"));
  var groups = slice(document.querySelectorAll(".daygroup"));
  var dayButtons = slice(document.querySelectorAll("[data-view]"));
  var searchInput = document.getElementById("search");
  var agendaSearch = document.getElementById("agenda-search");
  var countLabel = document.getElementById("filter-count");
  var summaryLabel = document.getElementById("filter-summary");
  var emptyState = document.getElementById("empty-state");
  var clearButtons = slice(document.querySelectorAll("[data-clear-filters]"));
  var freeButton = document.getElementById("filter-free");
  var ticketButton = document.getElementById("filter-ticket");
  var monthTrigger = document.getElementById("month-trigger");
  var monthLabel = document.getElementById("month-label");
  var monthPop = document.getElementById("month-pop");
  var monthOptions = slice(document.querySelectorAll("[data-month]"));
  var salaTrigger = document.getElementById("sala-trigger");
  var salaLabel = document.getElementById("sala-label");
  var salaPop = document.getElementById("sala-pop");
  var salaSearch = document.getElementById("sala-search");
  var salaOptions = slice(document.querySelectorAll(".sala-option[data-venue]"));
  var venueEmpty = document.getElementById("venue-empty");
  var typeTrigger = document.getElementById("type-trigger");
  var typeLabel = document.getElementById("type-label");
  var typePop = document.getElementById("type-pop");
  /* The type picker reuses the sala option look, not its data-venue rows. */
  var typeOptions = slice(document.querySelectorAll(".sala-option[data-type]"));
  var shortcuts = slice(document.querySelectorAll("[data-shortcut]"));
  var mobileFilters = document.getElementById("mobile-filters");
  var mobileBadge = document.getElementById("mobile-filter-count");
  var searchToggle = document.getElementById("agenda-search-toggle");
  var sheet = document.getElementById("filter-sheet");
  var sheetScrim = document.getElementById("filter-sheet-scrim");
  var sheetFree = document.getElementById("sheet-free");
  var sheetTicket = document.getElementById("sheet-ticket");
  var sheetSala = document.getElementById("sheet-sala");
  var sheetType = document.getElementById("sheet-type");
  var sheetApply = document.getElementById("sheet-apply");
  var sheetClear = document.getElementById("sheet-clear");
  var agendaSection = document.getElementById("agenda");
  var agendaBar = document.getElementById("agenda-bar");
  var searchInputs = [searchInput, agendaSearch].filter(Boolean);
  var pops = [monthPop, salaPop, typePop].filter(Boolean);
  var popPairs = [];
  var reduceMotion =
    window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

  var defaultView = "all";
  dayButtons.forEach(function (button) {
    if (button.classList.contains("is-on")) defaultView = button.dataset.view;
  });

  var state = {
    view: defaultView,
    free: false,
    ticket: storedTicketOnly(),
    venue: null,
    type: null,
    query: "",
    big: false,
  };
  var autoSwitched = false;

  function normalize(value) {
    return (value || "")
      .toString()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .trim();
  }

  /* The filter predicates live in filter.js, loaded before this script, so
     the page and the Node tests run one rule. If that asset is missing the
     page degrades to no client-side filtering -- every row and every tab
     stays visible and each count matches what is rendered -- instead of
     throwing on first paint. */
  var Filter = window.CarteleraFilter;
  var filterReady = Boolean(Filter);

  function matches(row) {
    return filterReady ? Filter.matchesFilters(row, state) : true;
  }

  function inView(row, view) {
    return filterReady ? Filter.inView(row, view, data.windows) : true;
  }

  /* What narrows the agenda: the chips, the sala, the show type, the query
     and the big condition a rail may have applied. The day or month view is a
     position in the agenda, not a filter. */
  function activeFilters() {
    return (
      state.free ||
      state.ticket ||
      Boolean(state.venue) ||
      Boolean(state.type) ||
      Boolean(state.query) ||
      state.big
    );
  }

  /* S2: a control only changes the agenda. Nothing on the page hides the
     featured hero or the intent rails any more, so "Limpiar filtros" covers
     a filter or a period away from the page's default view. */
  function anyFilter() {
    return activeFilters() || state.view !== defaultView;
  }

  function activeFilterCount() {
    return (
      (state.free ? 1 : 0) +
      (state.ticket ? 1 : 0) +
      (state.venue ? 1 : 0) +
      (state.type ? 1 : 0)
    );
  }

  /* The big condition only ever comes from the Grandes rail, whose cards are
     all big shows. Any direct control drops it, so a stale big filter can
     never keep an event hidden without a visible chip to turn it off. Like
     the flyer condition it replaces, it is not one of the chips counted in
     the mobile badge. */
  function clearBig() {
    state.big = false;
  }

  function motionBehavior() {
    return reduceMotion && reduceMotion.matches ? "auto" : "smooth";
  }

  /* S2: any control applied in the agenda brings the visitor to the agenda
     start, reduced-motion included. */
  function scrollToAgenda() {
    if (!agendaSection || !agendaSection.scrollIntoView) return;
    agendaSection.scrollIntoView({ behavior: motionBehavior(), block: "start" });
  }

  /* The sticky bar measures itself so the sticky day heads can park right
     below it, whatever the bar wraps to at the current width. */
  function syncBarHeight() {
    var root = document.documentElement;
    if (!agendaBar || !root || !root.style || !root.style.setProperty) return;
    root.style.setProperty("--agenda-bar-h", agendaBar.offsetHeight + "px");
  }

  /* Measured again when the viewport changes: crossing the mobile breakpoint
     swaps the filter row for the "Filtros" button and changes the height. */
  if (window.addEventListener) window.addEventListener("resize", syncBarHeight);

  /* ------------------------------------------------------------ popovers */

  /* A choice inside a popup hands keyboard focus back to the button that
     opened it, without fighting the scroll to the agenda. */
  function focusTrigger(trigger) {
    if (trigger && trigger.focus) trigger.focus({ preventScroll: true });
  }

  function triggerFor(pop) {
    var found = null;
    popPairs.forEach(function (pair) {
      if (pair.pop === pop) found = pair.trigger;
    });
    return found;
  }

  function closePop(pop) {
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    var trigger = triggerFor(pop);
    if (trigger) trigger.setAttribute("aria-expanded", "false");
  }

  function closePops(except) {
    pops.forEach(function (pop) {
      if (pop !== except) closePop(pop);
    });
  }

  function openPop(pop, trigger) {
    if (!pop) return;
    closePops(pop);
    pop.hidden = false;
    if (trigger) trigger.setAttribute("aria-expanded", "true");
    /* The sala picker opens with the cursor in its search box; the month
       menu lands on its first option so Tab never wanders out of the popup. */
    if (pop === salaPop) {
      if (salaSearch && salaSearch.focus) salaSearch.focus();
      return;
    }
    var first = pop.querySelector ? pop.querySelector("button") : null;
    if (first && first.focus) first.focus();
  }

  function bindPop(trigger, pop) {
    if (!trigger || !pop) return;
    popPairs.push({ trigger: trigger, pop: pop });
    trigger.addEventListener("click", function (event) {
      if (event && event.stopPropagation) event.stopPropagation();
      if (pop.hidden) openPop(pop, trigger);
      else closePop(pop);
    });
  }

  bindPop(monthTrigger, monthPop);
  /* The type picker has no search box, so it opens like the month menu. */
  bindPop(typeTrigger, typePop);
  if (salaTrigger && salaPop) {
    popPairs.push({ trigger: salaTrigger, pop: salaPop });
    salaTrigger.addEventListener("click", function (event) {
      if (event && event.stopPropagation) event.stopPropagation();
      if (salaPop.hidden) {
        if (salaSearch) salaSearch.value = "";
        applySalaVisibility();
        openPop(salaPop, salaTrigger);
      } else {
        closePop(salaPop);
      }
    });
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target) return;
    var inside = pops.some(function (pop) {
      return pop.contains(target);
    });
    var onTrigger = popPairs.some(function (pair) {
      return pair.trigger.contains(target);
    });
    if (!inside && !onTrigger) closePops();
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    var open = pops.filter(function (pop) {
      return !pop.hidden;
    })[0];
    if (open) {
      var trigger = triggerFor(open);
      closePop(open);
      if (trigger && trigger.focus) trigger.focus();
      return;
    }
    if (sheet && !sheet.hidden) closeSheet();
  });

  /* ------------------------------------------------------------- results */

  function updateTabCounts() {
    dayButtons.forEach(function (button) {
      var view = button.dataset.view;
      var count = rows.filter(function (row) {
        return matches(row) && inView(row, view);
      }).length;
      var badge = button.querySelector("i");
      if (badge) badge.textContent = count;
      button.classList.toggle("is-empty", count === 0);
      button.classList.toggle("is-on", state.view === view);
      button.setAttribute("aria-pressed", String(state.view === view));
    });
    /* The month menu shows the same filtered totals as the day tabs. */
    monthOptions.forEach(function (option) {
      var monthView = "month:" + option.dataset.month;
      var count = rows.filter(function (row) {
        return matches(row) && inView(row, monthView);
      }).length;
      var badge = option.querySelector("em");
      if (badge) badge.textContent = count;
      option.classList.toggle("is-empty", count === 0);
    });
  }

  function optionLabel(option) {
    return option.dataset.label || option.textContent || "";
  }

  function monthLabelFor(view) {
    var key = view.slice("month:".length);
    var label = key;
    monthOptions.forEach(function (option) {
      if (option.dataset.month === key) label = optionLabel(option);
    });
    return label;
  }

  function dayLabelFor(view) {
    var label = "";
    dayButtons.forEach(function (button) {
      if (button.dataset.view === view) label = button.dataset.label || "";
    });
    return label;
  }

  function venueLabel() {
    var label = "";
    salaOptions.forEach(function (option) {
      if (option.dataset.venue === state.venue) label = optionLabel(option);
    });
    return label || state.venue || "";
  }

  function typeName() {
    var label = "";
    typeOptions.forEach(function (option) {
      if (option.dataset.type === state.type) label = optionLabel(option);
    });
    return label || state.type || "";
  }

  function shortDate(iso) {
    return parseInt(iso.slice(8, 10), 10) + "/" + parseInt(iso.slice(5, 7), 10);
  }

  function viewSummary() {
    if (state.view === "all") return "Toda la agenda";
    if (state.view === "weekend") return "Este finde";
    if (state.view === "next-weekend") return "Próximo finde";
    if (state.view.indexOf("month:") === 0) return monthLabelFor(state.view);
    if (state.view.indexOf("from:") === 0) return "Desde el " + shortDate(state.view.slice("from:".length));
    return dayLabelFor(state.view) || "La agenda";
  }

  function summaryText() {
    var parts = [viewSummary()];
    if (state.free) parts.push("Gratis");
    if (state.ticket) parts.push("Con entrada online");
    if (state.big) parts.push("Grandes shows");
    if (state.type) parts.push(typeName());
    if (state.venue) parts.push(venueLabel());
    return parts.join(" · ");
  }

  function updateSummary() {
    if (summaryLabel) summaryLabel.textContent = summaryText();
  }

  function updateResultCount(visible) {
    if (countLabel) {
      countLabel.textContent = visible + (visible === 1 ? " evento" : " eventos");
    }
  }

  function sheetMatches() {
    return rows.filter(matches).length;
  }

  function updateSheet() {
    if (sheetFree) {
      sheetFree.setAttribute("aria-pressed", String(state.free));
      sheetFree.classList.toggle("is-on", state.free);
    }
    if (sheetTicket) {
      sheetTicket.setAttribute("aria-pressed", String(state.ticket));
      sheetTicket.classList.toggle("is-on", state.ticket);
    }
    if (sheetSala) sheetSala.value = state.venue || "";
    if (sheetType) sheetType.value = state.type || "";
    if (sheetApply) {
      var total = sheetMatches();
      sheetApply.textContent = "Ver " + total + (total === 1 ? " evento" : " eventos");
    }
    if (mobileBadge) {
      var count = activeFilterCount();
      mobileBadge.hidden = count === 0;
      mobileBadge.textContent = String(count);
    }
  }

  function syncControls() {
    if (freeButton) {
      freeButton.classList.toggle("is-on", state.free);
      freeButton.setAttribute("aria-pressed", String(state.free));
    }
    if (ticketButton) {
      ticketButton.classList.toggle("is-on", state.ticket);
      ticketButton.setAttribute("aria-pressed", String(state.ticket));
    }
    var isMonth = state.view.indexOf("month:") === 0;
    if (monthTrigger) {
      monthTrigger.classList.toggle("is-on", isMonth);
      monthTrigger.setAttribute("aria-pressed", String(isMonth));
    }
    if (monthLabel) monthLabel.textContent = isMonth ? monthLabelFor(state.view) : "Mes";
    monthOptions.forEach(function (option) {
      var on = state.view === "month:" + option.dataset.month;
      option.classList.toggle("is-on", on);
      option.setAttribute("aria-pressed", String(on));
    });
    if (salaTrigger) {
      salaTrigger.classList.toggle("is-on", Boolean(state.venue));
      salaTrigger.setAttribute("aria-pressed", String(Boolean(state.venue)));
    }
    if (salaLabel) {
      salaLabel.textContent = state.venue ? "Sala: " + venueLabel() : "Sala: todas";
    }
    salaOptions.forEach(function (option) {
      var on = option.dataset.venue === state.venue;
      option.classList.toggle("is-on", on);
      option.setAttribute("aria-pressed", String(on));
    });
    if (typeTrigger) {
      typeTrigger.classList.toggle("is-on", Boolean(state.type));
      typeTrigger.setAttribute("aria-pressed", String(Boolean(state.type)));
    }
    if (typeLabel) {
      typeLabel.textContent = state.type ? "Tipo: " + typeName() : "Tipo: todos";
    }
    typeOptions.forEach(function (option) {
      var on = option.dataset.type === state.type;
      option.classList.toggle("is-on", on);
      option.setAttribute("aria-pressed", String(on));
    });
    updateSheet();
  }

  function render(reason) {
    var visible = 0;

    groups.forEach(function (group) {
      var groupRows = slice(group.querySelectorAll("[data-row]"));
      var shown = 0;
      groupRows.forEach(function (row) {
        var show = matches(row);
        row.hidden = !show;
        if (show) shown += 1;
      });
      var groupInView = inView(group, state.view);
      group.hidden = !groupInView || shown === 0;
      var label = group.querySelector(".daygroup__count");
      if (label) label.textContent = shown + (shown === 1 ? " evento" : " eventos");
      if (groupInView) visible += shown;
    });

    updateTabCounts();
    updateResultCount(visible);
    updateSummary();

    /* Filters can empty the current day while matches exist elsewhere: land on
       "Todo" instead of a dead end. Runs once per user action. */
    if (activeFilters() && visible === 0 && !autoSwitched) {
      var elsewhere = rows.filter(matches).length;
      if (elsewhere > 0) {
        autoSwitched = true;
        state.view = "all";
        render("auto-todo");
        autoSwitched = false;
        return;
      }
    }

    if (emptyState) emptyState.hidden = visible !== 0;
    clearButtons.forEach(function (button) {
      button.hidden = !anyFilter();
    });
    syncControls();
    syncBarHeight();

    track("filter_change", {
      reason: reason,
      view: state.view,
      free: state.free,
      ticket: state.ticket,
      venue: state.venue,
      type: state.type,
      query: state.query,
      visible: visible
    });
  }

  function applySalaVisibility() {
    var query = normalize(salaSearch ? salaSearch.value : "");
    var shown = 0;
    salaOptions.forEach(function (option) {
      var match = !query || normalize(option.dataset.search || "").indexOf(query) !== -1;
      option.hidden = !match;
      if (match) shown += 1;
    });
    if (venueEmpty) venueEmpty.hidden = !(query && shown === 0);
  }

  function isMobileViewport() {
    return (
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 760px)").matches
    );
  }

  function openSheet() {
    if (!sheet) return;
    sheet.hidden = false;
    if (sheetScrim) sheetScrim.hidden = false;
    if (mobileFilters) mobileFilters.setAttribute("aria-expanded", "true");
    if (sheetFree && sheetFree.focus) sheetFree.focus();
  }

  function closeSheet() {
    if (!sheet || sheet.hidden) return;
    sheet.hidden = true;
    if (sheetScrim) sheetScrim.hidden = true;
    if (mobileFilters) {
      mobileFilters.setAttribute("aria-expanded", "false");
      if (mobileFilters.focus) mobileFilters.focus();
    }
  }

  function resetFilters() {
    state.free = false;
    state.ticket = false;
    persistTicketOnly(false);
    state.venue = null;
    state.type = null;
    state.query = "";
    state.view = defaultView;
    clearBig();
    searchInputs.forEach(function (input) {
      input.value = "";
    });
    if (salaSearch) {
      salaSearch.value = "";
      applySalaVisibility();
    }
    render("clear");
  }

  dayButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      var view = button.dataset.view;
      state.view = state.view === view && view !== "all" ? "all" : view;
      clearBig();
      render("view");
      scrollToAgenda();
    });
  });

  monthOptions.forEach(function (option) {
    option.addEventListener("click", function () {
      var view = "month:" + option.dataset.month;
      state.view = state.view === view ? "all" : view;
      clearBig();
      closePop(monthPop);
      render("month");
      scrollToAgenda();
      focusTrigger(monthTrigger);
    });
  });

  if (freeButton) {
    freeButton.addEventListener("click", function () {
      state.free = !state.free;
      clearBig();
      render("free");
      scrollToAgenda();
    });
  }

  if (ticketButton) {
    ticketButton.addEventListener("click", function () {
      state.ticket = !state.ticket;
      persistTicketOnly(state.ticket);
      clearBig();
      render("ticket");
      scrollToAgenda();
    });
  }

  salaOptions.forEach(function (option) {
    option.addEventListener("click", function () {
      var venue = option.dataset.venue || null;
      state.venue = state.venue === venue ? null : venue;
      clearBig();
      closePop(salaPop);
      render("venue");
      scrollToAgenda();
      focusTrigger(salaTrigger);
    });
  });

  typeOptions.forEach(function (option) {
    option.addEventListener("click", function () {
      var kind = option.dataset.type || null;
      state.type = state.type === kind ? null : kind;
      clearBig();
      closePop(typePop);
      render("type");
      scrollToAgenda();
      focusTrigger(typeTrigger);
    });
  });

  if (salaSearch) salaSearch.addEventListener("input", applySalaVisibility);

  /* The header's "Salas" anchor opens the same picker: the dropdown on a
     desktop, the bottom sheet where the filter row is collapsed. */
  slice(document.querySelectorAll("[data-sala-link]")).forEach(function (link) {
    link.addEventListener("click", function (event) {
      /* Same as the triggers: the document click-away must not close the
         picker this very click opens. */
      if (event && event.stopPropagation) event.stopPropagation();
      if (isMobileViewport()) {
        openSheet();
        return;
      }
      if (!salaPop) return;
      if (salaSearch) salaSearch.value = "";
      applySalaVisibility();
      openPop(salaPop, salaTrigger);
    });
  });

  shortcuts.forEach(function (link) {
    link.addEventListener("click", function (event) {
      if (event && event.preventDefault) event.preventDefault();
      var kind = link.dataset.shortcut;
      state.free = kind === "free";
      state.ticket = false;
      persistTicketOnly(false);
      state.venue = null;
      state.type = null;
      state.big = false;
      state.query = "";
      state.view = kind === "weekend" ? "weekend" : kind === "next-weekend" ? "next-weekend" : "all";
      searchInputs.forEach(function (input) {
        input.value = "";
      });
      if (salaSearch) {
        salaSearch.value = "";
        applySalaVisibility();
      }
      render("shortcut");
      scrollToAgenda();
      track("shortcut", { shortcut: kind });
    });
  });

  if (mobileFilters) {
    mobileFilters.addEventListener("click", function () {
      if (sheet && sheet.hidden) openSheet();
      else closeSheet();
    });
  }
  /* On a phone the agenda search collapses to an icon next to "Filtros";
     it focuses the header box, which is always on screen. */
  if (searchToggle) {
    searchToggle.addEventListener("click", function () {
      var target = searchInput || agendaSearch;
      if (target && target.focus) target.focus();
    });
  }
  if (sheetScrim) sheetScrim.addEventListener("click", closeSheet);
  if (sheetFree) {
    sheetFree.addEventListener("click", function () {
      state.free = !state.free;
      clearBig();
      render("sheet-free");
    });
  }
  if (sheetTicket) {
    sheetTicket.addEventListener("click", function () {
      state.ticket = !state.ticket;
      persistTicketOnly(state.ticket);
      clearBig();
      render("sheet-ticket");
    });
  }
  if (sheetSala) {
    sheetSala.addEventListener("change", function () {
      state.venue = sheetSala.value || null;
      clearBig();
      render("sheet-venue");
    });
  }
  if (sheetType) {
    sheetType.addEventListener("change", function () {
      state.type = sheetType.value || null;
      clearBig();
      render("sheet-type");
    });
  }
  if (sheetApply) {
    sheetApply.addEventListener("click", function () {
      closeSheet();
      scrollToAgenda();
      track("filter_apply", { visible: sheetMatches() });
    });
  }
  if (sheetClear) {
    sheetClear.addEventListener("click", function () {
      resetFilters();
    });
  }

  /* Both search boxes run the same query: the header one and the agenda's. */
  function setQuery(raw) {
    var hadQuery = Boolean(state.query);
    state.query = normalize(raw);
    searchInputs.forEach(function (input) {
      if (input.value !== raw) input.value = raw;
    });
    clearBig();
    render("search");
    /* The first character of a search is an applied control, so it lands on
       the agenda; the rest of the word only narrows it in place. */
    if (!hadQuery && state.query) scrollToAgenda();
  }

  searchInputs.forEach(function (input) {
    input.addEventListener("input", function () {
      setQuery(input.value);
    });
    /* Typing narrows the agenda where it stands; confirming the search (Enter
       or blur) is the moment that lands on the agenda start. */
    input.addEventListener("change", function () {
      if (normalize(input.value)) scrollToAgenda();
    });
    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") setQuery("");
    });
  });

  clearButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      resetFilters();
    });
  });

  /* "/" focuses the header search box, like the hint promises. */
  document.addEventListener("keydown", function (event) {
    if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
    var target = event.target || {};
    var tag = (target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable) return;
    if (!searchInput) return;
    event.preventDefault();
    searchInput.focus();
  });

  /* ------------------------------------------------------------- carousel */

  var featuredSlides = slice(document.querySelectorAll("[data-slide]"));
  var featuredDots = slice(document.querySelectorAll("[data-slide-to]"));
  var featuredDotsGroup = document.querySelector(".featured .dots");
  var featuredPrev = document.getElementById("featured-prev");
  var featuredNext = document.getElementById("featured-next");
  var featuredPageCount = document.getElementById("featured-page-count");
  var featuredStatus = document.getElementById("featured-status");
  var featuredIndex = 0;

  function showFeaturedSlide(index) {
    if (!featuredSlides.length) return;
    var total = featuredSlides.length;
    featuredIndex = (index + total) % total;
    featuredSlides.forEach(function (slide, position) {
      slide.hidden = position !== featuredIndex;
    });
    featuredDots.forEach(function (dot, position) {
      dot.setAttribute("aria-current", String(position === featuredIndex));
    });
    if (featuredPageCount) {
      featuredPageCount.textContent = featuredIndex + 1 + " / " + total;
    }
  }

  /* The hidden status is the carousel's only live region: the visible counter
     stays silent and nothing is announced on the initial render. */
  function announceFeaturedSlide() {
    if (!featuredStatus || !featuredSlides.length) return;
    var total = featuredSlides.length;
    var name = featuredSlides[featuredIndex].dataset.title || "";
    featuredStatus.textContent =
      "Destacado " + (featuredIndex + 1) + " de " + total + (name ? ": " + name : "");
  }

  if (featuredPrev) {
    featuredPrev.addEventListener("click", function () {
      showFeaturedSlide(featuredIndex - 1);
      announceFeaturedSlide();
    });
  }
  if (featuredNext) {
    featuredNext.addEventListener("click", function () {
      showFeaturedSlide(featuredIndex + 1);
      announceFeaturedSlide();
    });
  }
  featuredDots.forEach(function (dot) {
    dot.addEventListener("click", function () {
      showFeaturedSlide(parseInt(dot.dataset.slideTo, 10) || 0);
      announceFeaturedSlide();
    });
  });
  /* No autoplay: the dots double as a keyboard group with arrow keys. */
  if (featuredDotsGroup) {
    featuredDotsGroup.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      showFeaturedSlide(featuredIndex + (event.key === "ArrowRight" ? 1 : -1));
      announceFeaturedSlide();
      if (featuredDots[featuredIndex]) featuredDots[featuredIndex].focus();
    });
  }
  showFeaturedSlide(0);

  /* ---------------------------------------------------------------- rails */

  slice(document.querySelectorAll("[data-rail]")).forEach(function (rail) {
    var track = rail.querySelector(".rail__list");
    var prev = rail.querySelector('[data-dir="prev"]');
    var next = rail.querySelector('[data-dir="next"]');
    if (!track || !prev || !next) return;
    function step() {
      return Math.round(track.clientWidth);
    }
    function syncArrows() {
      /* A hidden rail measures 0px wide: keep the last real state instead of
         disabling both arrows until the next sync. */
      if (!track.clientWidth) return;
      var max = track.scrollWidth - track.clientWidth - 2;
      prev.disabled = track.scrollLeft <= 2;
      next.disabled = track.scrollLeft >= max;
    }
    prev.addEventListener("click", function () {
      track.scrollBy({ left: -step(), behavior: motionBehavior() });
    });
    next.addEventListener("click", function () {
      track.scrollBy({ left: step(), behavior: motionBehavior() });
    });
    track.addEventListener("scroll", syncArrows, { passive: true });
    window.addEventListener("resize", syncArrows);
    syncArrows();
  });

  /* "Ver todos": replace the agenda state with exactly the one the rail
     stands for, so an earlier day tab, chip or search cannot narrow it. A day
     without its own tab is still a valid view (filter.js matches the date).
     The link is a plain anchor to #agenda; this handler only adds the
     reduced-motion-aware jump and leaves everything else visible. */
  slice(document.querySelectorAll("[data-rail-all]")).forEach(function (link) {
    link.addEventListener("click", function (event) {
      if (event && event.preventDefault) event.preventDefault();
      state.view = link.dataset.railView || "all";
      state.free = link.dataset.railFree === "1";
      state.ticket = link.dataset.railTicket === "1";
      state.big = link.dataset.railBig === "1";
      state.venue = link.dataset.railVenue || null;
      state.type = null; /* No rail stands for a type: "Ver todos" clears it. */
      state.query = "";
      searchInputs.forEach(function (input) {
        input.value = "";
      });
      render("rail");
      scrollToAgenda();
    });
  });

  /* A rail card without a ticket link opens its row in the agenda. */
  slice(document.querySelectorAll("[data-rail-event]")).forEach(function (link) {
    link.addEventListener("click", function (event) {
      var row = null;
      rows.forEach(function (candidate) {
        if (!row && candidate.dataset.id === link.dataset.railEvent) row = candidate;
      });
      if (!row) return;
      event.preventDefault();
      state.free = false;
      state.ticket = false;
      persistTicketOnly(false);
      state.venue = null;
      state.type = null;
      state.query = "";
      state.big = false;
      state.view = "all";
      searchInputs.forEach(function (input) {
        input.value = "";
      });
      render("rail-event");
      setRowOpen(row, true);
      if (row.scrollIntoView) {
        row.scrollIntoView({ behavior: motionBehavior(), block: "center" });
      }
    });
  });

  /* -------------------------------------------------------------- details */

  function setRowOpen(row, open) {
    row.classList.toggle("is-open", open);
    var button = row.querySelector(".js-disclose");
    var details = row.querySelector(".row__details");
    if (button) button.setAttribute("aria-expanded", String(open));
    if (details) details.hidden = !open;
  }

  rows.forEach(function (row) {
    var button = row.querySelector(".js-disclose");
    if (button) {
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        setRowOpen(row, !row.classList.contains("is-open"));
      });
    }
    row.addEventListener("click", function (event) {
      if (event.target.closest("a, button, input, label")) return;
      setRowOpen(row, !row.classList.contains("is-open"));
    });
  });

  /* ---------------------------------------------------------- share + out */

  document.addEventListener("click", function (event) {
    var shareButton = event.target.closest(".js-share");
    if (shareButton) {
      var row = shareButton.closest("[data-row]");
      var card = shareButton.closest("[data-feature]");
      var title = shareButton.dataset.title;
      var venue = shareButton.dataset.venueName;
      var when = shareButton.dataset.when;
      var id = shareButton.dataset.eventId;
      if (row) {
        title = row.dataset.title;
        venue = row.dataset.venueName;
        when = row.dataset.when;
        id = row.dataset.id;
      } else if (card) {
        title = card.dataset.title;
        venue = card.dataset.venueName;
        when = card.dataset.when;
        id = card.dataset.eventId;
      }
      var url = location.href.split("#")[0] + "#" + (id || "");
      var lines = [title, when, venue].filter(Boolean).join(" · ");
      var text = lines + " — Entradas en " + (data.site && data.site.name ? data.site.name : "Cartelera MDP") + ": " + url;
      track("share_whatsapp", { event_id: id });
      window.open("https://wa.me/?text=" + encodeURIComponent(text), "_blank", "noopener");
      return;
    }
    var outbound = event.target.closest('[data-outbound="ticket"]');
    if (outbound) {
      track("outbound_ticket", { event_id: outbound.dataset.eventId, href: outbound.href });
    }
  });

  /* Fallbacks: a poster that fails to load becomes the typographic tile the
     generator renders, with the event title instead of initials. */
  function tileLabel(title) {
    var label = document.createElement("b");
    label.textContent = title;
    return label;
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-thumb]"), function (image) {
    function fallback() {
      var holder = image.parentElement;
      if (!holder) return;
      /* The hero backdrop is decorative: dropping it leaves the gradient. */
      if (image.classList.contains("slide__bg")) {
        image.remove();
        return;
      }
      var card = image.closest("[data-row], [data-feature], [data-rail-card]");
      var title = (card && card.dataset.title) || "?";
      var variant = (card && card.dataset.thumbVariant) || "";
      var typeClass = variant ? " t" + variant : "";
      if (holder.classList.contains("feature__poster")) {
        if (holder.querySelector(".feature__fallback")) return;
        var block = document.createElement("div");
        block.className = "feature__fallback" + typeClass;
        block.setAttribute("aria-hidden", "true");
        block.appendChild(tileLabel(title));
        holder.insertBefore(block, holder.firstChild);
      } else if (holder.classList.contains("rail-card__poster")) {
        holder.classList.add("rail-card__poster--type");
        if (variant) holder.classList.add("t" + variant);
        holder.setAttribute("aria-hidden", "true");
        holder.textContent = "";
        holder.appendChild(tileLabel(title));
      } else {
        holder.classList.add("row__thumb--type");
        if (variant) holder.classList.add("t" + variant);
        holder.setAttribute("aria-hidden", "true");
        holder.textContent = "";
        holder.appendChild(tileLabel(title));
      }
      image.remove();
    }
    /* The error can fire before this script runs: check the already-failed state. */
    if (image.complete && image.naturalWidth === 0) {
      fallback();
    } else {
      image.addEventListener("error", fallback);
    }
  });

  /* Analytics hook. TODO(analytics): forward to GoatCounter (or the provider we
     pick in Fase 3); for now it only names the events worth measuring. */
  function track(name, details) {
    void name;
    void details;
  }

  render("init");
})();
