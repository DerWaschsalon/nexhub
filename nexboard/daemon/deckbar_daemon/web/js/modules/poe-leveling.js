/* Module PoE 1 · und PoE 2 · Leveling-Guide: der aktuelle Schritt wie auf der Leiste, hier mit Symbolen und Layout-Bildern,
   dazu Bedienung und Einstellungen; bei PoE 1 auch PoB-Import und Suchtexte für Händler. */
import { fill, el, api, S, on, button, chip, callout, card, select, field, toast, collapsible } from "../core.js";
import { moduleSettings } from "../form.js";

const ACT_CHOICES = { 0: "zuerst möglich", ...Object.fromEntries(Array.from({ length: 10 }, (_, i) => [i + 1, `Akt ${i + 1}`])) };

/** Der Guide eines Spiels („poe1“ oder „poe2“): Adressen und Stand. */
class Guide {
  constructor(game) {
    this.id = `${game}.leveling`;
    this.key = `${game}_leveling`;  // Live-Meldung und Platz in S
    this.base = `/api/${game}/leveling`;
    this.files = `/static/${game}`;
  }

  get view() { return S[this.key]; }

  /** Befehl, Import oder Abruf; die Antwort ist der neue Stand. */
  async send(method, path = "", body = undefined) {
    try {
      S[this.key] = await api(method, `${this.base}${path}`, body);
      return this.view;
    } catch (e) {
      toast(e.message, true);
      return null;
    }
  }

  post(path, body) { return this.send("POST", path, body); }
}

function copyButton(text) {
  return button(null, async () => {
    try { await navigator.clipboard.writeText(text); toast("Kopiert – im Spiel Strg+F, einfügen"); } catch { toast("Kopieren ging nicht", true); }
  }, "sm icon ghost", "content-copy", { title: "Kopieren" });
}

function segment(guide, s, showLayout) {
  if (s.image) return el("img", { class: "gi", src: `${guide.files}/icons/${s.image}.png`, alt: s.image, onerror: (e) => e.target.remove() });
  const span = el("span", { style: `color:#${s.color}`, text: s.text });
  if (s.layout) {
    span.classList.add("layout-term");
    span.title = "Layout zeigen";
    span.onclick = () => showLayout(s.layout);
  }
  return span;
}

function stepCard(guide, view, draw) {
  const v = guide.view;
  const showLayout = (name) => { view.layout = view.layout === name ? null : name; draw(); };
  const chips = [
    v.running ? chip("PoE läuft", "ok") : chip("PoE nicht gestartet"),
    v.zone ? chip(`${v.act} · ${v.zone}`) : null,
    v.character ? chip(v.level ? `${v.character} · Stufe ${v.level}` : v.character) : chip("Charakter unbekannt", "warn"),
    v.recommended ? chip(`Stufe beim Betreten | Verlassen: ${v.recommended}`) : null,
    v.xp ? chip(`XP ${v.xp.text} · ohne Abzug ${v.xp.low}–${v.xp.high}`, v.xp.text === "100 %" ? "ok" : "warn") : null,
  ];
  const lines = el("ul", { class: "guide-lines" }, v.lines.map((line) =>
    el("li", { class: line.bullet || "plain" }, line.segments.map((s) => segment(guide, s, showLayout)))));
  const layout = view.layout
    ? el("figure", { class: "guide-layout" }, el("img", { src: `${guide.files}/layouts/${encodeURIComponent(view.layout.replaceAll(" ", "_"))}.jpg`, alt: view.layout }),
      el("figcaption", { class: "hint small", text: view.layout }))
    : null;
  const search = v.search.length
    ? el("div", { class: "stack", style: "gap:6px" }, el("b", { class: "small", style: "margin-top:12px", text: "Suchtext für den Händler" }),
      v.search.map((text) => el("div", { class: "row" }, el("code", { class: "grow", text }), copyButton(text))))
    : null;
  return card(`Schritt ${v.step} von ${v.steps}`, "Wie auf der Leiste; türkise Begriffe zeigen ein Layout-Bild", null,
    el("div", { class: "row wrap", style: "gap:6px" }, chips),
    v.message ? callout("warn", "information-outline", v.message) : null,
    lines, layout, search,
    el("div", { class: "row wrap", style: "margin-top:14px" },
      button("Zurück", () => guide.post("/command", { cmd: "back" }), "", "chevron-left"),
      button("Weiter", () => guide.post("/command", { cmd: "next" }), "primary", "chevron-right"),
      button("Zur aktuellen Zone", () => guide.post("/command", { cmd: "skip" }), "", "arrow-right", { title: "Springt zu dem Schritt, der in die Zone führt, in der du stehst (auf der Leiste: Weiter lange halten)" }),
      button("Von vorn", () => confirm("Guide auf Schritt 1 zurücksetzen?") && guide.post("/command", { cmd: "reset" }), "ghost", "restart")));
}

function gemSources(guide) {
  const v = guide.view;
  const gems = [...new Set((v.build?.skill_sets || []).flatMap((s) => s.groups.flatMap((g) => g.gems.map(gemKey))))];
  const save = (gem, act) => guide.send("PUT", "/gem-sources", { sources: { ...v.gem_sources, [gem]: Number(act) } });
  return el("table", { class: "list" }, el("tbody", {}, gems.map((gem) => el("tr", {},
    el("td", { text: gem }), el("td", {}, select(ACT_CHOICES, String(v.gem_sources[gem] || 0), (act) => save(gem, act)))))));
}

const gemKey = (g) => (g.support && !g.name.includes("support") ? `${g.name} support` : g.name);

/** Eigener Charakter: Build und Fortschritt gelten je Charakter (wie die Profile in Exile-UI). */
function characterField(guide) {
  const v = guide.view;
  const options = { "": "noch keiner – wird beim ersten Aufstieg in der Startzone erkannt", ...Object.fromEntries(v.characters.map((c) => [c, c])) };
  const pick = async (character) => {
    try { await api("PUT", `/api/m/${guide.id}/settings`, { character }); } catch (e) { toast(e.message, true); }
  };
  return field("Charakter", select(options, v.character, pick),
    `${v.builds ? "Build und Fortschritt gelten" : "Der Fortschritt gilt"} je Charakter. Steigt ein Charakter mit eigenem Stand auf, wechselt der Guide von selbst; Mitspieler zählen nicht.`);
}

/** Was der importierte PoB-Build im Guide bewirkt (nur PoE 1). */
function buildInfo(guide, view) {
  const v = guide.view;
  const b = v.build;
  return b
    ? el("div", { class: "stack", style: "gap:10px" },
      el("div", { class: "row wrap" }, chip(b.char_class), ...b.ascendancies.filter((a) => a !== "none").map((a) => chip(a, "info")),
        v.custom_guide ? chip("eigener Guide", "warn") : null),
      collapsible(`Gem-Gruppen (${b.skill_sets.length} ${b.skill_sets.length === 1 ? "Set" : "Sets"})`, view.sets, b.skill_sets.map((set) =>
        el("div", { style: "margin-top:8px" }, el("b", { class: "small", text: set.title }),
          el("div", { class: "gem-groups" }, set.groups.map((g) => el("div", { class: "gem-group" },
            g.label ? el("span", { class: "faint small", text: g.label }) : null,
            g.gems.map((gem) => el("span", { class: gem.support ? "gem support" : "gem", text: gem.name })))))))),
      v.gems_left.length ? callout("info", "information-outline", `Nicht im Guide untergekommen: ${v.gems_left.join(", ")}`) : null,
      v.build_search.length ? el("div", { class: "stack", style: "gap:6px" }, el("b", { class: "small", text: "Alle Gems des Builds (Lilly, ab Akt 6)" }),
        v.build_search.map((text) => el("div", { class: "row" }, el("code", { class: "grow", text }), copyButton(text)))) : null,
      collapsible("Kaufort je Gem", view.sources, el("p", { class: "hint small", text: "Ohne Wahl kauft der Guide jedes Gem beim ersten Händler, der es hat." }), gemSources(guide)))
    : el("p", { class: "hint", text: "Noch kein Build: ohne ihn zeigt der Guide keine Gem-Belohnungen und Käufe." });
}

function characterCard(guide, view) {
  const v = guide.view;
  const what = v.builds ? "PoB-Code, pobb.in-Link oder Guide (JSON aus Exile-UI)" : "Eigener Guide (JSON aus Exile-UI)";
  const area = el("textarea", { rows: 3, placeholder: what, spellcheck: "false" });
  const [title, hint] = v.builds
    ? ["Charakter und Build", "Aus Path of Building; Klasse, Banditen und Gems bestimmen die Belohnungen im Guide"]
    : ["Charakter und Guide", "Der mitgelieferte Guide gilt für jede Klasse"];
  return card(title, hint, null,
    characterField(guide), v.builds ? buildInfo(guide, view) : null,
    el("div", { class: "stack", style: "gap:8px;margin-top:14px" }, area,
      el("div", { class: "row wrap" },
        button("Übernehmen", async () => {
          const res = await guide.post("/import", { code: area.value });
          if (res) toast(res.kind === "guide" ? "Eigener Guide übernommen" : "Build übernommen");
        }, "primary sm", "download"),
        v.custom_guide ? button("Mitgelieferten Guide nutzen", () => guide.post("/default-guide"), "sm ghost", "restart") : null)));
}

function levelingPage(ctx, guide) {
  const box = el("div", { class: "stack" });
  const view = { layout: null, sets: {}, sources: {} };  // bleibt über Neuzeichnen: offenes Layout-Bild, aufgeklappte Teile
  const settings = moduleSettings(ctx, guide.id, "Einstellungen", "Gelten sofort, auch für die Leiste");
  const draw = () => {
    if (!guide.view) return;
    fill(box, el("div", { class: "cols" }, stepCard(guide, view, draw), characterCard(guide, view)), settings);
  };
  ctx.onUnmount(on(guide.key, draw));
  if (guide.view) draw();
  else guide.send("GET").then(draw);
  return box;
}

/** Seite und Karte für ein Spiel („poe1“ oder „poe2“). */
export default function poeLeveling(game) {
  const guide = new Guide(game);
  return {
    card() {
      const v = guide.view;
      return el("span", { class: "faint", text: v ? `Schritt ${v.step}/${v.steps}${v.zone ? ` · ${v.zone}` : ""}` : "Act Tracker nach Exile-UI" });
    },
    pages: [{ id: guide.id, name: "Leveling-Guide", render: (tab, ctx) => levelingPage(ctx, guide) }],
  };
}
