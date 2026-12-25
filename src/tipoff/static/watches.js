// The list of watches, and the page of a single one.

import { priceChart, priceTable } from "./chart.js";
import { KINDS, bar, evidenceList, gap, isRunning, line, link, photo, stepList, website } from "./parts.js";
import { $, api, day, el, icon, money, setText, show, when } from "./tools.js";

const bestOf = (watch) => watch.shops[0] ?? watch.last_price;

let listShown = "";

export function showWatches(state) {
  const now = JSON.stringify(state.watches);
  if (now === listShown) return;
  listShown = now;
  if (!state.watches.length) {
    show($("watches"), el("div", { class: "empty" }, el("h2", {}, "Nothing to watch yet"),
      el("p", {}, "Name a product and your price. I’ll keep checking, also while this page is closed."),
      el("a", { class: "button main", href: "#new" }, "Start a watch")));
    return;
  }
  show($("watches"), el("ul", { class: "list" }, ...state.watches.map((watch) => el("li", {}, row(watch)))));
}

function row(watch) {
  const best = bestOf(watch);
  return el("a", { class: `row watch-row ${watch.status}`, href: `#watch/${watch.id}` },
    photo(watch.picture, watch.kind),
    el("div", {}, el("h3", {}, watch.title), el("p", { class: "fine" }, limitInWords(watch))),
    line(watch.recent_prices),
    el("div", { class: "best" },
      !best ? el("span", { class: "fine" }, watch.last_check_at ? "Nothing found yet" : "")
        : !best.available ? el("span", { class: "fine" }, KINDS[watch.kind].soldOut)
        : [el("strong", { class: "amount" }, best.price ? money(best.price, watch.currency) : "On sale"), el("br"),
          watch.target_price && best.price ? gap(watch, best) : el("span", { class: "fine" }, best.shop ?? "")]),
    el("span", { class: "state" }, ...stateOf(watch)));
}

export function stateOf(watch) {
  const dot = (kind) => el("i", { class: `dot ${kind}` });
  if (watch.status === "paused") return [dot(""), "Paused"];
  if (isRunning(watch.run)) return [dot("work"), "Looking now"];
  if (watch.last_error) return [dot("bad"), "Has a problem"];
  if (!watch.last_check_at || new Date(watch.next_check_at) <= Date.now()) return [dot("work"), "Up next"];
  return [dot("good"), when(watch.last_check_at)];
}

function limitInWords(watch) {
  const { kind, target_price: limit } = watch;
  const price = limit ? `${money(limit, watch.currency)}${kind === "hotel" ? " a night" : ""} or less`
    : kind === "event" ? (watch.url ? "When tickets go on sale or get cheaper" : "As soon as I find it")
    : "Any real drop";
  return [trip(watch), price].filter(Boolean).join(", ");
}

function trip({ kind, starts_on: first, ends_on: last, people, nonstop }) {
  if (kind === "shopping") return "";
  const days = first && last ? `${day(first)} to ${day(last)}` : first ? day(first) : last ? `Until ${day(last)}` : "";
  return [days, kind === "flight" && !last && "one way", kind !== "event" && people > 1 && `${people} people`, nonstop && "non-stop"]
    .filter(Boolean).join(", ");
}

// --- one watch -------------------------------------------------------------------

let details = null; // what the server said about this watch: { id, asked, ... }
let watchShown = "";
let checking = null; // the last check before "Check now" was pressed

const lastTry = (watch) => `${watch.last_check_at} ${watch.failures}`;

export async function showWatch(state, id, refresh) {
  const watch = state.watches.find((one) => one.id === id);
  if (!watch) {
    watchShown = "";
    show($("watch"), back(), el("div", { class: "empty" }, el("h2", {}, "This watch has been stopped"),
      el("p", {}, "Its history is still there. Start the same watch again to go on.")));
    return;
  }
  if (checking && checking !== `${id} ${lastTry(watch)}`) checking = null;
  const asked = `${id} ${lastTry(watch)} ${watch.target_price}`;
  if (details?.asked !== asked) {
    details = { asked, id, ...(await api("GET", `/api/watches/${id}`)) };
  }
  const now = JSON.stringify([watch, details.asked, checking]);
  if (now === watchShown) return;
  watchShown = now;
  const act = async (action) => {
    try {
      await action();
    } catch (problem) {
      setText($("watch-problem"), problem.message);
      return;
    }
    await refresh();
  };
  show($("watch"), back(), head(watch, act), el("p", { class: "trouble", id: "watch-problem", role: "status" }, ...trouble(watch)),
    isRunning(watch.run) && el("section", { class: "at-work", "aria-label": "What I’m doing now" },
      el("h2", {}, el("i", { class: "dot work" }), "Looking now"), stepList(watch.run.steps)),
    el("div", { class: "columns" },
      el("div", {}, prices(watch), shops(watch), decisions(watch), checks()),
      facts(watch)));
}

const back = () => el("a", { class: "back", href: "#watches" }, icon("back"), "Watches");

const trouble = (watch) =>
  watch.last_error && watch.status === "active" ? [`${watch.last_error} Trying again `, when(watch.next_check_at), "."] : [];

function head(watch, act) {
  const patch = (changes) => act(() => api("PATCH", `/api/watches/${watch.id}`, changes));
  const active = watch.status === "active";
  const busy = Boolean(checking) || isRunning(watch.run);
  const check = () => {
    checking = `${watch.id} ${lastTry(watch)}`;
    return act(() => api("POST", `/api/watches/${watch.id}/check`));
  };
  const stop = async () => {
    await patch({ status: "stopped" });
    location.hash = "#watches";
    toast(`Stopped watching ${watch.title}.`, "Undo", () => patch({ status: "active" }));
  };
  const choice = (name, words, onclick) =>
    el("button", { class: "button ghost", type: "button", popovertarget: "watch-menu", popovertargetaction: "hide", onclick }, icon(name), words);
  return el("header", { class: "watch-head" }, photo(watch.picture, watch.kind),
    el("div", {}, el("h1", {}, watch.title), el("p", { class: "lead" }, limitInWords(watch), ". ", ...nextLook(watch))),
    el("div", { class: "actions" },
      active
        ? el("button", { class: busy ? "button busy" : "button", type: "button", disabled: busy, onclick: check }, icon("refresh"), busy ? "Looking…" : "Check now")
        : el("button", { class: "button main", type: "button", onclick: () => patch({ status: "active" }) }, icon("play"), "Resume"),
      el("a", { class: "button", href: `#edit/${watch.id}` }, icon("edit"), "Edit"),
      el("button", { class: "button ghost square", type: "button", "aria-label": "More actions", popovertarget: "watch-menu" }, icon("more")),
      el("div", { class: "menu", id: "watch-menu", popover: "auto" },
        active && choice("pause", "Pause", () => patch({ status: "paused" })), choice("x", "Stop watching", stop))));
}

function nextLook(watch) {
  if (watch.status === "paused") return ["Paused."];
  if (!watch.last_check_at || isRunning(watch.run) || new Date(watch.next_check_at) <= Date.now()) return [];
  return ["Looked ", when(watch.last_check_at), ", looks again ", when(watch.next_check_at), "."];
}

function prices(watch) {
  const { soldOut } = KINDS[watch.kind];
  const best = bestOf(watch);
  // An event has no price until its tickets are on sale. The chart needs a height for that time.
  let known = details.prices.find((p) => p.price !== null)?.price;
  const history = details.prices.map((p) => ({ ...p, price: (known = p.price ?? known) }));
  if (!best || known === undefined) {
    if (!watch.last_check_at) return null;
    const words = watch.kind === "event" ? "No tickets on sale yet." : "I haven’t found it at a big shop yet, so there’s no price to follow.";
    return el("section", { class: "block" }, el("h2", {}, "Price"), el("p", { class: "lead" }, words));
  }
  const figure = (name, value) => value && el("div", {}, el("dt", {}, name), el("dd", { class: "amount" }, money(value, watch.currency)));
  const long = new Date(history.at(-1).seen_at) - new Date(history[0].seen_at) > 3_600_000;
  const moved = history.some((p) => p.price !== history[0].price || p.available !== history[0].available);
  const lead = best.shop ? `Best price, at ${best.shop}` : watch.kind === "shopping" || watch.kind === "event" ? "Price now" : "Best price now";
  return el("section", { class: "block", "aria-label": "Price" },
    el("dl", { class: "figures" },
      el("div", {}, el("dt", {}, lead),
        el("dd", { class: "lead-figure amount" }, best.available ? money(best.price, watch.currency) : soldOut),
        best.available && watch.target_price && gap(watch, best)),
      details.prices.length > 2 && figure("Usually", details.usual), details.prices.length > 1 && figure("Lowest so far", details.lowest)),
    long || moved
      ? [priceChart(history, watch.currency, watch.target_price, soldOut), priceTable(history, watch.currency, soldOut)]
      : el("p", { class: "fine" }, "The price chart starts after the next check."));
}

function shops(watch) {
  if (!watch.shops.length) return null;
  const inStock = watch.shops.filter((shop) => shop.available && shop.price);
  const most = Math.max(...inStock.map((shop) => shop.price));
  return el("section", { class: "block" }, el("h2", {}, "At big shops"),
    el("ul", { class: "list" }, ...watch.shops.map((shop) =>
      el("li", {}, link(shop.url, shop === inStock[0] ? "row shop-row best" : "row shop-row",
        photo(shop.picture, watch.kind, "small"),
        el("div", {}, el("h3", {}, shop.shop), el("p", { class: "fine" }, shop.title)),
        shop.available ? bar(shop.price / most) : el("span", { class: "bar none" }),
        el("span", { class: "amount" }, shop.available ? money(shop.price, watch.currency) : el("span", { class: "fine" }, "Sold out")),
        icon("out"))))));
}

/** Everything that was cheap enough to judge, good or bad. */
function decisions(watch) {
  const all = details.decisions;
  if (!all.length) return null;
  return el("section", { class: "block" }, el("h2", {}, "What I decided"),
    el("ul", { class: "list" }, ...all.map((one) => el("li", {}, decision(one, watch.kind)))));
}

export function decision(one, kind, about = "") {
  const name = one.title ?? website(one.url);
  const facts = [about, name, one.seller && one.seller !== name && one.seller, one.price && money(one.price, one.currency)];
  const others = one.evidence.filter(({ says }) => says !== one.reason);
  return el("details", { "data-key": `decision-${one.id}` },
    el("summary", { class: one.good ? "row no-row good" : "row no-row" }, icon(one.good ? "check" : "x"),
      el("div", {}, el("p", { class: "reason" }, one.reason), el("p", { class: "fine" }, facts.filter(Boolean).join(", "))),
      el("span", { class: "aside fine" }, when(one.decided_at)), icon("down")),
    el("div", { class: "opened" },
      others.length ? evidenceList(others) : el("p", { class: "fine" }, "No more was written down about this one."),
      link(one.url, "button small", KINDS[kind].open, icon("out"))));
}

const checks = () => details.runs.length > 0 && el("section", { class: "block" }, el("h2", {}, "Last checks"),
  el("ul", { class: "list" }, ...details.runs.slice(0, 5).map((run) => el("li", {}, runRow(run)))));

export function runRow(run, about = "") {
  const kind = isRunning(run) ? "work" : run.failed ? "bad" : /new deal/.test(run.outcome) ? "good" : "";
  const looked = run.looked ? `${run.looked} offer${run.looked === 1 ? "" : "s"} seen` : "";
  return el("details", { "data-key": `run-${run.id}` },
    el("summary", { class: "row run-row" }, el("i", { class: `dot ${kind}` }),
      el("div", {}, about && el("strong", {}, `${about}: `), isRunning(run) ? "Looking now" : run.outcome || "Didn’t finish",
        looked && el("span", { class: "fine" }, ` ${looked}`)),
      el("span", { class: "aside fine" }, when(run.started_at)), icon("down")),
    el("div", { class: "opened" }, stepList(run.steps)));
}

function facts(watch) {
  const words = { browser: "This page", telegram: "Telegram", email: "Email" };
  const often = { 1: "Every hour", 24: "Once a day", 48: "Every 2 days" }[watch.check_every_hours] ?? `Every ${watch.check_every_hours} hours`;
  const shopping = watch.kind === "shopping" && !watch.url;
  const all = [
    ["Watching", watch.url ? link(watch.url, null, website(watch.url)) : watch.kind === "shopping" ? watch.query : `Google ${watch.kind}s`],
    ["From", watch.origin], [watch.origin ? "To" : "In", watch.place], ["When", trip(watch)],
    ...watch.details.map(({ name, value }) => [name, value]),
    ["Must not say", watch.avoid.join(", ")],
    ["Condition", shopping && (watch.condition === "new" ? "New only" : "Used is fine")],
    ["Sellers", shopping && (watch.sellers === "known" ? "Big shops only" : "Any shop that passes")],
    ["Also", watch.wants],
    ["Looks", often],
    ["Tells you by", watch.channels.map((channel) => words[channel]).join(", ")],
  ];
  return el("aside", { class: "facts", "aria-label": "What this watch looks for" },
    el("dl", {}, ...all.filter(([, value]) => value).map(([name, value]) => el("div", {}, el("dt", {}, name), el("dd", {}, value)))));
}

let hiding = null;

export function toast(words, action, onclick) {
  const hide = () => ($("toast").hidden = true);
  $("toast").replaceChildren(el("p", {}, words),
    action && el("button", { class: "button small", type: "button", onclick: () => (hide(), onclick()) }, action),
    el("button", { class: "button ghost small square", type: "button", "aria-label": "Dismiss", onclick: hide }, icon("x")));
  $("toast").hidden = false;
  clearTimeout(hiding);
  hiding = setTimeout(hide, 12_000);
}
