// Wakes Tipoff while someone reads the front page, and holds their click until it's up.
//
// The host's error page looks like any other answer from here, because browsers hide what other websites say.
// They do tell whether a picture loaded, so this asks for Tipoff's icon.

const app = document.querySelector('meta[name="app"]').content;
const STAYS_UP = 10 * 60_000; // the host waits 15 minutes before it puts Tipoff to sleep
const GIVE_UP = 2 * 60_000;
const ONE_TRY = 30_000;
const BETWEEN_TRIES = 2_000;

let lastUp = -Infinity;
let waking = null;
let goingTo = null; // the link they clicked, while they wait

const note = document.createElement("p");
note.className = "toast";
note.setAttribute("role", "status");
note.style.padding = ".625rem 1rem"; // page.css leaves room for a button in it
note.style.width = "max-content";
note.hidden = true;
document.body.append(note);

const say = (words) => {
  note.hidden = !words;
  note.textContent = words;
};
const isUp = () => Date.now() - lastUp < STAYS_UP;
const pause = (time) => new Promise((done) => setTimeout(done, time));

/** Whether Tipoff answers right now. */
function knock() {
  return new Promise((done) => {
    const icon = new Image();
    icon.onload = () => done(true);
    icon.onerror = () => done(false);
    setTimeout(done, ONE_TRY, false);
    icon.src = `${app}/static/icon.svg?${Date.now()}`;
  });
}

/** Keeps asking until Tipoff is up. Whoever calls it meanwhile waits for the same answer. */
function wake() {
  waking ??= (async () => {
    const end = Date.now() + GIVE_UP;
    while (Date.now() < end) {
      if (await knock()) {
        lastUp = Date.now();
        return true;
      }
      await pause(BETWEEN_TRIES);
    }
    return false;
  })().finally(() => { waking = null; });
  return waking;
}

document.addEventListener("click", async (event) => {
  const link = event.target.closest("a");
  if (!link?.href.startsWith(`${app}/`)) return;
  if (isUp() || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  const first = !goingTo;
  goingTo = link.href; // a second click only changes where they end up
  if (!first) return;
  say("Tipoff was asleep and is waking up. It opens by itself, usually within a minute.");
  const up = await wake();
  const to = goingTo;
  goingTo = null;
  say(up ? "" : "Tipoff isn’t answering. Try again in a few minutes.");
  if (up) location.assign(to);
});

wake();
