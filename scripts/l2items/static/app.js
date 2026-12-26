// l2items web: objects, recipes and craft calculator of the player's own characters (local, read-only).
// DOM is built with textContent only (never innerHTML with data); no inline code (strict CSP).
// State lives in the URL hash (#tab?c=Character&...), so every view is linkable and testable.

const POLL_MS = 3000;
const nf = new Intl.NumberFormat("es-ES");
const fmt = (n) => nf.format(n);
const nf1 = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

// ---------- tiny DOM helper ----------
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("aria-") && typeof v === "boolean") { el.setAttribute(k, String(v)); continue; }  // ARIA states are "true"/"false"
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "testid") el.dataset.testid = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const badge = (text, kind = "") => h("span", { class: `badge ${kind}` }, text);

function ago(ts) {
  if (!ts) return "nunca";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "hace un momento";
  if (s < 3600) return `hace ${Math.floor(s / 60)} min`;
  if (s < 86400) return `hace ${Math.floor(s / 3600)} h`;
  return `hace ${Math.floor(s / 86400)} d`;
}

// ---------- routing state ----------
function readHash() {
  const [tab, qs] = location.hash.replace(/^#/, "").split("?");
  return { tab: ["items", "recipes", "craft", "loot", "watch"].includes(tab) ? tab : "items", params: new URLSearchParams(qs || "") };
}
function go(tab, params, replace = false) {
  const p = new URLSearchParams(params);
  for (const [k, v] of [...p]) if (v === "" || v === null || v === undefined) p.delete(k);
  const url = `#${tab}${[...p].length ? "?" + p : ""}`;
  if (replace) history.replaceState(null, "", url); else location.hash = url;
  if (replace) render();
}
function current() {
  const { tab, params } = readHash();
  return { tab, params, character: params.get("c") || localStorage.getItem("l2items.character") || "" };
}
function withParams(changes) {
  const { tab, params } = readHash();
  for (const [k, v] of Object.entries(changes)) { if (v === null) params.delete(k); else params.set(k, v); }
  return [tab, params];
}

// ---------- API ----------
let inflight = null;
async function api(path, params = {}) {
  const url = new URL(path, location.origin);
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== undefined && v !== null) url.searchParams.set(k, v);
  const resp = await fetch(url, { signal: inflight?.signal, headers: { Accept: "application/json" } });
  const data = await resp.json();
  if (!resp.ok) throw Object.assign(new Error(data.error || resp.statusText), { status: resp.status });
  return data;
}

// The web's only write: the watch list (data/l2items/watch.json). Same-origin fetch + custom header + JSON;
// the server refuses anything else (CSRF), the database itself stays read-only.
async function postWatch(body) {
  const resp = await fetch("/api/watch", { method: "POST", headers: { "Content-Type": "application/json", "X-L2items": "1",
                                                                       Accept: "application/json" }, body: JSON.stringify(body) });
  const data = await resp.json();
  if (!resp.ok) throw Object.assign(new Error(data.error || resp.statusText), { status: resp.status });
  status = await fetch("/api/status", { headers: { Accept: "application/json" } }).then((r) => r.json());
  await render();
  return data;
}
function starButton(id, name) {
  const on = !!status?.watched?.includes(id);
  return h("button", { type: "button", class: "star", "aria-pressed": on, testid: `watch-${id}`,
                       title: on ? `Dejar de vigilar ${name}` : `Vigilar ${name}: aviso por el MSN del juego cuando te caiga`,
                       "aria-label": on ? `Dejar de vigilar ${name}` : `Vigilar ${name}`,
                       onclick: (e) => { e.stopPropagation(); postWatch({ op: on ? "remove_item" : "add_item", item: id }).catch(showError); } },
           on ? "★" : "☆");
}
function showError(err) { show(errorBox(err)); }

// ---------- top bar ----------
let status = null;
function liveSet() {
  return new Set(status?.capture?.capturing ? status.capture.characters || [] : []);
}
function renderTop() {
  const chars = document.getElementById("chars");
  const st = document.getElementById("status");
  const { character } = current();
  const live = liveSet();
  chars.replaceChildren(...(status?.characters || []).map((c) =>
    h("button", { class: "char", type: "button", "aria-pressed": c.name === character, testid: `char-${c.name}`,
                  title: c.stale ? "Datos posiblemente viejos (se perdieron paquetes)" : `Visto ${ago(c.last_seen)}`,
                  onclick: () => { localStorage.setItem("l2items.character", c.name); go(...withParams({ c: c.name })); } },
      h("span", { class: `dot ${live.has(c.name) ? "live" : c.stale ? "stale" : ""}` }), c.name)));
  const cap = status?.capture || {};
  let text, dot;
  if (cap.demo) { text = "Datos de demostración"; dot = "stale"; }
  else if (cap.capturing) { text = `En vivo · ${cap.ok || 0} conexión(es)`; dot = "live"; }
  else if (cap.error) { text = cap.error; dot = "stale"; }
  else { text = "Sin captura (se activa al lanzar el juego)"; dot = ""; }
  st.replaceChildren(h("span", { class: `dot ${dot}` }), text);
  for (const a of document.querySelectorAll(".tab")) {
    a.setAttribute("aria-selected", String(a.dataset.tab === current().tab));
    const p = new URLSearchParams(); if (character) p.set("c", character);
    a.href = `#${a.dataset.tab}${character ? "?" + p : ""}`;
  }
  const cat = status?.catalog;
  document.getElementById("foot").textContent = cat?.ok
    ? `Catálogo: ${fmt(cat.items)} objetos y ${fmt(cat.recipes)} recetas · ${cat.source?.repo || "?"} @ ${(cat.source?.commit || "").slice(0, 7)} (${cat.source?.license || "?"}) · solo local; la web solo escribe tu lista de vigilados`
    : `Catálogo no disponible: ${cat?.error || "?"}`;
}

// ---------- views ----------
// the only way to fill the main view: skips null/false children (replaceChildren would print them as text)
function show(...kids) {
  document.getElementById("view").replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
}
function empty(...lines) { return h("div", { class: "empty", testid: "empty" }, ...lines.map((l) => h("p", {}, l))); }
function errorBox(err) { return h("div", { class: "empty error", testid: "error" }, err.message || String(err)); }

const CATEGORIES = [
  ["all", "Todo", () => true],
  ["material", "Materiales", (r) => r.etc === "material"],
  ["recipe", "Recetas", (r) => r.etc === "recipe"],
  ["gear", "Equipo", (r) => r.type === "weapon" || r.type === "armor"],
  ["other", "Otros", (r) => r.etc !== "material" && r.etc !== "recipe" && r.type !== "weapon" && r.type !== "armor"],
];

async function renderItems(character, params) {
  if (!character) return show(noCharacter());
  const data = await api("/api/items", { character });
  const q = (params.get("q") || "").toLowerCase();
  const cat = params.get("cat") || "all";
  const where = params.get("where") || "both";
  const sort = params.get("sort") || "name";
  const test = CATEGORIES.find(([k]) => k === cat)?.[2] || (() => true);
  let rows = data.items.filter((r) => test(r) && r.name.toLowerCase().includes(q)
    && (where === "both" || r[where] > 0));
  const key = { name: (r) => r.name.toLowerCase(), total: (r) => -r.total, inventory: (r) => -r.inventory,
                warehouse: (r) => -r.warehouse }[sort] || ((r) => r.name);
  rows = rows.sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0));

  const adena = data.items.filter((r) => r.id === 57).reduce((s, r) => s + r.total, 0);
  const recipes = data.items.filter((r) => r.etc === "recipe").length;
  const cards = h("div", { class: "cards" },
    card("Adena", fmt(adena), "inventario + almacén"),
    card("Objetos distintos", fmt(data.items.length), `${fmt(recipes)} recetas sin aprender`),
    card("Inventario", data.inventory ? ago(data.inventory.updated_at) : "—",
         data.inventory?.stale ? "⚠ posiblemente viejo" : "última foto"),
    card("Almacén", data.warehouse ? ago(data.warehouse.updated_at) : "sin abrir",
         data.warehouse ? (data.warehouse.stale ? "⚠ posiblemente viejo" : "última vez que se abrió") : "ábrelo en el juego"));

  const search = h("input", { class: "search", type: "search", placeholder: "Buscar objeto…  ( / )", value: params.get("q") || "",
                              "aria-label": "Buscar objeto", testid: "items-search",
                              oninput: (e) => go(...withParams({ q: e.target.value }), true) });
  const toolbar = h("div", { class: "toolbar" }, search,
    seg(CATEGORIES.map(([k, label]) => [k, label]), cat, (v) => go(...withParams({ cat: v }), true), "items-cat"),
    seg([["both", "Ambos"], ["inventory", "Inventario"], ["warehouse", "Almacén"]], where,
        (v) => go(...withParams({ where: v }), true), "items-where"));

  const th = (label, k, cls = "") => h("th", { class: cls, onclick: () => go(...withParams({ sort: k }), true),
                                               "aria-sort": sort === k ? "descending" : null }, label);
  const table = h("div", { class: "table-wrap" }, h("table", { testid: "items-table" },
    h("thead", {}, h("tr", {}, th("Objeto", "name"), th("Inventario", "inventory", "n"), th("Almacén", "warehouse", "n"),
                              th("Total", "total", "n"))),
    h("tbody", {}, rows.map((r) => h("tr", {},
      h("td", {}, starButton(r.id, r.name), r.name, r.enchant ? badge(`+${r.enchant}`, "acc") : null, r.equipped ? badge("equipado", "info") : null,
        r.grade && r.grade !== "none" ? badge(r.grade.toUpperCase()) : null),
      num(r.inventory), data.warehouse ? num(r.warehouse) : unknown("almacén sin abrir en el juego"), num(r.total, "b"))))));
  show(cards, toolbar,
    rows.length ? table : empty(q ? `Nada coincide con “${q}”.` : "No hay objetos en esta vista."),
    h("p", { class: "sr", role: "status" }, `${rows.length} objetos`));
  restoreFocus(search);
}

function watchedBadge(id) {
  return status?.watched?.includes(id) ? h("span", { class: "badge warn", title: "aviso por el MSN del juego al caer (items watch)" }, "vigilado") : null;
}
function card(k, v, s) { return h("div", { class: "card" }, h("div", { class: "k" }, k), h("div", { class: "v" }, v), h("div", { class: "s" }, s)); }
function num(n, strong) { return h("td", { class: `n ${n ? "" : "zero"}` }, strong && n ? h("b", {}, fmt(n)) : fmt(n)); }
function unknown(title) { return h("td", { class: "n zero", title }, "—"); }
function seg(options, value, onpick, testid) {
  return h("div", { class: "seg", role: "group", testid },
    options.map(([k, label]) => h("button", { type: "button", "aria-pressed": k === value, "data-value": k,
                                              onclick: () => onpick(k) }, label)));
}
function noCharacter() {
  return status?.characters?.length
    ? empty("Elige un personaje arriba.")
    : empty("Todavía no hay datos de ningún personaje.",
            "Se capturan solos al lanzar el juego con ./scripts/l2_ctl.sh run: entra al mundo y abre el almacén una vez.");
}

async function renderRecipes(character, params) {
  const scope = character ? (params.get("scope") || "mine") : "all";
  const q = params.get("q") || "";
  const search = h("input", { class: "search", type: "search", placeholder: "Buscar receta o producto…  ( / )", value: q,
                              "aria-label": "Buscar receta", testid: "recipes-search",
                              oninput: (e) => go(...withParams({ q: e.target.value }), true) });
  const toolbar = h("div", { class: "toolbar" }, search,
    character ? seg([["mine", "Mis recetas"], ["all", "Todas"]], scope, (v) => go(...withParams({ scope: v }), true), "recipes-scope") : null);
  if (scope === "all" && q.trim().length < 2) {
    show(toolbar, empty("Escribe al menos dos letras para buscar en todo el catálogo."));
    return restoreFocus(search);
  }
  const data = await api("/api/recipes", { character, q, scope });
  const list = h("div", { class: "list", testid: "recipes-list" }, data.recipes.map((r) => {
    const where = r.where === "learned" ? badge("aprendida", "ok") : r.where === "inventory" ? badge("en inventario", "ok")
      : r.where === "warehouse" ? badge("en almacén", "ok") : badge("no la tienes", "warn");
    const can = character ? h("div", { class: "can" },
      h("div", {}, h("b", {}, fmt(r.max_direct)), " intentos ya"),
      r.max_expand > r.max_direct ? h("div", { class: "sub" }, `${fmt(r.max_expand)} fabricando intermedios`) : null) : null;
    return h("div", { class: "rrow", role: "link", tabindex: 0, testid: `recipe-${r.id}`,
                      onclick: () => go("craft", { c: character, r: r.id, n: Math.max(1, r.max_direct || 1) }),
                      onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); } },
      h("div", {},
        h("div", { class: "t" }, r.name, r.product_count > 1 ? ` ×${fmt(r.product_count)}` : "",
          badge(`${r.rate}%`, r.rate === 100 ? "ok" : "warn"), character ? where : null),
        h("div", { class: "sub" }, r.ingredients.map((i) => `${fmt(i.count)} ${i.name}`).join(" · "), ` · ${fmt(r.mp)} MP`)),
      can);
  }));
  const book = status?.characters?.find((c) => c.name === character);
  const bookHint = character && book && !book.recipes_at
    ? h("p", { class: "hint", testid: "recipes-book-hint" }, "Las recetas aprendidas aparecen cuando abres el libro de recetas en el juego (Crear objeto).")
    : null;
  const more = data.total > data.recipes.length ? h("p", { class: "sub" }, `Mostrando ${data.recipes.length} de ${data.total}: afina la búsqueda.`) : null;
  show(toolbar, scope === "mine" ? bookHint : null, data.recipes.length ? list : empty(scope === "mine"
    ? "No tienes recetas aprendidas ni en inventario o almacén. Busca en “Todas”." : `Ninguna receta coincide con “${q}”.`), more);
  restoreFocus(search);
}

async function renderCraft(character, params) {
  const recipeId = params.get("r");
  const n = Math.max(1, parseInt(params.get("n") || "1", 10) || 1);
  const mode = params.get("mode") === "successes" ? "successes" : "attempts";
  const expand = params.get("x") !== "0";

  const input = h("input", { class: "search", type: "search", placeholder: "Busca la receta a calcular…", autocomplete: "off",
                             "aria-label": "Buscar receta", testid: "craft-search", role: "combobox", "aria-expanded": "false" });
  const results = h("div", { class: "results", hidden: true, role: "listbox", testid: "craft-results" });
  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim();
      if (q.length < 2) { results.hidden = true; return; }
      const data = await api("/api/recipes", { character, q, scope: "all" });
      results.replaceChildren(...data.recipes.slice(0, 25).map((r) => h("button", { type: "button", role: "option",
        onclick: () => go("craft", { c: character, r: r.id, n, mode, x: expand ? 1 : 0 }) },
        h("span", {}, r.name, r.product_count > 1 ? ` ×${fmt(r.product_count)}` : ""),
        h("span", {}, badge(`${r.rate}%`, r.rate === 100 ? "ok" : "warn"), r.owned ? badge("tuya", "ok") : null))));
      results.hidden = !data.recipes.length;
      input.setAttribute("aria-expanded", String(!results.hidden));
    }, 150);
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Escape") results.hidden = true; });
  const picker = h("div", { class: "picker" }, input, results);

  const nInput = h("input", { class: "num", type: "number", min: 1, max: 100000, value: n, "aria-label": "Cantidad", testid: "craft-n",
                              onchange: (e) => go(...withParams({ n: Math.max(1, parseInt(e.target.value, 10) || 1) }), true) });
  const controls = h("div", { class: "toolbar" }, picker, nInput,
    seg([["attempts", "Intentos"], ["successes", "Éxitos"]], mode, (v) => go(...withParams({ mode: v }), true), "craft-mode"),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: expand, testid: "craft-expand",
      onchange: (e) => go(...withParams({ x: e.target.checked ? 1 : 0 }), true) }), "Fabricar intermedios"));

  if (!recipeId) {
    show(controls, empty("Elige una receta (tuya o no) y una cantidad: verás lo necesario, lo que tienes y lo que falta."));
    return restoreFocus(input);
  }
  const p = await api("/api/craft", { character, recipe: recipeId, n, mode, expand: expand ? 1 : 0 });
  const r = p.recipe;
  const missing = p.base.filter((b) => b.missing > 0);
  const title = h("h1", { class: "recipe-title", testid: "craft-title" }, r.name, r.product_count > 1 ? ` ×${fmt(r.product_count)}` : "",
    badge(`${r.rate}%`, r.rate === 100 ? "ok" : "warn"), character ? (r.learned ? badge("aprendida", "ok") : r.owned ? badge("la tienes", "ok") : badge("no la tienes", "warn")) : null);
  const summary = h("div", { class: "summary" },
    h("div", { class: `verdict ${p.complete ? "ok" : "bad"}`, testid: "craft-verdict" },
      p.complete ? "Tienes todo lo necesario" : `Faltan ${missing.length} material(es)`),
    card("Intentos", fmt(p.attempts), mode === "successes" ? `para ${fmt(p.n)} éxitos de media` : "los fallos también gastan"),
    card("Productos esperados", nf1.format(p.expected_products), r.rate < 100 ? "de media, no garantizado" : "garantizado"),
    card("MP total", fmt(p.mp), "incluye intermedios"));

  const goals = character ? (await api("/api/watch", { character })).goals : [];
  const goal = goals.find((g) => g.recipe === r.id);
  const actions = h("div", { class: "toolbar" },
    h("button", { class: "btn", type: "button", testid: "craft-copy", disabled: !missing.length,
                  onclick: () => copyList(r, p, missing) }, "Copiar lo que falta"),
    character ? h("button", { class: "btn", type: "button", testid: "craft-watch", "aria-pressed": !!goal,
      title: "Avisos por el MSN del juego cuando caiga un material, diciendo cuánto falta",
      onclick: () => postWatch(goal ? { op: "remove_goal", character, recipe: r.id }
                                    : { op: "set_goal", character, recipe: r.id, n, mode, expand }).catch(showError) },
      goal ? `Vigilando (${fmt(goal.n)}) · dejar de vigilar` : "Vigilar lo que falta") : null);
  const baseTable = h("div", { class: "table-wrap" }, h("table", { testid: "craft-base" },
    h("thead", {}, h("tr", {}, h("th", {}, "Material"), h("th", { class: "n" }, "Necesario"),
      h("th", { class: "n" }, "Inventario"), h("th", { class: "n" }, "Almacén"), h("th", { class: "n" }, "Falta"))),
    h("tbody", {}, p.base.map((b) => h("tr", {}, h("td", {}, b.name), h("td", { class: "n" }, fmt(b.need)),
      num(b.stock_inventory), num(b.stock_warehouse),
      h("td", { class: `n ${b.missing ? "miss" : "done"}` }, b.missing ? fmt(b.missing) : "✓"))))));
  const crafts = p.crafts.length ? [h("h2", {}, "Fabricar antes"), h("div", { class: "table-wrap" }, h("table", { testid: "craft-steps" },
    h("thead", {}, h("tr", {}, h("th", {}, "Intermedio"), h("th", { class: "n" }, "Intentos"), h("th", {}, "Receta"))),
    h("tbody", {}, p.crafts.map((c) => h("tr", {}, h("td", {}, c.name), h("td", { class: "n" }, fmt(c.attempts)),
      h("td", {}, c.owned ? badge("la tienes", "ok") : badge("no la tienes", "warn"),
        h("a", { href: `#craft?${new URLSearchParams({ c: character, r: c.recipe_id, n: c.attempts })}`, class: "badge" }, "abrir")))))))] : [];
  const tree = [h("h2", {}, "Árbol completo"), h("div", { class: "table-wrap", testid: "craft-tree" }, h("div", { class: "view" }, p.tree.map(treeNode)))];
  show(controls, title, summary, h("h2", {}, expand ? "Materiales base" : "Ingredientes"), actions, baseTable, ...crafts, ...tree);
}

function treeNode(n) {
  const label = [h("span", { class: "qty" }, fmt(n.need)), " ", n.name,
    n.have ? badge(`${fmt(n.have)} en stock`, "ok") : null, n.missing ? badge(`faltan ${fmt(n.missing)}`, "bad") : null];
  if (!n.craft) return h("div", { class: "leaf" }, ...label);
  return h("details", { class: "tree", open: true },
    h("summary", {}, ...label, badge(`fabricar: ${fmt(n.craft.attempts)} intentos`, n.craft.owned ? "info" : "warn")),
    n.craft.children.map(treeNode));
}

async function copyList(r, p, missing) {
  const text = [`${r.name} — ${p.attempts} intentos`, ...missing.map((b) => `${fmt(b.missing)} × ${b.name}`)].join("\n");
  try { await navigator.clipboard.writeText(text); toast("Copiado al portapapeles"); }
  catch { toast("No se pudo copiar"); }
}
function toast(text) {
  const t = h("div", { class: "toast", role: "status" }, text);
  document.body.append(t); setTimeout(() => t.remove(), 1800);
}

// focus survives re-renders while typing in a search box
let focusId = null, caret = 0;
document.addEventListener("focusin", (e) => { focusId = e.target.dataset?.testid || null; });
document.addEventListener("input", (e) => { caret = e.target.selectionStart ?? 0; });
function restoreFocus(el) {
  if (focusId && el.dataset.testid === focusId) { el.focus(); try { el.setSelectionRange(caret, caret); } catch { /* number inputs */ } }
}
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
    const s = document.querySelector(".search"); if (s) { e.preventDefault(); s.focus(); }
  }
});

// ---------- loot: what came in and went out, by session, day, week or month ----------
const KINDS = [["session", "Sesiones"], ["day", "Días"], ["week", "Semanas"], ["month", "Meses"]];
const dShort = new Intl.DateTimeFormat("es-ES", { weekday: "short", day: "numeric", month: "short" });
const dMonth = new Intl.DateTimeFormat("es-ES", { month: "long", year: "numeric" });
const dTime = new Intl.DateTimeFormat("es-ES", { hour: "2-digit", minute: "2-digit" });

function duration(s) {
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}
function periodLabel(kind, p) {
  const a = new Date(p.start * 1000);
  if (kind === "session") {
    const today = new Date().toDateString() === a.toDateString();
    return `${today ? "hoy" : dShort.format(a)} ${dTime.format(a)}–${dTime.format(new Date((p.end - 1) * 1000))}`;
  }
  if (kind === "day") return dShort.format(a);
  if (kind === "week") return `semana del ${dShort.format(a)}`;
  return dMonth.format(a);
}
function signed(n) { return h("td", { class: `n ${n > 0 ? "done" : n < 0 ? "miss" : "zero"}` }, n > 0 ? `+${fmt(n)}` : fmt(n)); }

async function renderLoot(character, params) {
  if (!character) return show(noCharacter());
  const kind = KINDS.some(([k]) => k === params.get("k")) ? params.get("k") : "session";
  const toolbar = h("div", { class: "toolbar" }, seg(KINDS, kind, (v) => go(...withParams({ k: v, p: null }), true), "loot-kind"));
  const data = await api("/api/periods", { character, kind });
  if (!data.periods.length) {
    return show(toolbar, empty("Todavía no hay botín registrado.",
      "Se cuenta desde que entras al mundo con el juego lanzado por ./scripts/l2_ctl.sh run: lo que entra y sale del inventario."));
  }
  const picked = data.periods.find((p) => String(Math.floor(p.start)) === params.get("p")) || data.periods[0];
  const list = h("div", { class: "plist", role: "listbox", "aria-label": "Periodos", testid: "loot-periods" },
    data.periods.map((p) => h("button", { type: "button", role: "option", "aria-selected": p === picked,
                                          testid: `period-${Math.floor(p.start)}`,
                                          onclick: () => go(...withParams({ p: Math.floor(p.start) }), true) },
      h("div", { class: "t" }, periodLabel(kind, p)),
      h("div", { class: "sub" }, p.active ? duration(p.active) : "sin sesión", " · ",
        h("b", { class: p.adena < 0 ? "neg" : "" }, `${p.adena > 0 ? "+" : ""}${fmt(p.adena)}`), " adena"),
      p.top.length ? h("div", { class: "sub" }, p.top.map((t) => `${fmt(t.count)} ${t.name}`).join(" · ")) : null)));

  const g = await api("/api/gains", { character, from: picked.start, to: picked.end });
  const q = (params.get("q") || "").toLowerCase();
  const rows = g.items.filter((r) => r.name.toLowerCase().includes(q));
  const search = h("input", { class: "search", type: "search", placeholder: "Filtrar objeto…  ( / )", value: params.get("q") || "",
                              "aria-label": "Filtrar objeto", testid: "loot-search",
                              oninput: (e) => go(...withParams({ q: e.target.value }), true) });
  const perHour = (n) => (n === null || n === undefined ? "—" : `${n > 0 ? "+" : ""}${Math.abs(n) >= 100 ? fmt(Math.round(n)) : nf1.format(n)}`);
  const detail = h("div", { class: "pdetail" },
    h("h2", { testid: "loot-title" }, periodLabel(kind, picked)),
    h("div", { class: "cards" },
      card("Adena neta", `${g.adena.net > 0 ? "+" : ""}${fmt(g.adena.net)}`, `+${fmt(g.adena.gained)} / −${fmt(g.adena.spent)}`),
      card("Adena por hora", perHour(g.adena.per_hour), "por hora jugada"),
      card("Tiempo jugado", g.active ? duration(g.active) : "—", "con cambios en el inventario"),
      card("Objetos", fmt(g.items.filter((r) => r.gained > 0).length), `obtenidos · ${fmt(g.items.filter((r) => r.spent > 0).length)} gastados`)),
    h("div", { class: "toolbar" }, search),
    rows.length ? h("div", { class: "table-wrap" }, h("table", { testid: "loot-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Objeto"), h("th", { class: "n" }, "Obtenido"), h("th", { class: "n" }, "Gastado"),
                                h("th", { class: "n" }, "Neto"), h("th", { class: "n" }, "Por hora"))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, r.name, watchedBadge(r.id)), num(r.gained), num(r.spent), signed(r.net),
                                          h("td", { class: "n" }, perHour(r.per_hour)))))))
      : empty(q ? `Nada coincide con “${q}”.` : "Sin cambios en el inventario en este periodo."),
    h("p", { class: "hint" }, "Cuenta todo lo que entra y sale del inventario: drops, compras, ventas, intercambios y lo que mueves al almacén."));
  show(toolbar, h("div", { class: "loot" }, list, detail));
  restoreFocus(search);
}

// ---------- watched items and recipe goals ----------
function fill(pct) {  // width through CSSOM: the CSP (style-src 'self') blocks inline style attributes
  const el = h("span");
  el.style.width = `${pct}%`;
  return el;
}
async function renderWatch(character, params) {
  const data = await api("/api/watch", { character });
  const items = data.items.length
    ? h("div", { class: "table-wrap" }, h("table", { testid: "watch-items" },
        h("tbody", {}, data.items.map((i) => h("tr", {}, h("td", {}, starButton(i.id, i.name), i.name),
          h("td", { class: "n" }, h("button", { class: "btn small", type: "button", testid: `unwatch-${i.id}`,
            onclick: () => postWatch({ op: "remove_item", item: i.id }).catch(showError) }, "Quitar")))))))
    : empty("No vigilas ningún objeto.", "Márcalo con ☆ en Objetos, o pídeselo a Claude (l2_ctl.sh items watch add)." );
  const goals = !character ? [noCharacter()] : data.goals.length ? data.goals.map((g) => {
    const pct = Math.round(g.covered * 100);
    return h("div", { class: "goal", testid: `goal-${g.recipe}` },
      h("div", { class: "goal-head" },
        h("div", {}, h("b", {}, g.name), ` · ${fmt(g.n)} ${g.mode === "successes" ? "éxitos" : "intentos"}`,
          g.finished ? badge("terminado", "ok") : g.complete ? badge("¡listo para fabricar!", "ok") : badge(`${pct}% reunido`, "warn"),
          h("span", { class: "hint", testid: `tally-${g.recipe}` }, ` ${g.tally.replace(/^\[X\] /, "")}`)),
        h("div", {},
          h("button", { class: "btn small", type: "button", onclick: () => go("craft", { c: character, r: g.recipe, n: g.n, mode: g.mode, x: g.expand ? 1 : 0 }) }, "Calculadora"),
          ...[["+ fallo", 1, 0, "fail"], ["+ éxito", 1, 1, "ok"], ["− intento", -1, 0, "undo"]].map(([label, tried, made, id]) =>
            h("button", { class: "btn small", type: "button", testid: `adjust-${id}-${g.recipe}`,
                          title: "Corrige a mano lo fabricado si la captura no lo vio",
                          onclick: () => postWatch({ op: "adjust_goal", character, recipe: g.recipe, tried, made }).catch(showError) }, label)),
          h("button", { class: "btn small", type: "button", testid: `ungoal-${g.recipe}`,
                        onclick: () => postWatch({ op: "remove_goal", character, recipe: g.recipe }).catch(showError) }, "Dejar de vigilar"))),
      h("div", { class: "bar", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 },
        fill(pct)),
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Material"), h("th", { class: "n" }, "Tienes"),
                                               h("th", { class: "n" }, "Necesario"), h("th", { class: "n" }, "Falta"))),
        h("tbody", {}, g.materials.map((m) => h("tr", {}, h("td", {}, m.name), num(m.have), num(m.need),
          h("td", { class: `n ${m.missing ? "miss" : "done"}` }, m.missing ? fmt(m.missing) : "✓"))))));
  }) : [empty("No vigilas ninguna receta.", "En la Calculadora, elige receta y cantidad y pulsa «Vigilar lo que falta».")];
  show(h("h2", {}, "Recetas"), ...goals, h("h2", {}, "Objetos"), items,
       h("p", { class: "hint" }, "Con --msn, el Messenger del juego muestra cada receta en los contactos «Botin 1…N»: lo que falta para lo que queda y, al fabricar, los creados y los intentos gastados (cuenta los fallos). Lo terminado se quita de la lista en la siguiente sesión."));
}

// ---------- render loop ----------
let renderSeq = 0;
async function render() {
  const seq = ++renderSeq;
  delete document.body.dataset.ready;  // set again when this render is on screen (agents and tests wait on it)
  inflight?.abort();
  inflight = new AbortController();
  const { tab, params, character } = current();
  renderTop();
  try {
    if (tab === "items") await renderItems(character, params);
    else if (tab === "recipes") await renderRecipes(character, params);
    else if (tab === "loot") await renderLoot(character, params);
    else if (tab === "watch") await renderWatch(character, params);
    else await renderCraft(character, params);
    if (seq === renderSeq) document.body.dataset.ready = `${tab}:${status?.revision ?? 0}`;
  } catch (err) {
    if (err.name === "AbortError") return;
    show(errorBox(err));
    document.body.dataset.ready = `error:${status?.revision ?? 0}`;
  }
}

async function poll() {
  try {
    const next = await fetch("/api/status", { headers: { Accept: "application/json" } }).then((r) => r.json());
    const changed = !status || next.revision !== status.revision;
    const first = !status;
    status = next;
    if (first && !current().params.get("c") && !localStorage.getItem("l2items.character") && status.characters.length) {
      localStorage.setItem("l2items.character", status.characters[0].name);
    }
    const typing = document.activeElement?.matches?.("input");
    if (changed && typing) pendingRender = true;  // never redraw under the user's cursor; catch up on blur
    if (changed && !typing) await render(); else renderTop();
  } catch {
    document.getElementById("status").replaceChildren(h("span", { class: "dot stale" }), "Servicio parado");
  }
}

let pendingRender = false;
document.addEventListener("focusout", () => {
  if (pendingRender) { pendingRender = false; setTimeout(() => { if (!document.activeElement?.matches?.("input")) render(); }, 0); }
});
window.addEventListener("hashchange", render);
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
setInterval(() => { if (!document.hidden) poll(); }, POLL_MS);
poll();
