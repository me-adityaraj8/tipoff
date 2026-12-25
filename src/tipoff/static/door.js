// The pages for signing up, signing in and choosing a password. Each has one form, which says where it goes.

const form = document.getElementById("door");
const wrong = document.getElementById("wrong");
const send = form.dataset.send;

// The link in the email carries its secret after the "#", which browsers don't send to any server.
const token = send === "/api/password" ? location.hash.slice(1) : "";
if (token) history.replaceState(null, "", location.pathname);
else if (send === "/api/password") finish("That link isn’t complete", "Open it from the email again, or get a new one below.");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  wrong.textContent = "";
  const typed = Object.fromEntries(new FormData(form));
  try {
    const response = await fetch(send, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(token ? { ...typed, token } : typed),
    });
    if (response.ok && send === "/api/join") {
      return finish("Check your email", `I sent a link to ${typed.email.trim()}. It works for an hour. If it’s not there in a few minutes, look in spam.`);
    }
    if (response.ok) return location.replace(`/${send === "/api/login" ? location.hash : ""}`);
    const answer = await response.json().catch(() => ({}));
    wrong.textContent = (answer.error ?? "Something went wrong inside Tipoff.").replace(/(\w)'(\w)/g, "$1’$2");
    form.querySelector("input:last-of-type").focus();
  } catch {
    wrong.textContent = "Can’t reach Tipoff. Try again in a moment.";
  }
  button.disabled = false;
});

/** Says what happened in place of the form. */
function finish(heading, words) {
  document.querySelector("h1").textContent = heading;
  document.querySelector(".lead").textContent = words;
  form.hidden = true;
  document.getElementById("main").focus();
}
