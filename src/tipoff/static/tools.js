// Small helpers used across the page.

/** Curly apostrophes, also in what the server and the shops say. */
const tidy = (words) => words.replace(/(\w)'(\w)/g, "$1’$2");

/** Builds an element. Children go in as text, never as HTML, so nothing a shop writes can run here. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value === true) node.setAttribute(name, "");
    else if (value !== false && value != null) node.setAttribute(name, value);
  }
  const wanted = children.flat().filter((child) => child != null && child !== false && child !== "");
  node.append(...wanted.map((child) => (typeof child === "string" ? tidy(child) : child)));
  return node;
}

export const $ = (id) => document.getElementById(id);

/** Changing text only when it differs keeps screen readers from repeating it. */
export function setText(node, words) {
  if (node.textContent !== tidy(words)) node.textContent = tidy(words);
}

/** Shows new children in place of the old ones. What was unfolded stays unfolded, and the focus stays put. */
export function show(box, ...children) {
  const open = new Set([...box.querySelectorAll("details[open]")].map((one) => one.dataset.key));
  const reachable = () => [...box.querySelectorAll("a, button, summary, input, [tabindex]")];
  const focused = reachable().indexOf(document.activeElement);
  box.replaceChildren(...children.flat().filter(Boolean));
  for (const one of box.querySelectorAll("details")) one.open ||= open.has(one.dataset.key);
  if (focused >= 0) reachable()[focused]?.focus({ preventScroll: true });
}

/** The login ran out, or the password changed. Signing in again comes back to the same view. */
function checkLogin(response) {
  if (response.status === 401) location.replace(`/login${location.hash}`);
}

/** The answer arrives as lines of JSON, one for each step. */
export async function* stream(path, body, signal) {
  const response = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal,
  });
  checkLogin(response);
  if (!response.ok) throw new Error((await response.json()).error);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    text += value;
    const lines = text.split("\n");
    text = lines.pop();
    for (const line of lines) yield JSON.parse(line);
  }
}

export async function api(method, path, body) {
  const headers = body ? { "Content-Type": "application/json" } : {};
  const response = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
  checkLogin(response);
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error ?? "Something went wrong inside Tipoff.");
  return answer;
}

/** Money is stored in paise, so 9500000 is ₹95,000. */
export function money(amount, currency) {
  const digits = amount % 100 ? 2 : 0;
  return new Intl.NumberFormat("en-IN", {
    style: "currency", currency, minimumFractionDigits: digits, maximumFractionDigits: digits,
  }).format(amount / 100);
}

export const sign = (currency) => money(0, currency).replace(/[\d.,\s]/g, "");

/** Builds an SVG element. */
export function shape(tag, props, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(props)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** One of the drawings at the top of index.html. The words beside it say the same, so screen readers skip it. */
export const icon = (name) => shape("svg", { class: "icon", "aria-hidden": "true" }, shape("use", { href: `#i-${name}` }));

function ago(iso) {
  const seconds = (new Date(iso) - Date.now()) / 1000;
  const minutes = Math.round(Math.abs(seconds) / 60);
  if (minutes === 0) return seconds > 0 ? "in a moment" : "just now";
  const [count, unit] =
    minutes < 60 ? [minutes, "minute"]
    : minutes < 60 * 24 ? [Math.round(minutes / 60), "hour"]
    : [Math.round(minutes / 60 / 24), "day"];
  const words = `${count} ${unit}${count === 1 ? "" : "s"}`;
  return seconds > 0 ? `in ${words}` : `${words} ago`;
}

/** "2027-02-14" is "14 Feb". The year is only there when it's almost a year away. */
export function day(iso) {
  const date = new Date(`${iso}T00:00`);
  const far = date - Date.now() > 300 * 86_400_000;
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short", ...(far && { year: "numeric" }) });
}

/** A time like "5 minutes ago". Call updateTimes() now and then to keep them all correct. */
export const when = (iso) => el("time", { datetime: iso, title: new Date(iso).toLocaleString("en-IN") }, ago(iso));

export function updateTimes() {
  for (const time of document.querySelectorAll("time")) time.textContent = ago(time.dateTime);
}
