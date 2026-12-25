// The price history of one page, as a stepped line: a price holds until a later check finds a new one.
// The line stops while the item is out of stock.

import { el, icon, money, shape, sign } from "./tools.js";

let charts = 0; // each chart's green part needs a name of its own
const HEIGHT = 150;
const ROOM = { top: 14, right: 104, bottom: 24, left: 60 }; // for the labels around the plot

/** `gone` is what to say while there's nothing to buy, such as "Out of stock". */
export function priceChart(prices, currency, target, gone) {
  const tip = el("div", { class: "tip", hidden: true });
  const picture = el("div", { class: "chart" }, tip);
  // Draw at the real width, so the text never stretches.
  new ResizeObserver(() => draw(picture, tip, prices, currency, target, gone)).observe(picture);
  return picture;
}

export function priceTable(prices, currency, gone) {
  const rows = prices.toReversed().map((p) =>
    el("tr", {}, el("td", {}, moment(p.seen_at)), el("td", {}, p.available ? money(p.price, currency) : gone)));
  const head = el("tr", {}, el("th", { scope: "col" }, "Checked"), el("th", { scope: "col" }, "Price"));
  const table = el("table", {}, el("thead", {}, head), el("tbody", {}, ...rows));
  return el("details", { class: "all-prices" },
    el("summary", {}, `All ${prices.length} prices`, icon("down")), el("div", { class: "scroll" }, table));
}

function draw(picture, tip, prices, currency, target, gone) {
  const width = picture.clientWidth;
  if (width < 160) return;
  const right = width - ROOM.right;
  const bottom = HEIGHT - ROOM.bottom;

  const amounts = prices.map((p) => p.price).concat(target ?? []);
  const { low, high, ticks } = scale(Math.min(...amounts), Math.max(...amounts));
  const [start, end] = [prices[0], prices.at(-1)].map((p) => +new Date(p.seen_at));
  const x = (p) => ROOM.left + ((new Date(p.seen_at) - start) / (end - start || 1)) * (right - ROOM.left);
  const y = (amount) => bottom - ((amount - low) / (high - low)) * (bottom - ROOM.top);

  const first = money(prices[0].price, currency);
  const svg = shape("svg", {
    viewBox: `0 0 ${width} ${HEIGHT}`, height: HEIGHT, tabindex: 0, role: "img",
    "aria-label": `Price history over ${prices.length} checks, from ${first} to ${lastPrice(prices, currency, gone)}. `
      + "Use the left and right arrow keys to read each one.",
  });

  for (const tick of ticks) {
    svg.append(
      shape("line", { class: "grid", x1: ROOM.left, x2: right, y1: y(tick), y2: y(tick) }),
      text(ROOM.left - 8, y(tick) + 4, short(tick, currency), "end"),
    );
  }
  const sameDay = end - start < 86_400_000;
  svg.append(
    text(ROOM.left, HEIGHT - 4, day(prices[0].seen_at, sameDay), "start"),
    text(right, HEIGHT - 4, day(prices.at(-1).seen_at, sameDay), "end"),
  );

  const last = prices.at(-1);
  const endLabelY = y(last.price) + 4;
  if (target != null) {
    const line = y(target);
    let labelY = line + 4;
    if (Math.abs(labelY - endLabelY) < 16) labelY = endLabelY + (target > last.price ? -16 : 16);
    svg.append(
      shape("line", { class: "limit", x1: ROOM.left, x2: right, y1: line, y2: line }),
      text(right + 10, labelY, `Limit ${money(target, currency)}`, "start"),
    );
  }

  const line = steps(prices, x, y);
  svg.append(shape("path", { class: "prices", d: line }));
  if (target != null) {
    // The same line once more in green, but only where it's at the limit or below it.
    const name = `good-${(charts += 1)}`;
    const good = shape("rect", { x: 0, y: y(target) - 2, width, height: HEIGHT });
    svg.append(shape("clipPath", { id: name }, good), shape("path", { class: "prices good", d: line, "clip-path": `url(#${name})` }));
  }
  const kind = target != null && last.price <= target ? "end good" : "end";
  if (last.available) svg.append(shape("circle", { class: kind, cx: x(last), cy: y(last.price), r: 5.5 }));
  const endText = last.available ? money(last.price, currency) : gone;
  svg.append(text(right + 10, endLabelY, endText, "start", "strong"));

  hover(svg, picture, tip, prices, currency, x, bottom, gone);
  picture.querySelector("svg")?.remove();
  picture.prepend(svg);
}

function steps(prices, x, y) {
  let path = "";
  let drawing = false;
  prices.forEach((p, i) => {
    if (p.available) {
      path += drawing ? `H${x(p)}V${y(p.price)}` : `M${x(p)} ${y(p.price)}`;
      const next = prices[i + 1];
      if (next && !next.available) path += `H${x(next)}`;
    }
    drawing = p.available;
  });
  return path;
}

/** The pointer or the arrow keys pick the nearest check, and a small box shows it. */
function hover(svg, picture, tip, prices, currency, x, bottom, gone) {
  const line = shape("line", { class: "crosshair", y1: ROOM.top, y2: bottom, visibility: "hidden" });
  svg.append(line);
  let chosen = prices.length - 1;

  const show = (index) => {
    chosen = Math.max(0, Math.min(prices.length - 1, index));
    const p = prices[chosen];
    line.setAttribute("x1", x(p));
    line.setAttribute("x2", x(p));
    line.setAttribute("visibility", "visible");
    tip.replaceChildren(el("strong", {}, p.available ? money(p.price, currency) : gone), moment(p.seen_at));
    tip.hidden = false;
    const left = x(p) + 12;
    const fits = left + tip.offsetWidth <= picture.clientWidth;
    tip.style.left = `${fits ? left : x(p) - 12 - tip.offsetWidth}px`;
  };
  const hide = () => {
    line.setAttribute("visibility", "hidden");
    tip.hidden = true;
  };

  svg.addEventListener("pointermove", (event) => {
    const at = event.clientX - svg.getBoundingClientRect().left;
    const distance = prices.map((p) => Math.abs(x(p) - at));
    show(distance.indexOf(Math.min(...distance)));
  });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => svg.matches(":focus-visible") && show(chosen));
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (event) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (move) {
      event.preventDefault();
      show(chosen + move);
    }
  });
}

/** Round numbers for the axis, such as 1,800 then 2,000 then 2,200. */
function scale(min, max) {
  const spread = max - min || max * 0.2;
  const rough = spread / 2;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * size).find((n) => n >= rough);
  const low = Math.max(0, Math.floor(min / step) * step);
  const high = Math.max(Math.ceil(max / step) * step, low + step);
  const ticks = [];
  for (let tick = low; tick <= high + step / 100; tick += step) ticks.push(tick);
  return { low, high, ticks };
}

function short(amount, currency) {
  const whole = amount / 100;
  if (whole < 10_000) return money(Math.round(amount), currency);
  const [size, unit] = currency === "INR" && whole >= 100_000 ? [100_000, "L"] : [1000, "K"];
  return `${sign(currency)}${+(whole / size).toFixed(2)}${unit}`;
}

function lastPrice(prices, currency, gone) {
  const last = prices.at(-1);
  return last.available ? money(last.price, currency) : gone.toLowerCase();
}

const moment = (iso) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

const day = (iso, showTime) =>
  new Date(iso).toLocaleString("en-IN", showTime ? { hour: "numeric", minute: "2-digit" } : { day: "numeric", month: "short" });

function text(x, y, words, anchor, kind = "") {
  const node = shape("text", { x, y, "text-anchor": anchor, class: kind });
  node.textContent = words;
  return node;
}
