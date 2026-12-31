# Foundry

Foundry coordinates development tasks with a private dashboard, a Python CLI and an isolated background worker. Each project has its own queue, progress, check results and history. The hosted service can import GitHub repositories and prepare draft pull requests. Local templates also support reviewed source ZIPs.

## Updating Foundry

The canonical source for the dashboard, app and worker is [amtronics/Foundry on main](https://github.com/amtronics/Foundry/tree/main). The [Foundry project](https://foundry.amintronics.uk/#project/foundry-dashboard) keeps its original dashboard task history.

1. Open that project and select **New task**. Use **Maintain** or **Extend** for code changes. **Verify only** runs checks without publishing a PR.
2. The worker checks GitHub main and creates an isolated worktree for each new change. Prior revisions and worktrees stay available for review. If the base moves while a proposal is under review, the worker stops publication so the work can be checked again on the new base.
3. After checks and reviews pass, use **Review on GitHub** to inspect the draft. **Request changes** updates an open draft. A new task starts from main and does not assume that other drafts have merged.
4. Merge only after review. Deployment is a separate owner action. Deploy from the selected merged commit and keep a rollback copy of the previous source. Never copy the running projects, queue, sessions, credentials, private source or host configuration into Git.

The [worker guide](worker/README.md) describes the two execution environments, source layout and checks.

## Working with an existing GitHub repository

On the hosted dashboard, select **New project → GitHub**, paste a link such as `https://github.com/owner/project`, then select **Add project**. Private repositories work when the worker’s connected GitHub account can read them. Use the ordinary repository link without credentials, a branch path or query parameters.

The worker pins the tip of the default branch, creates a dedicated worktree and selects checks automatically. Supported projects get an initial verification in their task queue. Repositories without a compatible offline runner open for source browsing and show what needs setup. You can close the dialog and follow progress or retry under **Projects**. Pasting the same link reopens the existing project and preserves its revision and history.

Choose **Extend** for a feature or **Maintain** for a fix, test or refactoring task. To create a new app from a template, use **New project → Template**. For manual registration in a local workspace, use the CLI below.

Use **Review on GitHub** for the current diff. Choose **New task** to start a fresh worktree, or **Request changes** to keep existing edits on the current draft. Other registered repositories stay pinned to their imported revision unless explicitly refreshed.

```sh
python3 -B factory.py show example
python3 -B repository.py diff example
python3 -B repository.py check example
```

The last command runs a fresh isolated check without advancing the graph. For a new project the command looks like this.

```sh
python3 -B repository.py add 'Example service' --id example --repo OWNER/REPO --mode extend --hold --split --brief 'Describe the feature, its limits and the evidence required.'
```

- The registrar accepts a GitHub slug and a simple base branch (default `main`). It clones a primary checkout inside the project, verifies a dedicated `codex/` worktree against the remote-tracking commit, and pins that commit. No credentials are saved by Foundry. Git must already have noninteractive HTTPS read access. A later change upstream never silently replaces local work. Use a fresh project to start from a newer base. Failed setups preserve their files for inspection.
- Omit `--hold` to enter the queue immediately. Use **Resume** on a held project when ready. `--split` adds frontend and database workers to the implementation and QA jobs. Each writer receives an isolated worktree at the pinned commit with the latest accepted changes copied in. QA owns test paths, frontend owns public, frontend, client and web directories, database owns SQL, migrations, db, prisma and database.ts. Other implementation belongs to the developer. Checks integrate their files before independent reviews. A coordinator must inspect the proposed work. Agents must leave the primary checkout and all other worktrees alone.
- Review includes tracked and nonignored new files, deletions and binary Git patches. A checkout supports up to 5,000 files and 64 MiB. Submodules, links, mode changes, common private configuration files and writes to protected paths such as workflows, dependency manifests and deployment scripts are refused. Never put secrets in the repository, the brief or handoffs. The dashboard is for the owner alone.
### Review changes in GitHub

The final `crew.py dispatch` opens a draft PR for each nonempty repository change after the configured checks and agent reviews pass. Choose **Review on GitHub** in the dashboard to see **Files changed**. GitHub may run the repository's CI on the new branch or PR. You decide whether to merge. Foundry never approves, merges, changes the base branch or deploys.

The coordinator needs a noninteractive GitHub CLI connection with read access to the pinned base and permission to write the working branch and open PRs on that repository. It checks the local and remote trees, saves the PR number, URL, branch, revision and commit, and reuses an existing match. The offline verification sandbox receives no GitHub credentials.

**Request changes** keeps edits on the same project. A subsequent checked revision fast-forwards the same draft only if the recorded head and base still match. A collaborator's changes, a closed PR, or a PR already marked ready for review prevent automatic updates. A fresh task after a merge should use a new ID on the current main branch. When a change has no diff, Foundry leaves previous PRs alone. Local-only templates have no GitHub destination and retain their existing review workflow.

If coordination stops after reaching review, the pending request persists and the next scheduled run can deliver it. Check `pull_request.state` and `reason` in `factory.py show ID`. After fixing a blocked delivery, use `python3 -B github_review.py ID --expect-run RUN`. The command checks for a matching branch and PR before writing. Add `--existing-only` to link an existing exact match without GitHub writes. Use `python3 -B repo_handoff.py ID --version VERSION` only if a separate local patch and manifest are needed.

### Verification profiles

The **voiceos** profile pins Node 24, pnpm 11.19.0 and reviewed dependency inputs. It runs an offline install with lifecycle scripts disabled, type checking, lint, prompt validation, browser script syntax, Vitest integration checks using a fresh private PostgreSQL 18 instance, and a TypeScript build. `--unit-only` explicitly selects the smaller suite and records database skips. Browser end-to-end, rollback and Docker checks remain with GitHub Actions. No production database, telephony, service login or deployment access is needed.

The **node** profile supports an existing package with a `node --test` or `vitest run` test script. Dependencies require the pinned pnpm version and a reviewed, cached registry-only lock. Other languages, package managers and custom workflows need a dedicated profile. Project scripts never become shell commands on the host.

Repository checks use Bubblewrap namespaces with external networking disabled on x86-64 Linux. The process sees a fresh source overlay, the fixed runner and its test dependencies. It cannot reach the real workspace, host home, database, credentials or Docker socket. A missing sandbox or missing tools stop verification. The project is still private data. Review the source and restrict host access to trusted operators.

For a fresh workspace, use Git, Python 3.11+, Node 24, npm, prlimit and Bubblewrap with user namespaces and temporary overlay support. After inspecting the pinned input files, run `python3 -B prepare_checks.py ID --revision REVISION` using the exact source revision from `show`. This explicit online preparation downloads the locked tools and registry packages into a temporary directory and installs the offline cache under `.cloud/`. It refuses to switch the cache while jobs are active. Use it before resuming held jobs and after dependency changes. The cache holds one approved VoiceOS lock and a compatible dependency set at a time. Existing workspaces keep the previous tools for recovery. Store the factory and its private project directories at stable absolute paths.

### GitHub status and completion

The dashboard checks tracked reviews in the background every minute with a two-minute cooldown per PR. Scheduled queue checks also reconcile PRs before picking work, even if the queue is idle. The checks use read-only GitHub requests and leave approvals and merges to you. To refresh a specific review on demand, run `python3 -B pr_status.py ID`.

A matching merged PR marks its project and run **Completed**. The original revision, worker evidence, test results, and historical queue receipt remain intact. Ready, closed without merging, and externally changed PRs stay protected from automatic edits. Closed reviews can reopen. A different head, target, or local revision never counts as completion. On a connection error the dashboard keeps the last known status and retries. After a merge, register any follow-up work against a fresh base.

### Evidence for unattended runs

A scheduler launch, a saved coordination checkpoint and a successful test run are different evidence. Inspect the scheduled task history alongside `python3 -B cloud_queue.py status`. For a repository require a matching project, run, commit, revision, completed workers and `verified: true` at review. The local receipt alone cannot establish who started the coordinator. To reproduce that evidence independently run `python3 -B cloud_audit.py ID RUN LABEL` with an unused label. It repeats the isolated checks and writes an audit JSON only if the saved receipt, review and fresh counts agree. It leaves the reviewed branch and queue unchanged.

## Build your first template app

Open this folder in Codex. Try either prompt.

> Follow AGENTS.md and the software-factory skill. Create an offline interval timer as a new web project and stop for review.

> Use Foundry to build a web app that splits a dinner bill, including tax and a tip. Round to cents and show who gets any leftover cents. Test equal and unequal shares.

The same workflow is available from the dashboard. Choose **New project**, select a template and enter your brief. Open **Orchestration → Set up run** to customize the checks and limits. Select **Copy Codex prompt** and paste it into a chat attached to this workspace. A new project starts with a word counter to demonstrate the template. Creating the brief alone does not start an AI run.

Open the project to inspect its files, test log and review note. Web apps in review have a sandboxed preview. **Request changes** puts feedback into the queue for your next Codex prompt. **Approve & package** creates a versioned source ZIP in **Releases**. Packaging does not publish the app.

## Workspace data

A fresh checkout starts without projects. Use the dashboard or CLI to add your own. Keep project source, checkouts, release archives, queue state and local caches in the original workspace. The Git repository contains the factory, templates, tests and tools.

## Run locally

Use Python 3.11 or newer on Linux or macOS. Web checks also require Node.js 20 or newer. The included checks were run with Python 3.12 and Node.js 24. The factory uses standard libraries. No package installation is needed.

```sh
python3 -B factory.py serve
```

For local use open [the dashboard](http://127.0.0.1:3000/). On a Codex Cloud computer, use the authenticated preview link for the environment. The app reads project files from disk, so you can close it between builds. Keep this folder or a backup when you move workspaces.

### Sign in to the hosted dashboard

Open [Password settings](https://foundry.amintronics.uk/account/password) or choose **Account → Password** in the hosted dashboard. Verify your GitHub account, enter the same password twice and choose **Save password**. Use 15–128 characters. Letters and numbers are enough. You can use a few unrelated words. Other sessions are signed out when you save or remove the password.

Next time you open [Foundry](https://foundry.amintronics.uk/), enter just the password. You can still use **Sign in with GitHub**. If you forget the password, choose **Reset password with GitHub**. To return to GitHub-only access, open **Password**, expand **Remove password** and confirm.

Only the configured GitHub owner can manage password access. GitHub verification lasts ten minutes for these settings. After five unsuccessful password attempts, password sign-in pauses temporarily. GitHub stays available. The gateway keeps a salted scrypt verifier and throttling state in the existing private session database outside the workspace.

### Recovering dashboard access

The Codex Cloud preview uses its own sign-in. Foundry keeps a separate anti-forgery token in memory. After a server restart, a rejected stale token triggers one workspace refresh and one retry with the original version. The dashboard never replays an ambiguous write after losing a connection. Check the project before submitting again if a save was unconfirmed.

For an expired preview login, use **Open workspace** in the recovery banner. Sign in in the new tab and return to your original tab to keep an unsaved form. The dashboard checks again on focus and reconnects after interruptions. Closing or reloading the original tab discards unsaved input. No credentials or form data are written to browser storage. Keep access restricted to your authenticated preview or a trusted loopback connection.

## How the multi-agent run works

A run is saved with the project. The orchestrator records the plan, releases independent jobs, integrates the results, tests a copy of the release files and requires all configured reviews before submitting for human approval.

```text
           ┌─ Change jobs ────┐                  ┌─ Code review ─────┐
Plan ──────┤                  ├─ Verification ──┤                   ├─ Human approval
           └─ Test coverage ──┘                  └─ Security review ─┘
```

### One native agent per change

Write a brief or revision as a top-level bullet list or numbered list, with shared constraints in the introduction. Separate change requests saved while queued are also grouped into the next run. A two-change brief can look like this.

```text
Keep the existing CLI interface.
- Add a date filter to the export command.
- Document the new flag and examples.
```

Foundry turns each item into a separate implementation task with a stable ID and private staging copy. Single requests keep the original implementation task. For a multi-part prose request, the architect can also identify changes using a JSON plan. Pass the full JSON as the plan note.

```json
{"contract":"Share the same flag syntax and date format.","changes":[{"summary":"Add a date filter to the export command.","paths":["main.py"]},{"summary":"Document the new flag and examples.","paths":["README.md"]}]}
```

The engine preserves the order and text of any explicit list. Exact relative paths are optional. Changes sharing a declared file run in order. Independent changes can run concurrently up to the configured limit. A conflicting edit is rejected before integration. Test and specialist ownership remains separate. All required jobs feed a single verification and review gate. Oversized lists stop at the existing budget for a human decision.

The Codex coordinator launches a fresh native worker with each job’s `agent` name. The scheduler checks the lease and the submitted agent name for every change job and records the handoff. Names identify assignments. Only the coordinator can observe the native worker and inspect the actual result. Retries receive fresh names, leases and staging directories.

- **Workers.** The [role registry](roles.json) defines seven AI roles and a local test runner. Each task records its role, owner, dependencies, attempts and handoff. The owner identifies a particular attempt. On a new chat, Codex reconstructs the context from the project and prior handoffs. A claimed task is a reservation with an expiry time. The dashboard cannot observe a live model process.
- **Hosted execution.** The background worker picks up queued tasks independently of your browser or chat. It coordinates isolated assignments using the connected plan. The dashboard shows the worker status and saves task history. If access or usage limits interrupt work, check the worker status before retrying.
- **Local execution.** A Codex conversation with access to the workspace can coordinate native subagents. Closing the conversation leaves progress on disk. Use the project prompt to continue from the same files in a later session.
- **Isolation.** Implementation and QA work in separate copies under `projects/ID/.work/`. Each result can change only its own files. The scheduler rejects conflicting source edits and expired, replayed or revoked claims. Scratch copies are local and excluded from release ZIPs. Access controls are cooperative in this trusted workspace.
- **Recovery.** Failed tests or rejected reviews return the work to implementation and QA. A worker failure retries that role on the next dispatch. **Pause** revokes active claims. **Resume** keeps completed work. These actions change what the scheduler accepts, and cannot terminate a running Codex process. If an old session lost its lease, wait for expiry or use pause and resume to reclaim its work. Reclaiming spends a new attempt.
- **Limits.** Defaults allow two concurrent assignments per run, twenty minutes per claim, three attempts per task and fourteen attempts in total including test runs. Each required review counts as an attempt. Expired or paused claims still count. The default minimum is one passing test, and security review is on. Customize the limits at setup or on resume. Security review is fixed when a run starts. Budget exhaustion stops the run until you authorize **Retry run** with sufficient limits. These budgets measure tasks, not money or tokens.
- **History.** The task graph, settings, event log and latest results live in `projects/ID/project.json`. The project lock serializes state changes across processes. A revision archives the old run's handoffs and owners. Downloaded product ZIPs contain only the app files.

## Work from the terminal

These commands are also the interface Codex uses. Run them from this folder. The factory [skill](.agents/skills/software-factory/SKILL.md) describes the full workflow.

```sh
python3 -B factory.py list
python3 -B factory.py show example
python3 -B factory.py prompt example
python3 -B factory.py new "Tip calculator" --template web --brief "Split a restaurant bill fairly."
```

### Scheduler commands

The [Codex skill](.agents/skills/software-factory/SKILL.md) handles these steps in chat. To operate the scheduler yourself, replace ID, TASK and TOKEN with the project ID and the current job's task ID and lease. Keep the lease private. Each invocation reloads saved state. Dispatch reserves work immediately, including when invoked just to inspect its output. Use status for inspection.

```sh
python3 -B crew.py init ID --parallel 2 --min-tests 4 --minutes 20 --attempts 3 --budget 14
python3 -B crew.py status ID
python3 -B crew.py dispatch ID
python3 -B crew.py finish ID TASK --lease TOKEN --agent NAME --note "Plan, implementation evidence or review findings"
```

Repeat dispatch and handoff until the state reads `review`. Only the local runner can complete verification. Before dispatching after all write tasks, inspect the integrated code for unexpected behavior.

| Operation | Command |
| --- | --- |
| Extend a live claim | `python3 -B crew.py heartbeat ID TASK --lease TOKEN --note "Progress"` |
| Return a failed attempt | `python3 -B crew.py fail ID TASK --lease TOKEN --note "Reason"` |
| Request repairs as a reviewer | `python3 -B crew.py reject ID TASK --lease TOKEN --note "Required changes"` |
| Pause or resume | `python3 -B crew.py pause ID` or `python3 -B crew.py resume ID` |
| Authorize more attempts for a blocked run | `python3 -B crew.py retry ID --attempts 4 --budget 18` |

### Manual projects and approvals

Projects without a run can still use the original manual workflow. Orchestrated projects reject manual start, verification and submission. Revision and approval are shared by both workflows.

| Step | Command |
| --- | --- |
| Record a plan | `python3 -B factory.py start ID --plan "Design and acceptance criteria"` |
| Implement | Change files and tests in `projects/ID/app/`. Replace the starter README. |
| Test the files going into the ZIP | `python3 -B factory.py verify ID` |
| Submit after review | `python3 -B factory.py submit ID --note "Evidence and limitations"` |
| Request changes | `python3 -B factory.py revise ID --note "Changes to make"` |
| Package an approved review | `python3 -B factory.py approve ID --version VERSION` using the version from `show` |

To register an existing local product, put a copy in a new `projects/ID/app/` directory, then run `new` with a name, template, brief, `--id ID` and `--adopt`. Existing metadata is never reused for a new project.

## What template checks cover

- The Python template uses unittest discovery. The web template uses Node's built-in test runner with `*.test.js`, `*.test.mjs` or `*.test.cjs` files. Tests run in a temporary copy of the release files with a 60-second timeout. Include all needed assets. Tests should run offline.
- A plan, changed implementation, replacement tests, a project README and a successful test run are required. Skipped and empty runs are rejected. A passing suite does not prove that the brief is satisfied. Inspect the product before approval.
- Review applies to the tested bytes. A later source change blocks approval. A new review invalidates earlier approval requests. ZIPs contain the app, tests and README. The server verifies each ZIP's checksum before download.
- The app folder is limited to 500 files and 16 MB. The file types are listed in `factory.py`. Hidden files, dependency folders and caches are excluded. Symlinks in the release tree are rejected.

## Trust and scope

Use a single trusted workspace. Keep the local dashboard on loopback or behind the owner's authenticated preview. Only the hosted HTTPS gateway provides the GitHub and password controls. The browser cannot run arbitrary shell commands or initiate AI usage. The legacy template runner runs tests with your operating-system permissions. A temporary copy does not isolate hostile code. Inspect unfamiliar code before verification and keep secrets out of projects, test output and logs. People with workspace write access can change metadata. The approval process is a workflow safeguard, not an access-control system.

The templates cover offline browser apps and standard-library Python tools. Hosted backends, deployment, production monitoring and usage billing are outside this version.

## Optional Codex Cloud queue

The hosted dashboard already uses the [background worker](worker/README.md). For a separate Codex Cloud installation, point its scheduler at the same durable workspace as its dashboard. A source ZIP does not include a schedule. The web preview is optional.

Use `python3 -B cloud_queue.py status` from this folder to read the last check time, current reservation and up to 50 recent outcomes. These are local receipts, separate from Codex’s scheduled run history. An empty receipt list alone does not confirm an idle or successful run.

A scheduled coordinator calls `python3 -B cloud_queue.py begin` once. This operation can initialize the oldest eligible queued brief. It skips completed, approved, paused, blocked and in-review projects and projects with live claims, except for pending PR delivery on a completed repository review. For action `pull_request`, reconcile the draft with `github_review.py ID --expect-run RUN` and close the reservation. An active reservation prevents another cloud coordinator from starting during the next 55 minutes. If the action is `coordinate`, use the assigned project and run ID with the Codex skill, then call `python3 -B cloud_queue.py close PROJECT RUN START` with the exact values from the reservation. Closing records what the project actually reports. A receipt does not approve a release.

To hold a project out of scheduled work, initialize its run and pause it before the next check. Scheduled checks use Codex capacity. A check can report missing access, account limits or unavailable workers. The durable queue keeps work available for a later session.

## Check the factory

```sh
python3 -B -m unittest discover -v
node --check ui/app.js
```

The tests create disposable project directories and use loopback HTTP. They do not approve or change your active projects.
