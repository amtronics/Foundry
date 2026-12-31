// Fixed offline checks for public/ sites. Never import or run repository scripts.
import { readdirSync, readFileSync } from 'node:fs';
import { posix, relative, sep } from 'node:path';
import { spawnSync } from 'node:child_process';

const files = new Set();
const pages = new Map();
const links = [];
let passed = 0;

function check(condition, message) {
  if (!condition) throw new Error(message);
  passed++;
}

function javascript(file, source, module) {
  const args = source === undefined ? ['--check', 'public/' + file]
    : ['--check', '--input-type=' + (module ? 'module' : 'commonjs')];
  const result = spawnSync(process.execPath, args, {
    input: source, stdio: ['pipe', 'ignore', 'ignore'], timeout: 5000
  });
  check(result.status === 0, 'JavaScript syntax check failed in ' + file);
}

function html(file, source) {
  const ids = new Set();
  pages.set(file, ids);
  const structure = [];
  // Keep quoted attribute values intact, including inline SVG data URLs.
  const tags = /<!--[\s\S]*?-->|<(\/?[\w:-]+)((?:[^<>"']|"[^"]*"|'[^']*')*)>/g;
  for (let match; (match = tags.exec(source));) {
    if (!match[1]) continue;
    const name = match[1].toLowerCase();
    if (['html', 'head', 'body', '/head', '/body', '/html'].includes(name)) structure.push(name);
    if (name.startsWith('/')) continue;
    const attrs = new Map();
    for (const attr of match[2].matchAll(/([^\s="'<>/]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>]+))/g)) {
      attrs.set(attr[1].toLowerCase(), attr[2] ?? attr[3] ?? attr[4]);
    }
    if (attrs.has('id')) {
      check(!ids.has(attrs.get('id')), 'Duplicate HTML id in ' + file);
      ids.add(attrs.get('id'));
    }
    for (const key of ['href', 'src', 'poster']) {
      if (attrs.has(key)) links.push([file, attrs.get(key)]);
    }
    if (['script', 'style', 'title', 'textarea'].includes(name)) {
      const end = new RegExp('</' + name + '\\s*>', 'ig');
      end.lastIndex = tags.lastIndex;
      const close = end.exec(source);
      if (!close) throw new Error('Unclosed ' + name + ' in ' + file);
      const raw = source.slice(tags.lastIndex, close.index).trim();
      tags.lastIndex = end.lastIndex;
      if (name === 'title' && raw) structure.push('title');
      const type = (attrs.get('type') || '').trim().toLowerCase();
      if (name === 'script' && raw && !attrs.has('src')
          && ['', 'text/javascript', 'application/javascript', 'module'].includes(type)) {
        javascript(file, raw, type === 'module');
      }
      if (name === 'style' && raw) css(file, raw);
    }
  }
  check(structure.join(' ') === 'html head title /head body /body /html',
    'Expected an HTML document with a nonempty title and body in ' + file);
}

function css(file, source) {
  // Sanity check delimiters outside comments and quoted strings.
  const stack = [];
  const pairs = { '(': ')', '{': '}', '[': ']' };
  const invalid = 'Malformed stylesheet in ' + file;
  let rules = 0;
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (ch === '/' && source[i + 1] === '*') {
      i = source.indexOf('*/', i + 2);
      if (i < 0) throw new Error(invalid);
      i++;
    } else if (ch === '"' || ch === "'") {
      while (++i < source.length && source[i] !== ch) if (source[i] === '\\') i++;
      if (i >= source.length) throw new Error(invalid);
    } else if (ch === '\\') i++;
    else if (pairs[ch]) stack.push(pairs[ch]);
    else if (')}]'.includes(ch)) {
      if (stack.pop() !== ch) throw new Error(invalid);
      if (ch === '}') rules++;
    } else if (ch === ';') rules++;
  }
  check(!stack.length && rules > 0, invalid);
  const refs = /\/\*[\s\S]*?\*\/|(?:url\(\s*|@import\s+)(?:"([^"]+)"|'([^']+)'|([^\s)'"]+))|"[^"]*"|'[^']*'/gi;
  for (const match of source.matchAll(refs)) {
    const url = match[1] || match[2] || match[3];
    if (url && !url.startsWith('#')) links.push([file, url]);
  }
}

function localLink(file, value) {
  const url = value.trim().replaceAll('&amp;', '&');
  if (!url || /^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(url)) return;
  const [path, hash] = url.split(/#(.*)/s);
  const decoded = decodeURIComponent(path.split('?')[0]);
  const name = !decoded ? file : decoded.startsWith('/') ? posix.normalize(decoded.slice(1) || '.')
    : posix.join(posix.dirname(file), decoded);
  const target = files.has(name) ? name : posix.join(name, 'index.html');
  check(files.has(target), 'Missing local asset or page linked from ' + file);
  if (hash && pages.has(target)) {
    check(pages.get(target).has(decodeURIComponent(hash)), 'Missing local fragment linked from ' + file);
  }
}

try {
  for (const item of readdirSync('public', { recursive: true, withFileTypes: true })) {
    if (!item.isFile()) continue;
    const dir = relative('public', item.parentPath).split(sep).join('/');
    files.add(posix.join(dir, item.name));
  }
  check(files.has('index.html'), 'Missing public/index.html');
  for (const file of files) {
    if (/\.html?$/i.test(file)) html(file, readFileSync('public/' + file, 'utf8'));
    if (/\.css$/i.test(file)) css(file, readFileSync('public/' + file, 'utf8'));
    if (/\.[cm]?js$/i.test(file)) javascript(file);
  }
  for (const [file, url] of links) localLink(file, url);
  console.log(passed);
} catch (error) {
  console.error(error.message.slice(0, 240).replace(/[\x00-\x1f\x7f]/g, ' '));
  process.exitCode = 1;
}
