// The practice shop's own controls: change the lamp, then show the page as visitors now see it.

const form = document.getElementById("change");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const { price, description, available, condition } = Object.fromEntries(new FormData(form));
  const response = await fetch("/practice/lamp", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ price: Number(price), description, available: available === "yes", condition }),
  });
  if (response.ok) location.reload();
  else document.getElementById("result").textContent = (await response.json()).error;
});
