const test = require("node:test");
const assert = require("node:assert/strict");
const { countWords } = require("./app.js");

test("blank input has no words", () => {
  assert.equal(countWords(""), 0);
  assert.equal(countWords(" \t\n"), 0);
});

test("spaces and line breaks separate words", () => {
  assert.equal(countWords("  one  two\nthree "), 3);
});
