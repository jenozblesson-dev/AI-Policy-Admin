// Gets the sentences of the AI for a figure when somebody opens its "Why?". The table of the steps is there without this script.
async function explain(place) {
  const words = document.createElement("p");
  words.className = "ai";
  words.setAttribute("role", "status");
  words.textContent = "The AI is writing an explanation.";
  const heading = place.querySelector("summary");
  if (heading) heading.after(words); else place.prepend(words);
  let sentences = null;
  try {
    const answer = await fetch("/explain/" + place.dataset.explain);
    if (answer.ok) sentences = (await answer.json()).sentences;
  } catch { /* the page keeps its table */ }
  if (!sentences) { words.remove(); return; }
  words.textContent = sentences + " ";
  const by = document.createElement("span");
  by.className = "note";
  by.textContent = "Written by the AI from the steps below.";
  words.append(by);
}
document.addEventListener("toggle", event => {
  const place = event.target;
  if (!place.open || !place.dataset.explain || place.dataset.asked) return;
  place.dataset.asked = "yes";
  explain(place);
}, true);
document.querySelectorAll("[data-now]").forEach(explain);
