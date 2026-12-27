"use strict";
const $ = q => document.querySelector(q);
const main = $("#main"), dialog = $("#dialog");
let projects = [], token = "", filter = "all", selected, page, toastTimer;
let cloud = {}, roles = {}, defaults = {}, flowProject, viewedRun, chosenTask, runSnapshot;
const stages = {queued:"Queued", building:"Building", failed:"Tests failed", verified:"Verified",
                review:"In review", changed:"Changed", completed:"Completed", released:"Packaged"};
const types = {web:"Web app", python:"Python CLI", repository:"Repository"};
const modes = {create:"Create", extend:"Extend", maintain:"Maintain"};
const modeLabel = p=>p.template==="repository" ? modes[p.repository?.mode] || types.repository : modes.create;
const paths = {
  repository:'M6 8v8M6 8a3 3 0 1 1 0-6 3 3 0 1 1 0 6ZM6 22a3 3 0 1 1 0-6 3 3 0 1 1 0 6ZM18 8a3 3 0 1 1 0-6 3 3 0 1 1 0 6ZM18 8q0 6-6 6t-6 2',
  diff:'M3 7h10M8 2v10M11 18h10',
  menu:'M4 3.5h16q1.5 0 1.5 1.5v14q0 1.5-1.5 1.5H4q-1.5 0-1.5-1.5V5Q2.5 3.5 4 3.5ZM9 4v16',
  overview:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  projects:'M2 6a2 2 0 0 1 2-2h6l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2ZM3 10h18',
  orchestration:'M3 9h6v6H3zM15 3h6v6h-6zM15 15h6v6h-6zM9 12h3M15 6h-3v12h3',
  pause:'M8 4v16M16 4v16', shield:'M12 2l9 4v6q0 6-9 10-9-4-9-10V6zM8 12l3 3 5-6',
  settings:'M3 6h8m4 0h6M3 18h3m4 0h11M3 12h12m4 0h2M11 4h4v4h-4zM15 10h4v4h-4zM6 16h4v4H6z',
  activity:'M2 12h5l3-9 4 18 3-9h5',
  releases:'M3 7 12 2l9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  templates:'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM3 9h18m-11 0v12',
  guide:'M12 6C9 4 6 3 2 4v15c4-1 7 0 10 2 3-2 6-3 10-2V4c-4-1-7 0-10 2Zm0 0v15',
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0ZM16 16l5 5',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 0 1 6 0c0 2-3 2.5-3 4.5M12 17v.1',
  plus:'M4 12h16M12 4v16', arrow:'M4 12h16m-6-6 6 6-6 6', next:'m9 6 6 6-6 6',
  web:'M22 12A10 10 0 1 1 2 12a10 10 0 0 1 20 0ZM2 12h20M12 2q-9 10 0 20 9-10 0-20Z',
  python:'M5 6l6 6-6 6m8 0h7', timer:'M21 13a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 8v5l3 1M10 1h4M19 6l2-2',
  calc:'M6 2h12q2 0 2 2v16q0 2-2 2H6q-2 0-2-2V4q0-2 2-2ZM8 7h8M8 11h.1m3.9 0h.1m3.9 0h.1M8 15h.1m3.9 0h.1m3.9 0v4M8 19h.1m3.9 0h.1',
  csv:'M6 2h8l6 6v12q0 2-2 2H6q-2 0-2-2V4q0-2 2-2Zm8 0v6h6M8 12h8v6H8zM8 15h8m-4-6v6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2',
  review:'M8 4H5q-1 0-1 1v15q0 1 1 1h14q1 0 1-1V5q0-1-1-1h-3M8 3q0-1 1-1h6q1 0 1 1v3H8zM8 13l3 3 5-5',
  check:'M22 12A10 10 0 1 1 2 12a10 10 0 0 1 20 0ZM8 12l3 3 5-6',
  close:'M6 6l12 12M18 6 6 18', copy:'M9 9h12v12H9zM5 15H3V3h12v2',
  code:'m7 7-5 5 5 5m10 0 5-5-5-5M10 20l4-16', download:'M12 3v13m-5-5 5 5 5-5M3 16v5h18v-5',
  eye:'M1.5 12Q12-4 22.5 12 12 28 1.5 12Zm14 0a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0Z',
  layers:'m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
};
function icon(name, size=18) {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}
const escapeHTML = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const h = escapeHTML;
const nav = {overview:"Overview", projects:"Projects", orchestration:"Orchestration", activity:"Activity", releases:"Releases", templates:"Templates", guide:"Factory guide"};
const newButton = `<button class="primary" data-new="">${icon("plus")}New project</button>`;
function ago(iso) {
  const seconds = Math.max(0, (Date.now() - Date.parse(iso))/1000);
  return seconds < 60 ? "Just now" : seconds < 3600 ? Math.floor(seconds/60)+"m ago" :
         seconds < 86400 ? Math.floor(seconds/3600)+"h ago" : new Date(iso).toLocaleDateString(undefined, {month:"short",day:"numeric"});
}
const time = iso => `<time datetime="${iso}" title="${h(new Date(iso).toLocaleString())}">${ago(iso)}</time>`;
function notice(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(()=> toast.hidden = true, 3500);
}
let pendingRefresh, pollTimer, failures = 0, connected = false;
let requestId = 0, lastConnection = 0;

function connection(id, state) {
  // A late poll must not bring an expired session back online.
  if (id < lastConnection) return false;
  lastConnection = id;
  connected = state === "online";
  const auth = state === "auth";
  failures = connected ? 0 : Math.min(4, failures + 1);
  $("#side").classList.toggle("ok", connected);
  $("#online").textContent = connected ? "Workspace online" : auth ? "Sign-in required" : "Reconnecting…";
  for (const banner of document.querySelectorAll(".reconnect")) {
    banner.hidden = connected;
    banner.querySelector("a").hidden = !auth;
    banner.querySelector("span").textContent = auth
      ? "Open the workspace in a new tab to sign in, then return here. Your form will stay open."
      : "Connection interrupted. Foundry will retry automatically. Keep this tab open to preserve your work.";
  }
  if (!connected && !token) main.textContent = "Waiting for workspace access…";
  return true;
}

async function request(path, body) {
  const payload = body && JSON.stringify(body);
  if (payload && !connected) throw Error("Reconnect before submitting this form.");
  for (let attempt = 0; ; attempt++) {
    const id = ++requestId, sent = token;
    const controller = new AbortController();
    const timeout = setTimeout(()=>controller.abort(), 15000);
    let response, data, auth = false;
    try {
      // Never follow a login redirect with a project payload or the anti-CSRF header.
      response = await fetch(path, {
        mode:"same-origin", credentials:"same-origin", cache:"no-store", redirect:"manual",
        signal:controller.signal,
        ...(payload ? {method:"POST", headers:{"Content-Type":"application/json","X-Factory-Token":sent}, body:payload} : {})
      });
      const type = response.headers.get("content-type") || "";
      auth = response.type==="opaqueredirect" || response.status===401 || response.status===403 ||
             (response.ok && type.startsWith("text/html"));
      if (!type.startsWith("application/json") || response.status>=500) throw Error();
      data = await response.json();
      if (!data || typeof data!=="object" ||
          (response.ok && path==="/api/workspace" && (!Array.isArray(data.projects) || typeof data.token!=="string" || !data.token)) ||
          (response.ok && payload && !data.id)) throw Error();
    } catch {
      connection(id, auth ? "auth" : "offline");
      throw Error(payload ? "Save unconfirmed. Check the project after reconnecting before trying again." :
                            "Workspace access interrupted.");
    } finally {
      clearTimeout(timeout);
    }
    if (response.ok) {
      if (path==="/api/workspace" && !connection(id, "online")) return null;
      return data;
    }
    if (payload && response.status===403 && data.code==="stale_token") {
      // Only Foundry's pre-write rejection is safe to retry. Keep the original version and body.
      if (!attempt && await refresh(true) && token!==sent) continue;
      throw Error("The workspace restarted. Reconnect and review before trying again.");
    }
    if (auth) {
      connection(id, "auth");
      throw Error("Workspace access denied. Sign in and check the project before trying again.");
    }
    if (path==="/api/workspace") connection(id, "offline");
    throw Error(data.error || "Request failed");
  }
}

// Coalesce wake/focus/poll requests. A save or expired token needs a read *after* any current poll.
async function refresh(force=false) {
  if (pendingRefresh) {
    if (!force) return pendingRefresh;
    await pendingRefresh;
    if (pendingRefresh) return pendingRefresh;
  }
  clearTimeout(pollTimer);
  pendingRefresh = loadWorkspace(force).finally(()=>{
    pendingRefresh = null;
    pollTimer = setTimeout(wake, Math.min(60000, 6000 * 2**failures));
  });
  return pendingRefresh;
}

function wake() {
  if (!document.hidden) refresh(!connected && !!pendingRefresh);
}

async function loadWorkspace(force) {
  try {
    const data = await request("/api/workspace");
    if (!data) return false;
    roles = data.roles || {};
    defaults = data.defaults || {};
    cloud = data.cloud || {};
    // A lease can expire between requests even when the saved version is unchanged.
    const runs = JSON.stringify([cloud, data.projects.map(p=>[p.run?.state,p.run?.tasks.map(taskState),p.pull_request,p.pr_status])]);
    const changed = !token || runs!==runSnapshot || data.projects.map(p=>p.version).join() !== projects.map(p=>p.version).join();
    runSnapshot = runs;
    projects = data.projects;
    token = data.token;
    $("#folder").textContent = data.root;
    if (force || changed) {
      render();
      const latest = projects.find(p=>p.id===selected?.id);
      if (dialog.open && dialog.matches(".detail") && latest && (latest.version!==selected.version ||
          JSON.stringify(latest.pull_request)!==JSON.stringify(selected.pull_request) ||
          JSON.stringify(latest.pr_status)!==JSON.stringify(selected.pr_status))) {
        const y = dialog.scrollTop;
        const expanded = [...dialog.querySelectorAll("details")].map(item=>item.open);
        details(latest);
        dialog.querySelectorAll("details").forEach((item,i)=>item.open=!!expanded[i]);
        dialog.scrollTop = y;
      }
    }
    document.querySelectorAll("time[datetime]").forEach(el=>el.textContent=ago(el.dateTime));
    return true;
  } catch (err) {
    if (connected) {
      runSnapshot = null;
      connection(++requestId, "offline");
    }
    if (force && token) notice(err.message);
    return false;
  }
}
function projectIcon(p) {
  if (p.template==="repository") return `<span class="tile mint">${icon("repository",20)}</span>`;
  const [glyph, color] = ({__proto__:null, estimate:["calc","purple"],"csv-audit":["csv","mint"],"focus-timer":["timer","orange"]})[p.id] || (p.template==="web" ? ["code","blue"] : ["python","purple"]);
  return `<span class="tile ${color}">${icon(glyph,20)}</span>`;
}
function stage(p) {
  if (p.template==="repository" && p.stage==="review") {
    const pr = p.pull_request;
    if (pr?.state==="closed") return '<span class="stage changed">PR closed</span>';
    if (pr?.state==="diverged") return '<span class="stage changed">PR changed</span>';
    if (pr?.state==="open") return `<span class="stage review">${pr.draft?"Draft PR":"PR ready"}</span>`;
  }
  return `<span class="stage ${h(p.stage)}">${h(stages[p.stage] || p.stage)}</span>`;
}
function tests(p) {
  if (p.stage==="changed") return "Outdated";
  if (!p.check) return "—";
  return p.check.passed ? `<span class="passed">${icon("check",15)}${p.check.count} passed</span>` : "Failed";
}
function table(rows) {
  if (!rows.length) return '<div class="empty">No matching projects.</div>';
  return `<div class="gridrow column"><span>Project</span><span>Project type</span><span>Status</span><span>Tests</span><span>Updated</span><span></span></div>` +
    rows.map(p=>`<button class="gridrow row" data-open="${p.id}">
      <span class="title">${projectIcon(p)}<strong>${h(p.name)}</strong></span>
      <span class="type">${icon(p.template,16)}${p.template==="repository"?modeLabel(p):types[p.template]}</span>
      <span>${stage(p)}</span><span>${tests(p)}</span>${time(p.updated)}${icon("next",16)}
    </button>`).join("");
}
function activity(limit) {
  let events = projects.flatMap(p=>p.events.map(e=>({...e,p}))).sort((a,b)=>b.time.localeCompare(a.time));
  if (limit) events = events.slice(0,limit);
  return events.map(e=>`<button class="event" data-open="${e.p.id}">
    <span class="mini ${e.text.includes("passed")?"mint":"blue"}">${icon(e.text.includes("passed")?"check":"activity",16)}</span>
    <span><strong>${h(e.p.name)}</strong> <span>${h(e.text)}</span></span>${time(e.time)}</button>`).join("") || '<div class="empty">No activity yet.</div>';
}
function heading(title, action="") {
  return `<div class="heading"><h1>${title}</h1>${action}</div>`;
}
function panel(title, link, content) {
  return `<section class="panel"><div class="paneltitle"><h2>${title}</h2><a href="#${link}">View all ${icon("arrow",16)}</a></div>${content}</section>`;
}
function overview() {
  const metrics = [["Total projects","layers","blue","all"], ["Build queue","clock","orange","work"],
                   ["In review","review","purple","review"], ["Completed","check","mint","completed"],
                   ["Packaged","releases","blue","released"]];
  return `<section class="hero">
    <div><h1>Software factory</h1><p>Create, extend and maintain software with Codex.</p>
    <div class="actions">${newButton}<a class="button" href="#orchestration">${icon("orchestration")}Orchestration</a></div></div>
    <img alt="" src="/factory.svg">
  </section>
  <section class="metrics">${metrics.map(([label,glyph,color,key])=>
    `<button data-filter="${key}"><span class="tile ${color}">${icon(glyph,22)}</span><span><span>${label}</span><b>${projects.filter(p=>matches(p,key)).length}</b></span></button>`).join("")}</section>
  ${panel("Recent projects","projects",table(projects.slice(0,5)))}
  ${panel("Recent activity","activity",activity(4))}`;
}
function matches(p,key) {
  return key==="all" || (key==="repository" && p.template==="repository") || (key==="work" ? !["review","completed","released"].includes(p.stage) : p.stage===key);
}
function projectList() {
  return heading("Projects",newButton) + `<section class="panel"><div class="filters">
   ${[["all","All projects"],["repository","Repositories"],["work","Build queue"],["review","In review"],["completed","Completed"],["released","Packaged"]].map(([key,name])=>
      `<button data-filter="${key}" aria-pressed="${key===filter}">${name}</button>`).join("")}
   </div>${table(projects.filter(p=>matches(p,filter)))}</section>`;
}
function download(p,r) {
  return `<a class="button" download href="/download/${p.id}/${h(r.name)}">${icon("download")}${h(r.name)}</a>`;
}
function releases() {
  const items = projects.flatMap(p=>p.releases.slice().reverse().map(r=>`<div class="release"><button data-open="${p.id}">${projectIcon(p)}${h(p.name)}</button>${download(p,r)}</div>`));
  return heading("Releases") + `<section class="panel">${items.join("") || `<div class="empty roomy">${icon("releases",34)}
  <h2>No packages yet</h2><p>Approve a web app or Python tool in review to save a versioned ZIP here. For repository changes, open the GitHub diff from Projects.</p>
  <button class="primary" data-filter="review">Review projects ${icon("arrow",16)}</button></div>`}</section>`;
}
function templates() {
  return heading("Templates") + `<div class="cards">${["web","python"].map(t=>
    `<section class="panel card"><span class="tile ${t==="web"?"blue":"purple"}">${icon(t,24)}</span>
      <h2>${types[t]}</h2><p>${t==="web"?"An offline browser app with HTML, CSS and JavaScript. Includes Node tests.":"A command-line tool with argument parsing and tests from Python’s standard library."}</p>
      <button class="button" data-new="${t}">Use template ${icon("arrow",16)}</button>
    </section>`).join("")}</div>
    <section class="panel card repo-start"><span class="tile mint">${icon("repository",24)}</span>
      <div><h2>Existing GitHub repository</h2><p>Add a feature or maintain your codebase on a separate branch. Foundry opens a draft pull request on GitHub after checks and review.</p></div>
      <div class="actions"><button class="button" data-new="extend">Extend ${icon("arrow",16)}</button><button class="button" data-new="maintain">Maintain ${icon("arrow",16)}</button></div>
    </section>`;
}
function guide() {
  return heading("Factory guide",newButton) + `<article class="panel guide">
  <h2>From brief to review</h2>
  <p>Foundry keeps the queue and files in your Codex workspace. You direct the build in a Codex conversation.</p>
  <h3>1. Choose a project</h3><p>Choose <b>Create</b> for a new web app or Python tool. Save a brief to queue the project. For an existing GitHub repository, choose <b>Extend</b> to add a feature or <b>Maintain</b> to address a bug or improve coverage. Copy the generated command into your Codex chat to register the repository. For more work on a registered branch, open <a href="#projects">Projects</a> and select <b>Request changes</b>.</p>
  <p>A connected Codex automation can pick up queued projects and unclaimed active runs. Check the Cloud queue panel in Orchestration for receipts.</p>
  <h3>2. Coordinate the build</h3><p>List separate changes as top-level bullets in a brief or a change request. Each change gets its own Codex worker and private copy. Workers can run in parallel when their files are independent. The full build passes through shared tests and review.</p><p>Open <a href="#orchestration">Orchestration</a>, choose your project and select <b>Set up run</b>. Choose how many tasks can be claimed at once, the time and attempt limits, and the required checks. Select <b>Copy Codex prompt</b> and paste it into this workspace’s Codex chat to start work.</p>
  <h3>3. Track tasks and resume work</h3><p>Select a task to see its dependencies, owner, lease and handoff. A claim reserves a task for a limited time. The dashboard saves progress and activity between chats. It does not launch agents. Paste the prompt into Codex again to continue an unfinished run. Pause to revoke current claims and stop new ones, or retry a blocked run after addressing the reason shown.</p>
  <h3>4. Check the result</h3><p>Open the project to inspect the plan, code, test log and review note. Web apps include a preview. For repositories, check the base commit and working branch. Look for skipped checks, then select <b>Review on GitHub</b> to inspect the draft pull request’s changed files. You can also inspect the local diff.</p>
  <h3>5. Decide what happens next</h3><p>Approve a reviewed web app or Python tool to save a downloadable ZIP. Foundry opens a draft pull request for verified repository changes. Choose <b>Request changes</b> on a draft to send feedback. When you merge the verified commit on GitHub, Foundry marks the change <b>Completed</b>. Closing a PR without merging keeps it out of Completed.</p>
  <p>Keep this single-user workspace private. Only run code you trust. Keep credentials out of briefs, code and test output.</p></article>`;
}

const runLabels = {active:"Active", paused:"Paused", blocked:"Blocked", review:"In review",
  completed:"Completed", released:"Packaged", superseded:"Superseded", waiting:"Waiting", ready:"Ready",
  claimed:"Claimed", done:"Done", expired:"Lease expired"};
const runColors = {active:"building", paused:"queued", blocked:"failed", ready:"queued",
  claimed:"building", done:"verified", completed:"completed", released:"released", review:"review", expired:"failed"};
const runButton = (p,action,label,primary=false) =>
  `<button class="${primary?"primary":"button"}" data-action="${action}" data-id="${p.id}">${label}</button>`;
function badge(state) {
  return `<span class="stage ${runColors[state] || ""}">${h(runLabels[state] || state)}</span>`;
}
function taskState(t) {
  return t.state==="claimed" && t.expires && Date.parse(t.expires)<=Date.now() ? "expired" : t.state;
}
function roleName(t) { return h(roles[t.role]?.name || t.role); }
function taskName(run,id) { return h(run.tasks.find(t=>t.id===id)?.title || id); }
function runMetrics(run) {
  const counts = [
    ["Tasks complete",run.tasks.filter(t=>t.state==="done").length,run.tasks.length],
    ["Leases in use",run.tasks.filter(t=>taskState(t)==="claimed").length,run.settings.parallel],
    ["Attempts used",run.used,run.settings.budget],
  ];
  return `<div class="run-metrics">${counts.map(([label,value,max])=>
    `<div><span>${label}</span><b>${value} / ${max}</b><progress value="${value}" max="${max}" aria-label="${label}"></progress></div>`).join("")}</div>`;
}
function protectedReview(p) {
  const pr = p.pull_request;
  return p.template==="repository" && (p.stage==="completed" || p.run?.state==="completed" ||
    ["closed","merged","diverged"].includes(pr?.state) || (pr?.state==="open" && pr.draft===false));
}
function repositoryReview(p) {
  if (p.template!=="repository" || !["review","completed"].includes(p.stage) || p.error) return {};
  const pr = p.pull_request;
  if (!pr) return {hint:"No GitHub pull request recorded for this review."};
  if (pr.state==="empty") return {hint:"No changes to send to GitHub."};
  if (pr.state==="blocked") return {hint:"Draft pull request blocked. "+h(pr.reason || "Check GitHub access in Codex.")};
  if (pr.state==="pending") return {hint:"Draft pull request pending. The GitHub link will appear here when ready."};

  // Build links from the verified repository and PR number, never from arbitrary metadata.
  const slug = p.repository.slug;
  const url = `https://github.com/${slug}/pull/${pr.number}`;
  if (!["open","closed","merged","diverged"].includes(pr.state) || !p.revision ||
      pr.revision!==p.revision || pr.run!==p.run?.id || pr.branch!==p.repository.branch ||
      (pr.state==="merged")!==(p.stage==="completed") ||
      !p.check?.passed || p.check.revision!==p.revision ||
      !/^[a-zA-Z0-9][a-zA-Z0-9_.-]*\/[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(slug) ||
      !Number.isSafeInteger(pr.number) || pr.number<1 || pr.url!==url) {
    return {hint:"No matching GitHub pull request for this revision. Check the local diff."};
  }
  const status = p.pr_status;
  const checked = Date.parse(status?.checked_at);
  const freshness = status?.error ? ` <span class="sync-error">Last known status. ${h(status.error)}</span>` :
    Number.isFinite(checked) ? ` <span class="pr-checked">Checked ${time(new Date(checked).toISOString())}</span>` : "";
  const name = `PR #${pr.number}`;
  if (pr.state==="diverged") {
    const remote = ({open:"is open",closed:"closed",merged:"merged"})[pr.remote_state] || "changed";
    return {hint:`${name} ${h(remote)} with a different commit on GitHub. The local checks apply only to the local diff. Start a new project for follow-up work.${freshness}`};
  }
  const merged = Date.parse(pr.merged_at);
  const date = Number.isFinite(merged) ? " on "+h(new Date(merged).toLocaleDateString()) : "";
  const commit = /^[0-9a-f]{40}$/.test(pr.merge_commit_sha) ? ` (<code>${h(pr.merge_commit_sha.slice(0,10))}</code>)` : "";
  const summary = pr.state==="merged" ? `${name} merged${date}${commit}. Start a new project for follow-up work.` :
    pr.state==="closed" ? `${name} closed without merging. Reopen it on GitHub or start a new project.` :
    pr.draft ? `${name} is a draft. Request changes here or mark it ready on GitHub.` :
    `${name} is ready for review. To request more changes here, convert it to a draft on GitHub.`;
  const label = pr.state==="open" ? "Review on GitHub" : "View diff on GitHub";
  return {
    action:`<a class="primary" href="${url}/files" target="_blank" rel="noopener noreferrer">${icon("repository",16)}${label}</a>`,
    hint:summary+freshness
  };
}
function runSummary(p,run,archived) {
  const complete = ["review","completed","released"].includes(p.stage);
  const open = `<button class="button" data-open="${p.id}">Project details ${icon("next",15)}</button>`;
  let actions = "", hint = "";
  if (archived) {
    actions = `<a class="button" href="#orchestration/${p.id}">Back to current project</a>`;
    hint = "You’re viewing a saved run. Its tasks, handoffs and activity are read-only.";
  } else if (complete || ["review","completed","released"].includes(run?.state)) {
    const review = repositoryReview(p);
    actions = review.action ? review.action + open :
      `<button class="primary" data-open="${p.id}">${p.stage==="review"?"Review project":"Open project"} ${icon("arrow",16)}</button>`;
    hint = p.stage==="changed" && protectedReview(p) ? "The local source changed. Start a new project for follow-up work." :
      p.stage==="changed" ? "Source files changed. Request changes in the project to start another run." :
      review.hint || (p.stage==="completed" ? "This change is complete. Start a new project for follow-up work." :
        `This ${run?"run":"project"} is ${p.stage==="review"?"ready for your review":"packaged"}. Request changes in the project to start another run.`);
  } else if (!run) {
    actions = `${open}${runButton(p,"init",icon("orchestration")+"Set up run",true)}`;
    hint = "A cloud check can pick up this brief. Set up a run to customize the limits or pause work before the next check.";
  } else {
    if (run.state==="active") actions = runButton(p,"pause",icon("pause",16)+"Pause");
    if (run.state==="paused") actions = runButton(p,"resume","Resume run",true);
    if (run.state==="blocked") actions = runButton(p,"retry","Retry run",true);
    actions += `<button class="${run.state==="active"?"primary":"button"}" data-run-copy="${p.id}">${icon("copy",16)}Copy Codex prompt</button>`;
    hint = run.state==="paused" ? "Resume the run before sending the prompt to Codex." :
      run.state==="blocked" ? "Resolve the blocker and retry the run before continuing in Codex." :
      "An active run is eligible for cloud checks. To continue manually, use the prompt in Codex. A claim reserves work until it expires.";
  }
  return `<section class="panel run-summary">
    <div class="run-main">
      <div class="run-line"><button class="title" data-open="${p.id}" title="Project details">${projectIcon(p)}<strong>${h(p.name)}</strong>${icon("next",15)}</button>
        ${!run || (!archived && complete) ? stage(p) : badge(run.state)}<div class="actions">${actions}</div></div>
      ${run?.reason?`<p class="run-reason">${h(run.reason)}</p>`:""}
      ${p.repository && !archived ? `<p class="branch-line">${icon("repository",15)} <strong>${modeLabel(p)}</strong> · ${h(p.repository.slug)} · ${h(p.repository.branch)}</p>` : ""}
      <p>${hint}</p>
    </div>${run?runMetrics(run):""}
  </section>`;
}
// Lay out each task one column beyond its last prerequisite. The same graph
// flows top-to-bottom in narrower workspaces.
function taskGraph(run,active) {
  const tasks = new Map(run.tasks.map(t=>[t.id,t]));
  const depths = new Map();
  function depth(t) {
    if (!depths.has(t.id)) depths.set(t.id,t.needs.length ? 1+Math.max(...t.needs.map(id=>depth(tasks.get(id)))) : 0);
    return depths.get(t.id);
  }
  const columns = [];
  for (const task of run.tasks) (columns[depth(task)] ??= []).push(task);
  return `<div class="graph${columns.length>4?" sequential":""}">
    <svg aria-hidden="true" class="edges"></svg>
    ${columns.map(lane=>`<div class="lane${lane.length>2?" split-lane":""}">${lane.map(t=>
      `<button class="task" data-task="${h(t.id)}" aria-pressed="${active.id===t.id}">
        ${badge(taskState(t))}<strong>${h(t.title)}</strong>
        <span>${roleName(t)}</span>
      </button>`).join("")}</div>`).join("")}
    </div>`;
}
function drawGraph() {
  const graph = $(".graph");
  if (!graph || !viewedRun) return;
  const vertical = getComputedStyle(graph).flexDirection==="column";
  const bounds = graph.getBoundingClientRect();
  const boxes = new Map([...graph.querySelectorAll("[data-task]")].map(el=>[el.dataset.task,el.getBoundingClientRect()]));
  const split = new Set([...graph.querySelectorAll(".split-lane [data-task]")].map(el=>el.dataset.task));
  $(".edges").innerHTML = viewedRun.tasks.flatMap(t=>t.needs.map(id=>{
    const from = boxes.get(id), to = boxes.get(t.id);
    const x = (vertical?from.left+from.width/2:from.right)-bounds.left;
    const y = (vertical?from.bottom:from.top+from.height/2)-bounds.top;
    const endX = (vertical?to.left+to.width/2:to.left)-bounds.left;
    const endY = (vertical?to.top:to.top+to.height/2)-bounds.top;
    const midX = (x+endX)/2, midY = (y+endY)/2;
    let line = vertical?`V${midY} H${endX} V${endY}`:`H${midX} V${endY} H${endX}`;
    let arrow = vertical?"m-4-5 4 5 4-5":"m-5-4 5 4-5 4";
    // On phones, route edges around a stack of specialists instead of through it.
    if (vertical && split.has(t.id)) {
      const left = to.left-bounds.left;
      line = `v12 H${left/2} V${endY+to.height/2} H${left}`;
      arrow = "m-5-4 5 4-5 4";
    } else if (vertical && split.has(id)) {
      const right = from.right-bounds.left;
      line = `M${right} ${y-from.height/2} H${(bounds.width+right)/2} V${endY-12} H${endX} V${endY}`;
    }
    const done = viewedRun.tasks.find(n=>n.id===id).state==="done";
    return `<path class="${done?"complete":""}" d="M${x} ${y} ${line} ${arrow}"/>`;
  })).join("");
}
const graphSize = new ResizeObserver(drawGraph);
function taskInfo(run,t) {
  const needs = t.needs.map(id=>taskName(run,id)).join(", ");
  const lease = t.expires ? `<div>Lease ${taskState(t)==="expired"?"expired":"expires"}<strong>${h(new Date(t.expires).toLocaleString())}</strong></div>` : "";
  return `<div class="task-facts">
    <div>Owner<strong>${h(t.owner || "Unassigned")}</strong></div>${lease}
    <div>Attempts<strong>${t.attempts} / ${run.settings.attempts}</strong></div>
    <div>Depends on<strong>${needs || "No prerequisites"}</strong></div></div>
    ${t.change?`<h3>Assigned change</h3><p>${h(t.change.summary)}</p>
      ${t.change.paths?`<p><b>Files</b> · ${t.change.paths.map(h).join(", ")}</p>`:""}
      ${t.agent?`<p><b>Codex agent</b> · ${h(t.agent)}</p>`:""}`:""}
    <h3>${h(t.title)} handoff</h3><p>${h(t.note || "No handoff recorded yet.")}</p>`;
}
function registry(run) {
  return `<section class="panel"><div class="paneltitle"><h2>Agent registry</h2></div>
    ${Object.entries(roles).map(([key,role])=>{
      const tasks = run?.tasks.filter(t=>t.role===key) || [];
      return `<div class="role-row">
        <span class="mini blue">${icon(({architect:"layers",developer:"code",qa:"check",runner:"python",frontend:"web",database:"layers",reviewer:"review",security:"shield"})[key]||"orchestration",16)}</span>
        <div><strong>${h(role.name)}</strong><p>${h(role.responsibility)}</p></div>
        ${run?`<div class="role-state">${tasks.map(t=>`${badge(taskState(t))}<small>${h(t.owner || "Unassigned")}</small>`).join("") || "Not in this run"}</div>`:""}
      </div>`;
    }).join("")}</section>`;
}
function workflow(run) {
  const active = run.tasks.find(t=>t.id===chosenTask) || run.tasks.find(t=>["blocked","claimed","ready"].includes(t.state)) || run.tasks.at(-1);
  return `<section class="panel flow">
    <div class="paneltitle"><h2>Task dependencies</h2>
      <button class="button" data-settings>${icon("settings",16)}Run settings</button></div>
      ${taskGraph(run,active)}
      <div id="task-info" aria-live="polite">${taskInfo(run,active)}</div>
    </section>
    <div class="run-lower">${registry(run)}
    <section class="panel"><div class="paneltitle"><h2>Run activity</h2><span class="run-count">${run.events.length} ${run.events.length===1?"event":"events"}</span></div>
      <div class="run-log">${run.events.slice().reverse().map(e=>`<div class="run-event">
        <span class="mini blue">${icon("activity",15)}</span>
        <div><strong>${e.task?taskName(run,e.task):"Run"}</strong><p>${h(e.text)}</p></div>${time(e.time)}
      </div>`).join("") || '<div class="empty">No events recorded yet.</div>'}</div>
    </section></div>`;
}
function queueStatus() {
  const stamp = value=>h(new Date(value).toLocaleString());
  const label = cloud.checked ? "Checked "+stamp(cloud.checked) : "No check recorded";
  const current = cloud.current;
  const reservation = current ? (Date.parse(current.expires)>Date.now()?"Reserved for ":"Reservation expired for ")+h(current.project) : "";
  const rows = (cloud.recent||[]).slice(0,5).map(r=>
    `<div class="log"><strong>${h(r.project)}</strong><span>${h(stages[r.stage]||r.outcome)}</span>${time(r.time)}</div>`).join("");
  return `<section class="panel queue-status">
    <div class="paneltitle"><h2>Cloud queue</h2><span>${label}</span></div>
    <div class="queue-log">${reservation?`<p>${reservation}</p>`:""}${rows}
    <p>These records come from the queue in this workspace. Check Scheduled in Codex for the automation’s status.</p></div></section>`;
}
function orchestration() {
  const [,id,archive] = location.hash.split("/");
  const p = projects.find(p=>p.id===id) || projects.find(p=>p.id===flowProject) ||
    projects.find(p=>p.run?.state==="active") || projects.find(p=>p.run) || projects.find(p=>p.stage==="queued") || projects[0];
  if (!p) return heading("Orchestration") + `<section class="panel roomy empty">
    ${icon("orchestration",34)}<h2>Create your first project</h2>
    <p>Save a brief to set up tasks and coordinate Codex agents.</p>${newButton}</section>`+registry();
  const history = p.history || [];
  const archived = history.find(r=>encodeURIComponent(r.id)===archive);
  const run = archived || p.run;
  if (p.id!==flowProject || run?.id!==viewedRun?.id) chosenTask = null;
  flowProject = p.id;
  viewedRun = run;
  const choices = `<div class="run-select">
    <select id="project-select" aria-label="Project">${projects.map(item=>
      `<option value="${item.id}" ${item.id===p.id?"selected":""}>${h(item.name)}</option>`).join("")}</select>
    ${history.length?`<select id="run-select" aria-label="Run history">
      <option value="">${p.run?"Current run":"Current project"}</option>
      ${history.slice().reverse().map(r=>`<option value="${h(encodeURIComponent(r.id))}" ${r===archived?"selected":""}>${h(r.id)} · ${h(runLabels[r.state]||r.state)}</option>`).join("")}
    </select>`:""}</div>`;
  return `<div class="run-heading">${heading("Orchestration",choices)}</div>` +
    runSummary(p,run,archived) + queueStatus() + (run?workflow(run):registry());
}
const limits = [
  ["parallel","Parallel leases",1,3],["minutes","Lease duration (min)",1,120],
  ["attempts","Attempts per task",1,8],["budget","Total attempt budget",5,64],
  ["min_tests","Minimum passing tests",1,100],
];
function runDialog(p,action) {
  const settings = action==="settings"?viewedRun.settings:p.run?.settings || defaults;
  const title = {init:"Set up run",pause:"Pause run",resume:"Resume run",retry:"Retry run",settings:"Run settings"}[action];
  if (action==="settings") {
    show(title,`<p>${h(viewedRun.id)}</p>${limits.map(([key,label])=>
      `<div class="log">${label}<strong>${settings[key]}</strong></div>`).join("")}
      <div class="log">Security review<strong>${settings.security?"Required":"Off"}</strong></div>
      <p>Security review is fixed at setup. Other limits can be adjusted when you resume or retry.</p>`);
    return;
  }
  selected = p;
  const fields = limits.map(([key,label,min,max])=>
    `<label>${label}<input type="number" name="${key}" min="${min}" max="${max}" required value="${settings[key]}"></label>`).join("");
  const security = action==="init" ? `<label class="security"><input name="security" type="checkbox" ${settings.security?"checked":""}>Require security review</label>` :
    `<p>Security review ${settings.security?"required":"off"}</p>`;
  show(title,`<form id="run-form" data-action="${action}">
    <p>${h(p.name)}</p>
    ${action==="pause"?"<p>Pausing revokes active leases and stops new claims. Unfinished tasks will need new claims when you resume. Completed handoffs stay saved.</p>":
    `<div class="settings-grid">${fields}${security}</div>
    <p>The budget counts task attempts. Each claim reserves a task until its lease expires. Continue in Codex to perform the work.</p>`}
    <div class="actions right"><button class="button" type="button" data-close>Cancel</button>
      <button class="primary">${title}</button></div></form>`);
}
async function saveRun(form,button) {
  const action = form.dataset.action;
  const body = {id:selected.id,version:selected.version,action};
  if (action!=="pause") {
    body.settings = Object.fromEntries(limits.map(([key])=>[key,Number(form.elements[key].value)]));
    body.settings.security = action==="init"?form.elements.security.checked:selected.run.settings.security;
  }
  button.disabled = true;
  try {
    await request("/api/run",body);
    if (dialog.contains(form)) dialog.close();
    await refresh(true);
    notice(action==="pause"?"Run paused.":"Run saved. Copy the prompt to continue in Codex.");
  } catch(err) { fail(err); }
  finally { button.disabled = false; }
}
document.addEventListener("change",event=>{
  const el = event.target;
  if (el.id==="project-select") location.hash="orchestration/"+el.value;
  if (el.id==="run-select") location.hash="orchestration/"+flowProject+(el.value?"/"+el.value:"");
});

function render() {
  const hash = location.hash.slice(1);
  page = hash.startsWith("orchestration/") ? "orchestration" : Object.hasOwn(nav,hash) ? hash : "overview";
  document.title = nav[page]+" · Foundry";
  $("#page").textContent = nav[page];
  $("#navigation").innerHTML = Object.entries(nav).map(([key,label])=>
    (key==="overview"?'<h4>Workspace</h4>':key==="templates"?'<h4>Resources</h4>':"")+
    `<a href="#${key}" ${page===key?'aria-current="page"':""}>${icon(key,19)}${label}${key==="projects"?`<small>${projects.length}</small>`:""}</a>`).join("");
  graphSize.disconnect();
  main.innerHTML = ({overview,orchestration,projects:projectList,activity:()=>heading("Activity")+'<section class="panel">'+activity()+'</section>',releases,templates,guide})[page]();
  if ($('.graph')) graphSize.observe($('.graph'));
}
function show(title, content, style="") {
  dialog.className = style;
  dialog.innerHTML = `<div class="dialoghead"><h2 id="dialogTitle">${title}</h2><button class="icon" aria-label="Close" data-close>${icon("close",21)}</button></div>
    <div class="inside">${content}<p id="error" role="alert"></p></div>`;
  // The rest of the page is inert while a dialog is open.
  dialog.querySelector(".inside").prepend($("#workspace > .reconnect").cloneNode(true));
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  dialog.querySelector("input:not([type=radio]), textarea, button[data-close]")?.focus();
}
function newProject(type) {
  const mode = type==="extend" || type==="maintain" ? type : "create";
  show("New project", String.raw`
    <fieldset><legend>Mode</legend><div class="choices modes">${Object.entries(modes).map(([key,label])=>
      `<label><input type="radio" name="mode" value="${key}" ${mode===key?"checked":""}>${label}</label>`).join("")}</div></fieldset>
    <form id="create">
    <label>Project name<input name="name" placeholder="e.g. Meeting cost calculator" required maxlength="72"></label>
    <fieldset id="template-options"><legend>Template</legend><div class="choices">${["web","python"].map(key=>
      `<label><input type="radio" name="template" value="${key}" ${(type==="python"?"python":"web")===key?"checked":""}>${icon(key,19)}${types[key]}</label>`).join("")}</div></fieldset>
    <fieldset id="repo-options" hidden disabled>
      <label>GitHub repository<input name="repo" placeholder="owner/repository" pattern="[a-zA-Z0-9][a-zA-Z0-9\x2D]*/[a-zA-Z0-9_.\x2D]+" title="Enter the owner and repository separated by a slash" required maxlength="150" spellcheck="false"></label>
      <div class="repo-fields">
        <label>New project ID<input name="key" placeholder="diary-export" pattern="[a-z0-9]+(\x2D[a-z0-9]+)*" title="Use lowercase letters, digits and single hyphens." required maxlength="64" spellcheck="false"></label>
        <label>Check profile<select name="profile"><option value="node">Node.js</option><option value="voiceos">VoiceOS</option></select></label>
      </div>
      <label class="split-option"><input name="split" type="checkbox">Assign frontend and database tasks to separate agents</label>
    </fieldset>
    <label>Project brief<textarea required name="brief" maxlength="6000" rows="4"></textarea></label>
    <small>For separate agents, list each change on a new line starting with a dash and a space.</small>
    <p id="create-hint"></p>
    <div class="actions right"><button class="button" type="button" data-close>Cancel</button><button class="primary" id="create-next"></button></div>
    </form>
    <div class="handoff" id="repo-command" hidden><b>Register from Codex</b>
      <p>Ask Codex to run this in the Foundry directory. The dashboard only prepares the command.</p>
      <code id="prompt"></code><div class="actions right"><button class="button" data-copy-command>${icon("copy",16)}Copy command</button></div>
    </div>`);
  const form = $("#create");
  function updateMode() {
    const mode = dialog.querySelector('[name="mode"]:checked').value;
    const repo = mode!=="create";
    for (const [selector, hide] of [["#repo-options",!repo],["#template-options",repo]]) {
      const group = $(selector);
      group.hidden = group.disabled = hide;
    }
    form.elements.name.placeholder = repo ? "e.g. Workshop diary export" : "e.g. Meeting cost calculator";
    form.elements.brief.placeholder = {
      create:"Who will use it? What should it do? Include examples or acceptance criteria.",
      extend:"Describe the feature, the affected users and how to check the new behavior.",
      maintain:"Describe the issue, reproduction steps and expected behavior."
    }[mode];
    $("#create-hint").textContent = repo
      ? "Use a new ID for a separate branch. To continue a registered branch, open its project and request changes."
      : "A scheduled Codex run can pick up this brief. You’ll also get a prompt to start it in chat.";
    $("#create-next").innerHTML = (repo?"Prepare command":"Create project")+" "+icon("arrow",16);
  }
  for (const radio of dialog.querySelectorAll('[name="mode"]')) radio.onchange = updateMode;
  dialog.querySelector(".modes").oninput = form.oninput = ()=>{
    $("#repo-command").hidden = true;
    $("#error").textContent = "";
  };
  updateMode();
  form.elements.name.focus();
}
function prepareCommand({name,repo,key,profile,brief,split}) {
  if (projects.some(p=>p.id===key)) return fail(Error("This project ID is already in use. Choose a new ID or request changes in the existing project."));
  if (!name.trim() || !brief.trim() || name.trim().startsWith("-")) return fail(Error("Enter a project name beginning with text and a nonempty brief."));
  // This is inert text for the user, never submitted to the dashboard server.
  const quote = text=>"'"+text.trim().replaceAll("'","'\\''")+"'";
  const mode = dialog.querySelector('[name="mode"]:checked').value;
  $("#prompt").textContent = `python3 -B repository.py add ${quote(name)} --id ${quote(key)} --repo ${quote(repo)} --mode ${quote(mode)} --profile ${quote(profile)}${split?" --split":""} --brief=${quote(brief)}`;
  $("#repo-command").hidden = false;
  const copy = $("[data-copy-command]");
  copy.innerHTML = icon("copy",16)+"Copy command";
  copy.focus();
}
function repositoryDetails(p, hint) {
  const repo = p.repository;
  const changes = repo.changes || [];
  const checks = p.check?.steps || [];
  const skipped = p.check?.skipped || [];
  const changeList = changes.map(change=>{
    const path = h(change.path);
    const status = `<span class="change-status">${h(change.status)}</span>`;
    return p.files.includes(change.path)
      ? `<button class="file" data-file="${path}">${status}${path}${icon("next",16)}</button>`
      : `<div class="file">${status}${path}</div>`;
  }).join("");
  return `<section class="repo-facts">
    <strong>${icon("repository",17)}${h(repo.slug)}</strong>
    <dl><div><dt>Base</dt><dd>${h(repo.base)} · <code title="${h(repo.commit)}">${h(repo.commit?.slice(0,10))}</code></dd></div>
        <div><dt>Branch</dt><dd>${h(repo.branch)}</dd></div>
        <div><dt>Checks</dt><dd>${h(repo.profile)}</dd></div></dl>
    ${hint?`<p role="status">${hint}</p>`:""}
    ${p.stage==="changed" ? `<p>Files have changed. ${protectedReview(p)?"Start a new project for follow-up work.":"Request changes to verify the current revision."}</p>` : ""}
    ${p.error ? "" : changes.length ? `<details><summary>Changed files · ${changes.length}</summary>${changeList}</details>` : "<p>No changes against the base commit.</p>"}
  </section>
  ${checks.length || skipped.length ? `<h3>${p.stage==="changed"?"Previous verification":"Verification"}</h3>
    ${checks.map(step=>`<div class="log repo-step"><span>${h(step.name)}</span><strong>${h(step.status)}</strong></div>`).join("")}
    ${skipped.length?`<div class="repo-skips"><b>Skipped</b><ul>${skipped.map(name=>`<li>${h(name)}</li>`).join("")}</ul></div>`:""}`:""}`;
}
function renderPatch(text) {
  const patch = $("#patch");
  if (!text.trim()) {
    patch.textContent = "No changes against the base commit.";
    return;
  }
  // Treat every line of the patch as untrusted text.
  const lines = text.split("\n");
  if (lines.length>10000) {
    patch.textContent = text;
    return;
  }
  patch.innerHTML = lines.map(line=>{
    const style = /^(diff --git |@@|--- |\+\+\+ )/.test(line) ? "header" :
      line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : "";
    return `<span class="${style}">${h(line)}</span>`;
  }).join("\n");
}
async function openSource(path) {
  const p = selected, dialogTitle = $("#dialogTitle");
  const url = path===undefined ? "/api/diff/"+p.id : "/source/"+p.id+"/"+path.split("/").map(encodeURIComponent).join("/");
  const file = await request(url);
  if (!dialog.open || selected?.id!==p.id || $("#dialogTitle")!==dialogTitle) return;
  if (!file.revision || file.revision!==p.revision) throw Error("Source changed. Reopen the project to review it.");
  if (path!==undefined) return show(h(path),`<pre>${h(file.text)}</pre>${back}`,"wide");
  const repo = p.repository;
  show(`${icon("diff")}${h(p.name)} · Diff`,`<p class="patch-base">${h(repo.base)} · ${h(repo.commit.slice(0,10))} → ${h(repo.branch)}</p><pre id="patch"></pre>${back}`,"wide");
  renderPatch(file.text);
}
function details(p) {
  selected = p;
  const ready = p.stage==="review", done = p.stage==="released", completed = p.stage==="completed";
  const repo = p.template==="repository";
  const github = repositoryReview(p);
  const action = repo && (ready || protectedReview(p)) ? github.action || "" : ready ? `<button class="primary" data-approve>${icon("releases")}Approve &amp; package</button>` :
    done ? download(p,p.releases.at(-1)) : `<button class="primary" data-copy>${icon("copy")}Copy Codex prompt</button>`;
  const diff = repo && !p.error ? `<button class="${(ready||completed) && !github.action?"primary":"button"}" data-diff>${icon("diff")}${ready||completed?"Local diff":"View diff"}</button>` : "";
  const preview = (ready||done) && p.template==="web" ? `<button class="button" data-preview>${icon("eye")}Preview app</button>` : "";
  const handoff = ready || done || protectedReview(p) ? "" : `<div class="handoff"><b>Build in Codex</b>
      <p>Use this prompt to build manually in Codex. Scheduled runs can also pick up eligible work.</p>
      <code id="prompt">${h(p.prompt)}</code></div>`;
  const review = ready||done||completed ? `<h3>Review note</h3><p>${h(p.review)}</p>` : "";
  const log = p.check ? `<details><summary>Test log · ${tests(p)}</summary><pre>${h(p.check.log)}</pre></details>` : "";
  show(`${projectIcon(p)}${h(p.name)}`, `<div class="meta">${stage(p)}<span class="type">${icon(p.template,16)}${types[p.template]}${repo?" · "+modeLabel(p):""}</span><span>${tests(p)}</span></div>
    <div class="actions">${action}${diff}${preview}<a class="button" href="#orchestration/${p.id}">${icon("orchestration",16)}Orchestration</a>${protectedReview(p)?"":'<button class="button" data-revise>Request changes</button>'}</div>
    ${p.error?`<p class="problem">${h(p.error)}</p>`:""}
    ${p.repository?repositoryDetails(p, github.hint):""}${handoff}<h3>Project brief</h3><p>${h(p.brief)}</p>
    ${p.feedback.length?'<h3>Change requests</h3>'+p.feedback.map(n=>`<p>${h(n)}</p>`).join(""):""}
    ${p.plan?`<h3>Implementation plan</h3><p>${h(p.plan)}</p>`:""}${review}
    ${log}
    <details><summary>Source files · ${p.files.length}</summary>
    ${p.files.map(name=>`<button class="file" data-file="${h(name)}">${icon("code",16)}${h(name)}${icon("next",16)}</button>`).join("")}</details>
    <details><summary>Activity · ${p.events.length}</summary>${p.events.slice().reverse().map(e=>`<div class="log">${h(e.text)}${time(e.time)}</div>`).join("")}</details>
    <small>${repo?h(p.repository?.workdir||""):"projects/"+p.id+"/app/"}</small>`,"detail");
}
const back = '<button type="button" class="button" data-back>Back to project</button>';
function search() {
  show("Search projects", '<input type="search" id="query" placeholder="Find a project or repository" aria-label="Search projects"><div id="results"></div>');
  const q = $("#query");
  q.oninput = () => {
    const term = q.value.trim().toLowerCase();
    const rows = projects.filter(p=>[p.name,p.brief,p.id,p.repository?.slug,p.repository?.branch].join(" ").toLowerCase().includes(term));
    $("#results").innerHTML = rows.map(p=>`<button data-open="${p.id}" class="result">${projectIcon(p)}<strong>${h(p.name)}</strong>${stage(p)}</button>`).join("") || '<p>No matching projects.</p>';
  };
  q.oninput();
  q.focus();
}
function fail(error) {
  if (dialog.open && $("#error")) $("#error").textContent = error.message;
  else notice(error.message);
}
async function save(path,body,button) {
  button.disabled = true;
  try {
    const {id} = await request(path,body);
    if (!await refresh(true)) {
      if (dialog.contains(button)) dialog.close();
      notice("Saved. Reconnect to see the updated project.");
      return;
    }
    if (!dialog.contains(button)) return;
    const p = projects.find(p=>p.id===id);
    if (!p) throw Error("Refresh to see the project.");
    details(p);
  } catch(err) { fail(err); }
  finally { button.disabled = false; }
}
function toggleMenu() {
  document.body.classList.toggle(matchMedia("(max-width: 840px)").matches ? "menuopen" : "collapsed");
}
document.addEventListener("click", async event=>{
  const el = event.target.closest("a,button");
  if (!el) return;
  const d = el.dataset;
  try {
    if (el.matches("a[href^='#']")) {
      if (dialog.open) dialog.close();
      if (el.hash==="#projects") { filter="all"; if(page==="projects") render(); }
      document.body.classList.remove("menuopen");
    }
    if (el.id==="menu" || el.id==="scrim") toggleMenu();
    if (el.id==="search") search();
    if ("new" in d) newProject(d.new);
    if ("open" in d) details(projects.find(p=>p.id===d.open));
    if ("filter" in d) {
      filter=d.filter;
      if (page==="projects") render();
      else location.hash="projects";
    }
    if ("close" in d) dialog.close();
    if ("back" in d) details(projects.find(p=>p.id===selected.id));
    if ("revise" in d) {
      show("Request changes", `<form id="revise"><label>Changes for ${h(selected.name)}<textarea name="note" rows="5" required maxlength="6000" placeholder="What should Codex change or fix?"></textarea></label>
        <small>Start each change with a dash and a space on a new line to assign separate agents.</small>
        <p>${selected.run?"This archives the run and revokes active claims. ":""}The project returns to the build queue. ${selected.repository?"Work continues on "+h(selected.repository.branch)+".":"Existing packages stay available."}</p>
        <div class="actions right">${back}<button class="primary">Save request</button></div></form>`);
      dialog.querySelector("textarea").focus();
    }
    if ("approve" in d && selected.template!=="repository") show("Approve this version?",`<p>Save a ZIP of the tested source files for <b>${h(selected.name)}</b> in Releases. Nothing is published.</p><div class="actions right">${back}<button class="primary" data-confirm>Approve &amp; package</button></div>`);
    if ("confirm" in d && selected.template!=="repository") await save("/api/approve",{id:selected.id,version:selected.version},el);
    if ("preview" in d) show(`Preview · ${h(selected.name)}`,`<iframe sandbox="allow-scripts allow-modals allow-forms" src="/preview/${selected.id}/index.html" title="Web app preview"></iframe>${back}`,"wide");
    if ("file" in d) await openSource(d.file);
    if ("diff" in d) await openSource();
    if ("action" in d) runDialog(projects.find(p=>p.id===d.id),d.action);
    if ("settings" in d) runDialog(null,"settings");
    if ("task" in d) {
      chosenTask = d.task;
      for (const task of main.querySelectorAll("[data-task]")) task.setAttribute("aria-pressed",task===el);
      const info = $("#task-info");
      info.innerHTML = taskInfo(viewedRun,viewedRun.tasks.find(t=>t.id===chosenTask));
      if (info.getBoundingClientRect().top>innerHeight-60) info.scrollIntoView({block:"nearest"});
    }
    if ("runCopy" in d) {
      const p = projects.find(p=>p.id===d.runCopy);
      try {
        await navigator.clipboard.writeText(p.prompt);
        notice("Prompt copied. Paste it into Codex to continue.");
      } catch {
        selected = p;
        show("Copy Codex prompt",`<code id="prompt">${h(p.prompt)}</code><div class="actions right"><button class="primary" data-copy>Copy Codex prompt</button></div>`);
      }
    }
    if ("copy" in d || "copyCommand" in d) {
      const copied = "copyCommand" in d ? "Command copied" : "Prompt copied";
      try {
        await navigator.clipboard.writeText($("#prompt").textContent);
        el.textContent=copied;
      } catch {
        const range = document.createRange();
        range.selectNodeContents($("#prompt"));
        getSelection().removeAllRanges();
        getSelection().addRange(range);
        el.textContent = document.execCommand("copy") ? copied : "Press Ctrl/Cmd + C";
      }
    }
  } catch(err) { fail(err); }
});
dialog.addEventListener("submit",event=>{
  event.preventDefault();
  if (event.target.id==="run-form") return saveRun(event.target,event.submitter);
  const body = Object.fromEntries(new FormData(event.target));
  if (event.target.id==="create" && !$("#repo-options").disabled) prepareCommand(body);
  else if (event.target.id==="create") save("/api/new",body,event.submitter);
  else save("/api/revise",{...body,id:selected.id,version:selected.version},event.submitter);
});
dialog.addEventListener("close",()=>dialog.replaceChildren());
dialog.addEventListener("click",e=>{
  if (e.target===dialog) {
    const r=dialog.getBoundingClientRect();
    if (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom) dialog.close();
  }
});
document.addEventListener("keydown",event=>{
  if (event.key==="Escape") document.body.classList.remove("menuopen");
  if (!dialog.open && (event.key==="/" || ((event.ctrlKey||event.metaKey) && event.key==="k"))) {
    event.preventDefault();
    search();
  }
});
$("#menu").innerHTML=icon("menu",19);
$("#help").innerHTML=icon("help",20);
$("#search").innerHTML=icon("search",16)+'<span>Search projects</span><kbd>/</kbd>';
$("#search").setAttribute("aria-label","Search projects");
window.addEventListener("hashchange",()=>{ dialog.close(); render(); window.scrollTo(0,0); });
document.addEventListener("click", e=>{ if (e.target.closest("[data-reconnect]")) wake(); });
document.addEventListener("visibilitychange", wake);
window.addEventListener("focus", wake);
window.addEventListener("pageshow", e=>{ if (e.persisted) wake(); });
window.addEventListener("online", wake);
window.addEventListener("offline", ()=>connection(++requestId, "offline"));
refresh(true);

