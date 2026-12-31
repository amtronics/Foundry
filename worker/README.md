# Hosted worker

The worker runs the shared project queue. The web process and the scheduler use the same project directory. Both see it under `/workspace/factory/projects` so Git worktree paths stay valid. Project data, credentials, access settings and machine configuration live outside the source checkout.

## Updating Foundry

Use the [existing Foundry board](https://foundry.amintronics.uk/#project/foundry-dashboard). A new task checks `amtronics/Foundry:main` and gets an isolated worktree. Older pins remain available for task history. A verification task only runs checks. A change with a clean review and a nonempty diff goes to a draft on a `codex/foundry-task-…` branch. Use **Request changes** to revise that draft. Merging and deploying are separate owner decisions.

- `service.py` runs the host scheduler. It starts an offline coordinator and handles a fixed set of requests. The coordinator calls `foundry_source.py` to select a Git revision and reconcile draft status.
- `github_import.py` reads a bounded Git pack. `foundry_remote.py` restricts GitHub writes to the Foundry task workflow. GitHub authentication stays on the host.
- `foundry_checks.py` tests a source archive using the Python and Node images pinned in `service.py`. The test containers have no network or project mounts. They receive no host credentials. The installed check definitions stay in effect until an approved deployment replaces them.

## Tests

From the repository root, use an isolated Linux environment with Python 3.11 or later, Git and Node.js 24. Use disposable directories and no production credentials.

```sh
PYTHONPATH="$PWD:$PWD/worker" python3 -B -m unittest discover -s worker -v
python3 -B -m unittest discover -v
node --check ui/app.js
node --test tests/dashboard.test.cjs tests/static_check.test.mjs
```

Some development tests require Playwright with Chromium, PyJWT with its cryptography dependencies, or a Linux environment supporting nested sandbox tests. Check skipped cases separately. The hosted suites require passing tests and reject skipped cases.

## Deployment layout

Deploy an explicitly approved Git revision. Check for active jobs first, back up the installed sources and project metadata privately, then pause the scheduler while switching code. Keep the application directory read-only in the web and coordinator containers. Never mount a candidate checkout as the running application.

| Installed location | Tracked source |
| --- | --- |
| `/opt/foundry/app` | Root application modules, UI, templates and support files |
| `/usr/local/lib/foundry-worker` | Worker runtime modules and the executable `auth` launcher |
| `/usr/local/lib/foundry-worker/checks` | Identical copies of root `check_profiles.py`, `factory.py`, `hokm_runner.py`, `repo_checks.py` and `static_check.mjs` |
| `/etc/systemd/system/foundry-worker.service` | `worker/foundry-worker.service` |

Verify the file hashes against the approved Git tree, restart affected processes, check the protected dashboard and run a verification task. Record the deployed commit outside the checkout. Keep the previous source available for rollback. The optional Windows helper `login.py` uses a locally configured OpenSSH host alias named `foundry` with a trusted host key.
