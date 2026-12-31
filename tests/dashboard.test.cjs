'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

// Load the actual browser script as a single unit. No parsing of its declarations
// or shim implementation of its logic. Keep the initial poll pending and inert.
const source = new vm.Script(readFileSync(join(__dirname, '..', 'ui', 'app.js'), 'utf8'), { filename: 'app.js' });
function dashboard() {
  const noop = () => {};
  const node = {
    classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
    addEventListener: noop, setAttribute: noop, querySelectorAll: () => [], dataset: {}
  };
  const location = { origin: 'https://example.invalid', hash: '#overview' };
  const matchMedia = () => ({ matches: false, addEventListener: noop });
  const context = vm.createContext({
    document: { ...node, querySelector: () => ({ ...node }), body: node, documentElement: node },
    window: { addEventListener: noop, matchMedia, location },
    location, matchMedia, ResizeObserver: class { observe() {} disconnect() {} },
    AbortController, setTimeout: noop, clearTimeout: noop, fetch: () => new Promise(noop)
  });
  source.runInContext(context, { timeout: 1000 });
  return vm.runInContext('({' +
    'state: p => projectState(p), projects: (...args) => filterProjects(...args),' +
    'history: (...args) => filterHistory(...args), queuedTasks, boardHref, boardContents, ' +
    'taskDetail, taskTitle, repositoryVerified, repositoryReview, gitUrl, revisionLink, ' +
    'load: data => (boards=projectBoards(data)), ' +
    'route: hash => {location.hash=hash; return boardFromHash()}' +
  '})', context);
}

const day = n => new Date(Date.UTC(2026, 10, n)).toISOString();
const task = (status, n, more = {}) => ({
  id: 'job-' + n, title: 'Task ' + n, brief: 'Update the project.', mode: 'maintain',
  created: day(n), updated: day(n), status, ...more
});
const repo = { slug: 'owner/Private_Site', base: 'trunk', commit: '1'.repeat(40), profile: 'static' };
const project = (changes = {}) => ({
  id: 'site-id', name: 'Landing page', template: 'repository', repository: { ...repo },
  stage: 'idle', updated: day(1), tasks: [], events: [], ...changes
});
const ids = rows => Array.from(rows, row => row.id);
function frozen(value) {
  if (value && typeof value === 'object') {
    for (const item of Object.values(value)) frozen(item);
    Object.freeze(value);
  }
  return value;
}

test('current activity takes precedence over historical success and queued requests', () => {
  const ui = dashboard();
  const tasks = frozen([task('passed', 1), task('queued', 6), task('paused', 3), task('running', 2)]);
  assert.equal(ui.state(project({ tasks })), 'running');
  assert.equal(ui.state(project({ tasks: tasks.slice(0, 3) })), 'paused');
  assert.equal(ui.state(project({ tasks: tasks.slice(0, 2) })), 'queued');
  assert.deepEqual(ids(ui.projects([project({ tasks })], 'completed', '')), []);
});

test('current state uses the latest meaningful update even with out-of-order history', () => {
  const ui = dashboard();
  const old = task('failed', 1, { updated: day(4) });
  const pass = task('passed', 2, { mode: 'verify', updated: day(5) });
  const tasks = frozen([old, task('cancelled', 8), pass, task('superseded', 10)]);
  assert.equal(ui.state(project({ tasks })), 'passed');
  assert.equal(ui.state(project({ tasks: [pass, { ...old, updated: day(6) }] })), 'attention');
  assert.equal(ui.state(project({ tasks: [task('cancelled', 1)] })), 'idle');
  assert.equal(ui.state(project({ tasks: [{ ...old, updated: day(1) }, task('review', 8, { updated: '' })] })), 'review');
});

test('changed snapshots, inaccessible sources and closed or diverged PRs require attention', () => {
  const ui = dashboard();
  for (const update of [
    { stage: 'changed' }, { error: 'Cannot inspect the checkout' },
    { stage: 'review', pull_request: { state: 'closed' } },
    { stage: 'review', pull_request: { state: 'diverged' } },
    { tasks: [task('blocked', 4)] }, { tasks: [task('failed', 4)] }
  ]) assert.equal(ui.state(project(update)), 'attention', JSON.stringify(update));
});

test('explicit release and completion stay distinct from verification and review', () => {
  const ui = dashboard();
  assert.equal(ui.state(project({ stage: 'completed' })), 'completed');
  assert.equal(ui.state(project({ template: 'web', stage: 'released' })), 'released');
  assert.equal(ui.state(project({ stage: 'review', pull_request: { state: 'open', draft: true } })), 'review');
  assert.equal(ui.state(project({ tasks: [task('passed', 2, { mode: 'verify' })] })), 'passed');
  assert.equal(ui.state(project()), 'idle');
});

test('project filters match exactly one current status group per project', () => {
  const ui = dashboard();
  const list = frozen([
    project({ id: 'live', tasks: [task('running', 8), task('passed', 1)] }),
    project({ id: 'checked', tasks: [task('passed', 1, { mode: 'verify' })] }),
    project({ id: 'review', tasks: [task('review', 4), task('blocked', 1)] }),
    project({ id: 'blocked', tasks: [task('blocked', 7)] }),
    project({ id: 'waiting', tasks: [task('queued', 7)] }),
    project({ id: 'done', stage: 'completed' }),
    project({ id: 'zip', template: 'web', repository: null, stage: 'released' }),
    project({ id: 'paused', tasks: [task('paused', 2)] })
  ]);
  for (const [key, expected] of Object.entries({
    work: ['live', 'waiting', 'paused'], review: ['review'], attention: ['blocked'],
    completed: ['done'], released: ['zip'], all: ids(list), repository: ids(list).filter(id => id !== 'zip')
  })) assert.deepEqual(ids(ui.projects(list, key, '  ')), expected, key);
});

test('project search combines text and status while preserving original order', () => {
  const ui = dashboard();
  const list = frozen([project(), project({ id: 'draft', name: 'Draft page', stage: 'review' })]);
  assert.deepEqual(ids(ui.projects(list, 'all', '  PAGE ')), ['site-id', 'draft']);
  assert.deepEqual(ids(ui.projects(list, 'review', '  PAGE ')), ['draft']);
  assert.deepEqual(ids(ui.projects(list, 'all', 'TE-iD')), ['site-id']);
  assert.deepEqual(ids(ui.projects(list, 'all', '  Owner/PRIVATE_ ')), ['site-id', 'draft']);
  assert.deepEqual(ids(ui.projects(list, 'all', '[no results]')), []);
  assert.deepEqual(ids(ui.projects([], 'work', '')), []);
});

test('queue keeps waiting work FIFO after in-flight work and excludes all finished tasks', () => {
  const ui = dashboard();
  const tasks = frozen([task('queued', 8), task('failed', 1), task('running', 3), task('queued', 6)]);
  assert.deepEqual(ids(ui.queuedTasks(project({ tasks }))), ['job-3', 'job-6', 'job-8']);
});

test('task history always excludes active and paused tasks, even with matching titles', () => {
  const ui = dashboard();
  const tasks = frozen(['queued','review','paused','failed','running','cancelled','passed'].map(
    (status, i) => task(status, i + 1, { title: 'Editor' })));
  assert.deepEqual(ids(ui.history(tasks, 'all', ' editor ')), ['job-2', 'job-4', 'job-6', 'job-7']);
  assert.deepEqual(ids(ui.history(tasks, 'queued', 'Editor')), []);
  assert.deepEqual(ids(ui.history([], 'all', '')), []);
});

test('history search combines an exact status with case-insensitive title or brief', () => {
  const ui = dashboard();
  const tasks = frozen([
    task('failed', 4, { title: 'Calendar update' }),
    task('passed', 2, { brief: 'Run calendar checks' }),
    task('blocked', 6, { title: 'Calendar permissions' }),
    task('failed', 8, { title: 'Refresh styles', brief: '' })
  ]);
  assert.deepEqual(ids(ui.history(tasks, 'failed', '  CaLeNDar ')), ['job-4']);
  assert.deepEqual(ids(ui.history(tasks, 'passed', 'CALENDAR')), ['job-2']);
  assert.deepEqual(ids(ui.history(tasks, 'failed', '')), ['job-4', 'job-8']);
  assert.deepEqual(ids(ui.history(tasks, 'all', '[]')), []);
  assert.deepEqual(ids(ui.history(tasks, 'fail', '')), []);
});

test('a source-only repository shows configuration guidance and no task actions', () => {
  const ui = dashboard();
  const item = project({ repository: { ...repo, profile: 'unconfigured',
    check_profile: { blockers: ['Offline runtime required'] } } });
  assert.equal(ui.state(item), 'source');
  const html = ui.boardContents(item);
  assert.match(html, /Offline runtime required/);
  assert.doesNotMatch(html, /data-task-(?:new|retry|cancel)/);
});

test('VoiceOS and regular boards retain direct task links and the older VoiceOS alias', () => {
  const ui = dashboard();
  const t = task('passed', 6, { id: 'test/one #2', mode: 'verify' });
  const boards = ui.load({ projects: [project()], voiceos: {
    slug: 'amtronics/VoiceOS', base: 'main', revision: 'a'.repeat(40), tasks: [t]
  } });
  assert.equal(boards.length, 2);
  const voice = boards.find(p => p.id === '@voiceos');
  assert.ok(voice && voice.connected);
  assert.equal(ui.boardHref(voice, t), '#project/@voiceos/test%2Fone%20%232');
  assert.equal(ui.route(ui.boardHref(voice, t)), voice);
  assert.equal(ui.route('#voiceos/test%2Fone%20%232'), voice);
  assert.equal(ui.route('#project/site-id/job-1').id, 'site-id');
  assert.ok(!ui.route('#project/missing'));
});

test('user-supplied titles, briefs, check summaries and labels render as text', () => {
  const ui = dashboard();
  const markup = '<img src=x onerror="boom()">';
  const t = task('failed', 3, { title: markup, brief: markup + ' & audit', summary: markup,
    checks: [{ name: markup, summary: markup, status: 'failed' }] });
  const html = ui.taskDetail(project({ tasks: [t] }), t);
  assert.doesNotMatch(html, /<img\b/i);
  assert.match(html, /&lt;img\b/);
  assert.match(html, /&amp; audit/);
  assert.doesNotMatch(ui.taskTitle(t), /<img\b/);
});

test('repository and PR links only target the registered GitHub repository', () => {
  const ui = dashboard();
  const p = project();
  const url = 'https://github.com/' + repo.slug;
  assert.equal(ui.gitUrl(p), url);
  for (const slug of ['owner/../other','owner/repo?key=x','user:name@github.com/repo','other/repo/tree/main'])
    assert.equal(ui.gitUrl(project({ repository: { ...repo, slug } })), '');
  assert.equal(ui.revisionLink(p, 'not-a-commit'), '');
  assert.ok(ui.revisionLink(p, repo.commit).includes(url + '/commit/' + repo.commit));
  const render = pr_url => ui.taskDetail(p, task('review', 1, { pr_url }));
  assert.ok(render(url + '/pull/27').includes(url + '/pull/27/files'));
  for (const bad of [url + '/pull/27?bad=true','https://github.com/other/site/pull/27','javascript:alert(1)'])
    assert.ok(!render(bad).includes('href="' + bad));
});

test('verification applies to the exact source snapshot and is invalidated on drift', () => {
  const ui = dashboard();
  const revision = 'f'.repeat(64);
  const p = project({ revision, tasks: [task('passed', 4, { mode: 'verify', verified_snapshot: revision })] });
  assert.ok(ui.repositoryVerified(p));
  assert.ok(!ui.repositoryVerified({ ...p, stage: 'changed' }));
  assert.ok(!ui.repositoryVerified({ ...p, revision: 'e'.repeat(64) }));
  assert.ok(!ui.repositoryVerified({ ...p, error: 'Unreadable' }));
});

test('queue cancellation and retry controls target only eligible tasks', () => {
  const ui = dashboard();
  for (const status of ['queued', 'running', 'failed', 'blocked', 'cancelled', 'passed']) {
    const t = task(status, 7);
    const html = ui.taskDetail(project({ tasks: [t] }), t);
    assert.equal(html.includes('data-task-cancel="job-7"'), status === 'queued', status);
    assert.equal(html.includes('data-task-retry="job-7"'), ['failed', 'blocked', 'cancelled'].includes(status), status);
  }
});

test('pause and resume actions apply only to the selected current run', () => {
  const ui = dashboard();
  function controls(status, run) {
    const t = task(status, 2, { run });
    return ui.taskDetail(project({ run: { id: 'current', tasks: [] }, tasks: [t] }), t);
  }
  assert.match(controls('running', 'current'), /data-action="pause"/);
  assert.match(controls('paused', 'current'), /data-action="resume"/);
  assert.doesNotMatch(controls('paused', 'archived'), /data-action="(?:pause|resume)"/);
  assert.doesNotMatch(controls('completed', 'archived'), /data-action="(?:pause|resume)"/);
});

test('project review action needs matching check, run, branch, revision and GitHub metadata', () => {
  const ui = dashboard();
  const revision = 'e'.repeat(64), branch = 'codex/work';
  const pr = { state: 'open', draft: true, number: 27, run: 'work', revision, branch,
    url: 'https://github.com/owner/Private_Site/pull/27' };
  const p = project({ stage: 'review', revision, run: { id: pr.run }, repository: { ...repo, branch },
    pull_request: pr, check: { revision, passed: true } });
  assert.ok(ui.repositoryReview(p).action.includes(pr.url + '/files'));
  for (const mismatch of [
    { revision: 'a'.repeat(64) }, { branch: 'codex/elsewhere' }, { run: 'unrelated' },
    { url: 'https://github.com/another/site/pull/27' }, { number: 28 }, { state: 'diverged' }
  ]) assert.ok(!ui.repositoryReview({ ...p, pull_request: { ...pr, ...mismatch } }).action);
  assert.ok(!ui.repositoryReview({ ...p, check: { revision, passed: false } }).action);
});
