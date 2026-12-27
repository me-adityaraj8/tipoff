// The page. It asks the server for the current state every few seconds and shows the view you're on.

import { startComposer, updateComposer } from "./composer.js";
import { lookAgain, newDeals, showDeals } from "./deals.js";
import { openEdit, openNew, startForm } from "./form.js";
import { isRunning } from "./parts.js";
import { showAccount, startAccount } from "./account.js";
import { showActivity, showTurnedDown } from "./records.js";
import { showWatch, showWatches, stateOf } from "./watches.js";
import { $, api, el, money, setText, show, updateTimes, when } from "./tools.js";

let state = null;
const LOCAL = ["127.0.0.1", "localhost"].includes(location.hostname);
let opened = null; // the address of the view that's shown

// --- staying up to date ------------------------------------------------------------

async function refresh() {
  try {
    state = await api("GET", "/api/state");
    notice(whatIsWrong());
    await showView();
  } catch (problem) {
    const gone = problem instanceof TypeError; // the browser's word for "no connection"
    if (gone) console.warn(problem);
    notice(gone ? `Can’t reach Tipoff. ${LOCAL ? "Start it again with: docker compose up -d" : "I’ll keep trying."}` : problem.message);
    return;
  }
  document.body.classList.remove("loading");
  if (await lookAgain(state)) await showView();
}

async function keepFresh() {
  await refresh();
  const busy = state?.watches.some((watch) => isRunning(watch.run));
  setTimeout(keepFresh, busy ? 1000 : 3000);
}

document.addEventListener("visibilitychange", () => document.hidden || refresh());

function notice(words) {
  $("notice").hidden = !words;
  setText($("notice-words"), words || "");
}

function whatIsWrong() {
  const active = state.watches.some((watch) => watch.status === "active");
  const late = Math.round(state.minutes_late);
  if (state.account) return active && late >= 300 && "Checks are running late. They go on by themselves.";
  if (active && !state.workers.length && late >= 1) {
    return `Nothing is checking prices right now. ${state.login ? "Look at the worker, or at the scheduled checks." : "Start it with: docker compose up -d worker"}`;
  }
  const patience = state.workers.some(({ name }) => name === "schedule") ? 300 : 15; // minutes
  return late >= patience && `Checks are ${late} minutes late.`;
}

// --- which view ----------------------------------------------------------------------

async function showView() {
  if (!state) return;
  const [name = "", rest = ""] = (location.hash.slice(1) || "deals").split(/\/(.*)/s);
  const form = name === "new" || name === "edit";
  const known = form || document.querySelector(`.view[data-view="${CSS.escape(name)}"]`);
  const view = form ? "new" : known ? name : "deals";
  const moved = opened !== location.hash;
  const first = opened === null;
  opened = location.hash;

  for (const section of document.querySelectorAll(".view")) section.hidden = section.dataset.view !== view;
  showSide(view, rest);
  if (moved && !first) scrollTo(0, 0);
  if (form && moved) await openForm(name, rest);

  showDeals(state, refresh); // also when hidden, because it announces new ones
  showHeadline();
  updateComposer(state);
  if (view === "watches") showWatches(state);
  if (view === "watch") await showWatch(state, Number(rest), refresh);
  if (view === "turned-down") await showTurnedDown();
  if (view === "activity") await showActivity();
  if (view === "account") showAccount(state);
  updateTimes();
  if (moved && !first && !form) $("content").focus({ preventScroll: true });
}

async function openForm(name, rest) {
  const watch = state.watches.find((one) => one.id === Number(rest));
  if (name === "edit" && watch) return openEdit(state, watch);
  await openNew(state, name === "new" ? decodeURIComponent(rest) : "");
}

window.addEventListener("hashchange", () => showView().catch((problem) => notice(problem.message)));

// --- the side -------------------------------------------------------------------------

let sideShown = "";

function showSide(view, rest) {
  const { account, ai, login, watches, workers } = state;
  const good = newDeals(state).filter((deal) => !deal.over && !deal.waiting).length;
  document.title = good ? `(${good}) Tipoff` : "Tipoff";
  setText($("count-deals"), good ? String(good) : "");
  setText($("count-watches"), watches.length ? String(watches.length) : "");
  const current = view === "watch" ? "watches" : view;
  for (const link of document.querySelectorAll(".nav a")) {
    if (link.dataset.view === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  const now = JSON.stringify([view, rest, watches.map((watch) => [watch.id, watch.title, watch.status, watch.shops[0], watch.last_price, watch.run?.id, watch.run?.finished_at, watch.last_error])]);
  if (now !== sideShown) {
    sideShown = now;
    $("side-watches").hidden = !watches.length;
    show($("side-list"), watches.map((watch) => {
      const best = watch.shops[0] ?? watch.last_price;
      return el("li", {}, el("a", { href: `#watch/${watch.id}`, "aria-current": view === "watch" && Number(rest) === watch.id && "page" },
        stateOf(watch)[0], el("span", { class: "name" }, watch.title),
        best?.available && best.price && el("span", { class: "amount" }, money(best.price, watch.currency))));
    }));
  }

  const busy = watches.some((watch) => isRunning(watch.run));
  const words = !workers.length ? (account ? "The next check comes soon" : "Nothing is checking") : busy ? "Checking prices now" : "Checking in the background";
  if ($("worker").textContent !== words) {
    $("worker").replaceChildren(el("i", { class: `dot ${!workers.length ? (account ? "" : "bad") : busy ? "work" : "good"}` }), el("span", { class: "words" }, words));
  }
  setText($("ai-use"), `AI today: ${Math.round(100 * ai.used / (ai.limit || 1))}% of the free limit`);
  $("ai-use").hidden = !ai.on || Boolean(account); // the limit is shared, so it's not theirs to manage
  $("ai-off").hidden = ai.on || Boolean(account);
  $("me").hidden = !account;
  setText($("me"), account?.email ?? "");
  if (view === "account") $("me").setAttribute("aria-current", "page");
  else $("me").removeAttribute("aria-current");
  $("leave").hidden = !login;
  $("notify").hidden = !("Notification" in window) || Notification.permission !== "default";
}

$("notify").addEventListener("click", async () => {
  await Notification.requestPermission();
  $("notify").hidden = true;
});

$("leave").addEventListener("click", async () => {
  await api("DELETE", "/api/login");
  location.reload();
});

$("theme").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("theme", root.dataset.theme);
});

// --- the headline -----------------------------------------------------------------------

function showHeadline() {
  setText($("headline"), headline());
  $("pulse").replaceChildren(...pulse());
}

const things = (count) => (count === 1 ? "one thing" : `${count} things`);

function headline() {
  const deals = newDeals(state);
  const good = deals.filter((deal) => !deal.over).length;
  const active = state.watches.filter((watch) => watch.status === "active").length;
  if (deals.some((deal) => deal.waiting)) return "Checking today’s prices…";
  if (good) return good === 1 ? "One deal worth a look." : `${good} deals worth a look.`;
  if (deals.length) return `${deals.length === 1 ? "That deal is" : "Those deals are"} over.${active ? " Still looking." : ""}`;
  if (!state.watches.length) return "What should I keep an eye on?";
  if (!active) return "Everything is paused.";
  return `Watching ${things(active)}.`;
}

/** The line under the headline, so you can see that it's at work. */
function pulse() {
  if (!state.watches.length) {
    return ["Say what you want and what you’d pay. I search the shops, check each offer, and stay quiet until one is worth it."];
  }
  const active = state.watches.filter((watch) => watch.status === "active");
  if (!active.length) return ["Resume a watch, or tell me what else you want."];
  const quiet = !newDeals(state).length && "No deal has passed every check yet. ";
  if (active.some((watch) => isRunning(watch.run))) return [quiet, "Looking now."].filter(Boolean);
  const [next] = active.map((watch) => watch.next_check_at).sort((a, b) => new Date(a) - new Date(b));
  return [quiet, "Next look ", when(next), "."].filter(Boolean);
}

startComposer(refresh);
startForm(refresh);
startAccount();
await keepFresh();
