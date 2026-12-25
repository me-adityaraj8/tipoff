// The form: a new watch, filled in from your words, or an old one to change. Beside it: what it costs now.

import { clear } from "./composer.js";
import { KINDS, photo, stepList } from "./parts.js";
import { $, api, day, el, icon, money, setText, show, sign, stream } from "./tools.js";

const form = $("form").elements;
let state = null;
let after = null; // shows the page again after a change
let editing = null; // the watch that's being changed, or null for a new one
let page = null; // what a pasted link turned out to be: { link, title, ... }
let looking = null; // stops an earlier look at the shops
let lookedAt = ""; // what the shops were last asked for
const lists = { details: [], avoid: [] };

/** What the form says for each kind. "link" is a product or an event with a pasted page. */
const SAYS = {
  shopping: { what: "Product or link", wants: "A nice box, a gift, a shop to avoid", help: "The model is enough here. What must be exact goes below." },
  flight: { starts: "Day", ends: "Way back, if any", price: "For everyone together, both ways.", wants: "Not before 7 in the morning" },
  hotel: {
    what: "Hotel, if you have one in mind", city: "City", starts: "Check in", ends: "Check out", price: "For one night.",
    help: "Leave it empty to hear about any well-rated hotel in the city.", wants: "A pool, or near the beach",
  },
  event: {
    what: "Artist, team, event or link", city: "City, if it matters", starts: "Not before", ends: "Not after",
    price: "Leave it empty to hear as soon as I find it.",
    help: "Give a name to search for, or paste the event’s page. District, BookMyShow and AllEvents work.", wants: "Only seats together",
  },
  link: { price: "Leave it empty to hear about any real drop.", wants: "Only in size 9" },
};
const NEEDS_KEY = "This search needs a free SerpApi key in the .env file. The README shows how.";
const NOT_YET = "This Tipoff only searches for products so far. For an event, you can paste the link of its page.";

/** "shop.com/lamp" and "https://shop.com/lamp" are links. "iPhone 17 Pro" isn't. */
function asLink(words) {
  if (/^https?:\/\/\S+$/i.test(words)) return words;
  if (/^(localhost|127\.0\.0\.1):\d+\/\S*$/.test(words)) return `http://${words}`; // the practice shop
  return /^[\w-]+(\.[\w-]+)+\/\S*$/.test(words) ? `https://${words}` : null;
}

const typedLink = () => (editing ? editing.url : asLink(form.what.value.trim()));

export function startForm(refresh) {
  after = refresh;
  form.what.addEventListener("change", readWhat);
  form.starts.addEventListener("change", showParts);
  for (const choice of form.kind) {
    choice.addEventListener("change", () => {
      problem("");
      if (typedLink() && !["shopping", "event"].includes(choice.value)) form.what.value = "";
      readWhat();
    });
  }
  for (const input of [...form.condition, ...form.sellers]) input.addEventListener("change", lookAtShops);
  for (const name of ["details", "avoid"]) startTokens(name);
  $("cancel").addEventListener("click", () => history.back());
  $("form").addEventListener("submit", save);
}

/** Opens it for a new watch, with whatever the words already say. */
export async function openNew(latest, words) {
  begin(latest, null);
  setText($("form-title"), "New watch");
  setText($("form-lead"), "I’ll keep checking, also while this page is closed.");
  setText($("save"), "Start watching");
  if (words) fill(await api("POST", "/api/understand", { text: words }));
  await readWhat();
  const empty = [...form].find((input) => input.required && !input.disabled && !input.value);
  (empty ?? (form.price.value ? $("save") : form.price)).focus();
}

export function openEdit(latest, watch) {
  begin(latest, watch);
  setText($("form-title"), "Edit watch");
  setText($("form-lead"), watch.title);
  setText($("save"), "Save");
  fill({ ...watch, product: watch.query });
  showParts();
  form.price.focus();
}

function begin(latest, watch) {
  state = latest;
  editing = watch;
  page = null;
  lookedAt = "";
  looking?.abort();
  $("form").reset();
  $("now").replaceChildren();
  $("limits").replaceChildren();
  lists.details = [];
  lists.avoid = [];
  showTokens();
  problem("");
  for (const box of form.channel) box.disabled = !state.channels.includes(box.value);
  $("channel-hint").hidden = state.channels.length === 3 || Boolean(state.account);
  $("by-telegram").hidden = Boolean(state.account);
  if (state.account) for (const box of form.channel) box.checked = !box.disabled; // nobody keeps a website open for days
  $("wants").hidden = !state.ai.on; // only the AI can read it
  $("kinds").hidden = Boolean(watch);
  setText($("currency"), sign(watch?.currency ?? state.currency));
  setHours(state.check_every_hours);
}

function setHours(hours) {
  const value = String(hours);
  if (![...form.hours.options].some((option) => option.value === value)) form.hours.add(new Option(`${value} hours`, value));
  form.hours.value = value;
}

/** Takes a sentence that was understood, a trip from a link, or a watch: they use the same names. */
function fill(wish) {
  form.kind.value = wish.kind;
  form.what.value = wish.link || wish.product || wish.words || "";
  if (wish.kind === "hotel" && form.what.value === "hotels") form.what.value = "";
  form.origin.value = wish.origin ?? "";
  form.lands.value = form.city.value = wish.place ?? "";
  form.starts.value = wish.starts_on ?? "";
  form.ends.value = wish.ends_on ?? "";
  form.people.value = wish.people ?? 1;
  form.guests.value = wish.people ?? 2;
  form.nonstop.checked = wish.nonstop ?? false;
  form.condition.value = wish.condition ?? "new";
  form.sellers.value = wish.sellers ?? "any";
  form.wants.value = wish.wants ?? "";
  form.price.value = wish.target_price ? wish.target_price / 100 : "";
  lists.details = [...(wish.details ?? [])];
  lists.avoid = [...(wish.avoid ?? [])];
  showTokens();
  showParts();
  if (wish.check_every_hours) setHours(wish.check_every_hours);
  const channels = wish.channels?.filter((channel) => state.channels.includes(channel));
  if (channels?.length) for (const box of form.channel) box.checked = channels.includes(box.value);
}

let countedBefore = null; // whether the kind shown before was one whose searches are limited

/** Show the parts that this kind needs. The hidden ones are turned off, so the browser doesn't ask for them. */
function showParts() {
  const kind = editing?.kind ?? form.kind.value;
  const part = typedLink() && ["shopping", "event"].includes(kind) ? "link" : kind;
  const says = { ...SAYS[kind], ...SAYS[part] };
  for (const box of document.querySelectorAll("#form [data-for]")) {
    box.hidden = !box.dataset.for.split(" ").includes(part) || (part === "link" && kind === "event" && box.matches("[data-for^=shopping].pair"));
  }
  // What a watch looks for stays the same. For something else, start another one.
  for (const name of ["what", "origin", "lands", "city"]) if (editing) form[name].closest(".field").hidden = true;
  if (editing) for (const name of ["people", "guests", "nonstop"]) form[name].closest(".field").hidden = true;
  $("found").hidden ||= Boolean(editing);
  for (const input of document.querySelectorAll("#form [data-for] input")) input.disabled = Boolean(input.closest("[hidden]"));
  for (const name of ["what", "city", "starts", "ends"]) setText($(`${name}-label`), says[name] ?? "");
  form.what.required = kind !== "hotel";
  form.city.required = kind === "hotel" && !form.what.value.trim();
  form.starts.required = kind === "flight" || kind === "hotel";
  form.ends.required = kind === "hotel";
  form.price.required = part !== "link" && kind !== "event";
  form.wants.placeholder = says.wants;
  const now = new Date();
  form.starts.min = new Date(now - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
  form.ends.min = form.starts.value || form.starts.min;

  $("price-hint").hidden = !says.price;
  setText($("price-hint"), part === "link" && kind === "event" ? "Leave it empty to hear when tickets go on sale or get cheaper." : says.price ?? "");
  $("needs-key").hidden = state.trips || part === "link" || kind === "shopping";
  setText($("needs-key"), state.account ? NOT_YET : kind === "event" ? `${NEEDS_KEY} Pasted event pages work without it.` : NEEDS_KEY);

  const counted = part !== "link" && kind !== "shopping"; // searches are limited, so not every hour
  for (const option of form.hours.options) option.disabled = option.hidden = counted && Number(option.value) < 12;
  if (counted !== countedBefore) setHours(counted ? 24 : state.check_every_hours);
  countedBefore = counted;
}

// --- exact details, as small labels ------------------------------------------------

function startTokens(name) {
  const box = $(name);
  const input = box.querySelector("input");
  const take = async () => {
    const text = input.value.trim().replace(/,$/, "");
    if (!text) return;
    input.value = "";
    lists[name].push(...(name === "avoid" ? [text] : await asDetails(text)));
    changed(name);
  };
  input.addEventListener("change", take);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      take();
    } else if (event.key === "Backspace" && !input.value && lists[name].length) {
      lists[name].pop();
      changed(name);
    }
  });
  box.addEventListener("click", (event) => event.target === box && input.focus());
}

/** "black" is a colour and "9" beside a shoe a size. The same reader that understands sentences knows. */
async function asDetails(text) {
  const { details } = await api("POST", "/api/understand", { text: `${form.what.value} ${text}` }).catch(() => ({ details: [] }));
  const known = new Set(lists.details.map(({ value }) => value));
  const found = details.filter(({ value }) => !known.has(value));
  return found.length ? found : [{ name: "Detail", value: text }];
}

function changed(name) {
  showTokens();
  if (name === "details" || name === "avoid") lookAtShops();
}

function showTokens() {
  for (const [name, list] of Object.entries(lists)) {
    $(name).querySelectorAll(".token").forEach((token) => token.remove());
    const input = $(name).querySelector("input");
    input.before(...list.map((one) => {
      const value = one.value ?? one;
      const remove = () => {
        lists[name] = lists[name].filter((other) => other !== one);
        changed(name);
        input.focus();
      };
      return el("span", { class: "token", title: one.name },
        value, el("button", { type: "button", "aria-label": `Remove ${value}`, onclick: remove }, icon("x")));
    }));
  }
}

// --- what it costs now --------------------------------------------------------------

/** Read a pasted link straight away, so you can see that it's the right page. Words go to the shops. */
async function readWhat() {
  const link = typedLink();
  showParts();
  if (!link) {
    page = null;
    setText($("found"), SAYS[form.kind.value].help ?? "");
    if (form.kind.value !== "shopping") $("now").replaceChildren();
    return lookAtShops();
  }
  if (page?.link === link) return;
  page = null;
  setText($("found"), "Reading the page…");
  $("limits").replaceChildren();
  try {
    const found = await api("POST", "/api/links/read", { link });
    if (found.trip) {
      fill(found.trip);
      setText($("found"), "");
      return;
    }
    page = { link, ...found };
    form.kind.value = found.kind;
    showParts();
    setText($("currency"), sign(found.currency || state.currency));
    setText($("found"), "I can read this page.");
    const price = !found.available ? KINDS[found.kind].soldOut : found.price ? money(found.price, found.currency) : "Price on the page";
    show($("now"), photo(found.picture, found.kind, "wide"), el("h2", {}, found.title),
      el("p", {}, el("strong", { class: "amount" }, price), found.seller && ` at ${found.seller}`),
      found.starts_on && el("p", { class: "fine" }, `On ${day(found.starts_on)}`));
  } catch (error) {
    setText($("found"), error.message);
    $("now").replaceChildren();
  }
}

const wanted = () => ({
  title: [form.what.value.trim(), ...lists.details.map(({ value }) => value)].join(" ").slice(0, 120),
  search_words: form.what.value.trim(),
  link: null,
  details: lists.details,
  avoid: lists.avoid,
  condition: form.condition.value,
  sellers: form.sellers.value,
  target_price: null,
  wants: "",
  channels: ["browser"],
  check_every_hours: null,
});

async function lookAtShops() {
  if (editing || form.kind.value !== "shopping" || typedLink() || form.what.value.trim().length < 2) return;
  const wish = wanted();
  if (JSON.stringify(wish) === lookedAt) return;
  lookedAt = JSON.stringify(wish);
  looking?.abort();
  looking = new AbortController();
  const { signal } = looking;
  $("limits").replaceChildren();
  const heading = el("h2", {}, "Asking the shops…");
  const box = el("div");
  $("now").replaceChildren(heading, box);
  let steps = [];
  try {
    for await (const event of stream("/api/look", wish, signal)) {
      if (event.error) throw new Error(event.error);
      if (event.steps) box.replaceChildren(stepList((steps = event.steps)));
      if (event.offers) {
        setText(heading, event.offers.length ? "What it costs now" : "Nobody sells it right now");
        box.replaceChildren(...offers(event.offers, steps));
        suggest(event.limits);
      }
    }
  } catch (error) {
    if (signal.aborted) return;
    setText(heading, "I couldn’t look at the shops");
    box.replaceChildren(el("p", {}, error.message), el("p", { class: "fine" }, "You can still start the watch. I’ll try again at every check."));
  }
}

function offers(found, steps) {
  const list = el("ul", { class: "offers" }, ...found.slice(0, 8).map((offer) =>
    el("li", { class: offer.too_cheap && "odd" }, el("a", { href: offer.url, target: "_blank", rel: "noopener noreferrer" },
      photo(offer.picture, "shopping", "small"),
      el("div", {}, el("p", {}, offer.shop, !offer.known && el("span", { class: "fine" }, " small shop")),
        el("p", { class: "title fine" }, offer.too_cheap ? "Far too cheap to trust" : offer.title)),
      el("span", { class: "amount" }, money(offer.price, offer.currency))))));
  return [
    found.length ? list : el("p", {}, "Check the name, or start the watch and I’ll tell you when it turns up."),
    el("details", { class: "all" }, el("summary", {}, `Where I looked`, icon("down")), stepList(steps)),
  ];
}

function suggest(limits) {
  $("limits").replaceChildren(...limits.map((limit) =>
    el("button", { class: "chip", type: "button", onclick: () => ((form.price.value = limit / 100), $("save").focus()) }, money(limit, state.currency))));
}

// --- saving ---------------------------------------------------------------------------

function problem(words) {
  $("form-problem").hidden = !words;
  $("form-problem").textContent = words;
}

async function save(event) {
  event.preventDefault();
  $("save").disabled = true;
  problem("");
  try {
    const id = editing ? await change() : await start();
    if (!id) return;
    clear();
    await after();
    location.hash = `#watch/${id}`;
  } catch (error) {
    problem(error.message);
  } finally {
    $("save").disabled = false;
  }
}

const settings = () => ({
  target_price: form.price.value ? Number(form.price.value) : null,
  wants: form.wants.value.trim(),
  channels: [...form.channel].filter((box) => box.checked && !box.disabled).map((box) => box.value),
  check_every_hours: Number(form.hours.value),
});

async function change() {
  const { id, kind, url } = editing;
  const exact = kind === "shopping" && !url && { ...lists, condition: form.condition.value, sellers: form.sellers.value };
  const days = kind !== "shopping" && !url && { starts_on: form.starts.value || null, ends_on: form.ends.value || null };
  await api("PATCH", `/api/watches/${id}`, { ...settings(), ...exact, ...days });
  return id;
}

async function start() {
  const link = typedLink();
  const kind = form.kind.value;
  if (link) {
    await readWhat();
    if (form.kind.value !== kind && !page) return null; // it was a trip, and the form now shows it
    if (!page) return problem($("found").textContent);
    const about = { title: page.title.slice(0, 120), search_words: null, link, details: [], avoid: [], sellers: "any" };
    return (await api("POST", "/api/watches", { ...wanted(), ...about, ...settings() })).id;
  }
  if (kind === "shopping") return (await api("POST", "/api/watches", { ...wanted(), ...settings() })).id;
  return (await api("POST", "/api/trips", {
    kind,
    words: form.what.disabled ? "" : form.what.value.trim(),
    origin: kind === "flight" ? form.origin.value.trim() : "",
    place: (kind === "flight" ? form.lands : form.city).value.trim(),
    starts_on: form.starts.value,
    ends_on: form.ends.value,
    people: Number((kind === "hotel" ? form.guests : form.people).value),
    nonstop: form.nonstop.checked,
    ...settings(),
  })).id;
}
