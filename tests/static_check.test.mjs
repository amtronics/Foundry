import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const runner = fileURLToPath(new URL('../static_check.mjs', import.meta.url));
const page = body => '<!doctype html><html><head><title>Test</title></head><body>' + body + '</body></html>';

function run(t, source, assets = {}) {
  const root = mkdtempSync(join(tmpdir(), 'foundry-static-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const [name, text] of Object.entries({ 'index.html': source, ...assets })) {
    const path = join(root, 'public', name);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, text);
  }
  const result = spawnSync(process.execPath, [runner], { cwd: root, encoding: 'utf8', timeout: 12000 });
  assert.ifError(result.error);
  return result;
}

test('nested asset references, fragments, SVG data, CSS and JS syntax without execution', t => {
  const result = run(t, page([
    '<link href="data:image/svg+xml,<svg></svg>"><link rel="stylesheet" href="css/a.css?v=1">',
    '<!-- <img src="missing.png"> --><a href="https://example.org/">External</a>',
    '<a href="#work">Work</a><div id=work></div><a href="/more/#hello">More</a>',
    '<script src="app.js"></script><script type="module">throw new Error("never run")</script>',
    '<script type="application/ld+json">{"id":"test"}</script>'
  ].join('')), {
    'more/index.html': page('<img src="../a%20b.png" id="hello"><a href="/">Home</a>'),
    'a b.png': 'image',
    'css/a.css': '/* url(no.svg) */ p:after { content: "}"; background: url("../a b.png") }',
    'app.js': 'throw new Error("never run");'
  });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /^[1-9]\d*\n$/);
  assert.equal(result.stderr, '');
});

for (const [description, source, assets, error] of [
  ['empty title', page('').replace('Test', ' '), {}, /title/],
  ['unclosed page', page('').replace('</body>', ''), {}, /document/],
  ['missing local file', page('<script src=missing.js></script>'), {}, /asset/],
  ['missing fragment', page('<a href="#gone">Work</a>'), {}, /fragment/],
  ['duplicate ids', page('<div id="a"></div><p id="a"></p>'), {}, /Duplicate/],
  ['broken CSS', page(''), { 'x.css': 'h1 { color: red' }, /stylesheet/],
  ['missing CSS asset', page(''), { 'x.css': 'p { background: url(missing.jpg) }' }, /asset/],
  ['invalid module', page(''), { 'scripts/main.mjs': 'export function {' }, /JavaScript/],
  ['invalid inline JS', page('<script>const =</script>'), {}, /JavaScript/],
  ['outside the site root', page('<img src="../public/index.html">'), {}, /asset/]
]) {
  test('rejects ' + description, t => {
    const result = run(t, source, assets);
    assert.equal(result.status, 1);
    assert.equal(result.stdout, '');
    assert.match(result.stderr, error);
  });
}
