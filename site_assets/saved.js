/* Cartelera MDP — Mis eventos.
   One small shared module for the home and the calendar page: saved entries
   live in localStorage under a project-specific key, with an in-memory
   fallback, validated snapshots per event + date and a storage listener for
   other tabs. Pure helpers are exported for Node tests. */
(function (global) {
  "use strict";

  var STORAGE_KEY = "cartelera-mdp-mis-eventos-v1";
  var ISO_RE = /^\d{4}-\d{2}-\d{2}$/;

  function isValidIsoDate(value) {
    if (typeof value !== "string" || !ISO_RE.test(value)) return false;
    var parts = value.split("-").map(Number);
    var dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return (
      dt.getUTCFullYear() === parts[0] &&
      dt.getUTCMonth() === parts[1] - 1 &&
      dt.getUTCDate() === parts[2]
    );
  }

  function makeEntry(id, date, title, venue, time) {
    if (typeof id !== "string" || !id.trim()) return null;
    if (!isValidIsoDate(date)) return null;
    if (typeof title !== "string" || !title.trim()) return null;
    if (typeof venue !== "string") return null;
    if (time !== undefined && time !== null && typeof time !== "string") return null;
    return {
      id: id,
      date: date,
      title: title,
      venue: venue,
      time: typeof time === "string" && time.trim() ? time : null
    };
  }

  function sanitizeEntry(item) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    return makeEntry(item.id, item.date, item.title, item.venue, item.time);
  }

  function copyEntry(entry) {
    return makeEntry(entry.id, entry.date, entry.title, entry.venue, entry.time);
  }

  function parseStored(raw) {
    if (typeof raw !== "string" || !raw.trim()) return [];
    var parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      return [];
    }
    if (!Array.isArray(parsed)) return [];
    var out = [];
    var seen = {};
    for (var i = 0; i < parsed.length; i++) {
      var entry = sanitizeEntry(parsed[i]);
      if (!entry) continue;
      var key = entry.date + "|" + entry.id;
      if (seen[key]) continue;
      seen[key] = true;
      out.push(entry);
    }
    return out;
  }

  function serializeEntries(entries) {
    var clean = [];
    (entries || []).forEach(function (entry) {
      var normalized = sanitizeEntry(entry);
      if (normalized) clean.push(normalized);
    });
    return JSON.stringify(clean);
  }

  function hasEntry(entries, date, id) {
    return Boolean(findEntry(entries, date, id));
  }

  function findEntry(entries, date, id) {
    var list = entries || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].date === date && list[i].id === id) return copyEntry(list[i]);
    }
    return null;
  }

  function upsertEntry(entries, entry) {
    var clean = sanitizeEntry(entry);
    var list = (entries || []).map(copyEntry).filter(Boolean);
    if (!clean) return list;
    for (var i = 0; i < list.length; i++) {
      if (list[i].date === clean.date && list[i].id === clean.id) {
        list[i] = clean;
        return list;
      }
    }
    list.push(clean);
    return list;
  }

  function removeEntry(entries, date, id) {
    return (entries || [])
      .filter(function (entry) { return !(entry.date === date && entry.id === id); })
      .map(copyEntry)
      .filter(Boolean);
  }

  function matchKey(title, venue) {
    return (String(title || "") + "|" + String(venue || ""))
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  /* Catalogue ids carry the first upcoming date, so a show with several nights
     gets a new id after each one. An entry whose id is gone takes the id of the
     event with the same title and venue that plays on the saved date. */
  function reconcileEntries(entries, events) {
    var byId = {};
    var byKey = {};
    (events || []).forEach(function (ev) {
      byId[ev.id] = ev;
      (ev.dates || []).forEach(function (date) {
        byKey[date + "|" + matchKey(ev.title, ev.venue)] = ev.id;
      });
    });
    return (entries || []).reduce(function (list, entry) {
      var known = Object.prototype.hasOwnProperty.call(byId, entry.id) &&
        byId[entry.id].dates.indexOf(entry.date) !== -1;
      var id = known ? entry.id : byKey[entry.date + "|" + matchKey(entry.title, entry.venue)] || entry.id;
      if (!hasEntry(list, entry.date, id)) {
        list.push(makeEntry(id, entry.date, entry.title, entry.venue, entry.time));
      }
      return list;
    }, []);
  }

  function savedCount(entries, date) {
    var count = 0;
    (entries || []).forEach(function (entry) {
      if (entry.date === date) count++;
    });
    return count;
  }

  function catalogGet(catalogById, id) {
    if (!catalogById) return null;
    if (typeof catalogById.get === "function") return catalogById.get(id) || null;
    if (Object.prototype.hasOwnProperty.call(catalogById, id)) return catalogById[id] || null;
    return null;
  }

  function timeSort(time) {
    if (!time) return 9999;
    var match = /^(\d{1,2}):(\d{2})/.exec(time);
    return match ? Number(match[1]) * 60 + Number(match[2]) : 9999;
  }

  function resolveEntries(entries, catalogById) {
    var items = [];
    (entries || []).forEach(function (raw) {
      var entry = sanitizeEntry(raw);
      if (!entry) return;
      var ev = catalogGet(catalogById, entry.id);
      var inCatalog = Boolean(
        ev && (!Array.isArray(ev.dates) || ev.dates.indexOf(entry.date) !== -1)
      );
      if (inCatalog) {
        items.push({
          id: entry.id,
          date: entry.date,
          title: typeof ev.title === "string" && ev.title ? ev.title : entry.title,
          venue: typeof ev.venue === "string" ? ev.venue : entry.venue,
          time: ev.time === undefined ? entry.time : (ev.time || null),
          snapshot: entry,
          event: ev,
          missing: false
        });
      } else {
        items.push({
          id: entry.id,
          date: entry.date,
          title: entry.title,
          venue: entry.venue,
          time: entry.time,
          snapshot: entry,
          event: null,
          missing: true
        });
      }
    });
    items.sort(function (a, b) {
      if (a.date !== b.date) return a.date < b.date ? -1 : 1;
      var ta = timeSort(a.time);
      var tb = timeSort(b.time);
      if (ta !== tb) return ta - tb;
      var byTitle = String(a.title || "").localeCompare(String(b.title || ""), "es");
      if (byTitle !== 0) return byTitle;
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    return items;
  }

  function groupSaved(entries, catalogById, todayIso) {
    var items = resolveEntries(entries, catalogById);
    var upcoming = [];
    var past = [];
    var currentDate = null;
    var currentGroup = null;
    items.forEach(function (item) {
      if (item.date !== currentDate) {
        currentDate = item.date;
        currentGroup = { date: item.date, items: [], count: 0 };
        if (item.date < todayIso) past.push(currentGroup);
        else upcoming.push(currentGroup);
      }
      currentGroup.items.push(item);
      currentGroup.count = currentGroup.items.length;
    });
    return { total: items.length, upcoming: upcoming, past: past };
  }

  function dayNotice(count) {
    if (count < 2) return null;
    return "Tenés " + count + " eventos este día";
  }

  function savedLinkLabel(count) {
    if (!count) return "Mis eventos";
    return "Mis eventos, " + count + " " + (count === 1 ? "guardado" : "guardados");
  }

  function createStore(storage, key) {
    var storageKey = key || STORAGE_KEY;
    var entries = [];
    var listeners = [];

    function notify(info) {
      listeners.slice().forEach(function (listener) {
        listener(info || {});
      });
    }

    function load() {
      try {
        if (storage && typeof storage.getItem === "function") {
          entries = parseStored(storage.getItem(storageKey));
        }
      } catch (error) {
        /* localStorage blocked: keep the in-memory list */
      }
      return entries.map(copyEntry);
    }

    function write() {
      try {
        if (storage && typeof storage.setItem === "function") {
          storage.setItem(storageKey, JSON.stringify(entries));
        }
      } catch (error) {
        /* private mode or quota: the in-memory list still works */
      }
    }

    function all() { return entries.map(copyEntry); }
    function count() { return entries.length; }
    function has(date, id) { return hasEntry(entries, date, id); }
    function find(date, id) { return findEntry(entries, date, id); }

    function add(entry) {
      var clean = sanitizeEntry(entry);
      if (!clean) return false;
      entries = upsertEntry(entries, clean);
      write();
      notify({ type: "add", entry: copyEntry(clean) });
      return true;
    }

    function remove(date, id) {
      var existing = findEntry(entries, date, id);
      if (!existing) return null;
      entries = removeEntry(entries, date, id);
      write();
      notify({ type: "remove", entry: existing });
      return existing;
    }

    function toggle(entry) {
      var clean = sanitizeEntry(entry);
      if (!clean) return false;
      if (has(clean.date, clean.id)) {
        remove(clean.date, clean.id);
        return false;
      }
      return add(clean);
    }

    function reconcile(events) {
      var next = reconcileEntries(entries, events);
      if (JSON.stringify(next) === JSON.stringify(entries)) return;
      entries = next;
      write();
      notify({ type: "reconcile" });
    }

    function reload(raw) {
      entries = parseStored(raw);
      notify({ type: "storage" });
    }

    function onChange(listener) {
      if (typeof listener !== "function") return function () {};
      listeners.push(listener);
      return function () {
        var index = listeners.indexOf(listener);
        if (index !== -1) listeners.splice(index, 1);
      };
    }

    return {
      key: storageKey,
      load: load,
      all: all,
      count: count,
      has: has,
      find: find,
      add: add,
      remove: remove,
      toggle: toggle,
      reconcile: reconcile,
      reload: reload,
      onChange: onChange
    };
  }

  var api = {
    STORAGE_KEY: STORAGE_KEY,
    isValidIsoDate: isValidIsoDate,
    makeEntry: makeEntry,
    parseStored: parseStored,
    serializeEntries: serializeEntries,
    hasEntry: hasEntry,
    findEntry: findEntry,
    upsertEntry: upsertEntry,
    removeEntry: removeEntry,
    savedCount: savedCount,
    resolveEntries: resolveEntries,
    groupSaved: groupSaved,
    dayNotice: dayNotice,
    savedLinkLabel: savedLinkLabel,
    createStore: createStore
  };

  if (typeof module === "object" && module.exports) {
    module.exports = api;
    return;
  }
  if (typeof document === "undefined") return;

  function browserStorage() {
    try {
      var local = global.localStorage;
      if (local && typeof local.getItem === "function" && typeof local.setItem === "function") {
        return local;
      }
    } catch (error) {
      /* fall through to memory */
    }
    var memory = {};
    return {
      getItem: function (key) {
        return Object.prototype.hasOwnProperty.call(memory, key) ? memory[key] : null;
      },
      setItem: function (key, value) {
        memory[key] = String(value);
      },
      removeItem: function (key) {
        delete memory[key];
      }
    };
  }

  function updateBadges() {
    var total = store.count();
    var links = document.querySelectorAll("[data-saved-link]");
    for (var i = 0; i < links.length; i++) {
      links[i].setAttribute("aria-label", savedLinkLabel(total));
    }
    var badges = document.querySelectorAll("[data-saved-count]");
    for (var j = 0; j < badges.length; j++) {
      badges[j].textContent = String(total);
      if (total > 0) badges[j].removeAttribute("hidden");
      else badges[j].setAttribute("hidden", "");
    }
  }

  var store = createStore(browserStorage(), STORAGE_KEY);
  store.load();
  store.onChange(updateBadges);
  updateBadges();
  if (document.readyState === "loading" && document.addEventListener) {
    document.addEventListener("DOMContentLoaded", updateBadges);
  }
  if (global.addEventListener) {
    global.addEventListener("storage", function (event) {
      if (!event) return;
      if (event.key === STORAGE_KEY || event.key === null) {
        store.reload(event.key === null ? "" : (event.newValue == null ? "" : event.newValue));
      }
    });
  }

  api.store = store;
  api.refresh = updateBadges;
  global.CarteleraSaved = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
