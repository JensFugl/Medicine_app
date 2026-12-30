"use strict";
const $ = (selector, root = document) => root.querySelector(selector);

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}
function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

const kr = (n) => n.toLocaleString("da-DK", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + "\u00a0kr.";
const number = (n) => n.toLocaleString("da-DK", { maximumFractionDigits: 2 });
const day = (iso, year) => new Date(iso + "T12:00").toLocaleDateString("da-DK",
  { day: "numeric", month: "long", ...(year && { year: "numeric" }) });
const title = (p) => `${p.name} ${p.strength}`.trim();
// The form is only named when it differs from what the person normally gets.
const packText = (p, own) => `${p.pack}${p.form === own.form ? "" : ` ${p.form}`}, varenr.\u00a0${p.vnr}`;
const unit = (p) => /tablet/i.test(p.form) ? "tabletter" : /kaps/i.test(p.form) ? "kapsler" : "doser";
const parse = (text) => text.trim() === "" ? NaN : Number(text.trim().replace(",", "."));
// A weekly dose such as 1/7 a day is shown as "1 om ugen".
const weekly = (perDay) => !Number.isInteger(perDay * 4) && Math.abs(perDay * 7 - Math.round(perDay * 7)) < 1e-6;

function notice(text) {
  $("#notice").textContent = text;
  $("#notice").hidden = !text;
}

let medicines = [];

async function load() {
  try {
    const status = await backend.status(), list = await backend.medicines();
    medicines = list;
    $("#status").textContent = status.valid ? `Priserne gælder til og med ${day(status.until)}` : "Ingen aktuelle priser";
    notice(status.valid ? "" : !backend.update
      ? "Priserne er udløbet, og de nye er ikke klar endnu. Prøv igen senere i dag eller i morgen."
      : status.newest
      ? "Priserne er udløbet. Hent nye priser for at se, hvad du skal købe."
      : "Start med at hente priserne. Det tager cirka et halvt minut.");
    $("#add").disabled = !status.newest;
    const open = new Set([...document.querySelectorAll("details[open]")].map((d) => d.dataset.id));
    $("#list").replaceChildren(...(list.length ? list.map((m) => card(m, open.has(String(m.id))))
      : status.newest ? [el("p", { className: "empty", textContent: "Tilføj din medicin for at se den billigste pakning, og hvornår du skal købe." })] : []));
  } catch (error) {
    notice(error.message);
  }
}

function adviceText(m) {
  const a = m.advice;
  if (!a) return null;
  if (a.action === "buy_early") return `Køb inden ${day(a.next_start)}. Så sparer du ca. ${kr(a.saving)}`;
  if (a.action === "wait") return `Vent til ${day(a.next_start)}. Så sparer du ca. ${kr(a.saving)}`;
  if (a.action === "buy") return a.best ? "Tid til at købe" : "Du er ved at løbe tør. Spørg på apoteket, da der ikke er en aktuel pris.";
  return null;
}

function card(m, open) {
  const a = m.advice, best = a?.best, text = adviceText(m);
  const use = weekly(m.per_day) ? `${number(m.per_day * 7)} om ugen` : `${number(m.per_day)} om dagen`;
  const node = el("article", { className: "card" },
    el("h2", { textContent: title(m.own) }),
    el("p", { className: "muted", textContent:
      `${number(m.left)} ${unit(m.own)} tilbage, nok til ${m.days_left} ${m.days_left === 1 ? "dag" : "dage"} (${use})` }),
    text ? el("p", { className: `advice ${a.action}`, textContent: text })
      : a ? el("p", { textContent: `Du har nok. Køb igen omkring ${day(m.buy_from, true)}.` }) : null);
  if (best) {
    node.append(el("div", { className: "best" },
      el("div", {}, el("div", { className: "muted", textContent: "Billigste pakning nu" }),
        el("strong", { textContent: best.name }),
        el("div", { textContent: packText(best, m.own) })),
      el("div", { className: "num" }, el("div", { className: "price", textContent: kr(best.price) }))));
    const extra = m.own.price && best.vnr !== m.own.vnr ? m.own.price / m.own.units * best.units - best.price : 0;
    if (extra >= 1) node.append(el("p", { textContent: `Din sædvanlige pakning er ${kr(extra)} dyrere for samme mængde.` }));
    if (a.high) node.append(el("p", { textContent: `Prisen er høj for tiden. Den er typisk ca. ${kr(a.usual_price)}` }));
  }
  const buy = el("button", { className: a?.action?.startsWith("buy") ? "primary" : "quiet", textContent: "Jeg har købt" });
  buy.onclick = () => openBuy(m);
  const edit = el("button", { className: "quiet", textContent: "Ret" });
  edit.onclick = () => openEdit(m);
  const remind = el("button", { className: "quiet", textContent: "Påmind mig" });
  remind.onclick = () => openRemind(m);
  node.append(el("div", { className: "actions" }, buy, m.days_left >= 2 ? remind : null, edit));
  if (best) {
    const more = el("details", { open }, el("summary", { textContent: "Prisudvikling og alle pakninger" }));
    more.dataset.id = m.id;
    if (a.history.length > 1) more.append(chart(a, best));
    more.append(options(a.options, m.own));
    node.append(more);
  }
  return node;
}

function options(list, own) {
  const rows = list.map((p) => el("tr", {},
    el("td", {}, p.name, el("br"), el("span", { className: "muted", textContent: packText(p, own) })),
    el("td", { className: "num", textContent: kr(p.price) }),
    el("td", { className: "num", textContent: kr(p.price / p.units) })));
  return el("div", { className: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, el("th", { textContent: "Pakning" }),
      el("th", { className: "num", textContent: "Pris" }), el("th", { className: "num", textContent: "Pr. stk." }))),
    el("tbody", {}, ...rows)));
}

function chart(a, best) {
  // Drawn at its real width, so the text keeps its size on a phone.
  const data = a.history, W = Math.max(260, $("#list").clientWidth - 34), H = 200, L = 48, R = 12, T = 12, B = 26;
  const time = (iso) => Date.parse(iso + "T00:00Z"), fortnight = 14 * 864e5;
  const t0 = time(data[0].start), t1 = time(data.at(-1).start) + fortnight;
  const top = Math.max(...data.map((d) => d.price), a.usual_price || 0);
  const step = [1, 2, 5].flatMap((n) => [0, 1, 2, 3, 4].map((e) => n * 10 ** e)).sort((x, y) => x - y)
    .find((s) => top / s <= 4) || top;
  const max = Math.ceil(top / step) * step;
  const x = (t) => L + (t - t0) / (t1 - t0) * (W - L - R), y = (p) => T + (1 - p / max) * (H - T - B);
  const plot = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `Billigste pris siden ${day(data[0].start, true)}, fra ${kr(Math.min(...data.map((d) => d.price)))} til ${kr(Math.max(...data.map((d) => d.price)))}` });
  for (let p = 0; p <= max + 1e-9; p += step) {
    plot.append(svg("line", { class: "grid", x1: L, x2: W - R, y1: y(p), y2: y(p) }),
      svg("text", { x: L - 8, y: y(p) + 4, "text-anchor": "end" }, number(p)));
  }
  // Name every third month, or every month when the history is short.
  const every = t1 - t0 > 150 * 864e5 ? 3 : 1, month = new Date(t0);
  month.setUTCDate(1);
  for (month.setUTCMonth(month.getUTCMonth() + 1); month < t1; month.setUTCMonth(month.getUTCMonth() + 1)) {
    const cx = x(+month);
    if (month.getUTCMonth() % every || cx > W - R - 16) continue;
    plot.append(svg("line", { class: "grid", x1: cx, x2: cx, y1: H - B, y2: H - B + 5 }),
      svg("text", { x: cx, y: H - 6, "text-anchor": "middle" },
        month.toLocaleDateString("da-DK", { month: "short", timeZone: "UTC" })));
  }
  if (a.usual_price) plot.append(svg("line", { class: "usual", x1: L, x2: W - R, y1: y(a.usual_price), y2: y(a.usual_price) }));
  // A price is fixed for its fortnight, so the line moves in steps, with gaps when nothing was on sale.
  let path = "", previous = null;
  for (const d of data) {
    const t = time(d.start);
    path += `${previous === t ? "L" : "M"}${x(t)} ${y(d.price)}H${x(t + fortnight)}`;
    previous = t + fortnight;
  }
  const dot = svg("circle", { class: "dot", r: 5, visibility: "hidden" });
  plot.append(svg("path", { class: "line", d: path }), dot);
  const tip = el("div", { className: "tip", hidden: true });
  plot.addEventListener("pointermove", (event) => {
    const box = plot.getBoundingClientRect();
    const t = t0 + ((event.clientX - box.left) / box.width * W - L) / (W - L - R) * (t1 - t0);
    const d = data.reduce((p, q) => Math.abs(time(q.start) + fortnight / 2 - t) < Math.abs(time(p.start) + fortnight / 2 - t) ? q : p);
    const cx = x(time(d.start) + fortnight / 2);
    dot.setAttribute("cx", cx); dot.setAttribute("cy", y(d.price)); dot.setAttribute("visibility", "visible");
    tip.textContent = `${day(d.start, true)}: ${kr(d.price)}`;
    tip.style.left = Math.min(80, Math.max(20, cx / W * 100)) + "%";
    tip.hidden = false;
  });
  plot.addEventListener("pointerleave", () => { tip.hidden = true; dot.setAttribute("visibility", "hidden"); });
  return el("figure", {}, el("figcaption", { textContent: `Billigste pris for ${number(best.units)} stk. i kr. ` +
    (t1 - t0 >= 364 * 864e5 ? "det seneste år." : `siden ${day(data[0].start, true)}.`) +
    (a.usual_price ? ` Stiplet linje: typisk pris (${kr(a.usual_price)})` : "") }), plot, tip);
}

let editing = null, chosen = null;

function choose(pack) {
  chosen = pack;
  $("#details").hidden = $("#save").hidden = !pack;
  $("#find").hidden = Boolean(pack);
  if (pack) $("#chosen").textContent = `${title(pack)}, ${pack.pack}`;
}

function openEdit(m) {
  editing = m;
  const dialog = $("#edit");
  $("form", dialog).reset();
  $(".error", dialog).textContent = "";
  $("#results").replaceChildren();
  $("#edit-title").textContent = m ? "Ret medicin" : "Tilføj medicin";
  $("#remove").hidden = !m;
  choose(m ? m.own : null);
  $("#email").value = m ? m.email : medicines.at(-1)?.email || "";
  if (m) {
    const week = weekly(m.per_day);
    $("#per").value = week ? "7" : "1";
    $("#use").value = number(week ? m.per_day * 7 : m.per_day).replaceAll(".", "");
    $("#left").value = number(m.left).replaceAll(".", "");
  }
  dialog.showModal();
  $(m ? "#use" : "#q").focus();
}

let searches = 0, timer;
$("#q").addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const mine = ++searches, q = $("#q").value.trim();
    try {
      const found = q.length < 2 ? [] : await backend.search(q);
      if (mine !== searches) return;
      $("#results").replaceChildren(...found.map((p) => {
        const button = el("button", { type: "button" }, el("strong", { textContent: title(p) }),
          el("span", { className: "muted", textContent: `${p.form}, ${p.pack}, varenr.\u00a0${p.vnr}, ${p.price ? kr(p.price) : "ikke til salg nu"}` }));
        button.onclick = () => { choose(p); $("#use").focus(); };
        return el("li", {}, button);
      }), ...(q.length >= 2 && !found.length ? [el("li", { className: "muted", textContent: "Ingen fundet. Cremer og flydende medicin er ikke med endnu." })] : []));
    } catch (error) {
      $("#edit .error").textContent = error.message;
    }
  }, 200);
});
$("#q").addEventListener("keydown", (event) => { if (event.key === "Enter") event.preventDefault(); });

async function submit(dialog, action) {
  const error = $(".error", dialog), buttons = dialog.querySelectorAll("button");
  error.textContent = "";
  buttons.forEach((b) => { b.disabled = true; });
  try {
    await action();
    dialog.close();
    await load();
  } catch (e) {
    error.textContent = e.message;
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}

$("#edit form").addEventListener("submit", (event) => {
  event.preventDefault();
  submit($("#edit"), async () => {
    const use = parse($("#use").value), left = parse($("#left").value);
    if (!(use > 0)) throw new Error("Skriv, hvor meget du bruger, fx 1 eller 0,5.");
    if (!(left >= 0)) throw new Error("Skriv, hvor mange du har tilbage, fx 30.");
    const body = { per_day: use / Number($("#per").value), left, email: $("#email").value.trim() };
    if (editing) await backend.change(editing.id, body);
    else await backend.add(chosen, body);
  });
});
$("#remove").addEventListener("click", () => {
  if (confirm(`Fjern ${title(editing.own)} fra listen?`)) submit($("#edit"), () => backend.remove(editing.id));
});

let buying = null, packs = [];
function openBuy(m) {
  buying = m;
  $("#buy .error").textContent = "";
  const options = m.advice?.options.length ? m.advice.options : [m.own], best = m.advice?.best;
  packs = best ? [best, ...options.filter((p) => p.vnr !== best.vnr)] : options;
  $("#bought").replaceChildren(...packs.map((p, i) => el("option", { value: i, textContent: `${p.name}, ${p.pack}` })));
  $("#packs").value = 1;
  $("#buy").showModal();
}
$("#buy form").addEventListener("submit", (event) => {
  event.preventDefault();
  submit($("#buy"), () => backend.bought(buying.id, packs[$("#bought").value], Number($("#packs").value)));
});

const addDays = (n) => {
  const d = new Date();
  return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate() + n)).toISOString().slice(0, 10);
};
function openRemind(m) {
  const when = $("#when"), a = m.advice, suggested = a?.action === "wait" ? a.next_start : m.buy_from;
  when.min = addDays(1);
  when.max = addDays(Math.min(365, m.days_left - 1));   // the last day with medicine left
  when.value = suggested < when.min ? when.min : suggested > when.max ? when.max : suggested;
  $("#remind-for").textContent = `${title(m.own)}: du har nok til og med ${day(addDays(m.days_left - 1), true)}.`;
  setReminder();
  $("#remind").showModal();
}
function setReminder() {
  const when = $("#when"), ok = when.checkValidity(), date = when.value.replaceAll("-", "");
  $("#remind .error").textContent = ok ? "" : `Vælg en dato fra ${day(when.min)} til ${day(when.max, true)}.`;
  if (!ok) return ["#ics", "#google"].forEach((id) => $(id).removeAttribute("href"));
  $("#ics").href = `calendar/${when.value}.ics`;
  $("#google").href = "https://calendar.google.com/calendar/render?" + new URLSearchParams({
    action: "TEMPLATE", text: "Køb medicin", dates: `${date}T170000/${date}T171500`,
    ctz: "Europe/Copenhagen", details: "Åbn Medicinpris, og se den billigste pakning." });
}
$("#when").addEventListener("input", setReminder);
const android = /Android/.test(navigator.userAgent);
$("#google").classList.add(android ? "primary" : "quiet");
$("#ics").classList.add(android ? "quiet" : "primary");
if (android) $("#ics").before($("#google"));

document.querySelectorAll(".close").forEach((b) => { b.onclick = () => b.closest("dialog").close(); });
$("#add").onclick = () => openEdit(null);
$("#update").onclick = async () => {
  const button = $("#update");
  button.disabled = true;
  button.textContent = "Henter priser…";
  try {
    const { new: isNew } = await backend.update();
    await load();
    notice(isNew ? "Priserne er hentet. Forslag om andre mærker følger i løbet af de næste minutter."
      : "Der er ikke kommet nye priser endnu.");
  } catch (error) {
    notice(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Hent nye priser";
  }
};

if (!backend.update) {
  // The home screen app: prices refresh by themselves, and there is no mail.
  $("#update").hidden = $("#mail").hidden = true;
  $("#private").hidden = $("#upgrade").hidden = false;
  const installed = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const apple = /iPhone|iPad/.test(navigator.userAgent);
  if (!installed && (apple || android)) {
    $("#install").textContent = apple
      ? "Læg appen på hjemmeskærmen: Tryk på Del-knappen i Safari, og vælg Føj til hjemmeskærm. Gør det, før du tilføjer medicin, da listen ikke følger med."
      : "Læg appen på hjemmeskærmen: Tryk på menuen i Chrome, og vælg Føj til startskærm eller Installer app.";
    $("#install").hidden = false;
  }
}
// Phones keep apps open for days, so refresh when the person comes back to it.
let loaded = Date.now();
document.addEventListener("visibilitychange", () => {
  if (document.hidden || Date.now() - loaded < 6e5 || document.querySelector("dialog[open]")) return;
  loaded = Date.now();
  load();
});
load();
