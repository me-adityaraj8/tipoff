// Writing what you want. The page tints what it understood while you type, and the chat answers when the AI is on.

import { $, api, day, el, icon, money, stream } from "./tools.js";

const EXAMPLES = {
  on: ["Find an iPhone 17 256GB under ₹85,000", "A flight from Delhi to Goa next month under ₹6,000", "Why haven’t I heard anything?"],
  off: ["iPhone 17 256GB, black, under ₹85,000", "Nike Pegasus 41, size UK 9, under 8k", "Sony WH-1000XM6, only big shops, below ₹30,000"],
};

let state = null;
let after = null; // what to do once the chat has changed something
let asked = 0;

const words = $("words");

export function startComposer(refresh) {
  after = refresh;
  words.addEventListener("input", () => {
    draw(null);
    asked += 1;
    setTimeout(understand, 90, asked);
  });
  words.addEventListener("scroll", () => ($("tint").scrollTop = words.scrollTop));
  words.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    $("composer").requestSubmit();
  });
  document.addEventListener("keydown", (event) => {
    const typing = event.target.closest("input, textarea, select");
    if ((event.key === "/" && !typing) || (event.key === "k" && (event.metaKey || event.ctrlKey))) {
      event.preventDefault();
      location.hash = "#deals";
      setTimeout(() => words.focus());
    }
  });
  $("composer").addEventListener("submit", send);
  $("open-form").addEventListener("click", openForm);
  $("clear-chat").addEventListener("click", async () => {
    await api("DELETE", "/api/chat");
    await showChat();
  });
}

export function updateComposer(latest) {
  const first = !state;
  state = latest;
  $("send").textContent = state.ai.on ? "Send" : "Look it up";
  if (!first) return;
  $("examples").replaceChildren(...EXAMPLES[state.ai.on ? "on" : "off"].map((example) =>
    el("li", {}, el("button", { class: "chip", type: "button", onclick: () => write(example) }, example))));
  showChat();
}

function write(text) {
  words.value = text;
  words.focus();
  words.dispatchEvent(new Event("input"));
}

/** Only the answer to the latest letters counts. */
async function understand(turn) {
  if (turn !== asked) return;
  const text = words.value;
  if (!text.trim()) return draw(null);
  const wish = await api("POST", "/api/understand", { text }).catch(() => null);
  if (turn === asked && text === words.value) draw(wish);
}

/** Colours the words behind the text, and says underneath what they mean. */
function draw(wish) {
  const text = words.value;
  if (!wish) {
    if (!text.trim()) $("understood").replaceChildren();
    $("tint").replaceChildren();
    return;
  }
  const letters = [...text]; // Python counts whole characters, also where JavaScript sees two
  const parts = [];
  let at = 0;
  for (const { start, end, about } of wish.marks) {
    parts.push(letters.slice(at, start).join(""), el("mark", { class: about }, letters.slice(start, end).join("")));
    at = end;
  }
  $("tint").replaceChildren(...parts, `${letters.slice(at).join("")}\u200b`);
  $("understood").replaceChildren(...inWords(wish).map(([name, value]) => el("li", {}, `${name} `, el("strong", {}, value))));
}

function inWords(wish) {
  const trip = wish.kind !== "shopping";
  const days = [wish.starts_on, wish.ends_on].filter(Boolean).map(day).join(" to ");
  return [
    ["Look for", wish.link ? "this link" : wish.kind === "flight" ? "a flight" : wish.product || (wish.kind === "hotel" && "a hotel")],
    ["From", wish.origin], [wish.origin ? "to" : "In", wish.place], ["On", days],
    ...wish.details.map(({ name, value }) => [name, value]),
    ["At most", wish.target_price && money(wish.target_price, "INR")],
    ["Not", wish.avoid.join(", ")],
    ["From", wish.sellers === "known" && "big shops"],
    ["", !trip && wish.condition === "any" && "used is fine"],
    ["Every", wish.check_every_hours && `${wish.check_every_hours} hours`],
    ["By", wish.channels.join(" and ")],
  ].filter(([, value]) => value);
}

const openForm = () => (location.hash = `#new/${encodeURIComponent(words.value.trim())}`);

async function send(event) {
  event.preventDefault();
  const text = words.value.trim();
  if (!text || $("send").disabled) return;
  if (!state?.ai.on) return openForm();
  clear();
  add("said-person", text);
  await chat("/api/chat", { text });
}

export function clear() {
  words.value = "";
  asked += 1;
  draw(null);
}

// --- the chat --------------------------------------------------------------------

function add(kind, text) {
  const words = kind === "said-tipoff" ? withBold(text) : [text];
  const line = el("div", { class: kind }, kind.startsWith("step") && icon("check"), ...words);
  $("conversation").hidden = false;
  $("examples").hidden = true;
  $("transcript").append(line);
  $("transcript").scrollTop = $("transcript").scrollHeight;
  return line;
}

/** The AI is asked for plain text, but some models still mark words as **bold**. */
const withBold = (text) =>
  text.split(/\*\*(\S(?:.*?\S)?)\*\*/).map((part, at) => (at % 2 ? el("strong", {}, part) : part)).filter(Boolean);

async function showChat() {
  const [messages, waiting] = await Promise.all([api("GET", "/api/chat"), api("GET", "/api/chat/question")]);
  $("transcript").replaceChildren();
  $("conversation").hidden = !messages.length && !waiting;
  $("examples").hidden = !$("conversation").hidden;
  for (const message of messages) {
    message.steps.forEach((step) => add("step", step));
    add(message.role === "person" ? "said-person" : "said-tipoff", message.text);
  }
  if (!waiting) return;
  add("said-person", waiting.asked);
  waiting.steps.forEach((step) => add("step", step));
  ask(waiting);
}

/** Something that needs a yes. Until then, nothing happens. */
function ask({ id, questions }) {
  const answer = (yes) => {
    box.remove();
    chat("/api/chat/answer", { id, yes });
  };
  const verbs = new Set(questions.map(({ yes }) => yes));
  const box = add("ask", el("div", { role: "group", "aria-label": "Tipoff needs your yes" },
    questions.map(({ text, items }) => [el("strong", {}, text), el("ul", {}, items.map((item) => el("li", {}, item)))]).flat(),
    el("div", { class: "ask-row" },
      el("button", { class: "button main small", type: "button", onclick: () => answer(true) }, verbs.size === 1 ? `Yes, ${[...verbs][0].toLowerCase()}` : "Yes, do it"),
      el("button", { class: "button small", type: "button", onclick: () => answer(false) }, "No, leave it"))));
}

async function chat(path, body) {
  for (const old of $("transcript").querySelectorAll(".ask")) old.remove(); // a new message replaces it
  $("send").disabled = true;
  let working = add("step working", "Thinking");
  let thinking = true;
  const finish = () => {
    if (thinking) working.remove();
    working.classList.remove("working");
    thinking = false;
  };
  try {
    for await (const event of stream(path, body)) {
      finish();
      if (event.step) working = add("step working", event.step);
      if (event.answer) add("said-tipoff", event.answer);
      if (event.ask) ask(event.ask);
      if (event.error) add("trouble", event.error);
    }
  } catch (problem) {
    finish();
    add("trouble", problem instanceof TypeError ? "The connection to Tipoff was lost." : problem.message);
  }
  finish();
  $("send").disabled = false;
  await after();
}
