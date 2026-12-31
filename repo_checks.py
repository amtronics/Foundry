"""Fixed, offline repository checks for Foundry's Linux cloud workspace.

Each step gets a fresh writable overlay of the same source snapshot. Only the
installer can populate the temporary node_modules directory. No Git checkout,
Docker socket, host home, external network or service credentials are mounted.
"""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import subprocess
import tempfile

import factory as f
import check_profiles as profiles

TOOLS = f.ROOT / ".cloud"
PNPM = profiles.PNPM
VOICE = profiles.VOICE

# Vitest 5 writes a file even without --outputFile. Read the file inside
# the sandbox and forward only its bytes on a separate stdout channel.
_VITEST = """
const { spawnSync } = require('node:child_process');
const { readFileSync } = require('node:fs');
const report = '/tmp/vitest.json';
const result = spawnSync(process.execPath, [...process.argv.slice(1), '--outputFile='+report],
                         {stdio:['ignore', 2, 2]});
if (result.status != null && require("node:fs").existsSync(report)) process.stdout.write(readFileSync(report));
process.exitCode = result.status ?? 1;
"""


# pg_ctl uses /bin/sh internally. These fixed arguments start a fresh instance
# inside this invocation's private network and tmpfs. No listener on the host.
_POSTGRES = """
const {execFileSync, spawnSync} = require('node:child_process');
const run = (cmd, args) => execFileSync('/pg/bin/'+cmd, args, {stdio:'ignore'});
const root = ['-D', '/tmp/data'];
async function integration() {
  run('initdb', [...root, '-U', 'postgres', '--no-locale', '-E', 'UTF8', '--auth=trust', '--no-sync']);
  run('pg_ctl', [...root,'-l','/tmp/pg.log','-o','-F -p 5432 -h 127.0.0.1 -k /tmp','-w','start']);
  try {
    const db = new (require('pg').Client)({host:'127.0.0.1', user:'postgres', database:'postgres'});
    await db.connect();
    try {
      const result = await db.query('SHOW server_version_num');
      if (Math.floor(Number(result.rows[0].server_version_num)/10000) !== 18) throw Error('PostgreSQL 18 required');
      await db.query('CREATE DATABASE voiceos_dashboard_test');
    } finally {
      await db.end();
    }
    process.exitCode = spawnSync(process.execPath, process.argv.slice(1), {
      stdio:'inherit',
      env:{...process.env, DASHBOARD_TEST_PORT:'5432', DASHBOARD_TEST_PASSWORD:'disposable-only'}
    }).status ?? 1;
  } finally {
    run('pg_ctl', [...root, '-m', 'immediate', '-w', 'stop']);
  }
}
integration().catch(() => { process.exitCode = 70; });
"""


def validate(p, files):
    """Do not turn package scripts, repository config or briefs into shell commands."""
    profile = p["repository"]["profile"]
    if profile not in {"node", "voiceos", "static", "foundry"}:
        raise f.Problem("Unsupported repository verification profile.")
    for name in files:
        parts = name.split("/")
        if (any(s in {"", ".", "..", ".git", "node_modules", ".npmrc", ".pnpmfile.cjs", ".pnpmfile.mjs"}
                or (s.startswith(".env") and s != ".env.example") for s in parts)
                or "\\" in name or "\0" in name):
            raise f.Problem("Unsafe source path, dependency directory or local configuration in the snapshot.")
    repo = p["repository"]
    if profile == "foundry" or repo.get("slug", "").casefold() == profiles.FOUNDRY_SLUG.casefold():
        if (profile != "foundry" or repo.get("slug", "").casefold() != profiles.FOUNDRY_SLUG.casefold()
                or repo.get("base") != "main" or not repo.get("check_profile")):
            raise f.Problem("Expected a pinned Foundry main checkout with automatic checks.")
    hokm = repo.get("slug","").casefold() == profiles.HOKM_SLUG.casefold()
    if hokm and "check_profile" not in repo:
        raise f.Problem("Register Hokm with automatic checks.")
    if profile == "static" and "check_profile" not in repo:
        raise f.Problem("Register static sites with automatic checks.")
    if "check_profile" in repo:
        try:
            expected = profiles.require_ready(profiles.analyse(repo["slug"], repo["commit"], files,
                                               unit_only=profile == "voiceos" and not repo["postgres"]))
        except ValueError as exc:
            raise f.Problem(str(exc)) from None
        if profile != expected["profile"] or profiles.public_plan(expected) != repo["check_profile"]:
            raise f.Problem("Verification inputs changed. Review the generated profile on a fresh base.")
    if profile in ("static", "foundry"):
        return False, {}
    try:
        pkg = json.loads(files["package.json"])
        scripts = pkg["scripts"]
        if not isinstance(scripts, dict):
            raise ValueError()
    except (KeyError, ValueError, TypeError, RecursionError):
        raise f.Problem("A valid package.json with scripts is required.") from None
    if profile == "voiceos":
        for name, command in VOICE.items():
            if scripts.get(name) != command:
                raise f.Problem(f"VoiceOS {name} changed. Review the pinned check profile.")
    elif scripts.get("test") not in ("vitest run", "node --test"):
        raise f.Problem("The Node profile supports node --test or vitest run.")
    dependencies = any(pkg.get(k) for k in ("dependencies", "devDependencies", "optionalDependencies"))
    install = profile == "voiceos" or scripts.get("test") == "vitest run" or dependencies
    version = "10.32.1" if hokm else PNPM
    if install and (not files.get("pnpm-lock.yaml") or pkg.get("packageManager") != f"pnpm@{version}"):
        raise f.Problem(f"Pin pnpm@{version} and provide pnpm-lock.yaml for offline verification.")
    return install, scripts


def _sandbox(base, *, install=False, postgres=False):
    node = shutil.which("node")
    if not node:
        raise f.Problem("Node 24 is required in the cloud environment.")
    cmd = [
        sys.executable, "-I", "-B", str(f.ROOT / "sandbox_guard.py"),
        "/usr/bin/prlimit", "--fsize=67108864", "--core=0", "--",
        "/usr/bin/bwrap", "--unshare-user", "--unshare-all", "--disable-userns",
        "--new-session", "--die-with-parent", "--cap-drop", "ALL",
        "--ro-bind", "/usr/lib/x86_64-linux-gnu", "/usr/lib/x86_64-linux-gnu",
        "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/lib", "lib",
        "--symlink", "usr/lib64", "lib64", "--ro-bind", str(Path(node).resolve()), "/bin/node",
        "--ro-bind", "/usr/share/zoneinfo", "/usr/share/zoneinfo",
        "--proc", "/proc", "--dev", "/dev", "--size", "1073741824", "--tmpfs", "/tmp",
        "--overlay-src", str(base / "source"), "--tmp-overlay", "/app", "--chdir", "/app",
        "--ro-bind", str(base / "passwd"), "/etc/passwd",
        "--ro-bind", str(base / "hosts"), "/etc/hosts", "--clearenv",
        "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/bin", "--setenv", "CI", "true",
        "--setenv", "LANG", "C.UTF-8", "--setenv", "TZ", "UTC", "--setenv", "NO_COLOR", "1",
    ]
    if install:
        pnpm = TOOLS / "toolchain/node_modules/pnpm"
        if not (pnpm / "bin/pnpm.mjs").is_file() or not (TOOLS / "pnpm-store/v11").is_dir():
            raise f.Problem("Missing offline pnpm toolchain or store. Refresh the approved dependency cache.")
        try:
            version = json.loads((pnpm / "package.json").read_bytes())["version"]
        except (KeyError, ValueError, TypeError, RecursionError):
            raise f.Problem("Invalid pnpm tooling manifest. Restore the offline toolchain.") from None
        if version != PNPM:
            raise f.Problem(f"Foundry requires its pinned pnpm@{PNPM} installation.")
        cmd += ["--ro-bind", str(pnpm), "/pnpm",
                "--overlay-src", str(TOOLS / "pnpm-cache"), "--tmp-overlay", "/cache",
                "--overlay-src", str(TOOLS / "pnpm-store"), "--tmp-overlay", "/store",
                "--bind", str(base / "modules"), "/app/node_modules"]
    else:
        cmd += ["--overlay-src", str(base / "modules"), "--tmp-overlay", "/app/node_modules"]
    if (base / "runner.mjs").is_file():
        cmd += ["--ro-bind", str(base / "runner.mjs"), "/runner.mjs"]
    if postgres:
        pg = TOOLS / "pg18"
        if not all((pg / "bin" / exe).is_file() for exe in ("initdb", "pg_ctl", "postgres")):
            raise f.Problem("PostgreSQL 18 tools missing. Cannot run the requested integration suite.")
        cmd += ["--ro-bind", str(pg), "/pg", "--ro-bind", "/usr/bin/dash", "/bin/sh"]
    return cmd + ["--", "/bin/node"]


def _locations(base, diagnostic):
    # Only return paths confirmed present in the untouched source, never
    # assertion text, test data, absolute host paths or package output.
    locations = set()
    pattern = rb"(?:^|[\s(\"'])(?:/app/)?([a-zA-Z0-9_./-]{1,200}\.[cm]?[jt]sx?)(?:[:(](\d{1,7})[:,](\d{1,7}))?"
    for match in re.finditer(pattern, diagnostic, re.M):
        path = match[1].decode()
        if path.startswith("/") or ".." in path.split("/") or not (base / "source" / path).is_file():
            continue
        point = f":{match[2].decode()}:{match[3].decode()}" if match[2] else ""
        locations.add(path + point)
        if len(locations) == 5:
            break
    return sorted(locations)


def _failure_info(base, data, errors):
    try:
        suites = json.loads(data)["testResults"]
        locations = []
        for suite in suites:
            if suite["status"] == "failed":
                locations.extend(_locations(base, json.dumps(suite).encode()))
            if len(locations) >= 5:
                break
        return ", ".join(locations[:5])
    except (TypeError, KeyError, ValueError, RecursionError):
        diagnostic = data[:65536] + errors
        codes = sorted(set(re.findall(rb"\b(?:TS[0-9]{4,5}|ERR_[A-Z_]{1,40}|EAI_AGAIN|ECONNREFUSED)\b", diagnostic)))
        return ", ".join(_locations(base, diagnostic) + [c.decode() for c in codes[:5]])


def _run(base, name, args, **options):
    cmd = _sandbox(base, **options) + args
    # Do not echo untrusted stdout or stderr, which may include caller data.
    with tempfile.TemporaryFile(dir=base) as out, tempfile.TemporaryFile(dir=base) as err:
        try:
            result = subprocess.run(cmd, cwd=base, env={}, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=err, timeout=180)
        except subprocess.TimeoutExpired:
            raise f.Problem(f"{name} exceeded its 180 second limit.") from None
        except OSError:
            raise f.Problem("Cannot start the required Bubblewrap sandbox.") from None
        out.seek(0)
        data = out.read(8_000_001)
        if result.returncode:
            err.seek(0)
            errors = err.read(65536)
            if b"bwrap:" in errors:
                raise f.Problem("Bubblewrap isolation is unavailable. Run checks on a supported cloud host.")
            if options.get("install"):
                raise f.Problem("Frozen offline install failed. Check the lockfile and refresh the approved cache.")
            if options.get("postgres") and result.returncode == 70:
                raise f.Problem("Could not prepare the disposable PostgreSQL 18 database.")
            suffix = _failure_info(base, data, errors)
            raise f.Problem(f"{name} exited with status {result.returncode}. {suffix}".strip())
        if len(data) > 8_000_000:
            raise f.Problem(f"{name} output exceeded the reporting limit.")
        return data


def _vitest(data):
    try:
        report = json.loads(data)
        count, skipped = report["numPassedTests"], report["numPendingTests"]
        if (report["success"] is not True or report["numFailedTests"] or report.get("numTodoTests")
                or report.get("numFailedTestSuites")
                or type(count) is not int or count < 1 or type(skipped) is not int or skipped < 0
                or report["numTotalTests"] != count + skipped):
            raise ValueError()
        results = [test["status"] for suite in report["testResults"] for test in suite["assertionResults"]]
        if results.count("passed") != count or len(results) != count + skipped:
            raise ValueError()
        return count, skipped
    except (ValueError, KeyError, TypeError, RecursionError):
        raise f.Problem("Vitest returned no passing tests or inconsistent evidence.") from None


# Keep Node's discovery and per-file process isolation. Only child summaries
# count. The global total also includes files without a single registered test.
_NODE_TESTS = """
import {run} from 'node:test';
let count = 0, success = false;
for await (const {type, data} of run({concurrency: 4})) {
  if (type === 'test:fail' && data.file) console.error(data.file);
  if (type !== 'test:summary') continue;
  const {passed, skipped, todo, cancelled} = data.counts;
  if (data.entryFile) count += passed;
  else success = data.success && !skipped && !todo && !cancelled;
}
if (success && count > 0) console.log(count);
else process.exitCode = 1;
"""


def static_script():
    # The runner is installed alongside this module, outside the repository.
    return Path(__file__).with_name("static_check.mjs").read_text(encoding="utf-8")


def static_result(files, output):
    if not re.fullmatch(rb"[1-9]\d{0,7}\n", output):
        raise f.Problem("Static website checks returned inconsistent evidence.")
    steps = [dict(name=profiles.LABELS[key], status="passed") for key in profiles.STATIC_STEPS]
    return dict(passed=True, count=int(output), revision=f.digest(files), steps=steps, skipped=[],
                log=f"{int(output)} static website checks passed offline.")


def check(p, files):
    install, scripts = validate(p, files)
    if p["repository"]["profile"] == "foundry":
        from worker.foundry_checks import verify
        from worker.service import box, PY, NODE
        return verify(files, box, PY, NODE)
    if p["repository"].get("slug","").casefold() == profiles.HOKM_SLUG.casefold():
        from hokm_runner import verify
        return verify(files, p["repository"]["check_profile"])
    voice = p["repository"]["profile"] == "voiceos"
    postgres = voice and p["repository"].get("postgres", True)
    steps, skipped = [], []

    with tempfile.TemporaryDirectory(dir=f.PROJECTS, prefix=".verify-") as tmp:
        base = Path(tmp)
        source = base / "source"
        (source / "node_modules").mkdir(parents=True)
        (base / "modules").mkdir()
        (base / "passwd").write_text(f"runner:x:{os.getuid()}:{os.getgid()}::/tmp:/bin/sh\n")
        (base / "hosts").write_text("127.0.0.1 localhost\n::1 localhost\n")
        for name, data in files.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        def run(name, args, **options):
            data = _run(base, name, args, **options)
            steps.append({"name": name, "status": "passed"})
            return data

        if not run("Node.js 24", ["--version"]).startswith(b"v24."):
            raise f.Problem("The isolated runner requires Node.js 24.")
        if p["repository"]["profile"] == "static":
            (base / "runner.mjs").write_text(static_script(), encoding="utf-8")
            return static_result(files, _run(base, "Static website checks", ["/runner.mjs"]))
        if install:
            cache = TOOLS / "pnpm-cache"
            if not (cache / "lockfile-verified.jsonl").is_file():
                raise f.Problem("Provide the approved pnpm policy cache before verification.")
            if voice:
                for name in ("pnpm-lock.yaml", "pnpm-workspace.yaml"):
                    if not (cache / name).is_file() or (cache / name).read_bytes() != files.get(name):
                        raise f.Problem("VoiceOS dependency policy or lock changed. Refresh the approved cache.")
            run("Frozen offline install", ["/pnpm/bin/pnpm.mjs", "install", "--frozen-lockfile", "--offline",
                "--ignore-scripts", "--ignore-pnpmfile", "--package-import-method=copy",
                "--store-dir=/store", "--cache-dir=/cache", "--fetch-retries=0"], install=True)
        required = p["repository"].get("check_profile", {}).get("required", [])
        if voice or "typecheck" in required:
            run("typecheck", ["node_modules/typescript/bin/tsc", "--noEmit"])
        if voice or "lint" in required:
            run("lint", ["node_modules/eslint/bin/eslint.js", "."])
        if voice:
            run("prompts:check", ["--import", "tsx", "scripts/prompts.ts", "check"])
            browser = sorted(n for n in files if re.fullmatch(r"public/(workshop/)?[^/]+\.js", n))
            if not browser:
                raise f.Problem("Missing VoiceOS browser scripts.")
            for path in browser:
                _run(base, "browser syntax", ["--check", path])
            steps.append({"name": f"Browser syntax ({len(browser)} files)", "status": "passed"})

        if not voice and scripts["test"] == "node --test":
            (base / "runner.mjs").write_text(_NODE_TESTS)
            data = run("node --test", ["/runner.mjs"])
            if not re.fullmatch(rb"[1-9]\d{0,7}\n", data):
                raise f.Problem("Node tests returned inconsistent results.")
            count = int(data)
        else:
            args = ["--input-type=commonjs", "-e", _VITEST, "--",
                    "node_modules/vitest/vitest.mjs", "run", "--reporter=json", "--maxWorkers=4"]
            label = "test:unit" if voice else "test"
            if postgres:
                label = "test:ci (PostgreSQL 18)"
                args = ["--input-type=commonjs", "-e", _POSTGRES, "--", *args, "--mode", "integration"]
            count, pending = _vitest(run(label, args, postgres=postgres))
            if pending and (postgres or not voice):
                raise f.Problem(f"Vitest skipped {pending} tests in a required suite.")
            if voice and not postgres:
                skipped.append(f"PostgreSQL integration disabled. Vitest skipped {pending} tests.")
        if voice or "build" in required:
            run("build", ["node_modules/typescript/bin/tsc", "-p", "tsconfig.build.json"])
        if voice:
            skipped.append("Browser end-to-end tests and container checks remain with GitHub Actions.")

    log = "\n".join(f"PASS  {s['name']}" for s in steps) + f"\n{count} tests passed"
    log += "".join(f"\nSKIP  {item}" for item in skipped)
    return dict(passed=True, count=count, log=log, steps=steps, skipped=skipped, revision=f.digest(files))

