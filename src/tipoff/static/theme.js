// Runs before anything is drawn, so a chosen theme never flashes the other one first.
const chosenTheme = localStorage.getItem("theme");
if (chosenTheme) document.documentElement.dataset.theme = chosenTheme;
