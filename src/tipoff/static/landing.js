// The landing page: a round of "which one is real?", and a way in for links to a view of the app.

// Someone who isn't signed in followed a link to one of their watches. It opens once they are.
if (/^#(deals|watch|watches|turned-down|activity|new)(\/|$)/.test(location.hash)) {
  location.replace(`/login${location.hash}`);
}

const game = document.getElementById("game");
const question = document.getElementById("question");

game.addEventListener("click", (event) => {
  const picked = event.target.closest(".pick");
  if (!picked || game.classList.contains("over")) return;
  game.classList.add("over");
  picked.classList.add("yours");
  for (const one of game.querySelectorAll(".pick")) one.setAttribute("aria-disabled", "true");
  question.textContent = "real" in picked.dataset
    ? "Good eye. Tipoff picked the same one."
    : "Tipoff turned that one down. Here’s why.";
});
