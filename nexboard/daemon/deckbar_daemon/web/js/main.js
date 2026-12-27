/* Web-UI: Gerüst (Seitenleiste, Kopfzeile), Router, Dashboard, Modulverwaltung, Einstellungen.
   Jedes Modul hat eine eigene Datei in js/modules/ mit seinen Seiten (pages), Dashboard-Karte und Status.
   Ein Modul kann mehrere Seiten haben (Radar: Warnungen, Radar & Karte); die Seitenleiste zeigt Seiten. */
import {
  fill, $, el, icon, glyph, api, S, on, emit, connectLive, loadIcons, mod, modOn, setModule, modIcon, toast,
  setSaveState, sw, field, select, button, chip, callout, card, closedCard, settingsRow, seg, throttle, dpsDiff,
} from "./core.js";
import { schemaForm } from "./form.js";
import { setupPage } from "./setup.js";
import deck from "./modules/deck.js";
import dps from "./modules/aion2-dps.js";
import overlay, { cmd as overlayCommand } from "./modules/aion2-overlay.js";
import runs from "./modules/aion2-runs.js";
import radar, { fieldBosses, warnings } from "./modules/aion2-radar.js";
import schedule from "./modules/aion2-schedule.js";
import plugins from "./modules/aion2-plugins.js";
import poeClient from "./modules/poe-client.js";
import poeLeveling from "./modules/poe-leveling.js";
import hub from "./modules/hub.js";
import updates from "./modules/updates.js";

export const BRAND = "NexBoard";
// Reihenfolge = Reihenfolge in der Seitenleiste je Bereich (Im Spiel: Overlay, Warnungen, Radar & Karte, Termine,
// Kampfdaten, Plugins)
const UI = {
  "aion2.overlay": overlay, "aion2.warnings": warnings, "aion2.radar": radar, "aion2.field_bosses": fieldBosses,
  "aion2.schedule": schedule, "aion2.dps": dps, "aion2.effects": { pages: [], home: "aion2.dps" }, "aion2.plugins": plugins,
  "poe1.leveling": poeLeveling("poe1"), "poe1.client": poeClient("poe1", "Path of Exile"),
  "poe2.leveling": poeLeveling("poe2"), "poe2.client": poeClient("poe2", "Path of Exile 2"), deck, "aion2.runs": runs, hub, updates,
};
// Seiten-ID → { page, mid }; die erste Seite eines Moduls trägt meist seine ID
const PAGES = new Map(Object.entries(UI).flatMap(([mid, ui]) => ui.pages.map((page) => [page.id, { page, mid }])));
// Module ohne eigene Seite nennen die Seite, auf der sie stehen (home)
const firstPage = (mid) => UI[mid]?.pages[0]?.id ?? UI[mid]?.home ?? mid;
// In der Gruppe eines Spiels steht dessen Name nicht noch einmal vor jeder Seite
const shortName = (m) => m.name.replace(/^(AION 2|PoE 1|PoE 2) · /, "");
// Bereiche mit einem Spiel dahinter und die Symbole der aufklappbaren Gruppen
const GAMES = ["aion2", "poe1", "poe2"];
const GROUP_ICON = { aion2: "sword-cross", poe1: "gamepad-variant", poe2: "gamepad-variant", system: "cog" };
const NAV_OPEN_KEY = "nexboard.nav.open";
const SYSTEM = [
  { id: "setup", name: "Einrichtung", icon: "star-four-points" },
  { id: "modules", name: "Module", icon: "puzzle" },
  { id: "settings", name: "Einstellungen", icon: "cog" },
];

let unmount = [];
let route = { page: "dashboard", tab: null };

/* ================================================================ Router */
function parseHash() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (!parts.length) return { page: "dashboard", tab: null };
  return { page: parts[0], tab: parts[1] || null };
}

export function go(page, tab) {
  location.hash = `#/${page === "dashboard" ? "" : encodeURIComponent(page) + (tab ? `/${encodeURIComponent(tab)}` : "")}`;
}

function render() {
  for (const fn of unmount) { try { fn(); } catch (e) { console.error(e); } }
  unmount = [];
  route = parseHash();
  document.body.classList.remove("nav-open");
  const ctx = { onUnmount: (fn) => unmount.push(fn), go };
  const view = $("view");
  let content, title, crumb, tabs = null;
  if (route.page === "dashboard") {
    title = "Übersicht";
    crumb = BRAND;
    content = dashboard(ctx);
  } else if (route.page === "setup") {
    title = "Einrichtung";
    crumb = "System";
    content = setupPage(ctx, go);
  } else if (route.page === "modules") {
    title = "Module";
    crumb = "System";
    content = modulesPage(ctx);
  } else if (route.page === "settings") {
    title = "Einstellungen";
    crumb = "System";
    content = settingsPage(ctx);
  } else if (PAGES.has(route.page) && mod(PAGES.get(route.page).mid)) {
    const { page, mid } = PAGES.get(route.page);
    const m = mod(mid);
    title = page.name || shortName(m);
    crumb = S.modules.categories[m.category] || "Module";
    if (crumb === title) crumb = BRAND; // Bereich mit nur einer Seite (Touch-Leiste, NexHub)
    const pageTabs = page.tabs || [];
    const tab = pageTabs.some((t) => t.id === route.tab) ? route.tab : pageTabs[0]?.id;
    if (pageTabs.length > 1) tabs = seg(pageTabs, tab, (id) => go(page.id, id));
    content = m.enabled ? page.render(tab, { ...ctx, m }) : disabledPage(m);
  } else {
    title = "Nicht gefunden";
    crumb = BRAND;
    content = el("div", { class: "empty glass card" }, icon("alert-circle"), "Diese Seite gibt es nicht.", el("p", {}, button("Zur Übersicht", () => go("dashboard"), "primary")));
  }
  $("crumb").textContent = crumb;
  $("title").textContent = title;
  document.title = `${title} · ${BRAND}`;
  $("tabs").replaceChildren(...(tabs ? [tabs] : []));
  fill(view, el("div", { class: "view" }, content));
  renderNav();
  renderBanners(); // hängt von der Seite ab
  window.scrollTo({ top: 0 });
}

function disabledPage(m) {
  return el("div", { class: "stack" }, card(null, null, null,
    el("div", { class: "row", style: "align-items:flex-start;gap:18px" }, modIcon(m, "off"),
      el("div", { class: "stack", style: "flex:1;gap:8px" },
        el("h2", { style: "margin:0;font-size:18px", text: `${m.name} ist ausgeschaltet` }),
        el("p", { class: "hint", text: m.summary }),
        m.requires.length ? el("p", { class: "hint small", text: `Schaltet mit ein: ${m.requires.map((r) => mod(r)?.name || r).join(", ")}` }) : null,
        el("div", {}, button("Modul einschalten", async () => { await setModule(m.id, true).catch((e) => toast(e.message, true)); render(); }, "primary", "power"))))));
}

/* ================================================================ Seitenleiste */
function badgeFor(m) {
  if (!m.enabled) return null;
  const st = UI[m.id]?.status?.(m);
  if (!st) return null;
  return el("span", { class: `badge ${st}`, title: st });
}

/** Aufgeklappte Gruppen merkt sich der Browser. */
function openGroups() {
  try { return new Set(JSON.parse(localStorage.getItem(NAV_OPEN_KEY) || "[]")); } catch { return new Set(); }
}

function toggleGroup(cat) {
  const open = openGroups();
  if (open.has(cat)) open.delete(cat); else open.add(cat);
  localStorage.setItem(NAV_OPEN_KEY, JSON.stringify([...open]));
  renderNav();
}

/** Seiten eines Bereichs: die der eingeschalteten Module, bei System dazu die festen Seiten. */
function pagesOf(cat) {
  const pages = Object.keys(UI).map((mid) => mod(mid)).filter((m) => m?.enabled && m.category === cat)
    .flatMap((m) => UI[m.id].pages.map((p) => ({ id: p.id, name: p.name || shortName(m), icon: p.icon || m.icon, badge: badgeFor(m) })));
  return cat === "system" ? [...SYSTEM, ...pages] : pages;
}

/** Bereich der aktuellen Seite (für die Seitenleiste und den Breadcrumb im Kopf). */
function categoryOf(pageId) {
  return Object.keys(S.modules?.categories || {}).find((cat) => pagesOf(cat).some((p) => p.id === pageId));
}

/** Ein Bereich mit einer Seite ist ein Link; mit mehreren eine Gruppe, die auf- und zuklappt. Die Gruppe der
    aktuellen Seite ist immer offen. */
function renderNav() {
  const nav = $("nav");
  if (!S.modules) return;
  const link = (p, sub) => el("a", { href: `#/${p.id === "dashboard" ? "" : p.id}`, class: `${route.page === p.id ? "on" : ""} ${sub ? "sub" : ""}`.trim(), "aria-current": route.page === p.id ? "page" : null },
    sub ? null : icon(p.icon), el("span", { class: "t", text: p.name }), p.badge);
  const open = openGroups();
  const current = categoryOf(route.page);
  const items = [link({ id: "dashboard", name: "Übersicht", icon: "view-dashboard" })];
  for (const [cat, label] of Object.entries(S.modules.categories)) {
    const pages = pagesOf(cat);
    if (pages.length === 1) items.push(link({ ...pages[0], name: label }));
    if (pages.length < 2) continue;
    const isOpen = cat === current || open.has(cat);
    items.push(el("button", { type: "button", class: `group ${cat === current ? "within" : ""}`.trim(), "aria-expanded": String(isOpen), onclick: () => toggleGroup(cat) },
      icon(GROUP_ICON[cat] || "puzzle"), el("span", { class: "t", text: label }), icon("chevron-down", "chevron")));
    if (isOpen) items.push(el("div", { class: "group-pages" }, pages.map((p) => link(p, true))));
  }
  fill(nav, ...items);
}

/* ================================================================ Dashboard */
function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Gute Nacht" : h < 11 ? "Guten Morgen" : h < 17 ? "Hallo" : h < 22 ? "Guten Abend" : "Gute Nacht";
}

function dashboard(ctx) {
  const box = el("div");
  const draw = () => {
    if (!S.modules) { fill(box, el("div", { class: "empty" }, icon("connection"), "Verbinde mit dem Daemon …")); return; }
    const enabled = S.modules.modules.filter((m) => m.enabled);
    const off = S.modules.modules.filter((m) => !m.enabled);
    const parts = [];
    const devs = S.devices.length;
    parts.push(el("div", { class: "hero" },
      el("div", {}, el("h2", { text: greeting() }), el("p", { text: `${enabled.length} von ${S.modules.modules.length} Modulen aktiv · ${S.settings?.settings?.name || BRAND}` })),
      el("div", { class: "row wrap" },
        modOn("deck") ? chip(devs ? `${devs} Gerät${devs === 1 ? "" : "e"} verbunden` : "Kein Gerät verbunden", devs ? "ok" : "") : null,
        S.updates?.available ? el("a", { href: "#/updates", class: "chip info", style: "text-decoration:none" }, el("span", { class: "dot" }), "Update verfügbar") : null,
        modOn("aion2.overlay") ? button("Overlay bearbeiten", () => (S.overlay?.socket ? overlayCommand("edit") : go("aion2.overlay")), "sm", "cursor-move") : null)));
    // frische Installation (noch nichts für ein Spiel eingeschaltet): auf die Einrichtung hinweisen
    if (!enabled.some((m) => GAMES.includes(m.category))) {
      parts.push(callout("info", "star-four-points", "Neu hier? Die Einrichtung schaltet in drei Schritten ein, was du brauchst.",
        button("Einrichtung starten", () => go("setup"), "sm primary", "arrow-right")));
    }
    for (const [cat, label] of Object.entries(S.modules.categories)) {
      const mods = enabled.filter((m) => m.category === cat);
      if (!mods.length) continue;
      parts.push(el("div", { class: "section-title", text: label }));
      parts.push(el("div", { class: "cards" }, mods.map((m) => tile(m))));
    }
    if (off.length) {
      parts.push(el("div", { class: "section-title", text: "Weitere Module" }));
      parts.push(el("div", { class: "cards" }, off.map((m) => el("div", { class: "tile glass", onclick: (e) => { if (!e.target.closest(".switch")) go(firstPage(m.id)); } },
        el("div", { class: "tile-head" }, modIcon(m, "off"), el("div", { class: "t" }, el("b", { text: m.name }), el("small", { text: S.modules.categories[m.category] })),
          sw(false, (v) => setModule(m.id, v).catch((e) => toast(e.message, true)), { title: "Einschalten" })),
        el("div", { class: "body" }, el("span", { text: m.summary }))))));
    }
    fill(box, ...parts);
  };
  let frame = 0;
  const soon = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; draw(); }); };
  for (const t of ["hello", "modules", "devices", "dps", "runs", "updates", "hub", "overlay", "settings", "online"]) ctx.onUnmount(on(t, soon));
  // State-Diffs (im Kampf 2×/s) betreffen hier nur die DPS-Kachel: nur diese, höchstens 1×/s
  const slow = throttle(soon, 1000);
  ctx.onUnmount(on("state", (v) => { if (dpsDiff(v)) slow(); }));
  ctx.onUnmount(slow.cancel);
  draw();
  return box;
}

function tile(m) {
  const ui = UI[m.id];
  return el("a", { class: "tile glass", href: `#/${firstPage(m.id)}` },
    el("div", { class: "tile-head" }, modIcon(m), el("div", { class: "t" }, el("b", { text: shortName(m) }), el("small", { text: m.tags.filter((tag) => tag !== S.modules.categories[m.category]).join(" · ") })), icon("chevron-right", "faint")),
    el("div", { class: "body" }, ui?.card ? ui.card(m) : null));
}

/* ================================================================ Module verwalten */
function modulesPage(ctx) {
  const box = el("div", { class: "stack" });
  const draw = () => {
    if (!S.modules) return;
    const sections = Object.entries(S.modules.categories).map(([cat, label]) => {
      const mods = S.modules.modules.filter((m) => m.category === cat);
      if (!mods.length) return null;
      // Spiele stehen offen, der Rest klappt auf
      return (GAMES.includes(cat) ? card : closedCard)(label, null, null, el("div", {}, mods.map((m) => el("div", { class: "mod-row" },
        modIcon(m, m.enabled ? "" : "off"),
        el("div", { class: "txt" },
          el("div", { class: "row", style: "gap:8px" }, el("b", { text: m.name }), m.enabled ? chip("aktiv", "ok") : null),
          el("p", { text: m.summary }),
          el("div", { class: "tags" }, m.tags.map((t) => el("span", { class: "tag", text: t })),
            m.requires.length ? el("span", { class: "tag", text: `braucht ${m.requires.map((r) => mod(r)?.name || r).join(", ")}` }) : null)),
        m.enabled ? button(null, () => go(firstPage(m.id)), "ghost icon", "chevron-right", { title: "Öffnen" }) : null,
        sw(m.enabled, async (v, inp) => {
          if (!v && m.dependents.some(modOn)) {
            const deps = m.dependents.filter(modOn).map((d) => mod(d).name).join(", ");
            if (!confirm(`${m.name} ausschalten? Damit gehen auch aus: ${deps}`)) { inp.checked = true; return; }
          }
          try { await setModule(m.id, v); } catch (e) { inp.checked = !v; toast(e.message, true); }
        }, { "aria-label": `${m.name} ein/aus` })))));
    });
    fill(box,
      callout("info", "puzzle", el("span", {}, "Jedes Modul lässt sich einzeln ein- und ausschalten, ohne Neustart. Ausgeschaltete Module laufen nicht im Hintergrund und verschwinden aus der Seitenleiste. Abhängige Module werden mitgeschaltet.")),
      ...sections.filter(Boolean));
  };
  ctx.onUnmount(on("modules", draw));
  draw();
  return box;
}

/* ================================================================ Einstellungen */
function settingsPage(ctx) {
  const box = el("div", { class: "stack" });
  const view = {}; // „Erweitert“ bleibt beim Neuzeichnen offen
  const save = async (patch) => {
    setSaveState("Speichere …");
    try {
      const res = await api("PUT", "/api/settings", patch);
      S.settings = { settings: res.settings, schema: res.schema, config_dir: res.config_dir, restart_fields: res.restart_fields, restart: res.restart };
      setSaveState("Gespeichert ✓");
      draw();
    } catch (e) {
      setSaveState("Nicht gespeichert", true);
      toast(e.message, true);
    }
  };
  const draw = () => {
    const st = S.settings?.settings;
    if (!st) return;
    const theme = storedTheme();
    const restartNeeded = S.settings.restart || []; // gespeichert, gilt aber erst nach einem Neustart
    const patch = (p) => { Object.assign(st, p); save(p); };
    fill(box,
      restartNeeded.length ? callout("warn", "restart", el("span", { text: `Wirkt erst nach einem Neustart des Daemons: ${restartNeeded.join(", ")}` }),
        button("Jetzt neu starten", restartDaemon, "primary sm", "restart")) : null,
      card("Allgemein", "Port, Token, USB und mDNS stehen unter „Erweitert“", null,
        schemaForm(S.settings.schema, st, patch, view),
        el("div", { class: "grid" }, field("Darstellung", select({ auto: "Wie das System", dark: "Dunkel", light: "Hell" }, theme, (v) => setTheme(v)), "Gilt nur für diesen Browser")),
        settingsRow("Geräte-Token im Klartext", "Für secrets.h der Firmware", token
          ? el("div", { class: "row" }, el("input", { class: "input mono", readonly: true, value: token, "aria-label": "Geräte-Token", style: "min-width:260px" }),
            button("Kopieren", copyToken, "sm", "content-copy"), button("Verbergen", () => { token = null; draw(); }, "sm ghost", "eye-off"))
          : button("Anzeigen", showToken, "sm", "eye"))),
      card("Daemon", S.settings.config_dir ? `Konfiguration: ${S.settings.config_dir}` : null, null,
        el("div", { class: "row wrap" },
          button("Daemon neu starten", restartDaemon, "", "restart"),
          el("span", { class: "hint small", text: `Version ${S.status?.version || "?"}` }))));
  };
  let token = null; // nur solange „Anzeigen“ gedrückt wurde
  async function showToken() {
    try {
      token = (await api("POST", "/api/settings/token")).token;
      draw();
    } catch (e) { toast(e.message, true); }
  }
  async function copyToken() {
    try {
      await navigator.clipboard.writeText(token);
      toast("Token kopiert");
    } catch { toast("Kopieren ging nicht, bitte von Hand markieren", true); }
  }
  ctx.onUnmount(on("settings", draw));
  draw();
  if (!S.settings) api("GET", "/api/settings").then((s) => { S.settings = s; draw(); });
  return box;
}

async function restartDaemon() {
  try {
    await api("POST", "/api/restart");
    toast("Daemon startet neu …");
  } catch (e) { toast(e.message, true); }
}

/* ================================================================ Gerüst */
const systemDark = matchMedia("(prefers-color-scheme: dark)");

function storedTheme() {
  try { return localStorage.getItem("theme") || "auto"; } catch { return "auto"; } // privates Fenster
}

/** Hell oder dunkel an <html>; „auto“ folgt dem System (tokens.css kennt nur dunkel und hell). */
function applyTheme(choice) {
  const dark = choice === "auto" ? systemDark.matches : choice === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

function setTheme(v) {
  try { if (v === "auto") localStorage.removeItem("theme"); else localStorage.setItem("theme", v); } catch { /* privat */ }
  applyTheme(v);
}

function renderConn() {
  const c = $("conn");
  c.classList.toggle("off", !S.online);
  c.querySelector(".t").textContent = S.online ? `Verbunden · v${S.status?.version || "?"}` : "Daemon nicht erreichbar";
}

function renderBanners() {
  const b = $("banners");
  const parts = [];
  if (!S.online && S.modules) parts.push(callout("bad", "lan", "Keine Verbindung zum Daemon. Läuft deckbar.service? Die Seite verbindet sich von selbst neu."));
  if (S.layoutError) parts.push(callout("bad", "alert", `Layout ungültig – ${S.layoutError}`));
  const missing = Object.entries(S.status?.tools || {}).filter(([, ok]) => !ok).map(([t]) => t);
  // nur dort, wo es um die Leiste geht: auf jeder Seite wäre der Hinweis Dauerrauschen
  const aboutDeck = ["dashboard", "deck", "setup"].includes(route.page);
  if (modOn("deck") && aboutDeck && missing.length) parts.push(callout("warn", "information-outline", `Nicht installiert: ${missing.join(", ")} – die zugehörigen Aktionen und Anzeigen bleiben inaktiv.`));
  fill(b, ...parts);
}

async function init() {
  applyTheme(storedTheme());
  systemDark.addEventListener("change", () => { if (storedTheme() === "auto") applyTheme("auto"); });
  await loadIcons();
  $("logo").textContent = glyph("gesture-tap-button");
  $("brand-name").textContent = BRAND;
  $("menu-btn").append(icon("menu"));
  $("menu-btn").addEventListener("click", () => document.body.classList.toggle("nav-open"));
  $("scrim").addEventListener("click", () => document.body.classList.remove("nav-open"));
  $("theme-btn").append(icon("theme-light-dark"));
  $("theme-btn").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  addEventListener("hashchange", render);
  on("hello", () => { render(); renderConn(); renderBanners(); });
  on("modules", () => { renderNav(); if (PAGES.has(route.page)) render(); });
  on("online", () => { renderConn(); renderBanners(); });
  on("layout_error", renderBanners);
  on("layout", renderBanners);
  for (const t of ["dps", "runs", "updates", "hub", "overlay", "devices"]) on(t, renderNav);
  // Erststand per REST (sofort sichtbar), danach live über den WebSocket
  try {
    const [modules, st, deck] = await Promise.all([api("GET", "/api/modules"), api("GET", "/api/status"), api("GET", "/api/layout")]);
    Object.assign(S, { modules, status: st, state: st.state, devices: st.devices, layout: deck.layout });
    render();
  } catch {
    render();
  }
  renderConn();
  connectLive();
}

init();
emit("boot");
