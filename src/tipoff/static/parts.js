// Pieces that several views share: the four kinds, pictures, evidence, steps and price bars.

import { el, icon, money, shape } from "./tools.js";

export const KINDS = {
  shopping: {
    drawing: "bag", by: "At", open: "Open the shop", soldOut: "Out of stock", gone: "The shop no longer lists it.",
  },
  flight: {
    drawing: "plane", by: "With", open: "Open Google Flights", soldOut: "No flights", gone: "I didn’t find it when I last looked.",
  },
  hotel: {
    drawing: "bed", by: "At", open: "Open Google Hotels", soldOut: "Full", gone: "I didn’t find it when I last looked.",
  },
  event: {
    drawing: "ticket", by: "At", open: "See the tickets", soldOut: "Not on sale", gone: "I didn’t find it when I last looked.",
  },
};

export const link = (url, kind, ...words) =>
  el("a", { href: url, class: kind, target: "_blank", rel: "noopener noreferrer" }, ...words);

export const website = (url) => new URL(url).hostname.replace(/^www\./, "");

/** A shop's picture, whole and with nothing over it, or a drawing of what kind of thing it is. */
export function photo(address, kind, size = "") {
  const box = el("div", { class: `photo ${size}` });
  const none = () => {
    box.classList.add("none");
    box.replaceChildren(icon(KINDS[kind].drawing));
  };
  if (address) box.append(el("img", { src: address, alt: "", loading: "lazy", onerror: none }));
  else none();
  return box;
}

const MARKS = { yes: "check", no: "x", careful: "alert", unknown: "question" };
const IN_WORDS = { yes: "Good: ", no: "Problem: ", careful: "Careful: ", unknown: "Unclear: " };
const ORDER = ["no", "careful", "yes", "unknown"];

/** Everything that was checked about a listing. Problems come first. */
export function evidenceList(evidence) {
  const sorted = evidence.toSorted((a, b) => ORDER.indexOf(a.verdict) - ORDER.indexOf(b.verdict));
  return el("ul", { class: "evidence" }, ...sorted.map(({ verdict, says }) =>
    el("li", { class: verdict }, icon(MARKS[verdict]),
      el("span", {}, el("span", { class: "hidden" }, IN_WORDS[verdict]), says))));
}

const NAMES = { search: "Search", compare: "Compare", verify: "Verify", judge: "Decide" };
const STATES = { done: "check", problem: "alert", doing: "refresh" };

/** What a check did, one step after the other. */
export const stepList = (steps) =>
  el("ol", { class: "steps" }, ...steps.map(({ about, who, says, state }) =>
    el("li", { class: state }, icon(STATES[state]), el("span", { class: "who" }, who || NAMES[about]), el("span", { class: "says" }, says))));

export function bar(part) {
  const node = el("div", { class: "bar", "aria-hidden": "true" });
  node.style.width = `${Math.max(2, 100 * part)}%`;
  return node;
}

/** What each shop asks. The bars start at zero, so their lengths are honest. */
export function priceBars(offers, currency) {
  const most = Math.max(...offers.map((offer) => offer.price));
  return el("ul", { class: "bars" }, ...offers.map(({ shop, price, isThis }) =>
    el("li", { class: isThis ? "this" : null }, el("span", { class: "shop-name" }, shop), bar(price / most),
      el("span", { class: "amount" }, money(price, currency)))));
}

export const isRunning = (run) => run && !run.finished_at && Date.now() - new Date(run.started_at) < 300_000;

/** The last 30 days in small. Fewer than three prices don't make a line. */
export function line(prices) {
  const known = prices.filter((p) => p.available && p.price);
  const box = shape("svg", { class: "line", viewBox: "0 0 100 30", preserveAspectRatio: "none", "aria-hidden": "true" });
  if (known.length < 3) return box;
  const amounts = known.map((p) => p.price);
  const [low, high] = [Math.min(...amounts), Math.max(...amounts)];
  const [start, end] = [known[0], known.at(-1)].map((p) => +new Date(p.seen_at));
  const x = (p) => (94 * (new Date(p.seen_at) - start)) / (end - start || 1);
  const y = (p) => (high === low ? 15 : 27 - (24 * (p.price - low)) / (high - low));
  box.append(shape("path", { d: known.map((p, i) => (i ? `H${x(p)}V${y(p)}` : `M${x(p)} ${y(p)}`)).join("") + "H100" }));
  return box;
}

export function gap(watch, best) {
  const over = best.price - watch.target_price;
  return el("span", { class: over > 0 ? "gap fine" : "gap fine good" },
    over > 0 ? `${money(over, watch.currency)} over your limit` : "Within your limit");
}
