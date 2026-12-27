function countWords(text) {
  const trimmed = text.trim();
  return trimmed ? trimmed.split(/\s+/u).length : 0;
}

if (typeof document !== "undefined") {
  const input = document.querySelector("#text");
  const output = document.querySelector("output");
  function update() {
    const count = countWords(input.value);
    output.value = count === 1 ? "1 word" : count + " words";
  }
  input.addEventListener("input", update);
  update();
}

if (typeof module !== "undefined") module.exports = { countWords };
