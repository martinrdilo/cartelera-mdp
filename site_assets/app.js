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
  var dayButtons = slice(document.querySelectorAll(".day"));
  var searchInput = document.getElementById("search");
  var countLabel = document.getElementById("filter-count");
  var emptyState = document.getElementById("empty-state");
  var clearButton = document.getElementById("clear-filters");
  var freeButton = document.getElementById("filter-free");
  var ticketButton = document.getElementById("filter-ticket");
  var venueChips = slice(document.querySelectorAll(".fchip[data-venue]"));
  var salaToggle = document.getElementById("sala-toggle");
  var salaDrawer = document.getElementById("sala-drawer");
  var salaClose = document.getElementById("sala-close");
  var salaOptions = slice(document.querySelectorAll(".sala-option"));
  var salaShowAll = document.getElementById("sala-show-all");
  var salaClear = document.getElementById("sala-clear");
  var venueSearch = document.getElementById("venue-search");
  var venueEmpty = document.getElementById("venue-empty");
  var activePills = document.getElementById("active-filters");
  var activeVenuePill = document.getElementById("active-venue-filter");
  var activeVenueLabel = document.getElementById("active-venue-label");
  var filterbar = document.querySelector(".filterbar");
  var featuredSection = document.querySelector("[data-featured]");
  var railsSection = document.getElementById("rails");
  var previewLimit = salaDrawer ? parseInt(salaDrawer.dataset.preview, 10) || 12 : 12;

  var defaultView = "all";
  dayButtons.forEach(function (button) {
    if (button.classList.contains("is-on")) defaultView = button.dataset.view;
  });

  var state = {
    view: defaultView,
    free: false,
    ticket: storedTicketOnly(),
    venue: null,
    query: "",
    flyer: false,
  };
  var autoSwitched = false;
  var showAllVenues = false;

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

  function activeFilters() {
    return (
      state.free ||
      state.ticket ||
      Boolean(state.venue) ||
      Boolean(state.query) ||
      state.flyer
    );
  }

  /* The flyer condition only ever comes from the Verano rail, whose cards all
     carry a poster. Any direct control drops it, so a stale flyer filter can
     never keep an event hidden without a visible chip to turn it off. */
  function clearFlyer() {
    state.flyer = false;
  }

  /* Every rail's arrow sync, replayed once the rails come back from
     display:none: their widths were unmeasurable while hidden. */
  var railResyncs = [];

  /* S4/S5: the hero and the intent rails step aside so the agenda can answer
     a filtered query. A plain day-tab change is still the agenda's own view. */
  function syncSections() {
    var away = activeFilters();
    if (featuredSection) featuredSection.hidden = away;
    if (railsSection) railsSection.hidden = away;
    if (away) return;
    railResyncs.forEach(function (resync) {
      resync();
    });
  }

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
    var chipHasVenue = false;
    venueChips.forEach(function (chip) {
      var on = chip.dataset.venue === state.venue;
      chip.classList.toggle("is-on", on);
      chip.setAttribute("aria-pressed", String(on));
      if (on) chipHasVenue = true;
    });
    salaOptions.forEach(function (option) {
      var on = option.dataset.venue === state.venue;
      option.classList.toggle("is-on", on);
      option.setAttribute("aria-pressed", String(on));
    });

    var selected = null;
    if (state.venue) {
      selected = salaOptions.filter(function (option) {
        return option.dataset.venue === state.venue;
      })[0] || null;
    }
    var showPill = Boolean(selected) && !chipHasVenue;
    if (activeVenuePill) {
      activeVenuePill.hidden = !showPill;
      if (showPill && activeVenueLabel) {
        activeVenueLabel.textContent =
          selected.dataset.label || selected.querySelector(".sala-option__name").textContent;
      }
    }
    if (activePills) activePills.hidden = !showPill;
  }

  function updateResultCount(visible) {
    if (countLabel) {
      countLabel.textContent = visible + (visible === 1 ? " evento" : " eventos");
    }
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
    syncControls();
    syncSections();

    track("filter_change", {
      reason: reason,
      view: state.view,
      free: state.free,
      ticket: state.ticket,
      venue: state.venue,
      query: state.query,
      visible: visible
    });
  }

  function setDrawer(open) {
    if (!salaDrawer || !salaToggle) return;
    salaDrawer.hidden = !open;
    salaToggle.setAttribute("aria-expanded", String(open));
    salaToggle.classList.toggle("is-open", open);
    if (filterbar) filterbar.classList.toggle("filterbar--open", open);
    if (open) {
      if (venueSearch) venueSearch.value = "";
      showAllVenues = false;
      applyVenueVisibility();
    }
  }

  function applyVenueVisibility() {
    var query = normalize(venueSearch ? venueSearch.value : "");
    var shown = 0;
    salaOptions.forEach(function (option, index) {
      var match = !query || normalize(option.dataset.search || "").indexOf(query) !== -1;
      var inPreview = Boolean(query) || showAllVenues || index < previewLimit;
      var visible = match && inPreview;
      option.hidden = !visible;
      if (visible) shown += 1;
    });
    if (venueEmpty) venueEmpty.hidden = !(query && shown === 0);
    if (salaShowAll) {
      salaShowAll.hidden = Boolean(query) || salaOptions.length <= previewLimit;
      salaShowAll.setAttribute("aria-expanded", String(showAllVenues));
      salaShowAll.textContent = showAllVenues
        ? "Ver solo las más activas"
        : "Ver todas las salas (" + salaOptions.length + ")";
    }
  }

  function focusToggle() {
    if (!salaToggle) return;
    try {
      salaToggle.focus({ preventScroll: true });
    } catch (error) {
      salaToggle.focus();
    }
  }

  function resetFilters() {
    state.free = false;
    state.ticket = false;
    persistTicketOnly(false);
    state.venue = null;
    state.query = "";
    state.view = "all";
    clearFlyer();
    if (searchInput) searchInput.value = "";
    if (venueSearch) venueSearch.value = "";
    showAllVenues = false;
    applyVenueVisibility();
    render("clear");
  }

  dayButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      var view = button.dataset.view;
      state.view = state.view === view && view !== "all" ? "all" : view;
      clearFlyer();
      render("view");
    });
  });

  if (freeButton) {
    freeButton.addEventListener("click", function () {
      state.free = !state.free;
      clearFlyer();
      render("free");
    });
  }

  if (ticketButton) {
    ticketButton.addEventListener("click", function () {
      state.ticket = !state.ticket;
      persistTicketOnly(state.ticket);
      clearFlyer();
      render("ticket");
    });
  }

  venueChips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      state.venue = state.venue === chip.dataset.venue ? null : chip.dataset.venue;
      clearFlyer();
      render("venue");
    });
  });

  salaOptions.forEach(function (option) {
    option.addEventListener("click", function () {
      var venue = option.dataset.venue || null;
      state.venue = state.venue === venue ? null : venue;
      clearFlyer();
      render("venue");
      setDrawer(false);
      focusToggle();
    });
  });

  if (salaToggle) {
    salaToggle.addEventListener("click", function () {
      setDrawer(Boolean(salaDrawer && salaDrawer.hidden));
    });
  }
  /* The header's "Salas" anchor opens the same drawer; the default anchor
     navigation still jumps to the toggle for keyboard and screen readers. */
  slice(document.querySelectorAll("[data-sala-link]")).forEach(function (link) {
    link.addEventListener("click", function () {
      setDrawer(true);
      focusToggle();
    });
  });
  /* The header's Gratis and Verano anchors point at a rail that a filter or a
     search hides. Clear exactly the state that hides the rails, keep the day
     view, re-render and let the default anchor jump land on a rail that is
     visible again. Without this script the plain anchor still jumps. */
  slice(document.querySelectorAll("[data-rail-link]")).forEach(function (link) {
    link.addEventListener("click", function () {
      state.free = false;
      state.ticket = false;
      persistTicketOnly(false);
      state.venue = null;
      state.query = "";
      state.flyer = false;
      if (searchInput) searchInput.value = "";
      render("rail-link");
    });
  });
  if (salaClose) {
    salaClose.addEventListener("click", function () {
      setDrawer(false);
      focusToggle();
    });
  }
  if (salaShowAll) {
    salaShowAll.addEventListener("click", function () {
      showAllVenues = !showAllVenues;
      applyVenueVisibility();
    });
  }
  if (venueSearch) venueSearch.addEventListener("input", applyVenueVisibility);
  if (salaClear) {
    salaClear.addEventListener("click", function () {
      resetFilters();
      setDrawer(false);
      focusToggle();
    });
  }
  if (activeVenuePill) {
    activeVenuePill.addEventListener("click", function () {
      state.venue = null;
      clearFlyer();
      render("clear-venue");
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && salaDrawer && !salaDrawer.hidden) {
      setDrawer(false);
      focusToggle();
    }
  });

  document.addEventListener("click", function (event) {
    if (!salaDrawer || salaDrawer.hidden) return;
    if (salaDrawer.contains(event.target)) return;
    if (salaToggle && salaToggle.contains(event.target)) return;
    if (event.target.closest("[data-sala-link]")) return;
    setDrawer(false);
  });

  /* "/" focuses the search box, like the hint in the header promises. */
  document.addEventListener("keydown", function (event) {
    if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
    var target = event.target || {};
    var tag = (target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable) return;
    if (!searchInput) return;
    event.preventDefault();
    searchInput.focus();
  });

  if (searchInput) {
    searchInput.addEventListener("input", function () {
      state.query = normalize(searchInput.value);
      clearFlyer();
      render("search");
    });
    searchInput.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        searchInput.value = "";
        state.query = "";
        clearFlyer();
        render("search");
      }
    });
  }

  if (clearButton) {
    clearButton.addEventListener("click", function () {
      resetFilters();
      setDrawer(false);
    });
  }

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

  var reduceMotion =
    window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

  function motionBehavior() {
    return reduceMotion && reduceMotion.matches ? "auto" : "smooth";
  }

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
    railResyncs.push(syncArrows);
  });

  /* "Ver todos": replace the agenda state with exactly the one the rail
     stands for, so an earlier day tab, chip or search cannot narrow it. A day
     without its own tab is still a valid view (filter.js matches the date).
     The link is a plain anchor to #agenda, so without this script it still
     lands there. */
  slice(document.querySelectorAll("[data-rail-all]")).forEach(function (link) {
    link.addEventListener("click", function () {
      state.view = link.dataset.railView || "all";
      state.free = link.dataset.railFree === "1";
      state.ticket = link.dataset.railTicket === "1";
      state.flyer = link.dataset.railFlyer === "1";
      state.venue = link.dataset.railVenue || "";
      state.query = "";
      if (searchInput) searchInput.value = "";
      render("rail");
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
      state.query = "";
      state.flyer = false;
      state.view = "all";
      if (searchInput) searchInput.value = "";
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

  /* Fallbacks: a poster that fails to load becomes a typographic tile. */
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
      var initials = (card && card.dataset.initials) || "?";
      if (holder.classList.contains("feature__poster")) {
        if (holder.querySelector(".feature__fallback")) return;
        var block = document.createElement("div");
        block.className = "feature__fallback";
        var label = document.createElement("b");
        label.textContent = initials;
        block.appendChild(label);
        holder.insertBefore(block, holder.firstChild);
      } else if (holder.classList.contains("rail-card__poster")) {
        holder.classList.add("rail-card__poster--type");
        holder.textContent = initials;
      } else {
        holder.classList.add("row__thumb--type");
        holder.textContent = initials;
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
