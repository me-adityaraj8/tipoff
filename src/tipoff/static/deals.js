// The deals you haven't seen yet, with today's price and the reasons, and the ones from before.

import { KINDS, evidenceList, gap, line, link, photo, priceBars, website } from "./parts.js";
import { $, api, el, icon, money, show, when } from "./tools.js";

const isNew = (alert) => !alert.read_at;
const announced = new Set();
const pricesShown = new Set(); // so that only news moves

let today = null; // what each new deal looks like now, by its number. null until the first answer
let askedAbout = ""; // which alerts that answer was about
let askedAt = 0;
let shown = "";

/** What do the new deals cost now? The server keeps the answer for ten minutes, so asking often is fine. */
export async function lookAgain(state) {
  const fresh = state.alerts.filter(isNew).map((alert) => alert.id).join();
  if (!fresh || document.hidden) return false;
  if (fresh === askedAbout && Date.now() - askedAt < 60_000) return false;
  askedAbout = fresh;
  askedAt = Date.now();
  try {
    today = await api("GET", "/api/deals/now");
  } catch {
    today = {}; // then each deal says that its price couldn't be checked
  }
  return true;
}

/** Every new deal once. The ones that are over come last. */
export function newDeals(state) {
  const deals = new Map();
  for (const alert of state.alerts.filter(isNew)) {
    for (const item of alert.items) {
      const offer = sameOffer(alert, item);
      if (!deals.has(offer)) deals.set(offer, { alert, item, ...howItIsNow(alert, item) });
    }
  }
  return [...deals.values()].sort((a, b) => Boolean(a.over) - Boolean(b.over));
}

/** An offer whose price keeps dropping is in several alerts. Its link is only the same up to a point. */
function sameOffer(alert, item) {
  if (item.source === "page") return `page ${alert.watch_id}`;
  if (item.source === "shop") return `shop ${alert.watch_id} ${item.offer_id}`;
  if (item.source === "google") return `google ${alert.watch_id} ${item.title} ${item.seller}`; // flights share one link
  return `${item.url.split("?")[0]} ${item.url.match(/[?&]variant=(\w+)/)?.[1]}`;
}

/** Today's price, or the words to show instead. "over" says why it isn't a deal any more. */
function howItIsNow(alert, item) {
  const now = today?.[item.id];
  const kind = KINDS[alert.kind];
  if (item.turned_down) return { now, price: now?.price ?? item.price, words: "Turned down", over: `I looked again and wouldn't buy it. ${item.turned_down}` };
  if (now?.available && now.price === null) return { now, words: "Price on the page" }; // an event
  if (!now) return { price: item.price, waiting: !item.price && !today, unknown: !item.price && today };
  if (now.price === null) return { now, words: "Gone", over: kind.gone };
  if (!now.available) return { now, words: "Sold out", over: "There are none left right now." };
  if (now.price <= (alert.target_price ?? item.price)) return { now, price: now.price, changed: now.changed };
  return { now, price: now.price, over: alert.target_price ? "It’s over your limit now." : "The price went back up." };
}

export function showDeals(state, refresh) {
  const now = JSON.stringify([state.alerts, today, state.watches.map((watch) => [watch.shops, watch.target_price])]);
  if (now === shown) return;
  const firstLook = shown === "";
  shown = now;
  const deals = newDeals(state);
  const trips = new Set();
  for (const deal of deals) {
    deal.first = !trips.has(deal.alert.watch_id);
    trips.add(deal.alert.watch_id);
  }
  const old = state.alerts.filter((alert) => !isNew(alert));
  const seen = async () => {
    await api("POST", "/api/alerts/read");
    await refresh();
  };
  show($("deals"),
    deals.length > 0 && el("section", { class: "block", "aria-labelledby": "deals-title" },
      el("div", { class: "block-head" }, el("h2", { id: "deals-title" }, "Deals"),
        el("button", { class: "button ghost small", type: "button", onclick: seen }, icon("check"), "Mark as seen")),
      el("div", { class: "deals" }, ...deals.map((deal) => card(deal, state)))),
    closest(state, deals),
    !state.watches.length && !state.account && practice(),
    old.length > 0 && el("section", { class: "block" }, el("h2", {}, "Earlier deals"),
      el("ul", { class: "list" }, ...old.flatMap(earlier).slice(0, 12))));

  for (const alert of state.alerts.filter(isNew)) {
    if (!announced.has(alert.id) && !firstLook) announce(alert);
    announced.add(alert.id);
  }
}

/** The big price. Catalog prices are deleted after ten minutes, so without a new one it shows the limit instead. */
function bigPrice({ alert, item, price, words, waiting }) {
  if (waiting) return el("strong", { class: "words fine" }, "Checking today’s price…");
  if (price) return el("strong", { class: "amount" }, money(price, item.currency));
  return el("strong", { class: "words" }, words ?? inWords(alert));
}

const inWords = (alert) => (alert.target_price ? `Under ${money(alert.target_price, alert.currency)}` : "Price drop");

function saving({ alert, item, price, over }) {
  const left = alert.target_price - price;
  return !over && price && left > 0 && el("span", { class: "saving" }, `${money(left, item.currency)} under your limit`);
}

/** "13 Feb, 22:10 to 00:45 the next day, 1 stop", which google.py writes, in its parts. */
function flightTimes(title) {
  const [, on, leaves, lands, later, stops] = title?.match(/^(.+?), ([\d:]+) to ([\d:]+)(?: (.+?))?, (.+)$/) ?? [];
  return leaves && { leaves, lands, rest: [on, later && `lands ${later}`, stops].filter(Boolean).join(", ") };
}

/** A flight has no picture, so its card shows the trip. The airports are in the words of its link. */
function route({ leaves, lands }, item) {
  const [, from, to] = new URL(item.url).searchParams.get("q")?.match(/from (\w+) to (\w+)/) ?? [];
  return el("div", { class: "photo route" },
    el("p", {}, el("strong", {}, leaves), from), icon("plane"), el("p", {}, el("strong", {}, lands), to));
}

function card(deal, state) {
  const { alert, item, now, price, waiting, unknown, over, changed } = deal;
  const kind = KINDS[alert.kind];
  const title = item.title ?? alert.watch_title;
  const times = alert.kind === "flight" && flightTimes(title);
  const watch = state.watches.find((one) => one.id === alert.watch_id);
  const checked = now ? [", checked ", when(now.checked_at), ". ", changed && "The offer has changed since. "]
    : unknown ? [". I couldn’t check today’s price. "] : [". "];
  const big = bigPrice(deal);
  const name = `${item.id} ${big.textContent}`;
  const node = el("article", { class: over ? "deal over" : "deal" },
    times ? route(times, item) : photo(now?.picture, alert.kind),
    el("div", { class: "deal-body" },
      el("div", {},
        el("h3", {}, times ? alert.watch_title : title),
        el("p", { class: "price-line" }, big, alert.kind === "hotel" && price && "a night", saving(deal)),
        el("p", { class: "seller" }, [times?.rest, item.seller && `${times ? "with" : kind.by} ${item.seller}`].filter(Boolean).join(" "))),
      el("div", { class: "deal-more" },
        el("p", { class: "reason" }, over || item.reason), // the reason was about the old price
        item.check_first && !over && el("p", { class: "first" }, icon("alert"), el("span", {}, el("strong", {}, "Check first: "), item.check_first)),
        el("p", { class: "fine" }, "Found ", when(alert.created_at), ...checked, ...alert.deliveries.map(delivery)),
        el("p", { class: "deal-foot" },
          link(item.url, over ? "button" : "button main", kind.open, icon("out")),
          watch && el("a", { class: "button ghost", href: `#watch/${watch.id}` }, "See the watch")))),
    !waiting && comparison(deal, watch), !waiting && why(deal));
  node.classList.toggle("news", !waiting && !pricesShown.has(name));
  if (!waiting) pricesShown.add(name);
  return node;
}

/** What the big shops ask, or how the price moved, beside the deal. */
function comparison({ item, price, over, first }, watch) {
  if (!price || over || !watch) return null;
  const others = watch.shops.filter((shop) => shop.available && shop.price && shop.shop !== item.seller);
  if (others.length) {
    const offers = [...others.map(({ shop, price }) => ({ shop, price })), { shop: item.seller || website(item.url), price, isThis: true }];
    return el("div", { class: "deal-side" }, el("h4", {}, "Compared with big shops"),
      priceBars(offers.sort((a, b) => a.price - b.price).slice(0, 5), item.currency));
  }
  if (!first) return null; // two flights of one trip share their history
  const past = watch.recent_prices.filter((p) => p.available && p.price).map((p) => p.price);
  if (past.length < 3) return null;
  return el("div", { class: "deal-side" }, el("h4", {}, "Last 30 days"), line(watch.recent_prices),
    el("p", { class: "fine" }, `Between ${money(Math.min(...past), item.currency)} and ${money(Math.max(...past), item.currency)}`));
}

/** The evidence behind a deal. */
function why({ item }) {
  if (!item.evidence?.length) return null;
  const passed = item.evidence.filter(({ verdict }) => verdict === "yes").length;
  return el("details", { "data-key": `why-${item.id}` },
    el("summary", {}, "Why I picked it", el("span", { class: "fine" }, `passed ${passed} of ${item.evidence.length} checks`), icon("down")),
    evidenceList(item.evidence));
}

function delivery({ channel, status, last_error }) {
  const name = channel[0].toUpperCase() + channel.slice(1);
  if (status === "sent") return `Sent by ${name}. `;
  if (status === "failed") return `${name} didn’t work: ${last_error} `;
  return last_error ? `${name} hasn’t worked yet: ${last_error} ` : `Sending by ${name}. `;
}

const earlier = (alert) => alert.items.map((item) =>
  el("li", {}, link(item.url, "row no-row", icon("tag"),
    el("span", {}, [alert.kind === "flight" && alert.watch_title, item.title ?? alert.watch_title].filter(Boolean).join(", ")),
    el("span", { class: "aside fine" }, item.price ? money(item.price, item.currency) : inWords(alert), ", ", when(alert.created_at)), icon("out"))));

/** For watches without a deal: how far each price still is from the limit. */
function closest(state, deals) {
  const near = state.watches
    .filter((watch) => watch.status === "active" && !deals.some((deal) => deal.alert.watch_id === watch.id))
    .map((watch) => ({ watch, best: watch.shops[0] ?? watch.last_price }))
    .filter(({ watch, best }) => best?.price && best.available && watch.target_price)
    .sort((a, b) => a.best.price / a.watch.target_price - b.best.price / b.watch.target_price)
    .slice(0, 4);
  if (!near.length) return null;
  return el("section", { class: "block" }, el("h2", {}, "Closest to your price"),
    el("ul", { class: "list" }, ...near.map(({ watch, best }) =>
      el("li", {}, el("a", { class: "row near-row", href: `#watch/${watch.id}` },
        photo(watch.picture, watch.kind), el("h3", {}, watch.title),
        el("span", { class: "amount" }, money(best.price, watch.currency)), gap(watch, best))))));
}

const practice = () => el("section", { class: "block empty lamp" },
  el("img", { src: "/static/lamp.svg", alt: "", width: 80, height: 80 }),
  el("div", {}, el("h2", {}, "See it work in a minute"),
    el("p", {}, "The practice shop is a pretend product page. Watch it, lower the price yourself, and get your first alert.")),
  el("a", { class: "button", href: `#new/${encodeURIComponent(`${location.origin}/practice/lamp`)}` }, "Watch the practice shop"));

function announce(alert) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const [item] = alert.items;
  const price = item.price ? ` for ${money(item.price, item.currency)}` : "";
  const note = new Notification(`${alert.watch_title}${price}`, { body: item.reason, tag: `tipoff-${alert.id}` });
  note.onclick = () => window.focus();
}
