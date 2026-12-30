"use strict";
// Used by the home screen app: medicines are kept on this phone only. The sums
// follow advice.py, and the tests check that both give the same answers.
const DAY = 864e5;
const dayNumber = (iso) => Date.parse(iso + "T00:00Z") / DAY;
const isoDay = (number) => new Date(number * DAY).toISOString().slice(0, 10);

const product = (p) => [p.name, p.strength, p.form].join("|");
function index(packs, key) {
  const map = new Map();
  for (const p of packs) {
    if (map.has(key(p))) map.get(key(p)).push(p);
    else map.set(key(p), [p]);
  }
  return map;
}
function readData(raw) {
  // group: packs that officially can replace each other, or -1 when that is not known.
  // Data saved by the first version has "groups", which were not the official ones.
  const packs = raw.packs.map(([vnr, name, strength, form, pack, units, group, prices]) =>
    ({ vnr, name, strength, form, pack, units, group: raw.groups ? -1 : group, prices }));
  return { rules: raw.rules, starts: raw.starts, packs,
    products: index(packs, product), groups: index(packs, (p) => p.group) };
}
// All packs of the person's own product, and the official substitutes for their pack
// or another size of it. The reasons for sameKind are in advice.py.
function alternatives(data, own) {
  const known = data.packs.find((p) => p.vnr === own.vnr) || { ...own, group: -1 };
  const sizes = data.products.get(product(known)) || [];
  const sameKind = (p) => p.pack.includes("+") === known.pack.includes("+")
    && (p.units !== known.units || known.group < 0);
  const official = new Set(sizes.filter((p) => p.group >= 0 && (p === known || sameKind(p))).map((p) => p.group));
  return [...new Set([...sizes, ...[...official].flatMap((g) => data.groups.get(g))])];
}

const publicPack = (p, price) => ({ vnr: p.vnr, name: p.name, strength: p.strength, form: p.form,
  pack: p.pack, units: p.units, price: price || null });

function currentPeriod(data, today) {
  const now = data.starts.findLastIndex((s) => s <= today);
  return now >= 0 && dayNumber(today) - dayNumber(data.starts[now]) < data.rules.periodDays ? now : -1;
}

const remaining = (m, today) =>
  Math.max(0, m.units_left - Math.max(0, dayNumber(today) - dayNumber(m.counted_on)) * m.per_day);

function median(values) {
  const v = [...values].sort((a, b) => a - b), half = v.length >> 1;
  return v.length % 2 ? v[half] : (v[half - 1] + v[half]) / 2;
}

function describe(data, m, today) {
  const { rules } = data, left = remaining(m, today), days = Math.floor(left / m.per_day + 1e-6);
  const own = publicPack(m.own), out = { id: m.id, per_day: m.per_day, left: Math.round(left * 100) / 100,
    email: "", days_left: days, own, advice: null,
    buy_from: isoDay(dayNumber(today) + Math.max(0, days - rules.runningLowDays)) };
  const now = currentPeriod(data, today);
  if (now < 0) return out;
  const group = alternatives(data, own);
  own.price = group.find((p) => p.vnr === own.vnr)?.prices[now] || null;
  const onSale = group.filter((p) => p.prices[now]);
  const limit = Math.max((rules.maxStockDays - days) * m.per_day, own.units,
    onSale.length ? Math.min(...onSale.map((p) => p.units)) : 0);
  const fits = group.filter((p) => p.units <= limit);
  const byUnitPrice = (i) => (p, q) => p.prices[i] / p.units - q.prices[i] / q.units || (p.vnr < q.vnr ? -1 : 1);
  const cheapest = (i) => fits.filter((p) => p.prices[i]).sort(byUnitPrice(i))[0];
  const best = cheapest(now), low = days <= rules.runningLowDays;
  out.advice = { action: low ? "buy" : "nothing", high: false, usual_price: null, best: null, options: [], history: [] };
  if (!best) return out;
  const price = best.prices[now];
  const history = [];
  for (let i = 0; i <= now; i++) {
    const p = cheapest(i);
    if (p && dayNumber(data.starts[now]) - dayNumber(data.starts[i]) <= 364) {
      history.push({ start: data.starts[i], price: p.prices[i] / p.units * best.units });
    }
  }
  const past = history.slice(0, -1).map((h) => h.price);
  const usual = past.length >= 6 ? median(past) : null;
  Object.assign(out.advice, { best: publicPack(best, price), usual_price: usual,
    high: usual !== null && price >= rules.highPrice * usual, history,
    options: onSale.sort(byUnitPrice(now)).map((p) => publicPack(p, p.prices[now])) });
  return out;
}

function searchPacks(data, q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean), last = data.starts.length - 1;
  const text = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  return data.packs.filter((p) => {
    const t = `${p.name} ${p.strength} ${p.pack}`.toLowerCase();
    return words.every((w) => t.includes(w));
  }).sort((p, r) => !p.prices[last] - !r.prices[last] || text(p.name, r.name)
    || text(p.strength, r.strength) || p.units - r.units)
    .slice(0, 60).map((p) => publicPack(p, p.prices[last]));
}

const backend = (() => {
  const KEY = "medicinpris";
  let data = null;
  const today = () => {
    const d = new Date();
    return isoDay(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / DAY);
  };
  const read = () => JSON.parse(localStorage.getItem(KEY) || "[]");
  function write(list) {
    try {
      localStorage.setItem(KEY, JSON.stringify(list));
    } catch {
      throw new Error("Kunne ikke gemme på telefonen. Bruger du privat browsing?");
    }
  }
  async function change(id, edit) {
    const list = read(), m = list.find((x) => x.id === id);
    if (!m) throw new Error("Medicinen findes ikke længere på listen.");
    Object.assign(m, edit(m), { counted_on: today() });
    write(list);
  }
  return {
    async status() {
      try {
        const response = await fetch("data.json", { cache: "no-cache" });
        if (!response.ok) throw new Error(String(response.status));
        data = readData(await response.json());
      } catch {
        if (!data) throw new Error("Priserne kunne ikke hentes. Tjek din internetforbindelse, og prøv igen.");
      }
      const now = currentPeriod(data, today());
      return { valid: now >= 0, newest: data.starts.at(-1),
        until: now >= 0 ? isoDay(dayNumber(data.starts[now]) + data.rules.periodDays - 1) : null };
    },
    medicines: async () => read().map((m) => describe(data, m, today())),
    search: async (q) => searchPacks(data, q),
    async add(pack, { per_day, left }) {
      const list = read();
      write([...list, { id: Math.max(0, ...list.map((m) => m.id)) + 1, own: publicPack(pack),
        per_day, units_left: left, counted_on: today() }]);
      navigator.storage?.persist?.();   // ask the browser not to clear the list
    },
    change: (id, { per_day, left }) => change(id, () => ({ per_day, units_left: left })),
    bought: (id, pack, packs) => change(id, (m) => ({ units_left: remaining(m, today()) + pack.units * packs })),
    remove: async (id) => write(read().filter((m) => m.id !== id)),
  };
})();

if (typeof module !== "undefined") module.exports = { readData, describe, searchPacks };
else navigator.serviceWorker?.register("sw.js");
