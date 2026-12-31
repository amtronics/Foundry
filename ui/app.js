"use strict";
const $ = q => document.querySelector(q);
const main = $("#main"), dialog = $("#dialog");
let projects = [], token = "", filter = "all", selected, page, toastTimer;
let cloud = {}, roles = {}, defaults = {}, flowProject, viewedRun, chosenTask, runSnapshot;
let boards = [], worker = {}, imports = [];
let projectQuery = "", renderedHash, navigationMarkup;
const stages = {idle:"Ready", queued:"Queued", building:"Building", failed:"Tests failed", verified:"Verified",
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
  logout:'M10 4H4v16h6M9 12h12m-5-5 5 5-5 5',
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
const nav = {overview:"Overview", projects:"Projects", activity:"Activity", orchestration:"Orchestration", releases:"Releases", templates:"Templates", guide:"Factory guide"};
const pageTitles = {...nav, project:"Project"};
const newButton = `<button class="primary" data-new="">${icon("plus")}New project</button>`;
function ago(iso) {
  const seconds = Math.max(0, (Date.now() - Date.parse(iso))/1000);
  return seconds < 60 ? "Just now" : seconds < 3600 ? Math.floor(seconds/60)+"m ago" :
         seconds < 86400 ? Math.floor(seconds/3600)+"h ago" : new Date(iso).toLocaleDateString(undefined, {month:"short",day:"numeric"});
}
const time = iso => `<time datetime="${h(iso)}" title="${h(new Date(iso).toLocaleString())}">${ago(iso)}</time>`;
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
    worker = data.worker || {};
    imports = data.imports || [];
    boards = projectBoards(data);
    // Worker leases can change between snapshots of the same project.
    const runs = JSON.stringify([cloud,worker,imports,boards.map(p=>[p.tasks,p.run?.state,p.run?.tasks.map(taskState),p.pull_request,p.pr_status,p.repository?.check_profile])]);
    const changed = !token || runs!==runSnapshot || data.projects.map(p=>p.version).join() !== projects.map(p=>p.version).join();
    runSnapshot = runs;
    projects = data.projects;
    token = data.token;
    $("#folder").textContent = `${boards.length} project${boards.length===1?"":"s"}`;
    $("#folder").title = data.root || "";
    if (force || changed) {
      const openingBoard=!$("#task-detail");
      render();
      if(openingBoard && page==="project" && !dialog.open) focusBoard();
      const latest = projects.find(p=>p.id===selected?.id);
      if (dialog.open && dialog.matches(".detail") && latest && (latest.version!==selected.version ||
          JSON.stringify(latest.pull_request)!==JSON.stringify(selected.pull_request) ||
          JSON.stringify(latest.pr_status)!==JSON.stringify(selected.pr_status))) {
        const restore=rememberView(dialog);
        details(latest);
        restore();
      }
    }
    if (dialog.open && $("#import-project")?.dataset.job) updateImport($("#import-project"));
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
  if (sourceOnly(p)) return '<span class="stage queued">Source only</span>';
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
const taskModes = {maintain:"Maintain", extend:"Extend", verify:"Verify only"};
const activeTask = t=>["queued","running","paused"].includes(t.status);
const workOrder = {running:0, paused:1, queued:2};
const queuedTasks = p=>(p.tasks||[]).filter(activeTask).sort((a,b)=>
  workOrder[a.status]-workOrder[b.status] || Date.parse(a.created)-Date.parse(b.created));
const taskTitle = t=>h(t.title||"Untitled task");
const taskMode = t=>Object.hasOwn(taskModes,t.mode)?taskModes[t.mode]:t.mode==="create"?"Create":"Task";
const taskTime = value=>Number.isFinite(Date.parse(value))?time(new Date(value).toISOString()):"";
const boardHref = (p,t)=>"#project/"+p.id+(t?"/"+encodeURIComponent(t.id):"");
const boardFromHash = ()=>boards.find(p=>p.id===(location.hash.startsWith("#voiceos")?"@voiceos":location.hash.split("/")[1]));
const githubLink = /^https:\/\/github\.com\/[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?\/(?!(?:\.{1,2}|\.git|project\.json)(?:\.git)?\/?$)[a-z0-9_.][a-z0-9_.-]{0,99}(?:\.git)?\/?$/i;
const gitUrl = p=>{
  const url="https://github.com/"+(p.repository?.slug||"");
  return githubLink.test(url) ? url : "";
};
const sourceOnly = p=>p?.repository?.profile==="unconfigured";
function projectBoards(data) {
  const all = data.projects.map(p=>({...p,tasks:p.tasks||[]}));
  const v=data.voiceos;
  if (v?.slug==="amtronics/VoiceOS") {
    const tasks=v.tasks||[];
    all.push({id:"@voiceos",name:"VoiceOS",template:"repository",connected:true,events:[],tasks,
      updated:tasks[0]?.updated || v.profile?.baseline?.finished || "",
      repository:{slug:v.slug,base:v.base,commit:v.revision,check_profile:v.profile,mode:"maintain"}});
  }
  return all.sort((a,b)=>(Date.parse(b.updated)||0)-(Date.parse(a.updated)||0));
}
function taskStatus(status) {
  const state=String(status||"pending").toLowerCase();
  const [color,label]=({__proto__:null,queued:["queued","Queued"],running:["building","Running"],
    passed:["verified","Passed"],review:["review","In review"],failed:["failed","Failed"],
    cancelled:["","Cancelled"],blocked:["failed","Blocked"],skipped:["queued","Skipped"],
    completed:["completed","Completed"],done:["verified","Done"],pending:["","Pending"],
    paused:["queued","Paused"],superseded:["","Superseded"],closed:["","Closed"],idle:["","Ready"]})[state]||["",state];
  return `<span class="stage ${color}">${h(label)}</span>`;
}
function latestTask(tasks=[]) {
  let latest, stamp=-Infinity;
  for (const task of tasks) {
    if (["cancelled","superseded"].includes(task.status)) continue;
    const at=Date.parse(task.updated) || Date.parse(task.created) || 0;
    if (at>stamp) { latest=task; stamp=at; }
  }
  return latest;
}
// A board has exactly one current state. Historical passes and reviews are
// still accessible in the task list, but never inflate today's filters.
function projectState(p) {
  if (sourceOnly(p)) return "source";
  if (p.error || p.stage==="changed") return "attention";
  const tasks=p.tasks||[];
  for (const status of ["running","paused","queued"]) {
    if (tasks.some(t=>t.status===status)) return status;
  }
  const latest=latestTask(tasks)?.status;
  const pr=p.pull_request?.state;
  if (["closed","diverged"].includes(pr) || ["failed","blocked","closed"].includes(latest) ||
      (!latest && (p.stage==="failed" || p.run?.state==="blocked"))) return "attention";
  if (p.stage==="review" && pr!=="empty" || latest==="review") return "review";
  if (p.stage==="released" || latest==="released") return "released";
  if (p.stage==="completed" || latest==="completed") return "completed";
  if (latest==="passed" || p.stage==="verified") return "passed";
  if (!latest && ["queued","building"].includes(p.stage) && !p.run) return p.stage==="queued"?"queued":"running";
  return "idle";
}
function matches(p,key) {
  if (key==="all") return true;
  if (key==="repository") return p.template==="repository";
  const state=projectState(p);
  if (key==="decisions") return ["attention","review"].includes(state);
  return key==="work" ? ["running","paused","queued"].includes(state) : key===state;
}
function filterProjects(list,key,query="") {
  const term=query.trim().toLowerCase();
  return list.filter(p=>matches(p,key) && (!term ||
    [p.name,p.id,p.repository?.slug].some(value=>value?.toLowerCase().includes(term))));
}
function boardStatus(p) {
  const state=projectState(p);
  if (state==="source" || state==="released" && p.stage==="released" || state==="review" && p.stage==="review") return stage(p);
  if (state==="released") return '<span class="stage released">Packaged</span>';
  if (state==="attention") {
    if (p.error || p.stage==="changed") return '<span class="stage changed">Check source</span>';
    if (["closed","diverged"].includes(p.pull_request?.state))
      return `<span class="stage changed">${p.pull_request.state==="closed"?"PR closed":"PR changed"}</span>`;
    const status=latestTask(p.tasks)?.status;
    return taskStatus(status==="blocked" || status==="closed"?status:"failed");
  }
  return taskStatus(state);
}
function table(rows) {
  if (!rows.length) return '<div class="empty">No matching projects.</div>';
  return `<div class="gridrow column"><span>Project</span><span>Project type</span><span>Status</span><span>Task queue</span><span>Updated</span><span></span></div>`+
    rows.map(p=>{
      const pending=queuedTasks(p);
      const count=pending.filter(t=>t.status==="queued").length;
      const summary=count?`${count} waiting`:pending.length?pending[0].status==="paused"?"Paused":"In progress":"Empty";
      const evidence=latestTask(p.tasks);
      const passed=(!evidence||["review","passed","completed"].includes(evidence.status)) &&
        (evidence?.count || p.repository?.check_profile?.baseline?.passed);
      const results=passed && !pending.length && !p.error && p.stage!=="changed" ?
        `<small>${h(passed)} test${passed===1?"":"s"} passed</small>` :
        (p.repository?.slug ? `<small>${h(p.repository.slug)}</small>` : "");
      return `<button class="gridrow row" data-open="${h(p.id)}">
        <span class="title">${projectIcon(p)}<span class="project-name"><strong>${h(p.name)}</strong>${results}</span></span>
        <span class="type">${icon(p.template,16)}${types[p.template]}</span>
        <span>${boardStatus(p)}</span><span>${summary}</span><span>${taskTime(p.updated)||"—"}</span>${icon("next",16)}
      </button>`;
    }).join("");
}
function activity(limit) {
  let events=boards.flatMap(p=>[
    ...(p.events||[]).filter(e=>!/^Task (queued|cancelled|passed|failed|blocked) · /.test(e.text)).map(e=>({...e,p})),
    ...p.tasks.map(t=>({time:t.updated||t.created,text:t.title+" · "+(t.phase||t.status),p,t}))
  ]);
  events.sort((a,b)=>Date.parse(b.time)-Date.parse(a.time));
  if(limit) events=events.slice(0,limit);
  return events.map(e=>`<a class="event" href="${h(boardHref(e.p,e.t))}">
    <span class="mini ${e.t?.status==="passed"?"mint":"blue"}">${icon(e.t?.status==="passed"?"check":"activity",16)}</span>
    <span><strong>${h(e.p.name)}</strong> <span>${h(e.text)}</span></span>${taskTime(e.time)}</a>`).join("")||'<div class="empty">No activity yet.</div>';
}
function revisionLink(p,rev) {
  const url=gitUrl(p);
  return url&&/^[a-f0-9]{40}$/i.test(rev)?
    `<a href="${url}/commit/${rev}" target="_blank" rel="noopener noreferrer"><code title="${rev}">${rev.slice(0,9)}</code></a>`:"";
}
function disclosure(id,label,content) {
  return `<details data-disclosure="${h(id)}"><summary>${h(label)}</summary>${content}</details>`;
}
function taskEvidence(label,items) {
  if (!Array.isArray(items)||!items.length) return "";
  const rows=items.map(r=>`<div><div><strong>${h(r.name)}</strong>${r.summary?`<p>${h(r.summary)}</p>`:""}</div>${taskStatus(r.status)}</div>`).join("");
  const failed=items.filter(r=>["failed","blocked"].includes(r.status)).length;
  if(items.length>3 || items.some(r=>r.summary?.length>160)) {
    const count=failed?`${failed} of ${items.length} need attention`:items.length;
    return disclosure(label,`${label} · ${count}`,`<section class="task-evidence">${rows}</section>`);
  }
  return `<section class="task-evidence"><h3>${label} <span>${items.length}</span></h3>${rows}</section>`;
}
const successfulTask=t=>["passed","review","completed","released"].includes(t.status);
const hasPassingTests=t=>Number.isSafeInteger(t.count) && t.count>0 && successfulTask(t);
function taskProgress(t) {
  const agents=Array.isArray(t.agents) ? t.agents : [];
  const checks=Array.isArray(t.checks) ? t.checks : [];
  // A test count is a result, not a denominator for the worker's progress.
  const passed=r=>["done","completed","passed"].includes(r.status);
  const skipped=(rows,unit)=>{
    const n=rows.filter(r=>r.status==="skipped").length;
    return n?`${n} ${unit}${n===1?"":"s"} skipped`:"";
  };
  const results=[hasPassingTests(t)?`${t.count.toLocaleString()} test${t.count===1?"":"s"} passed`:"",
    skipped(agents,"step"),skipped(checks,"check")].filter(Boolean);
  const items=(agents.length ? agents : checks).filter(r=>r.status!=="skipped");
  if(!items.length) return results.length?`<p class="task-phase">${results.join(" · ")}</p>`:"";
  const done=items.filter(passed).length;
  const complete=successfulTask(t)&&agents.every(passed)&&checks.every(passed);
  const unit=agents.length ? "step" : "check";
  const label=`${done} of ${items.length} ${unit}${items.length===1?"":"s"} ${agents.length?"complete":"passed"}`;
  return `<div class="task-progress">
    <label for="task-progress-bar">${[label,...results].join(" · ")}</label>
    <progress id="task-progress-bar"${complete?" data-complete":""} value="${done}" max="${items.length}">${label}</progress></div>`;
}
function taskSummary(t) {
  const failed=["failed","blocked"].includes(t.status);
  const issue=r=>["failed","blocked"].includes(r.status) && r.summary;
  const summary=t.summary || (failed && (t.checks?.find(issue)?.summary || t.agents?.find(issue)?.summary));
  const countOnly=/^(?:all\s+)?([\d,]+)\s+tests?\s+passed\.?$/i.exec(String(summary||"").trim());
  if(countOnly && hasPassingTests(t) && Number(countOnly[1].replaceAll(",",""))===t.count) return "";
  const heading=({__proto__:null,failed:"Task failed",blocked:"Task blocked",review:"Ready for review"})[t.status];
  if(!summary&&!heading) return "";
  const text=summary || (failed?"Check the task brief and results before retrying.":"Review the proposed changes before continuing.");
  const message=text.length>320?
    `<p>${h(text.slice(0,280).trimEnd())}…</p>${disclosure("task-summary","Full summary",`<p>${h(text)}</p>`)}`:
    `<p>${h(text)}</p>`;
  return `<div class="task-summary" data-state="${h(t.status)}">${heading?`<strong>${heading}</strong>`:""}${message}</div>`;
}
function taskDetail(p,t,empty="") {
  const back=`<a class="task-back" href="${h(boardHref(p))}">${icon("next",15)}Back to tasks</a>`;
  const blank=`<section id="task-detail" tabindex="-1" class="panel empty roomy task-detail task-empty">`;
  if (sourceOnly(p)) return `${blank}${icon("repository",30)}<h2>Source only</h2>
    <p>Tasks will be available when the worker supports this repository’s checks.</p>
    <button class="button" data-details="${h(p.id)}">Browse source</button></section>`;
  if (empty==="missing") return `${blank}${icon("layers",30)}<h2>Task unavailable</h2>
    <p>This task is no longer on the project board.</p><a class="button" href="${h(boardHref(p))}">Back to tasks</a></section>`;
  if (!t&&p.tasks?.length) return `${blank}${icon("search",30)}<h2>No matching tasks</h2>
    <p>Change your filters or search for a different title or brief.</p></section>`;
  if (!t) return `${blank}${icon("layers",30)}<h2>Ready for a task</h2>
    <p>Describe a change or run the project’s automated checks.</p><button class="button" data-task-new="verify">Verify project</button></section>`;
  const url=gitUrl(p);
  const prefix=url+"/pull/";
  const number=url&&t.pr_url?.startsWith(prefix)?t.pr_url.slice(prefix.length).replace(/\/files\/?$/,""):"";
  const current=t.run&&t.run===p.run?.id;
  const draft=current&&p.pull_request ? repositoryReview(p).action||"" :
    /^[1-9]\d{0,11}$/.test(number)?`<a href="${prefix}${number}/files" class="primary" target="_blank" rel="noopener noreferrer">${icon("diff",16)}${t.status==="review"?"Review":"View"} PR #${number}</a>`:"";
  const action = t.status==="queued" ? `<button class="button" data-task-cancel="${h(t.id)}">Cancel task</button>` :
    ["failed","blocked","cancelled"].includes(t.status) ? `<button class="button" data-task-retry="${h(t.id)}">Retry as new task</button>` : "";
  const run=t.run?`<a class="button" href="#orchestration/${h(p.id)}${current?"":"/"+encodeURIComponent(t.run)}">${icon("orchestration",16)}Run details</a>`:"";
  const control=current && t.status==="paused"?runButton(p,"resume","Resume"):current && t.status==="running"?runButton(p,"pause","Pause"):"";
  const inspect=current&&t.status==="review"&&!draft?`<button class="primary" data-details="${h(p.id)}">Review changes ${icon("arrow",16)}</button>`:
    !current&&t.mode!=="verify"&&p.repository&&t.verified_snapshot&&t.branch?`<button class="button" data-saved-diff="${h(t.id)}">${icon("diff",16)}View saved diff</button>`:"";
  const brief=t.brief?`<p>${h(t.brief)}</p>`:"";
  const revision=revisionLink(p,t.revision);
  return `<article class="panel task-detail" id="task-detail" tabindex="-1" aria-labelledby="task-name" data-task-id="${h(t.id)}">
    ${back}
    <div class="task-meta">${taskStatus(t.status)}<span>${taskMode(t)}</span>${taskTime(t.updated||t.created)}</div>
    <h2 id="task-name">${taskTitle(t)}</h2>
    ${t.phase&&t.phase.toLowerCase()!==t.status?`<p class="task-phase">${h(t.phase)}</p>`:""}
    ${taskProgress(t)}
    ${taskSummary(t)}
    ${draft||inspect||control||action||run?`<div class="actions">${draft}${inspect}${control}${action}${run}</div>`:""}
    ${t.branch||revision?`<div class="task-meta">${icon("repository",16)}<code>${h(t.branch||p.repository?.base||"")}</code>${revision}</div>`:""}
    ${brief&&(t.brief.length>260||t.brief.split("\n").length>4?disclosure("brief","Task brief",brief):"<h3>Task brief</h3>"+brief)}
    ${taskEvidence("Codex agents",t.agents)}
    ${t.profile && t.profile.revision!==p.repository?.check_profile?.revision?profileDetails(t.profile,"Task checks"):""}
    ${taskEvidence("Automated checks",t.checks)}
  </article>`;
}
function heading(title, action="") {
  return `<div class="heading"><h1>${title}</h1>${action}</div>`;
}
function panel(title, link, content) {
  return `<section class="panel"><div class="paneltitle"><h2>${title}</h2><a href="#${link}">View all ${icon("arrow",16)}</a></div>${content}</section>`;
}

function profileDetails(plan, title="Repository checks", verified=false) {
  if (!plan) return "";
  if (plan.blockers?.length) return `<div class="repo-skips"><b>Repository checks unavailable</b>
    <ul>${plan.blockers.map(text=>`<li>${h(text)}</li>`).join("")}</ul></div>`;
  const list = keys => keys.map(key=>`<li>${h(plan.labels[key]||key)}${plan.ci?.includes(key)?' <small title="Detected in GitHub Actions">CI</small>':""}</li>`).join("");
  const stack = [plan.node ? "Node "+plan.node : "", plan.manager,
    ...plan.detected.filter(x=>!(x==="Node.js" && plan.node) && !(plan.manager||"").startsWith(x+"@"))].filter(Boolean);
  return `<details class="check-plan" data-plan="${h(plan.revision)}">
    <summary><strong>${h(title)}</strong> <span>${plan.required.length} required · ${h(plan.revision.slice(0,8))}</span>${plan.baseline?` <span>· VPS baseline · ${plan.baseline.passed} tests passed</span>`:""}</summary>
    <div class="plan-body">
      <p>${h(plan.runner==="vps"?"VPS · isolated Docker":plan.runner==="windows"?"Windows · Docker Desktop":"Linux · isolated runner")} · ${plan.workflows} workflow${plan.workflows===1?"":"s"} analysed. CI marks checks found in GitHub Actions.</p>
      <div class="plan-stack">${stack.map(x=>`<span>${h(x)}</span>`).join("")}</div>
      <h4>Required checks</h4><ol>${list(plan.required)}</ol>
      ${plan.external.length?`<h4>Separate CI checks</h4><ul>${list(plan.external)}</ul>`:""}
      ${plan.warnings.map(x=>`<p>${h(x)}</p>`).join("")}
      ${plan.baseline?`<p>VPS baseline verified ${h(new Date(plan.baseline.finished).toLocaleString())}. All ${plan.required.length} required checks passed. ${plan.baseline.passed} tests passed, 0 failed, 0 skipped.</p>`:
        verified?"<p>Verification passed for this revision. See the recorded checks for details.</p>":"<p>These are planned checks. Run verification to see results.</p>"}
    </div></details>`;
}
const historyFilters=new Map();
function filterHistory(tasks,status="all",query="") {
  const term=query.trim().toLowerCase();
  return tasks.filter(t=>!activeTask(t) && (status==="all"||t.status===status) &&
    (!term||[t.title,t.brief].some(text=>text?.toLowerCase().includes(term))));
}
function boardTasks(p) {
  const queue=queuedTasks(p);
  const filters=historyFilters.get(p.id) || {status:"all",query:""};
  const history=filterHistory(p.tasks,filters.status,filters.query);
  const selectedId=location.hash.split("/").slice(location.hash.startsWith("#voiceos")?1:2).join("/");
  const current=selectedId?p.tasks.find(t=>encodeURIComponent(t.id)===selectedId):queue[0]||history[0];
  return {queue,filters,history,selectedId,current};
}
function historyTools(tasks,{status,query}) {
  const statuses=new Set(tasks.map(t=>t.status));
  if(status!=="all") statuses.add(status);
  const label=value=>value==="review"?"In review":value.charAt(0).toUpperCase()+value.slice(1);
  return `<div class="history-tools">
    <input type="search" aria-label="Search task history" placeholder="Search history" data-history-search value="${h(query)}">
    <select aria-label="Filter task history by status" data-history-filter>
      <option value="all">All statuses</option>${[...statuses].sort().map(value=>
        `<option value="${h(value)}" ${status===value?"selected":""}>${h(label(value))}</option>`).join("")}
    </select></div>`;
}
function listCount(count,total) {
  return count===total?`${count} task${count===1?"":"s"}`:`${count} of ${total}`;
}
function taskRows(p,rows,current,queue) {
  const filtered=!queue&&p.tasks.some(t=>!activeTask(t));
  const empty=queue?"No tasks waiting or running.":filtered?
    'No matching tasks. <button class="button" data-clear-history>Clear filters</button>':"Finished tasks will appear here.";
  return rows.map(t=>`<a href="${h(boardHref(p,t))}" ${t===current?'aria-current="true"':""}>
    <strong>${taskTitle(t)}</strong><div class="task-meta">${taskStatus(t.status)}<span>${taskMode(t)}</span>${taskTime(t.updated||t.created)}</div>
  </a>`).join("")||`<p class="list-empty">${empty}</p>`;
}
function taskList(p,rows,current,filters) {
  const queue=!filters;
  const title=queue?"Task queue":"Task history";
  const all=queue?rows:filterHistory(p.tasks);
  return `<section class="panel task-history">
    <div class="paneltitle"><h2>${title}</h2><span class="run-count" role="status">${listCount(rows.length,all.length)}</span></div>
    ${!queue&&all.length?historyTools(all,filters):""}
    <div class="task-list" data-list="${queue?"queue":"history"}">${taskRows(p,rows,current,queue)}</div></section>`;
}
function updateHistory() {
  const p=boardFromHash(), list=$('[data-list="history"]');
  if(!p||!list) return;
  historyFilters.set(p.id,{status:$("[data-history-filter]").value,query:$("[data-history-search]").value});
  const {history,current,selectedId,queue}=boardTasks(p);
  // Leave the actual input in place, including composition, caret and focus.
  list.innerHTML=taskRows(p,history,current,false);
  list.scrollTop=0;
  list.closest(".task-history").querySelector(".run-count").textContent=listCount(history.length,p.tasks.length-queue.length);
  const detail=$("#task-detail");
  if(!selectedId&&detail.dataset.taskId!==current?.id) detail.outerHTML=taskDetail(p,current);
}
main.addEventListener("input",e=>{if(e.target.matches("[data-history-search]")) updateHistory();});
main.addEventListener("change",e=>{if(e.target.matches("[data-history-filter]")) updateHistory();});
function workerInfo() {
  const checked=taskTime(worker.checked);
  const status=worker.status||"VPS · Waiting for check-in";
  const state=!checked || /paused|waiting for check-in/i.test(status)?"waiting":/running/i.test(status)?"busy":"online";
  return `<div class="worker-info"><div class="worker-caption"><span class="worker-dot ${state}"></span><strong>Background worker</strong></div>
    <div class="worker-state">${h(status)}</div>
    <div class="worker-seen">${icon("clock",15)}${checked?`Last check-in ${checked}`:"Awaiting first check-in"}</div></div>`;
}
function verifiedTask(p) {
  if (!p.revision || p.stage==="changed" || p.error) return;
  return p.tasks?.find(t=>t.mode==="verify" && t.status==="passed" && t.verified_snapshot===p.revision);
}
function repositoryVerified(p) {
  return !!verifiedTask(p) || (p.stage!=="changed" && !p.error && !!p.revision &&
    p.check?.passed===true && p.check.revision===p.revision);
}
function boardContents(p) {
  const {queue,history,current,filters,selectedId}=boardTasks(p);
  const repo=p.repository, url=gitUrl(p);
  const source=url?`<a class="task-source" href="${url}" target="_blank" rel="noopener noreferrer">${icon("repository",19)}${h(repo.slug)}</a>
    <span>${h(repo.base)}</span>${revisionLink(p,repo.commit)}`:
    `<span class="task-source">${icon(p.template,19)}${types[p.template]}</span><span>Local project</span>`;
  const verified=repositoryVerified(p);
  const newTask=sourceOnly(p)?"":`<button class="primary" data-task-new>${icon("plus")}New task</button>`;
  const tools=`<div class="actions"><button class="button" data-details="${h(p.id)}">${icon("layers",16)}Project details</button>${newTask}</div>`;
  return `<div class="project-heading"><a href="#projects" class="back-projects">${icon("next",15)}Projects</a>
    ${heading(h(p.name),tools)}</div>
    <section class="panel task-info">
      <div class="task-meta">${source}</div>
      ${workerInfo()}
      ${p.error?`<p class="problem">${h(p.error)}</p>`:""}
      ${profileDetails(repo?.check_profile,"Repository checks",verified)}
    </section>
    <div data-board="${h(p.id)}" class="task-layout${p.tasks.length?" has-tasks":""}${selectedId?" task-focused":""}">
      <div class="task-column">${taskList(p,queue,current)}${taskList(p,history,current,filters)}</div>
      ${taskDetail(p,current,selectedId&&!current?"missing":"")}</div>`;
}
function projectPage() {
  const p=boardFromHash();
  return p?boardContents(p):heading("Project unavailable")+'<section class="panel empty"><a class="button" href="#projects">Back to projects</a></section>';
}
function projectDetails(p) {
  if (!p.connected) return details(p);
  const repo=p.repository;
  show(`${projectIcon(p)}${h(p.name)}`,`<div class="meta">${boardStatus(p)}<span>Repository</span></div>
    <div class="actions"><a class="button" href="${gitUrl(p)}" target="_blank" rel="noopener noreferrer">${icon("repository",16)}View on GitHub</a></div>
    <h3>Source</h3><p>${h(repo.slug)} · ${h(repo.base)} · ${revisionLink(p,repo.commit)}</p>
    ${profileDetails(repo.check_profile)}
    <h3>Review</h3><p>Each task uses its own worktree. Verified changes open as draft pull requests for you to review on GitHub.</p>`);
}
function taskForm(p,task={}) {
  if (sourceOnly(p)) return fail(Error("Tasks are unavailable for this repository."));
  const mode=Object.hasOwn(taskModes,task.mode)?task.mode:"maintain";
  show(task.id?"Retry as new task":"New task",`<form id="project-task-form" data-project="${h(p.id)}">
    <p class="form-target">${projectIcon(p)}<strong>${h(p.name)}</strong></p>
    <fieldset aria-describedby="task-help"><legend>Mode</legend><div class="choices modes">${Object.entries(taskModes).map(([key,label])=>
      `<label><input type="radio" name="mode" value="${key}" ${mode===key?"checked":""}>${label}</label>`).join("")}</div></fieldset>
    <p id="task-help" role="status"></p>
    <label>Task title<input required name="title" maxlength="100" value="${h(task.title||"")}" placeholder="Give this task a short name"></label>
    <label>Task brief<textarea name="brief" required maxlength="4000" rows="5" aria-describedby="brief-help" placeholder="Describe the goal, any constraints and how to verify it.">${h(task.brief||"")}</textarea></label>
    <small id="brief-help">Keep secrets and customer data out of the brief.</small>
    <div class="actions right"><button class="button" type="button" data-close>Cancel</button><button class="primary">Queue task ${icon("arrow",16)}</button></div></form>`);
  const form=$("#project-task-form");
  form.dataset.requestId=crypto.randomUUID();
  const title=form.elements.title,brief=form.elements.brief;
  const defaultTitle=("Verify "+p.name).slice(0,100), defaultBrief="Run the automated checks and report the results without changing any files.";
  let filledTitle=false, filledBrief=false;
  const explain=()=>{
    const mode=form.elements.mode.value;
    const verify=mode==="verify";
    const purpose=mode==="extend"?"Add a feature or expand a workflow.":"Fix a problem or refine an existing feature.";
    $("#task-help").textContent=p.repository?.by_commit?
      (verify?"Check the Foundry source without opening a pull request.":
        "Start from GitHub main in an isolated worktree. Verified changes go to a draft pull request."):
      verify?"Run the configured checks without changing files or opening a pull request.":
      purpose+(p.repository?" Review the changes before merging.":" Review the changes before packaging.");
    brief.placeholder=mode==="extend"?"What should users be able to do? Describe how to check it.":
      verify?"Describe what to verify.":"What happens now, what should change and how can we check it?";
    if(verify) {
      if(!title.value) { title.value=defaultTitle; filledTitle=true; }
      if(!brief.value) { brief.value=defaultBrief; filledBrief=true; }
    } else {
      if(filledTitle && title.value===defaultTitle) title.value="";
      if(filledBrief && brief.value===defaultBrief) brief.value="";
      filledTitle=filledBrief=false;
    }
  };
  form.onchange=e=>{if(e.target.name==="mode") explain();};
  form.oninput=e=>{
    if(e.target===title) filledTitle=false;
    if(e.target===brief) filledBrief=false;
    form.dataset.requestId=crypto.randomUUID();
  };
  explain();
  title.focus();
}
async function saveTask(form,button) {
  if(!button||button.disabled) return;
  const cancel=form.id==="cancel-task";
  const p=boards.find(p=>p.id===form.dataset.project);
  if (!p) return fail(Error("Project unavailable. Refresh and try again."));
  if (!cancel&&sourceOnly(p)) return fail(Error("Tasks are unavailable for this repository."));
  const body=cancel?{project:p.id,id:form.dataset.id}:{project:p.id,...Object.fromEntries(new FormData(form)),request_id:form.dataset.requestId};
  if(!cancel&&(!body.title.trim()||!body.brief.trim())) {
    (body.title.trim()?form.elements.brief:form.elements.title).focus();
    return fail(Error("Enter a title and a brief."));
  }
  button.disabled=true;
  try {
    const {id}=await request(cancel?"/api/tasks/cancel":"/api/tasks/new",body);
    const synced=await refresh(true);
    if (dialog.contains(form)) {
      dialog.close();
      location.hash=boardHref(p,{id});
    }
    notice((cancel?"Task cancelled.":"Task queued for "+p.name+".")+(synced?"":" Reconnect to see the update."));
  } catch(err) {fail(err);}
  finally {button.disabled=false;}
}

function workRow(p,t) {
  const unavailable=p.error || p.stage==="changed";
  const title=unavailable ? "Inspect project files" : t?.title || "Open project";
  const phase=!unavailable && t?.phase && t.phase.toLowerCase()!==t.status ? t.phase : "";
  return `<a class="work-row" href="${h(boardHref(p,unavailable?null:t))}">
    <span class="work-copy"><strong>${h(title)}</strong><small>${h(p.name)}${phase?" · "+h(phase):""}</small></span>
    ${boardStatus(p)}${taskTime(t?.updated||t?.created||p.updated)}</a>`;
}
function workPanel(title,projects,key) {
  const rows=projects.slice(0,4).map(p=>{
    const state=projectState(p);
    const current=state==="review"?latestTask(p.tasks.filter(t=>t.status==="review")):
      state==="attention"?latestTask(p.tasks):queuedTasks(p)[0];
    return workRow(p,current);
  }).join("");
  return `<section class="panel"><div class="paneltitle"><h2>${title}</h2>
    <button class="link-button" data-filter="${key}">View all ${icon("arrow",16)}</button></div>${rows}</section>`;
}
function overview() {
  const metrics=[["Projects","layers","blue","all"],["Active work","activity","orange","work"],
                 ["Needs attention","shield","red","attention"],["In review","review","purple","review"]];
  const quick=boards.some(p=>!sourceOnly(p)) ? `<button class="button" data-quick-task>${icon("plus")}New task</button>` : "";
  const head=`<div class="overview-head heading"><h1>Overview</h1><div class="actions">${quick}${newButton}</div></div>
    <section class="worker-strip" aria-label="Worker status">${workerInfo()}</section>`;
  if (!boards.length) return head+importList()+`<section class="panel empty roomy">
    ${icon("projects",28)}<h2>Add your first project</h2>
    <p>Paste a public or private GitHub link in New project, or start from a template.</p>
    <a class="button" href="#templates">Browse templates ${icon("arrow",16)}</a></section>`;
  const counts=metrics.map(([label,glyph,color,key])=>
    `<button data-filter="${key}"><span class="tile ${color}">${icon(glyph,22)}</span><span><span>${label}</span><b>${filterProjects(boards,key).length}</b></span></button>`).join("");
  const active=filterProjects(boards,"work").sort((a,b)=>
    workOrder[projectState(a)]-workOrder[projectState(b)] ||
    Date.parse(queuedTasks(a)[0]?.created)-Date.parse(queuedTasks(b)[0]?.created));
  const attention=filterProjects(boards,"attention");
  const review=filterProjects(boards,"review");
  const queue=active.length ? workPanel("Active work",active,"work") : "";
  const choices=attention.concat(review);
  const decisions=choices.length ? workPanel(attention.length && review.length?"Action needed":
    attention.length?"Needs attention":"In review",choices,attention.length&&review.length?"decisions":attention.length?"attention":"review") : "";
  const recent=panel("Recent projects","projects",table(boards.slice(0,5)));
  const activityPanel=panel("Recent activity","activity",activity(4));
  return head+`<section class="metrics" aria-label="Project totals">${counts}</section>`+importList()+
    (queue||decisions ? `<div class="overview-grid">${queue||decisions}${queue&&decisions?decisions:activityPanel}</div>` : "")+
    recent+(queue&&decisions||!queue&&!decisions?activityPanel:"");
}
function projectResults() {
  const rows=filterProjects(boards,filter,projectQuery);
  if (rows.length) return table(rows);
  if (!boards.length) return '<div class="empty">Add a project from GitHub or choose a template to get started.</div>';
  return '<div class="empty">No projects match these filters. <button class="button" data-clear-projects>Clear filters</button></div>';
}
function projectList() {
  const filters=[["all","All projects"],["work","Active"],["attention","Needs attention"],["review","In review"],
                 ["completed","Completed"],["repository","Repositories"],["released","Packaged"]];
  if (filter==="decisions") filters.splice(2,0,["decisions","Action needed"]);
  return heading("Projects",newButton) + importList() + `<section class="panel">
    <div class="project-toolbar">
      <label class="project-search">${icon("search",17)}<input type="search" data-project-search aria-label="Filter projects" placeholder="Filter by project or repository" autocomplete="off" value="${h(projectQuery)}"></label>
      <div class="filters" role="group" aria-label="Project filters">
      ${filters.map(([key,name])=>`<button data-filter="${key}" aria-pressed="${key===filter}">${name}</button>`).join("")}
      </div></div>
    <div id="project-results" aria-live="polite">${projectResults()}</div></section>`;
}
document.addEventListener("input",event=>{
  if (event.target.matches("[data-project-search]")) {
    projectQuery=event.target.value;
    $("#project-results").innerHTML=projectResults();
  }
});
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
      <div><h2>Existing GitHub repository</h2><p>Paste a public or private repository link. Foundry imports the default branch and detects its checks.</p></div>
      <button class="button" data-new="github">Add from GitHub ${icon("arrow",16)}</button>
    </section>`;
}
function guide() {
  return heading("Factory guide",newButton) + `<article class="panel guide">
  <h2>From brief to review</h2>
  <p>Open any project in <a href="#projects">Projects</a>. Its <b>Task queue</b> shows active work first and waiting tasks in the order they were added. <b>Task history</b> keeps results, reviews and cancelled tasks.</p>
  <h3>1. Choose a project</h3><p>Open <b>New project</b>, paste a GitHub repository link and select <b>Add project</b>. The worker can import private repositories it has permission to read. Foundry checks the default branch and queues verification when supported. Track progress in <b>Projects</b>. To start a web app or Python tool, choose <b>Template</b> instead.</p>
  <h3>2. Queue work</h3><p>Choose <b>New task</b>. Use <b>Maintain</b> for fixes, <b>Extend</b> for features or <b>Verify only</b> to run the configured checks without editing files. Add a short title and a brief. Use one top-level bullet per distinct change.</p>
  <h3>3. Follow progress</h3><p>The background worker checks for work about once a minute when idle. Each project shows its latest check-in. Codex assignments wait for included usage to become available. You can cancel a waiting request or retry a failed one as a new task.</p>
  <h3>4. Review results</h3><p>Select a task to inspect agent handoffs, automated checks and review notes. Open <b>Project details</b> for source and review options. Use <b>Run details</b> when available to inspect individual assignments, pause a run or resume it.</p>
  <h3>5. Decide what happens next</h3><p>Approve a reviewed web app or Python tool to save a ZIP in Releases. For repository changes, review the local diff or follow the verified draft link on GitHub. Foundry never merges or deploys.</p>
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
  if (pr.state==="pending") return {hint:"The local diff is ready for review. The GitHub draft request is awaiting handoff."};

  // Build links from the verified repository and PR number, never from arbitrary metadata.
  const source = gitUrl(p);
  const url = `${source}/pull/${pr.number}`;
  if (!["open","closed","merged","diverged"].includes(pr.state) || !p.revision ||
      pr.revision!==p.revision || pr.run!==p.run?.id || pr.branch!==p.repository.branch ||
      (pr.state==="merged")!==(p.stage==="completed") ||
      !p.check?.passed || p.check.revision!==p.revision ||
      !source ||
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
  if (sourceOnly(p)) return `<section class="panel card"><h2>Source only</h2><p>This repository needs supported checks before a run can start.</p>${profileDetails(p.repository.check_profile)}</section>`;
  const complete = ["review","completed","released"].includes(p.stage);
  const open = `<button class="button" data-details="${p.id}">Project details ${icon("next",15)}</button>`;
  let actions = "", hint = "";
  if (archived) {
    actions = `<a class="button" href="#orchestration/${p.id}">Back to current project</a>`;
    hint = "You’re viewing a saved run. Its tasks, handoffs and activity are read-only.";
  } else if (complete || ["review","completed","released"].includes(run?.state)) {
    const review = repositoryReview(p);
    actions = review.action ? review.action + open :
      `<button class="primary" data-details="${p.id}">${p.stage==="review"?"Review project":"Open project"} ${icon("arrow",16)}</button>`;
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
    <p>These records come from the queue in this workspace. Open a project to check the background worker and its task history.</p></div></section>`;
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
    `<div class="actions"><a class="button" href="${boardHref(p)}">${icon("projects",16)}Open project tasks</a></div>` + runSummary(p,run,archived) + queueStatus() + (run?workflow(run):registry());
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
    <p>The budget counts task attempts. Each claim reserves a task until its lease expires. The background worker processes eligible tasks.</p>`}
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
    notice(action==="pause"?"Run paused.":"Run saved. The background worker checks for eligible work automatically.");
  } catch(err) { fail(err); }
  finally { button.disabled = false; }
}
document.addEventListener("change",event=>{
  const el = event.target;
  if (el.id==="project-select") location.hash="orchestration/"+el.value;
  if (el.id==="run-select") location.hash="orchestration/"+flowProject+(el.value?"/"+el.value:"");
});

// Polling can replace the main view while someone is typing, scrolling a
// queue or inspecting evidence. Keep the user's place on that route only.
function rememberView(root) {
  const key=el=>el.id || el.getAttribute("href") || JSON.stringify(el.dataset);
  const detailKey=el=>el.dataset.plan || el.dataset.disclosure || el.querySelector("summary")?.textContent.trim();
  const expanded=new Map([...root.querySelectorAll("details")].map(el=>[detailKey(el),el.open]));
  const offsets=new Map([...root.querySelectorAll(".task-list[data-list]")].map(el=>[el.dataset.list,el.scrollTop]));
  const active=root.contains(document.activeElement) ? document.activeElement : null;
  const selected=active && key(active);
  const range=active && typeof active.selectionStart==="number" ?
    [active.selectionStart,active.selectionEnd,active.selectionDirection] : null;
  const scroll=root.scrollTop;
  return ()=>{
    for (const el of root.querySelectorAll("details")) {
      const id=detailKey(el);
      if (id && expanded.has(id)) el.open=expanded.get(id);
    }
    for (const el of root.querySelectorAll(".task-list[data-list]"))
      if (offsets.has(el.dataset.list)) el.scrollTop=offsets.get(el.dataset.list);
    if (active) {
      const next=[...root.querySelectorAll("a,button,input,textarea,select,summary,[tabindex]")].find(el=>
        el.tagName===active.tagName && (active.tagName==="SUMMARY" ?
          detailKey(el.parentElement)===detailKey(active.parentElement) : key(el)===selected));
      next?.focus({preventScroll:true});
      if (next && range && typeof next.selectionStart==="number") next.setSelectionRange(...range);
    }
    root.scrollTop=scroll;
  };
}
function render() {
  const hash = location.hash.slice(1);
  const restore=renderedHash===hash ? rememberView(main) : null;
  renderedHash=hash;
  page = hash.startsWith("orchestration/") ? "orchestration" : /^(?:project\/|voiceos(?:\/|$))/.test(hash) ? "project" : Object.hasOwn(nav,hash) ? hash : "overview";
  const title=page==="project"?boardFromHash()?.name||"Project":pageTitles[page];
  document.title = title+" · Foundry";
  $("#page").textContent = page==="project"?"Projects":title;
  const section = page==="project" ? "projects" : page;
  const navigation = Object.entries(nav).map(([key,label])=>
    (key==="overview"?'<h4>Workspace</h4>':key==="templates"?'<h4>Resources</h4>':"")+
    `<a href="#${key}" ${section===key?'aria-current="page"':""}>${icon(key,19)}${label}${key==="projects"?`<small>${boards.length}</small>`:""}</a>`).join("") +
    (location.origin === "https://foundry.amintronics.uk" ? `<h4>Account</h4>
      <a href="/account/password">${icon("shield",19)}Password</a>
      <a href="/oauth2/logout">${icon("logout",19)}Sign out</a>` : "");
  if (navigation!==navigationMarkup) {
    const restoreNav=rememberView($("#navigation"));
    $("#navigation").innerHTML=navigation;
    navigationMarkup=navigation;
    restoreNav();
  }
  syncMenu();
  graphSize.disconnect();
  main.innerHTML = ({overview,project:projectPage,orchestration,projects:projectList,activity:()=>heading("Activity")+'<section class="panel">'+activity()+'</section>',releases,templates,guide})[page]();
  restore?.();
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
function importMessage(row) {
  return row.message || (row.status==="failed" ? "Foundry couldn’t import this repository." :
    row.status==="running" ? "Importing the default branch…" : "Waiting for the background worker…");
}
function importList() {
  const pending=imports.filter(row=>["queued","running","failed"].includes(row.status));
  if (!pending.length) return "";
  return `<section class="panel import-list" aria-label="GitHub imports">
    <div class="paneltitle"><h2>GitHub imports</h2></div>
    ${pending.map(row=>`<div class="import-row">
      <span class="tile mint">${icon("repository",19)}</span>
      <div class="import-copy"><strong>${h(row.slug)}</strong><p>${h(importMessage(row))}</p></div>
      ${taskStatus(row.status)}
      ${row.status==="failed"?`<div class="actions">
        <button class="button" data-import-retry="${h(row.id)}">Retry</button>
        <button class="button" data-import-dismiss="${h(row.id)}">Dismiss</button></div>`:""}
    </div>`).join("")}</section>`;
}
function newProject(type) {
  const template=type==="web" || type==="python";
  show("New project", `
    <fieldset id="project-source"><legend>Project source</legend><div class="choices">
      <label><input type="radio" name="source" value="github" ${template?"":"checked"}>${icon("repository",18)}GitHub</label>
      <label><input type="radio" name="source" value="template" ${template?"checked":""}>${icon("templates",18)}Template</label>
    </div></fieldset>
    <form id="import-project" autocomplete="off" ${template?"hidden":""}>
      <label>GitHub repository URL<input name="url" type="url" placeholder="https://github.com/owner/repo" required maxlength="200"
        autocomplete="off" autocapitalize="none" spellcheck="false" aria-describedby="import-help import-status error"></label>
      <p id="import-help">Paste a public repository link or a private one that Foundry’s connected GitHub account can read. No access token needed.</p>
      <p id="import-status" role="status"></p>
      <div class="actions right"><button class="button" type="button" data-close>Cancel</button>
        <button class="primary" id="import-submit">Add project ${icon("arrow",16)}</button></div>
    </form>
    <form id="create" ${template?"":"hidden"}>
      <label>Project name<input name="name" placeholder="e.g. Meeting cost calculator" required maxlength="72"></label>
      <fieldset><legend>Template</legend><div class="choices">${["web","python"].map(key=>
        `<label><input type="radio" name="template" value="${key}" ${(type==="python"?"python":"web")===key?"checked":""}>${icon(key,19)}${types[key]}</label>`).join("")}</div></fieldset>
      <label>Project brief<textarea required name="brief" maxlength="6000" rows="4" placeholder="Who will use it? What should it do? Include examples or acceptance criteria."></textarea></label>
      <small>For separate agents, list each change on a new line starting with a dash and a space.</small>
      <div class="actions right"><button class="button" type="button" data-close>Cancel</button><button class="primary" id="create-next">Create project ${icon("arrow",16)}</button></div>
    </form>`);
  const form=$("#import-project");
  $("#project-source").onchange=e=>{
    form.hidden=e.target.value!=="github";
    $("#create").hidden=!form.hidden;
    $("#error").textContent="";
  };
  form.oninput=()=>{
    $("#error").textContent="";
    if (form.dataset.job) {
      delete form.dataset.job;
      $("#import-status").classList.remove("problem");
      $("#import-status").textContent="";
      $("#import-submit").textContent="Add project";
    }
  };
  $("#create").oninput=()=>$("#error").textContent="";
  (template?$("#create").elements.name:form.elements.url).focus();
}
function importBusy(form,busy) {
  form.elements.url.readOnly=busy;
  $("#project-source").disabled=busy;
  $("#import-submit").disabled=busy;
  $("#import-submit").textContent=busy?"Adding…":"Add project";
  form.querySelector("[data-close]").textContent=busy?"Close":"Cancel";
}
function updateImport(form, row=imports.find(item=>item.id===form.dataset.job)) {
  if (!dialog.open || !dialog.contains(form) || form.hidden) return;
  const project=row?.project || form.dataset.project;
  const board=boards.find(p=>p.id===project);
  if (board) {
    dialog.close();
    location.hash=boardHref(board);
    return;
  }
  if (!row || form.dataset.state===row.status) return;
  form.dataset.state=row.status;
  const failed=row.status==="failed";
  const status=$("#import-status");
  status.classList.toggle("problem",failed);
  status.textContent=failed ? importMessage(row) : row.status==="ready" ? "Opening project…" :
    importMessage(row)+" You can close this window and follow progress in Projects.";
  if (failed) {
    importBusy(form,false);
    $("#import-submit").textContent="Retry";
  }
}
async function importProject(form) {
  if ($("#import-submit").disabled) return;
  const url=form.elements.url.value.trim();
  if (!githubLink.test(url)) {
    form.elements.url.focus();
    return fail(Error("Paste a link like https://github.com/owner/repo without credentials, extra paths or query parameters."));
  }
  $("#error").textContent="";
  $("#import-status").classList.remove("problem");
  $("#import-status").textContent="";
  delete form.dataset.job;
  delete form.dataset.state;
  importBusy(form,true);
  try {
    const row=await request("/api/import",{url});
    if (dialog.open && dialog.contains(form)) {
      form.dataset.job=row.id;
      form.dataset.project=row.project||"";
      updateImport(form,row);
    }
    await refresh(true);
  } catch(err) {
    if (dialog.open && dialog.contains(form)) {
      importBusy(form,false);
      fail(err);
    } else notice(err.message);
  }
}
function repositoryDetails(p, hint) {
  const repo = p.repository;
  const changes = repo.changes || [];
  const checks = p.check?.steps || verifiedTask(p)?.checks || [];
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
        <div><dt>Branch</dt><dd>${h(repo.branch)}</dd></div></dl>
    ${profileDetails(repo.check_profile, "Repository checks",repositoryVerified(p))}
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
  const allowRevision=!protectedReview(p)&&!sourceOnly(p)&&(!p.repository?.by_commit ||
    p.run && (p.pull_request?.state==="open"&&p.pull_request?.draft ||
      p.pull_request?.state==="blocked" || p.run.state==="blocked"));
  const action = sourceOnly(p) ? `<a class="button" href="${gitUrl(p)}" target="_blank" rel="noopener noreferrer">${icon("repository",16)}View on GitHub</a>` :
    repo && (ready || protectedReview(p)) ? github.action || "" : ready ? `<button class="primary" data-approve>${icon("releases")}Approve &amp; package</button>` :
    done ? download(p,p.releases.at(-1)) : `<button class="primary" data-copy>${icon("copy")}Copy Codex prompt</button>`;
  const diff = repo && !p.error ? `<button class="${(ready||completed) && !github.action?"primary":"button"}" data-diff>${icon("diff")}${ready||completed?"Local diff":"View diff"}</button>` : "";
  const preview = (ready||done) && p.template==="web" ? `<button class="button" data-preview>${icon("eye")}Preview app</button>` : "";
  const handoff = ready || done || protectedReview(p) || sourceOnly(p) ? "" : `<div class="handoff"><b>Build in Codex</b>
      <p>Use this prompt for manual coordination in Codex. The background worker handles queued tasks.</p>
      <code id="prompt">${h(p.prompt)}</code></div>`;
  const review = ready||done||completed ? `<h3>Review note</h3><p>${h(p.review)}</p>` : "";
  const log = p.check ? `<details><summary>Test log · ${tests(p)}</summary><pre>${h(p.check.log)}</pre></details>` : "";
  show(`${projectIcon(p)}${h(p.name)}`, `<div class="meta">${stage(p)}<span class="type">${icon(p.template,16)}${types[p.template]}${repo?" · "+modeLabel(p):""}</span><span>${tests(p)}</span></div>
    <div class="actions">${action}${diff}${preview}<a class="button" href="#orchestration/${p.id}">${icon("orchestration",16)}Orchestration</a>${allowRevision?'<button class="button" data-revise>Request changes</button>':""}</div>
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
function search(forTask=false) {
  const title=forTask?"Choose a project":"Search projects and tasks";
  show(title,`<input type="search" id="query" role="combobox" aria-autocomplete="list" aria-expanded="true"
    aria-controls="results" autocomplete="off" aria-label="${title}"
    placeholder="${forTask?"Find a project for your task":"Find a project, repository or task"}">
    <div id="results" role="listbox" aria-label="Search results"></div>`);
  const q=$("#query"), results=$("#results");
  let index=0;
  function choose(i) {
    const items=results.querySelectorAll(".result");
    if (!items.length) return;
    items[index]?.setAttribute("aria-selected","false");
    index=(i+items.length)%items.length;
    items[index].setAttribute("aria-selected","true");
    q.setAttribute("aria-activedescendant",items[index].id);
    items[index].scrollIntoView({block:"nearest"});
  }
  q.oninput=()=>{
    const term=q.value.trim().toLowerCase();
    const rows=boards.filter(p=>(!forTask||!sourceOnly(p)) &&
      [p.name,p.brief,p.id,p.repository?.slug,p.repository?.branch].join(" ").toLowerCase().includes(term));
    const tasks=forTask||!term ? [] : boards.flatMap(p=>p.tasks.filter(t=>
      [t.title,t.id,t.branch,t.brief].join(" ").toLowerCase().includes(term)).map(t=>({p,t})));
    const group=(name,links)=>links.length ?
      `<div role="group" aria-label="${name}"><h3 class="result-group">${name}</h3>${links.join("")}</div>`:"";
    let id=0;
    const attrs=()=>`id="result-${++id}" class="result" role="option" aria-selected="false" tabindex="-1"`;
    results.innerHTML=group("Projects",rows.map(p=>
      `<button data-${forTask?"create-for":"open"}="${h(p.id)}" ${attrs()}>${projectIcon(p)}<strong>${h(p.name)}</strong>${boardStatus(p)}</button>`))+
      group("Tasks",tasks.map(({p,t})=>
        `<a href="${h(boardHref(p,t))}" ${attrs()}>${icon("activity",18)}<strong>${h(p.name)} · ${taskTitle(t)}</strong>${taskStatus(t.status)}</a>`)) ||
      `<p role="status">No matching ${forTask?"projects":"projects or tasks"}.</p>`;
    q.removeAttribute("aria-activedescendant");
    index=0;
    choose(0);
  };
  q.onkeydown=event=>{
    if (event.isComposing) return;
    if (event.key==="ArrowDown"||event.key==="ArrowUp") {
      event.preventDefault();
      choose(index+(event.key==="ArrowDown"?1:-1));
    } else if (event.key==="Enter") {
      event.preventDefault();
      results.querySelector('[aria-selected="true"]')?.click();
    }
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
    if (path==="/api/new") { dialog.close(); location.hash=boardHref(p); }
    else details(p);
  } catch(err) { fail(err); }
  finally { button.disabled = false; }
}
function mobileMenu() { return matchMedia("(max-width: 840px)").matches; }
function syncMenu() {
  const mobile=mobileMenu();
  if (!mobile) document.body.classList.remove("menuopen");
  const expanded=mobile?document.body.classList.contains("menuopen"):!document.body.classList.contains("collapsed");
  $("#menu").setAttribute("aria-expanded",String(expanded));
  $("#side").inert=!expanded;
  $("#workspace").inert=mobile && expanded;
}
function closeMenu() {
  if (!document.body.classList.contains("menuopen")) return;
  document.body.classList.remove("menuopen");
  syncMenu();
  $("#menu").focus({preventScroll:true});
}
function toggleMenu() {
  if (mobileMenu() && document.body.classList.contains("menuopen")) return closeMenu();
  document.body.classList.toggle(mobileMenu() ? "menuopen" : "collapsed");
  syncMenu();
  if (mobileMenu()) $("#side a[aria-current]")?.focus();
}
window.addEventListener("resize",syncMenu);
document.addEventListener("click", async event=>{
  const el = event.target.closest("a,button");
  if (!el) return;
  const d = el.dataset;
  try {
    if (el.id==="skip-main") {
      event.preventDefault();
      closeMenu();
      main.focus({preventScroll:true});
      window.scrollTo(0,0);
      return;
    }
    if (el.matches("a[href^='#']")) {
      if (dialog.open) dialog.close();
      if (el.hash==="#projects") {
        if (el.closest("#navigation") || page!=="project") { filter="all"; projectQuery=""; }
        if(page==="projects") render();
      }
      closeMenu();
    }
    if (el.id==="menu" || el.id==="scrim") toggleMenu();
    if (el.id==="search") search();
    if ("quickTask" in d) search(true);
    if ("createFor" in d) {
      const project=boards.find(p=>p.id===d.createFor);
      if (!project) throw Error("Project unavailable. Refresh and try again.");
      taskForm(project);
    }
    if ("clearHistory" in d) {
      const search=$("[data-history-search]");
      search.value="";
      $("[data-history-filter]").value="all";
      updateHistory();
      search.focus();
    }
    if ("taskNew" in d) taskForm(boardFromHash(),{mode:d.taskNew});
    if ("taskRetry" in d) {
      const p=boardFromHash();
      taskForm(p,p.tasks.find(t=>t.id===d.taskRetry));
    }
    if ("taskCancel" in d) {
      const p=boardFromHash(),task=p.tasks.find(t=>t.id===d.taskCancel);
      if(task?.status!=="queued") throw Error("This task has already left the queue.");
      show("Cancel queued task?",`<form id="cancel-task" data-id="${h(task.id)}" data-project="${h(p.id)}">
        <p>Remove <strong>${taskTitle(task)}</strong> from the queue for ${h(p.name)}? It will stay in task history.</p>
        <div class="actions right"><button type="button" class="button" data-close>Keep queued</button><button class="primary">Cancel task</button></div></form>`);
    }
    if ("new" in d) newProject(d.new);
    if ("importRetry" in d) {
      const row=imports.find(r=>r.id===d.importRetry && r.status==="failed");
      if (!row) throw Error("Refresh the project list and try again.");
      newProject("github");
      const form=$("#import-project");
      form.elements.url.value="https://github.com/"+row.slug;
      return importProject(form);
    }
    if ("importDismiss" in d) {
      el.disabled=true;
      try {
        await request("/api/import/dismiss",{id:d.importDismiss});
        await refresh(true);
      } finally { el.disabled=false; }
    }
    if ("savedDiff" in d) {
      const p=boardFromHash(),t=p.tasks.find(t=>t.id===d.savedDiff);
      const file=await request("/api/task-diff/"+p.id+"/"+encodeURIComponent(t.id));
      if(file.revision!==t.verified_snapshot) throw Error("Review changed. Refresh the project.");
      if(el.isConnected&&!dialog.open) {
        show(`${icon("diff")}${taskTitle(t)} · Saved diff`,`<p class="patch-base">${h(t.branch)}</p><pre id="patch"></pre>`,"wide");
        renderPatch(file.text);
      }
    }
    if ("details" in d) projectDetails(boards.find(p=>p.id===d.details));
    if ("open" in d) {
      if(dialog.open) dialog.close();
      const project=boards.find(p=>p.id===d.open);
      if (!project) throw Error("Project unavailable. Refresh and try again.");
      location.hash=boardHref(project);
    }
    if ("filter" in d) {
      filter=d.filter;
      if (page==="projects") render();
      else { projectQuery=""; location.hash="projects"; }
    }
    if ("clearProjects" in d) {
      filter="all";
      projectQuery="";
      render();
      $("[data-project-search]")?.focus();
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
    if ("copy" in d) {
      const copied = "Prompt copied";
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
  if (event.target.matches("#project-task-form,#cancel-task")) return saveTask(event.target,event.submitter);
  if (event.target.id==="run-form") return saveRun(event.target,event.submitter);
  if (event.target.id==="import-project") return importProject(event.target);
  const body = Object.fromEntries(new FormData(event.target));
  if (event.target.id==="create") save("/api/new",body,event.submitter);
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
  if (dialog.open || event.isComposing || event.defaultPrevented) return;
  if (event.key==="Escape") return closeMenu();
  if (event.target.matches?.("input,textarea,select") || event.target.isContentEditable) return;
  if (event.key==="/" || ((event.ctrlKey||event.metaKey) && event.key==="k")) {
    event.preventDefault();
    closeMenu();
    search();
  }
});
$("#menu").innerHTML=icon("menu",19);
$("#help").innerHTML=icon("help",20);
$("#search").innerHTML=icon("search",16)+'<span>Search projects and tasks</span><kbd>/</kbd>';
$("#search").setAttribute("aria-label","Search projects and tasks");
$("#search").setAttribute("aria-keyshortcuts","/ Control+k Meta+k");
let boardPosition;
function rememberBoard() {
  const board=$(".task-layout[data-board]");
  if(!board || board.dataset.board!==boardFromHash()?.id) {
    boardPosition=undefined;
    return;
  }
  if(board.classList.contains("task-focused") && matchMedia("(max-width: 760px)").matches) {
    // A direct link has no previous scroll position. Return to that task's row.
    boardPosition??={id:board.dataset.board,link:board.querySelector(".task-list a[aria-current]")?.hash};
    return;
  }
  boardPosition={id:board.dataset.board,y:window.scrollY,link:document.activeElement?.closest(".task-list a")?.hash||location.hash,
    offsets:new Map([...board.querySelectorAll("[data-list]")].map(list=>[list.dataset.list,list.scrollTop]))};
}
function focusBoard() {
  const board=$(".task-layout[data-board]");
  if(!board) return false;
  if(board.classList.contains("task-focused") && matchMedia("(max-width: 760px)").matches) {
    const detail=$("#task-detail");
    const target=detail.querySelector(".task-back") || detail.querySelector("a,button") || detail;
    target.focus({preventScroll:true});
    window.scrollTo(0,0);
    if(target.getBoundingClientRect().bottom>window.innerHeight-16) detail.scrollIntoView({block:"start"});
    return true;
  }
  if(boardPosition?.id!==board.dataset.board) return false;
  const link=[...board.querySelectorAll(".task-list a")].find(a=>a.hash===boardPosition.link);
  if(!boardPosition.offsets) {
    link?.focus({preventScroll:true});
    link?.scrollIntoView({block:"nearest"});
    return !!link;
  }
  for(const list of board.querySelectorAll("[data-list]"))
    list.scrollTop=boardPosition.offsets.get(list.dataset.list)||0;
  link?.focus({preventScroll:true});
  window.scrollTo(0,boardPosition.y);
  return true;
}
window.addEventListener("hashchange",()=>{
  rememberBoard();
  closeMenu();
  dialog.close();
  render();
  main.focus({preventScroll:true});
  if (!focusBoard()) window.scrollTo(0,0);
});
document.addEventListener("click", e=>{ if (e.target.closest("[data-reconnect]")) wake(); });
document.addEventListener("visibilitychange", wake);
window.addEventListener("focus", wake);
window.addEventListener("pageshow", e=>{ if (e.persisted) wake(); });
window.addEventListener("online", wake);
window.addEventListener("offline", ()=>connection(++requestId, "offline"));
refresh(true);

