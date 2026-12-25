// The login: sends the password, then opens the view that needed it.

const form = document.getElementById("login");
const wrong = document.getElementById("wrong");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  wrong.textContent = "";
  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: form.password.value }),
    });
    if (response.ok) return location.replace(`/${location.hash}`);
    const answer = await response.json().catch(() => ({}));
    wrong.textContent = (answer.error ?? "Something went wrong inside Tipoff.").replace("'", "’");
    form.password.select();
  } catch {
    wrong.textContent = "Can’t reach Tipoff. Try again in a moment.";
  }
  button.disabled = false;
});
