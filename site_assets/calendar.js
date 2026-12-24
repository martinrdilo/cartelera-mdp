/* Cartelera MDP — calendario de eventos.
   The date/filter helpers are pure and exported for Node tests; in the
   browser the same functions drive the calendar, the day panel and the
   detail dialog. No dependencies and no external requests. */
(function (global) {
  "use strict";

  var TIMEZONE = "America/Argentina/Buenos_Aires";
  var MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
  ];
  var MONTHS_SHORT = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  var WEEKDAYS = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];
  var WEEKDAYS_TINY = ["Dom", "Lun", "Mar", "Mié", "Jue", "Vie", "Sáb"];

  function pad2(n) { return n < 10 ? "0" + n : String(n); }

  function isValidIsoDate(iso) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(iso || ""))) return false;
    var parts = String(iso).split("-").map(Number);
    var dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return (
      dt.getUTCFullYear() === parts[0] &&
      dt.getUTCMonth() === parts[1] - 1 &&
      dt.getUTCDate() === parts[2]
    );
  }

  function parseISO(iso) {
    var parts = String(iso).split("-").map(Number);
    return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  }

  function weekdayIndex(iso) { return parseISO(iso).getUTCDay(); }

  function addDays(iso, delta) {
    var dt = parseISO(iso);
    dt.setUTCDate(dt.getUTCDate() + delta);
    return dt.toISOString().slice(0, 10);
  }

  function monthOf(iso) { return String(iso).slice(0, 7); }
  function dayOfMonth(iso) { return Number(String(iso).slice(8, 10)); }
  function yearOf(iso) { return String(iso).slice(0, 4); }

  function daysInMonth(ym) {
    var parts = String(ym).split("-").map(Number);
    return new Date(Date.UTC(parts[0], parts[1], 0)).getUTCDate();
  }

  function isoFor(ym, d) { return ym + "-" + pad2(d); }

  function addMonths(ym, delta) {
    var parts = String(ym).split("-").map(Number);
    var index = parts[0] * 12 + (parts[1] - 1) + delta;
    var year = Math.floor(index / 12);
    var month = (index % 12) + 1;
    return String(year) + "-" + pad2(month);
  }

  function monthRange(todayIso, events) {
    var minMonth = monthOf(todayIso);
    var maxMonth = minMonth;
    (events || []).forEach(function (ev) {
      (ev.dates || []).forEach(function (date) {
        if (!isValidIsoDate(date)) return;
        var month = monthOf(date);
        if (month > maxMonth) maxMonth = month;
      });
    });
    var months = [];
    var current = minMonth;
    while (current <= maxMonth) {
      months.push(current);
      current = addMonths(current, 1);
    }
    return { minMonth: minMonth, maxMonth: maxMonth, months: months };
  }

  function monthGrid(ym) {
    var offset = (weekdayIndex(ym + "-01") + 6) % 7;
    var cells = [];
    for (var i = 0; i < offset; i++) cells.push(null);
    var total = daysInMonth(ym);
    for (var d = 1; d <= total; d++) cells.push(isoFor(ym, d));
    return cells;
  }

  function todayInBuenosAires(now) {
    var when = now instanceof Date ? now : (now === undefined || now === null ? new Date() : new Date(now));
    try {
      var parts = new Intl.DateTimeFormat("en-US", {
        timeZone: TIMEZONE,
        year: "numeric",
        month: "2-digit",
        day: "2-digit"
      }).formatToParts(when);
      var found = {};
      parts.forEach(function (part) { found[part.type] = part.value; });
      if (found.year && found.month && found.day) {
        return found.year + "-" + found.month + "-" + found.day;
      }
    } catch (error) {
      /* fall through to UTC */
    }
    return when.toISOString().slice(0, 10);
  }

  function monthLabel(ym) {
    var parts = String(ym).split("-").map(Number);
    var name = MONTHS[parts[1] - 1];
    return name.charAt(0).toUpperCase() + name.slice(1) + " " + parts[0];
  }

  function monthName(iso) {
    return MONTHS[Number(String(iso).slice(5, 7)) - 1];
  }

  function weekdayCap(iso) {
    var wd = WEEKDAYS[weekdayIndex(iso)];
    return wd.charAt(0).toUpperCase() + wd.slice(1);
  }

  function dayLabel(iso) {
    return weekdayCap(iso) + " " + dayOfMonth(iso) + " de " + monthName(iso);
  }

  function shortDate(iso, refIso) {
    var base = WEEKDAYS_TINY[weekdayIndex(iso)] + " " + dayOfMonth(iso) + " " +
      MONTHS_SHORT[Number(String(iso).slice(5, 7)) - 1];
    if (refIso && yearOf(refIso) === yearOf(iso)) return base;
    return base + " " + yearOf(iso);
  }

  function plural(n, one, many) { return n === 1 ? one : many; }
  function timeLabel(t) { return t || "Horario a confirmar"; }

  function timeSort(t) {
    if (!t) return 9999;
    var match = /^(\d{1,2}):(\d{2})/.exec(t);
    return match ? Number(match[1]) * 60 + Number(match[2]) : 9999;
  }

  function isFree(ev) {
    return ev.is_free === true || ev.price_label === "Gratis";
  }

  function priceText(ev) {
    if (isFree(ev)) return "Gratis";
    return ev.price_label || "Sin info de precio";
  }

  function normText(value) {
    return String(value || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  function matchesFilters(ev, filters) {
    var active = filters || {};
    if (active.free && !isFree(ev)) return false;
    if (active.big && !ev.big) return false;
    var q = normText(active.q);
    if (q) {
      var hay = normText((ev.title || "") + " " + (ev.venue || ""));
      if (hay.indexOf(q) === -1) return false;
    }
    return true;
  }

  function compareEvents(a, b) {
    var ta = timeSort(a.time);
    var tb = timeSort(b.time);
    if (ta !== tb) return ta - tb;
    return String(a.title || "").localeCompare(String(b.title || ""), "es");
  }

  function eventsByDate(events, filters) {
    var map = {};
    (events || []).forEach(function (ev) {
      if (!matchesFilters(ev, filters)) return;
      var seen = {};
      (ev.dates || []).forEach(function (date) {
        if (!isValidIsoDate(date) || seen[date]) return;
        seen[date] = true;
        if (!map[date]) map[date] = [];
        map[date].push(ev);
      });
    });
    Object.keys(map).forEach(function (date) {
      map[date].sort(compareEvents);
    });
    return map;
  }

  function countByDate(events, filters) {
    var index = eventsByDate(events, filters);
    var counts = {};
    Object.keys(index).forEach(function (date) {
      if (index[date].length) counts[date] = index[date].length;
    });
    return counts;
  }

  function nearestEventDay(index, date, direction) {
    var keys = Object.keys(index || {}).filter(function (key) {
      return (index[key] || []).length > 0;
    }).sort();
    if (direction < 0) {
      var best = null;
      for (var i = 0; i < keys.length; i++) {
        if (keys[i] < date) best = keys[i];
        else break;
      }
      return best;
    }
    for (var j = 0; j < keys.length; j++) {
      if (keys[j] > date) return keys[j];
    }
    return null;
  }

  function parseHashDay(hash, minMonth, maxMonth, todayIso) {
    try {
      var raw = String(hash == null ? "" : hash).replace(/^#/, "");
      if (!raw) return todayIso;
      var params = new URLSearchParams(raw);
      var day = params.get("dia");
      if (!day || !isValidIsoDate(day)) return todayIso;
      var month = monthOf(day);
      if (month < minMonth || month > maxMonth) return todayIso;
      return day;
    } catch (error) {
      return todayIso;
    }
  }

  var api = {
    isValidIsoDate: isValidIsoDate,
    addDays: addDays,
    daysInMonth: daysInMonth,
    monthOf: monthOf,
    monthGrid: monthGrid,
    monthRange: monthRange,
    addMonths: addMonths,
    todayInBuenosAires: todayInBuenosAires,
    monthLabel: monthLabel,
    dayLabel: dayLabel,
    shortDate: shortDate,
    matchesFilters: matchesFilters,
    eventsByDate: eventsByDate,
    countByDate: countByDate,
    nearestEventDay: nearestEventDay,
    parseHashDay: parseHashDay,
    isFree: isFree,
    priceText: priceText,
    normalizeText: normText
  };

  if (typeof module === "object" && module.exports) {
    module.exports = api;
    return;
  }
  if (typeof document === "undefined") return;

  /* ------------------------------------------------------------------ */
  /* Browser page                                                        */
  /* ------------------------------------------------------------------ */

  var payloadElement = document.getElementById("events-data");
  var DATA = payloadElement ? JSON.parse(payloadElement.textContent || "{}") : { events: [] };
  var EVENTS = Array.isArray(DATA.events) ? DATA.events : [];
  var BY_ID = new Map();
  EVENTS.forEach(function (ev) { BY_ID.set(ev.id, ev); });

  var TODAY = todayInBuenosAires();
  var RANGE = monthRange(TODAY, EVENTS);
  var MIN_MONTH = RANGE.minMonth;
  var MAX_MONTH = RANGE.maxMonth;
  var MONTH_ORDER = RANGE.months;
  var MIN_DATE = MIN_MONTH + "-01";
  var MAX_DATE = isoFor(MAX_MONTH, daysInMonth(MAX_MONTH));
  var BASE_INDEX = eventsByDate(EVENTS, { free: false, big: false, q: "" });
  var currentIndex = BASE_INDEX;
  var dialogCtx = null;

  function $(selector) { return document.querySelector(selector); }

  var els = {
    filters: $("#filters"),
    fFree: $("#f-free"),
    fBig: $("#f-big"),
    fQ: $("#f-q"),
    fClear: $("#f-clear"),
    prevMonth: $("#prev-month"),
    nextMonth: $("#next-month"),
    todayBtn: $("#today-btn"),
    monthName: $("#month-title .month__name"),
    monthYear: $("#month-title .month__year"),
    monthCount: $("#month-count"),
    grid: $("#day-grid"),
    daypanel: $("#daypanel"),
    daypanelTitle: $("#daypanel-title"),
    daypanelSub: $("#daypanel-sub"),
    daypanelList: $("#daypanel-list"),
    prevDay: $("#prev-day"),
    nextDay: $("#next-day"),
    dialog: $("#detail-dialog"),
    detailClose: $("#detail-close"),
    detailPoster: $("#detail-poster"),
    detailWhen: $("#detail-when"),
    detailTitle: $("#detail-title"),
    detailBig: $("#detail-big"),
    detailVenue: $("#detail-venue"),
    detailAddressRow: $("#detail-address-row"),
    detailAddress: $("#detail-address"),
    detailPrice: $("#detail-price"),
    detailSourceRow: $("#detail-source-row"),
    detailSource: $("#detail-source"),
    detailBuy: $("#detail-buy"),
    detailShare: $("#detail-share"),
    detailMaps: $("#detail-maps"),
    detailStatus: $("#detail-status"),
    detailDates: $("#detail-dates"),
    detailDateBtns: $("#detail-date-btns"),
    detailPrev: $("#detail-prev"),
    detailNext: $("#detail-next"),
    detailPos: $("#detail-pos")
  };

  var initialDay = parseHashDay(global.location.hash, MIN_MONTH, MAX_MONTH, TODAY);
  var state = {
    month: monthOf(initialDay),
    day: initialDay,
    filters: { free: false, big: false, q: "" }
  };

  function replaceHash(date) {
    try {
      var hash = "#dia=" + date;
      if (global.location.hash !== hash) {
        global.history.replaceState(null, "", hash);
      }
    } catch (error) {
      /* history may be blocked in a sandbox */
    }
  }

  function pushHash(date) {
    try {
      global.history.pushState(null, "", "#dia=" + date);
    } catch (error) {
      /* history may be blocked in a sandbox */
    }
  }

  function filtersActive() {
    return state.filters.free || state.filters.big || normText(state.filters.q).length > 0;
  }

  function isMobileLayout() {
    return global.matchMedia && global.matchMedia("(max-width: 980px)").matches;
  }

  function motionBehavior() {
    return global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  }

  function clearElement(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function setChildren(node, child) {
    if (node.replaceChildren) {
      node.replaceChildren(child);
      return;
    }
    clearElement(node);
    if (child) node.appendChild(child);
  }

  function svgIcon(kind) {
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    var path = document.createElementNS(NS, "path");
    if (kind === "star") {
      path.setAttribute("d", "M12 2.5c.6 5.1 3.9 8.4 9 9-5.1.6-8.4 3.9-9 9-.6-5.1-3.9-8.4-9-9 5.1-.6 8.4-3.9 9-9Z");
      path.setAttribute("fill", "currentColor");
    } else if (kind === "arrow-left") {
      path.setAttribute("d", "M19 12H5m0 0 6-6m-6 6 6 6");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "2");
      path.setAttribute("stroke-linecap", "round");
      path.setAttribute("stroke-linejoin", "round");
    } else {
      path.setAttribute("d", "M5 12h14m0 0-6-6m6 6-6 6");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "2");
      path.setAttribute("stroke-linecap", "round");
      path.setAttribute("stroke-linejoin", "round");
    }
    svg.appendChild(path);
    return svg;
  }

  function dayAriaLabel(date, count, hasBig, isToday, isPast) {
    var label = dayLabel(date);
    if (count || !isPast) label += ", " + count + " " + plural(count, "evento", "eventos");
    if (hasBig) label += ", gran show";
    if (isToday) label += ", hoy";
    if (isPast) label += ", día pasado";
    return label;
  }

  function makeDayTitle(date, count) {
    var span = document.createElement("span");
    span.textContent = dayLabel(date);
    var sep = document.createElement("span");
    sep.className = "daypanel__sep";
    sep.textContent = "·";
    var total = document.createElement("span");
    total.className = "daypanel__count";
    total.textContent = count + " " + plural(count, "evento", "eventos");
    return [span, document.createTextNode(" "), sep, document.createTextNode(" "), total];
  }

  function renderGrid(opts) {
    opts = opts || {};
    var active = document.activeElement;
    var activeInGrid = Boolean(active && active.closest && active.closest("#day-grid"));
    var activeDate = activeInGrid && active.dataset ? active.dataset.day : null;
    var focusDate = opts.focusGridDate || activeDate;

    var maxCount = 1;
    Object.keys(currentIndex).forEach(function (date) {
      if (currentIndex[date].length > maxCount) maxCount = currentIndex[date].length;
    });

    var cells = monthGrid(state.month);
    var selectedInMonth = monthOf(state.day) === state.month;
    var roveDate = selectedInMonth ? state.day : state.month + "-01";
    if (!selectedInMonth && monthOf(TODAY) === state.month) roveDate = TODAY;

    var frag = document.createDocumentFragment();
    cells.forEach(function (date) {
      if (!date) {
        var blank = document.createElement("span");
        blank.className = "calday calday--blank";
        blank.setAttribute("aria-hidden", "true");
        frag.appendChild(blank);
        return;
      }
      var events = currentIndex[date] || [];
      var count = events.length;
      var hasBig = events.some(function (ev) { return ev.big; });
      var isSelected = date === state.day;
      var isToday = date === TODAY;
      var isPast = date < TODAY;

      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "calday" + (isSelected ? " is-selected" : "") +
        (isToday ? " is-today" : "") + (isPast ? " is-past" : "") +
        (count === 0 ? " is-empty" : "") + (hasBig ? " has-big" : "");
      btn.dataset.day = date;
      btn.setAttribute("aria-pressed", String(isSelected));
      if (isToday) btn.setAttribute("aria-current", "date");
      btn.tabIndex = date === roveDate ? 0 : -1;
      btn.setAttribute("aria-label", dayAriaLabel(date, count, hasBig, isToday, isPast));
      var intensity = count === 0 ? 0 : Math.min(1, count / maxCount);
      var tint = count === 0 ? 0 : 0.035 + 0.115 * intensity;
      if (btn.style && btn.style.setProperty) btn.style.setProperty("--tint", tint.toFixed(3));

      var top = document.createElement("span");
      top.className = "calday__top";
      var num = document.createElement("span");
      num.className = "calday__num";
      num.textContent = String(dayOfMonth(date));
      top.appendChild(num);
      var marks = document.createElement("span");
      marks.className = "calday__marks";
      marks.setAttribute("aria-hidden", "true");
      if (hasBig) {
        var big = document.createElement("span");
        big.className = "calday__mark calday__mark--big";
        big.appendChild(svgIcon("star"));
        marks.appendChild(big);
      }
      top.appendChild(marks);
      btn.appendChild(top);

      var bottom = document.createElement("span");
      bottom.className = "calday__bottom";
      var cnt = document.createElement("span");
      cnt.className = "calday__count";
      var numCount = document.createElement("b");
      numCount.textContent = String(count);
      cnt.appendChild(numCount);
      var evFull = document.createElement("span");
      evFull.className = "calday__ev";
      evFull.textContent = " " + plural(count, "evento", "eventos");
      cnt.appendChild(evFull);
      var evShort = document.createElement("span");
      evShort.className = "calday__ev--short";
      evShort.setAttribute("aria-hidden", "true");
      evShort.textContent = " ev";
      cnt.appendChild(evShort);
      bottom.appendChild(cnt);
      var bar = document.createElement("span");
      bar.className = "calday__bar";
      bar.setAttribute("aria-hidden", "true");
      var fill = document.createElement("i");
      fill.style.width = count === 0 ? "0%" : Math.max(8, Math.round(intensity * 100)) + "%";
      bar.appendChild(fill);
      bottom.appendChild(bar);
      /* The catalog drops past events, so a past day has no count to show. */
      if (count || !isPast) btn.appendChild(bottom);
      frag.appendChild(btn);
    });
    setChildren(els.grid, frag);
    els.grid.setAttribute("aria-label", "Días de " + monthLabel(state.month));
    if (focusDate) {
      var target = els.grid.querySelector('button.calday[data-day="' + focusDate + '"]');
      if (target && target.focus) target.focus();
    }
  }

  function createEventRow(ev, date) {
    var row = document.createElement("div");
    row.className = "event";
    row.dataset.id = ev.id;
    row.dataset.date = date;

    var open = document.createElement("button");
    open.type = "button";
    open.className = "event__open";
    open.dataset.openEvent = "";
    open.dataset.id = ev.id;
    open.dataset.date = date;
    var ariaBits = [ev.title, timeLabel(ev.time), ev.venue, priceText(ev)];
    if (ev.big) ariaBits.push("gran show");
    open.setAttribute("aria-label", "Ver detalle: " + ariaBits.join(", "));

    var time = document.createElement("span");
    time.className = "event__time";
    time.textContent = ev.time || "—";

    var main = document.createElement("span");
    main.className = "event__main";

    var titleLine = document.createElement("span");
    titleLine.className = "event__titleline";
    if (ev.big) {
      var big = document.createElement("span");
      big.className = "event__big";
      big.setAttribute("aria-hidden", "true");
      big.appendChild(svgIcon("star"));
      titleLine.appendChild(big);
    }
    var title = document.createElement("span");
    title.className = "event__title";
    title.textContent = ev.title;
    titleLine.appendChild(title);
    main.appendChild(titleLine);

    var meta = document.createElement("span");
    meta.className = "event__meta";
    var venue = document.createElement("span");
    venue.className = "event__venue";
    venue.textContent = ev.venue;
    meta.appendChild(venue);
    var sep = document.createElement("span");
    sep.className = "event__sep";
    sep.setAttribute("aria-hidden", "true");
    sep.textContent = "·";
    meta.appendChild(sep);
    var price = document.createElement("span");
    price.className = "event__price" + (isFree(ev) ? " is-free" : "");
    price.textContent = priceText(ev);
    meta.appendChild(price);
    main.appendChild(meta);

    open.appendChild(time);
    open.appendChild(main);
    row.appendChild(open);
    return row;
  }

  function makeEmpty(titleText, bodyText, actions) {
    var box = document.createElement("div");
    box.className = "empty";
    var heading = document.createElement("h3");
    heading.textContent = titleText;
    box.appendChild(heading);
    if (bodyText) {
      var p = document.createElement("p");
      p.textContent = bodyText;
      box.appendChild(p);
    }
    if (actions && actions.length) {
      var row = document.createElement("div");
      row.className = "empty__actions";
      actions.forEach(function (action) { row.appendChild(action); });
      box.appendChild(row);
    }
    return box;
  }

  function makeClearButton() {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn--soft";
    btn.dataset.clearFilters = "";
    btn.textContent = "Limpiar filtros";
    return btn;
  }

  function makeNearButton(date, direction) {
    var count = (currentIndex[date] || []).length;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "nearbtn";
    btn.dataset.gotoDay = date;
    var label = direction < 0 ? "Día anterior con eventos" : "Día siguiente con eventos";
    btn.setAttribute("aria-label", label + ": " + dayLabel(date) + ", " + count + " " + plural(count, "evento", "eventos"));
    var icon = svgIcon(direction < 0 ? "arrow-left" : "arrow-right");
    var text = document.createElement("span");
    text.textContent = shortDate(date, state.day) + " · " + count + " " + plural(count, "evento", "eventos");
    if (direction < 0) {
      btn.appendChild(icon);
      btn.appendChild(text);
    } else {
      btn.appendChild(text);
      btn.appendChild(icon);
    }
    return btn;
  }

  function renderDayPanel() {
    var events = currentIndex[state.day] || [];
    var base = BASE_INDEX[state.day] || [];
    var n = events.length;
    if (els.daypanelTitle.replaceChildren) {
      els.daypanelTitle.replaceChildren.apply(els.daypanelTitle, makeDayTitle(state.day, n));
    } else {
      clearElement(els.daypanelTitle);
      makeDayTitle(state.day, n).forEach(function (node) { els.daypanelTitle.appendChild(node); });
    }
    var showSub = filtersActive() && base.length > 0;
    els.daypanelSub.hidden = !showSub;
    if (showSub) {
      els.daypanelSub.textContent = n + " de " + base.length + " " +
        plural(base.length, "evento", "eventos") + " con los filtros activos";
    } else {
      els.daypanelSub.textContent = "";
    }
    els.prevDay.disabled = state.day <= MIN_DATE;
    els.nextDay.disabled = state.day >= MAX_DATE;
    els.prevDay.setAttribute("aria-label", "Día anterior" + (state.day > MIN_DATE ? ": " + dayLabel(addDays(state.day, -1)) : ""));
    els.nextDay.setAttribute("aria-label", "Día siguiente" + (state.day < MAX_DATE ? ": " + dayLabel(addDays(state.day, 1)) : ""));

    clearElement(els.daypanelList);
    els.daypanelList.scrollTop = 0;
    if (n > 0) {
      var frag = document.createDocumentFragment();
      events.forEach(function (ev) { frag.appendChild(createEventRow(ev, state.day)); });
      els.daypanelList.appendChild(frag);
      return;
    }
    if (base.length > 0) {
      els.daypanelList.appendChild(makeEmpty(
        "Los filtros ocultan los eventos de este día.",
        "Hay " + base.length + " " + plural(base.length, "evento", "eventos") +
          " en esta fecha. Probá con otros filtros o limpialos.",
        [makeClearButton()]
      ));
      return;
    }
    var prev = nearestEventDay(currentIndex, state.day, -1);
    var next = nearestEventDay(currentIndex, state.day, 1);
    var actions = [];
    if (prev) actions.push(makeNearButton(prev, -1));
    if (next) actions.push(makeNearButton(next, 1));
    if (filtersActive()) actions.push(makeClearButton());
    var body = "Elegí un día cercano con eventos.";
    if (!prev && !next) body = "No hay días cercanos con eventos para estos filtros.";
    els.daypanelList.appendChild(makeEmpty(state.day < TODAY ? "Este día ya pasó." : "No hay eventos este día.", body, actions));
  }

  function monthTotal(ym) {
    var total = 0;
    var totalDays = daysInMonth(ym);
    for (var d = 1; d <= totalDays; d++) {
      total += (currentIndex[isoFor(ym, d)] || []).length;
    }
    return total;
  }

  function renderCalendar(opts) {
    var label = monthLabel(state.month);
    var parts = label.split(" ");
    els.monthName.textContent = parts[0];
    els.monthYear.textContent = parts.slice(1).join(" ");
    var total = monthTotal(state.month);
    els.monthCount.textContent = total + " " + plural(total, "evento", "eventos") +
      (filtersActive() ? " con filtros" : "");
    els.prevMonth.disabled = state.month === MIN_MONTH;
    els.nextMonth.disabled = state.month === MAX_MONTH;
    renderGrid(opts);
    renderDayPanel();
  }

  function syncControls() {
    els.fFree.classList.toggle("is-on", state.filters.free);
    els.fFree.setAttribute("aria-pressed", String(state.filters.free));
    els.fBig.classList.toggle("is-on", state.filters.big);
    els.fBig.setAttribute("aria-pressed", String(state.filters.big));
    if (els.fQ.value !== state.filters.q) els.fQ.value = state.filters.q;
    els.fClear.disabled = !filtersActive();
  }

  function renderAll(opts) {
    opts = opts || {};
    currentIndex = eventsByDate(EVENTS, state.filters);
    syncControls();
    renderCalendar(opts);
  }

  function maybeScrollPanelToView() {
    if (!isMobileLayout()) return;
    var rect = els.daypanel.getBoundingClientRect();
    var vh = global.innerHeight || document.documentElement.clientHeight;
    if (rect.top > vh * 0.58 || rect.bottom < 160) {
      els.daypanel.scrollIntoView({ behavior: motionBehavior(), block: "start" });
    }
  }

  function focusDayNav(which) {
    var btn = which === "prev" ? els.prevDay : els.nextDay;
    if (!btn.disabled) { btn.focus(); return; }
    var other = which === "prev" ? els.nextDay : els.prevDay;
    if (!other.disabled) other.focus();
    else els.daypanelTitle.focus();
  }

  function selectDay(date, opts) {
    opts = opts || {};
    if (!isValidIsoDate(date) || date < MIN_DATE || date > MAX_DATE) return;
    var changed = date !== state.day;
    if (changed && opts.history !== false) pushHash(date);
    state.day = date;
    state.month = monthOf(date);
    renderAll({ focusGridDate: opts.gridFocusDate || null });
    if (opts.focus === "panelTitle") {
      els.daypanelTitle.focus();
    } else if (opts.focus === "daypanel-prev") {
      focusDayNav("prev");
    } else if (opts.focus === "daypanel-next") {
      focusDayNav("next");
    }
    if (opts.scrollPanel !== false) maybeScrollPanelToView();
  }

  function changeMonth(delta) {
    var idx = MONTH_ORDER.indexOf(state.month);
    var next = MONTH_ORDER[idx + delta];
    if (!next) return;
    var active = document.activeElement;
    var dayNum = dayOfMonth(state.day);
    var targetDay = next === monthOf(TODAY) ? TODAY : isoFor(next, Math.min(dayNum, daysInMonth(next)));
    state.month = next;
    state.day = targetDay;
    pushHash(targetDay);
    renderAll();
    if (active === els.prevMonth && els.prevMonth.disabled) {
      if (!els.nextMonth.disabled) els.nextMonth.focus();
      else els.todayBtn.focus();
    } else if (active === els.nextMonth && els.nextMonth.disabled) {
      if (!els.prevMonth.disabled) els.prevMonth.focus();
      else els.todayBtn.focus();
    }
  }

  function clearFilters(opts) {
    opts = opts || {};
    state.filters = { free: false, big: false, q: "" };
    els.fQ.value = "";
    renderAll();
    if (opts.focus === "panel") els.daypanelTitle.focus();
    else if (opts.focus === "search") els.fQ.focus();
  }

  function variantFor(text) {
    var seed = String(text || "");
    var sum = 0;
    for (var i = 0; i < seed.length; i++) sum += seed.charCodeAt(i);
    return sum % 4;
  }

  function fallbackPoster(ev) {
    var poster = els.detailPoster;
    poster.className = "detail__poster detail__poster--type t" + variantFor(ev.venue || ev.title);
    poster.setAttribute("aria-hidden", "true");
    clearElement(poster);
    var label = document.createElement("b");
    label.textContent = ev.title;
    poster.appendChild(label);
  }

  function renderPoster(ev) {
    var poster = els.detailPoster;
    poster.className = "detail__poster";
    poster.setAttribute("aria-hidden", "true");
    clearElement(poster);
    if (!ev.image_url) {
      fallbackPoster(ev);
      return;
    }
    var failed = false;
    var img = document.createElement("img");
    function fail() {
      if (failed) return;
      failed = true;
      fallbackPoster(ev);
    }
    img.addEventListener("error", fail);
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    img.setAttribute("referrerpolicy", "no-referrer");
    img.setAttribute("data-thumb", "");
    img.src = ev.image_url;
    poster.appendChild(img);
    if (img.complete && img.naturalWidth === 0) fail();
  }

  function mapsUrl(ev) {
    return "https://www.google.com/maps/search/?api=1&query=" +
      encodeURIComponent(ev.address + ", " + ev.venue);
  }

  function renderDialog() {
    if (!dialogCtx) return;
    var ev = dialogCtx.list[dialogCtx.index];
    if (!ev) return;
    var date = dialogCtx.date;
    dialogCtx.eventId = ev.id;

    renderPoster(ev);
    els.detailWhen.textContent = dayLabel(date) + " · " +
      (ev.time ? ev.time + " hs" : "Horario a confirmar");
    els.detailTitle.textContent = ev.title;
    els.detailBig.hidden = !ev.big;
    els.detailVenue.textContent = ev.venue;
    if (ev.address) {
      els.detailAddressRow.hidden = false;
      els.detailAddress.textContent = ev.address;
    } else {
      els.detailAddressRow.hidden = true;
      els.detailAddress.textContent = "";
    }
    els.detailPrice.textContent = priceText(ev);
    els.detailPrice.classList.toggle("is-free", isFree(ev));

    clearElement(els.detailBuy);
    if (ev.ticket_url) {
      var buy = document.createElement("a");
      buy.className = "btn btn--primary";
      buy.href = ev.ticket_url;
      buy.target = "_blank";
      buy.rel = "noopener";
      buy.setAttribute("data-outbound", "ticket");
      buy.setAttribute("data-event-id", ev.id);
      buy.textContent = ev.seller ? "Comprar en " + ev.seller + " ↗" : "Comprar ↗";
      els.detailBuy.appendChild(buy);
    } else if (ev.primary_url) {
      var primary = document.createElement("a");
      primary.className = "btn btn--ghost";
      primary.href = ev.primary_url;
      primary.target = "_blank";
      primary.rel = "noopener";
      primary.textContent = "Ver en " + (ev.primary_label || "la fuente") + " ↗";
      els.detailBuy.appendChild(primary);
    }

    clearElement(els.detailSource);
    if (ev.source_label) {
      els.detailSourceRow.hidden = false;
      if (ev.source_url && ev.source_url !== ev.ticket_url) {
        var source = document.createElement("a");
        source.href = ev.source_url;
        source.target = "_blank";
        source.rel = "noopener";
        source.textContent = "Ver en " + ev.source_label + " ↗";
        els.detailSource.appendChild(source);
      } else {
        els.detailSource.textContent = ev.source_label;
      }
    } else {
      els.detailSourceRow.hidden = true;
    }

    if (ev.address) {
      els.detailMaps.hidden = false;
      els.detailMaps.href = mapsUrl(ev);
      els.detailMaps.setAttribute("aria-label", "Cómo llegar a " + ev.venue + ", " + ev.address);
    } else {
      els.detailMaps.hidden = true;
      els.detailMaps.removeAttribute("href");
      els.detailMaps.removeAttribute("aria-label");
    }

    var otherDates = (ev.dates || []).filter(function (d) { return d !== date; }).sort();
    els.detailDates.hidden = otherDates.length === 0;
    clearElement(els.detailDateBtns);
    otherDates.forEach(function (d) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "datebtn";
      btn.dataset.jumpDate = d;
      btn.setAttribute("aria-label", "Ir al " + dayLabel(d) +
        (yearOf(d) !== yearOf(date) ? " de " + yearOf(d) : ""));
      btn.textContent = shortDate(d, date);
      els.detailDateBtns.appendChild(btn);
    });

    els.detailPos.textContent = (dialogCtx.index + 1) + " de " + dialogCtx.list.length;
    els.detailPrev.disabled = dialogCtx.index <= 0;
    els.detailNext.disabled = dialogCtx.index >= dialogCtx.list.length - 1;
    var prevEv = dialogCtx.list[dialogCtx.index - 1];
    var nextEv = dialogCtx.list[dialogCtx.index + 1];
    els.detailPrev.setAttribute("aria-label", prevEv ? "Evento anterior: " + prevEv.title : "Evento anterior");
    els.detailNext.setAttribute("aria-label", nextEv ? "Evento siguiente: " + nextEv.title : "Evento siguiente");
    els.detailStatus.textContent = "";
  }

  function openDetail(id, date, trigger, list) {
    var ev = BY_ID.get(id);
    if (!ev) return;
    var items = Array.isArray(list) && list.length ? list.slice() : [ev];
    if (!items.some(function (item) { return item.id === id; })) items = [ev];
    var index = items.findIndex(function (item) { return item.id === id; });
    if (index < 0) index = 0;
    dialogCtx = { date: date, eventId: id, list: items, index: index, trigger: trigger || null };
    renderDialog();
    if (!els.dialog.open) {
      if (typeof els.dialog.showModal === "function") {
        try {
          els.dialog.showModal();
        } catch (error) {
          els.dialog.setAttribute("open", "");
        }
      } else {
        els.dialog.setAttribute("open", "");
      }
    }
    document.body.classList.add("dialog-open");
    els.detailClose.focus();
  }

  function closeDetail(opts) {
    opts = opts || {};
    var ctx = dialogCtx;
    dialogCtx = null;
    if (els.dialog.open) {
      try { els.dialog.close(); } catch (error) { els.dialog.removeAttribute("open"); }
    } else {
      els.dialog.removeAttribute("open");
    }
    document.body.classList.remove("dialog-open");
    if (els.detailStatus) els.detailStatus.textContent = "";
    if (opts.skipFocus) return;
    var trigger = ctx && ctx.trigger;
    if (trigger && trigger.isConnected) { trigger.focus(); return; }
    els.daypanelTitle.focus();
  }

  function openDetailFromRow(id, date, trigger) {
    openDetail(id, date, trigger, currentIndex[date] || []);
  }

  function stepDialog(delta) {
    if (!dialogCtx) return;
    var nextIndex = dialogCtx.index + delta;
    if (nextIndex < 0 || nextIndex >= dialogCtx.list.length) return;
    dialogCtx.index = nextIndex;
    dialogCtx.eventId = dialogCtx.list[nextIndex].id;
    renderDialog();
    var dest = delta > 0 ? els.detailNext : els.detailPrev;
    if (!dest.disabled) { dest.focus(); return; }
    var other = delta > 0 ? els.detailPrev : els.detailNext;
    if (!other.disabled) other.focus();
    else els.detailClose.focus();
  }

  function handleEventAreaClick(event, source) {
    var clearBtn = event.target.closest("[data-clear-filters]");
    if (clearBtn) {
      event.preventDefault();
      clearFilters({ focus: source === "panel" ? "panel" : "search" });
      return true;
    }
    var openBtn = event.target.closest("[data-open-event]");
    if (openBtn) {
      event.preventDefault();
      openDetailFromRow(openBtn.dataset.id, openBtn.dataset.date, openBtn);
      return true;
    }
    var row = event.target.closest(".event");
    if (row && !event.target.closest("button, a")) {
      var trigger = row.querySelector("[data-open-event]");
      openDetailFromRow(row.dataset.id, row.dataset.date, trigger || row);
      return true;
    }
    return false;
  }

  /* events wiring */
  els.grid.addEventListener("click", function (event) {
    var btn = event.target.closest("button.calday[data-day]");
    if (!btn) return;
    var date = btn.dataset.day;
    if (date === state.day) {
      if (isMobileLayout()) maybeScrollPanelToView();
      return;
    }
    selectDay(date, { gridFocusDate: date });
  });

  els.grid.addEventListener("keydown", function (event) {
    var btn = event.target.closest("button.calday[data-day]");
    if (!btn) return;
    var target = null;
    if (event.key === "ArrowLeft") target = addDays(btn.dataset.day, -1);
    else if (event.key === "ArrowRight") target = addDays(btn.dataset.day, 1);
    else if (event.key === "ArrowUp") target = addDays(btn.dataset.day, -7);
    else if (event.key === "ArrowDown") target = addDays(btn.dataset.day, 7);
    else return;
    event.preventDefault();
    if (!isValidIsoDate(target) || target < MIN_DATE || target > MAX_DATE) return;
    selectDay(target, { gridFocusDate: target });
  });

  els.daypanelList.addEventListener("click", function (event) {
    if (handleEventAreaClick(event, "panel")) return;
    var near = event.target.closest("[data-goto-day]");
    if (near) {
      event.preventDefault();
      selectDay(near.dataset.gotoDay, { focus: "panelTitle" });
    }
  });

  els.prevMonth.addEventListener("click", function () { changeMonth(-1); });
  els.nextMonth.addEventListener("click", function () { changeMonth(1); });
  els.todayBtn.addEventListener("click", function () {
    selectDay(TODAY, { focus: null });
  });
  els.prevDay.addEventListener("click", function () {
    var target = addDays(state.day, -1);
    if (!isValidIsoDate(target) || target < MIN_DATE) return;
    selectDay(target, { focus: "daypanel-prev" });
  });
  els.nextDay.addEventListener("click", function () {
    var target = addDays(state.day, 1);
    if (!isValidIsoDate(target) || target > MAX_DATE) return;
    selectDay(target, { focus: "daypanel-next" });
  });

  els.fFree.addEventListener("click", function () {
    state.filters.free = !state.filters.free;
    renderAll();
  });
  els.fBig.addEventListener("click", function () {
    state.filters.big = !state.filters.big;
    renderAll();
  });
  els.fQ.addEventListener("input", function () {
    state.filters.q = els.fQ.value;
    renderAll();
  });
  els.fClear.addEventListener("click", function () { clearFilters({ focus: "search" }); });

  els.detailClose.addEventListener("click", function () { closeDetail(); });
  els.dialog.addEventListener("click", function (event) {
    if (event.target === els.dialog) closeDetail();
  });
  els.dialog.addEventListener("cancel", function (event) {
    event.preventDefault();
    closeDetail();
  });
  els.dialog.addEventListener("close", function () {
    document.body.classList.remove("dialog-open");
  });
  els.dialog.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && els.dialog.open) {
      event.preventDefault();
      closeDetail();
    }
  });
  els.detailPrev.addEventListener("click", function () { stepDialog(-1); });
  els.detailNext.addEventListener("click", function () { stepDialog(1); });

  els.detailShare.addEventListener("click", function () {
    if (!dialogCtx) return;
    var ev = BY_ID.get(dialogCtx.eventId);
    if (!ev) return;
    var url = global.location.href.split("#")[0] + "#dia=" + encodeURIComponent(dialogCtx.date);
    function setStatus(message) {
      if (els.detailStatus) els.detailStatus.textContent = message;
    }
    function copyFallback() {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(url).then(function () {
          setStatus("Link copiado");
        }, function () {
          setStatus("Copiá el link desde la barra del navegador.");
        });
        return;
      }
      setStatus("Copiá el link desde la barra del navegador.");
    }
    if (navigator.share) {
      navigator.share({ title: ev.title, url: url }).then(function () {
        setStatus("Link compartido");
      }, function (error) {
        if (error && error.name === "AbortError") return;
        copyFallback();
      });
      return;
    }
    copyFallback();
  });

  els.detailDateBtns.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-jump-date]");
    if (!btn || !dialogCtx) return;
    var target = btn.dataset.jumpDate;
    closeDetail({ skipFocus: true });
    if (!isValidIsoDate(target) || target < MIN_DATE || target > MAX_DATE) return;
    selectDay(target, { focus: "panelTitle" });
  });

  function syncFromHash() {
    var day = parseHashDay(global.location.hash, MIN_MONTH, MAX_MONTH, TODAY);
    replaceHash(day);
    if (day === state.day && state.month === monthOf(day)) return;
    if (dialogCtx) closeDetail({ skipFocus: true });
    state.day = day;
    state.month = monthOf(day);
    renderAll({ focusGridDate: day });
  }

  if (global.addEventListener) {
    global.addEventListener("popstate", syncFromHash);
    global.addEventListener("hashchange", syncFromHash);
  }

  replaceHash(initialDay);
  renderAll();
})(typeof globalThis !== "undefined" ? globalThis : this);
