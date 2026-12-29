// Opens a piece of evidence beside the report. Without this script the same link opens the evidence as its own page.
const review = document.querySelector(".review"), panel = document.getElementById("panel");
let opened = null;
const close = () => {
  if (!opened) return;
  panel.hidden = true; review.classList.remove("open"); opened.setAttribute("aria-expanded", "false"); opened.focus(); opened = null;
};
document.querySelectorAll(".proof").forEach(link => {
  link.setAttribute("aria-expanded", "false"); link.setAttribute("aria-controls", "panel");
  link.addEventListener("click", async event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const answer = await fetch(link.href).catch(() => null);
    const found = answer && answer.ok && new DOMParser().parseFromString(await answer.text(), "text/html").querySelector(".evidence");
    if (!found) { location.href = link.href; return; }  // signed out, or the app was closed: the page itself says so
    if (opened) opened.setAttribute("aria-expanded", "false");
    opened = link; link.setAttribute("aria-expanded", "true");
    const top = document.createElement("div"), button = document.createElement("button");
    top.className = "top"; button.type = "button"; button.className = "quiet"; button.textContent = "Close"; button.addEventListener("click", close);
    top.append(found.querySelector("h1"), button); panel.replaceChildren(top, found);
    panel.hidden = false; review.classList.add("open"); panel.focus();
  });
});
document.addEventListener("keydown", event => { if (event.key === "Escape") close(); });
