// What was turned down, and what every check did.

import { decision, runRow } from "./watches.js";
import { $, api, el, show } from "./tools.js";

const shown = {};

async function load(name, path, draw) {
  const rows = await api("GET", path);
  const now = JSON.stringify(rows);
  if (shown[name] !== now) show($(name), draw(rows));
  shown[name] = now;
}

const empty = (title, words) => el("div", { class: "empty" }, el("h2", {}, title), el("p", {}, words));

export const showTurnedDown = () => load("turned-down", "/api/turned-down", (rows) =>
  rows.length ? el("ul", { class: "list" }, ...rows.map((one) => el("li", {}, decision(one, one.kind, `For ${one.watch_title}`))))
    : empty("Nothing turned down yet", "When something is cheap enough but fails a check, it’s listed here with the reason."));

export const showActivity = () => load("activity", "/api/activity", (runs) => {
  if (!runs.length) return empty("No checks yet", "As soon as you start a watch, each check is written down here.");
  const days = Map.groupBy(runs, (run) => new Date(run.started_at).toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" }));
  return [...days].flatMap(([day, some]) => [
    el("h2", { class: "day" }, day),
    el("ul", { class: "list" }, ...some.map((run) => el("li", {}, runRow(run, run.watch_title)))),
  ]);
});
