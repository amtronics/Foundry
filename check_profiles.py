"""Static repository inspection shared by the dashboard, registrar and Windows worker.

Only reviewed check identifiers leave this module. Workflow lines are evidence,
never executable input. The standalone CLI inspects local Git objects only.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

PNPM = "11.19.0"
VOICE = {
    "typecheck": "tsc --noEmit", "lint": "eslint .", "prompts:check": "tsx scripts/prompts.ts check",
    "test:unit": "vitest run", "test:ci": "vitest run --mode integration", "build": "tsc -p tsconfig.build.json",
}
BROWSER_TESTS = (
    "tests/e2e/reception-staging.test.ts", "tests/e2e/workshop.test.ts",
    "tests/e2e/telegram-windows.test.ts",
)
VOICE_SLUG = "amtronics/VoiceOS"
FOUNDRY_SLUG = "amtronics/Foundry"
FOUNDRY_INPUTS = frozenset({
    "factory.py", "crew.py", "gateway.py", "server.py", "ui/app.js", "ui/index.html",
    "worker/service.py", "worker/coordinator.py", "tests/dashboard.test.cjs",
    "tests/test_github_review.py", "worker/test_project_tasks.py",
})
FOUNDRY_STEPS = ("foundry-core", "foundry-worker", "foundry-ui")
# The isolated Hokm image uses its own reviewed pnpm store, separate from VoiceOS.
HOKM_SLUG = "amtronics/Hokm"
HOKM_INPUTS = {
    "package.json": "0d0ac4e38dc87131fb1350857fcd00c9f5a5f1bd125b712018391a36654f5dee",
    "pnpm-lock.yaml": "ad6070d9055832869747bc4cdd70fa9aec443a1d09a56424590eba8631d39a5a",
}
HOKM_STEPS = ("node24", "install", "typecheck", "vitest", "rollback", "build")
STATIC_STEPS = ("site-html", "site-assets", "site-css", "site-js")
MANIFESTS = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "package-lock.json",
             "yarn.lock", ".nvmrc", ".node-version", "pyproject.toml", "requirements.txt",
             "go.mod", "Cargo.toml")
# A public directory in a larger application is not evidence of a standalone site.
BUILD_INPUTS = frozenset(MANIFESTS) | {
    "tsconfig.json", "tsconfig.build.json", "vite.config.ts", "vite.config.js", "bun.lock", "bun.lockb",
    "deno.json", "deno.jsonc", "Pipfile", "setup.py", "Gemfile", "composer.json", "pom.xml", "build.gradle",
}
EXTRAS = ("typecheck", "lint", "build")
LABELS = {
    "node24": "Node.js 24", "install": "Frozen offline install", "typecheck": "TypeScript",
    "lint": "ESLint", "prompts": "Prompt validation", "browser": "Browser JavaScript",
    "build": "Build", "node-test": "Node test runner", "vitest": "Vitest",
    "integration": "Unit and integration", "database": "Start PostgreSQL 18",
    "e2e": "Reception and mobile workshop E2E", "rollback": "Rollback rehearsal (local stubs)",
    "syntax": "Configuration script syntax", "offline": "Confirm no outbound routes",
    "prepare": "Prepare offline sandbox", "image": "Container build and smoke test",
    "site-html": "HTML structure", "site-assets": "Local links and assets",
    "site-css": "Stylesheet checks", "site-js": "JavaScript syntax",
    "foundry-core": "Foundry Python and repository tests",
    "foundry-worker": "Background worker tests",
    "foundry-ui": "Dashboard syntax and Node.js tests",
}
WINDOWS_STEPS = ("offline", "prepare", "typecheck", "lint", "prompts", "browser", "build",
                 "rollback", "syntax", "database", "integration", "e2e")
FACTS = {"Node.js", "TypeScript", "Fastify", "Vitest", "ESLint", "Playwright", "PostgreSQL",
         "PostgreSQL 18", "Docker", "GitHub Actions", "Python", "Go", "Rust", "Node test runner",
         "npm", "pnpm", "Yarn", "Chromium", "Twilio", "Redis"}
WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml")
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}/(?!\.{1,2}$)[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}")
REV = re.compile("[0-9a-f]{40}")
MAX_BYTES = 8 * 1024 * 1024


def _relevant(name):
    return (name.rsplit("/", 1)[-1] in BUILD_INPUTS or WORKFLOW.fullmatch(name) or name in BROWSER_TESTS
            or name in FOUNDRY_INPUTS
            or name in {"scripts/prompts.ts",
                        "deploy/test-talk.sh", "deploy/configure-talk.py", "deploy/smoke-talk.sh",
                        "deploy/test-deploy.sh", "deploy/deploy.sh", "server/index.ts"}
            or re.fullmatch(r"(?:[^/]+/)*Dockerfile(?:\.[^/]+)?", name)
            or (name.startswith("public/") and name.endswith((".html", ".css", ".js", ".mjs", ".cjs"))))


def _content(name):
    return name in MANIFESTS or WORKFLOW.fullmatch(name)


def inspect_git(checkout, ref="HEAD", *, git="git"):
    """Return only analysis inputs at one immutable commit, never working files or credentials."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]{0,180}", ref) or ".." in ref:
        raise ValueError("Choose a simple Git ref or commit.")
    def read(*args, data=None):
        result = subprocess.run([git, "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                                 "-c", "core.fsmonitor=false", "-C", str(checkout), *args],
                                input=data, capture_output=True, timeout=45)
        if result.returncode:
            raise ValueError("Cannot read the committed Git snapshot. Check the local path and ref.")
        return result.stdout
    rev = read("rev-parse", "--verify", ref+"^{commit}").decode("ascii").strip()
    if not REV.fullmatch(rev):
        raise ValueError("Expected a pinned Git commit.")
    entries = read("ls-tree", "-rlz", "--full-tree", rev).split(b"\0")
    if len(entries) > 5001:
        raise ValueError("Repository exceeds Foundry’s 5,000 file limit.")
    files, selected, total = {}, [], 0
    for line in entries:
        if not line:
            continue
        header, raw = line.split(b"\t", 1)
        name = raw.decode("utf-8")
        mode, kind, oid, size = header.split()
        if not _relevant(name):
            continue
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError("Only regular committed analysis inputs are supported.")
        files[name] = b""
        if _content(name):
            total += int(size)
            if total > MAX_BYTES or len(selected) >= 96:
                raise ValueError("Too much manifest or workflow data to inspect.")
            selected.append((name, oid, int(size)))
    if selected:
        data = read("cat-file", "--batch", data=b"".join(oid+b"\n" for _, oid, _ in selected))
        pos = 0
        for name, oid, size in selected:
            end = data.index(b"\n", pos)
            if data[pos:end] != oid+b" blob "+str(size).encode() or data[end+size+1:end+size+2] != b"\n":
                raise ValueError("Invalid Git blob response.")
            files[name] = data[end+1:end+1+size]
            pos = end+size+2
        if pos != len(data):
            raise ValueError("Unexpected extra Git data.")
    return rev, files


def workflow_evidence(text):
    """Recognise direct, single-line CI steps. Never interpret YAML or shell text."""
    hits = set()
    commands = {"typecheck":"typecheck", "lint":"lint", "prompts:check":"prompts",
                "test:unit":"vitest", "test:ci":"integration", "test:e2e":"e2e", "build":"build"}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(?:-\s*)?run:\s*(.+?)\s*", line)
        if not match:
            continue
        cmd = match[1]
        call = re.fullmatch(r"(?:pnpm(?: run)?|npm run) ([\w:-]+)(?: [A-Za-z0-9_./-]+)*", cmd)
        if call and call[1] in commands:
            hits.add(commands[call[1]])
        if cmd.startswith("for script in public/") and "node --check " in cmd:
            hits.add("browser")
        if cmd == "bash deploy/test-talk.sh":
            hits.add("rollback")
        if cmd == "python3 -m py_compile deploy/configure-talk.py":
            hits.add("syntax")
        if cmd.startswith("docker build ") or cmd == "bash deploy/smoke-talk.sh":
            hits.add("image")
    return sorted(hits)


def analyse(slug, revision, files, *, windows=False, unit_only=False, locks=None):
    if not SLUG.fullmatch(slug) or not REV.fullmatch(revision):
        raise ValueError("Expected a GitHub owner/repository and a pinned commit.")
    voice = slug.casefold() == VOICE_SLUG.casefold()
    hokm = slug.casefold() == HOKM_SLUG.casefold()
    if windows and (not voice or unit_only):
        raise ValueError("The Windows worker only supports the complete VoiceOS suite.")
    inputs = sorted(n for n in files if _relevant(n))
    manifests = [n for n in inputs if _content(n)]
    if len(manifests) > 96 or sum(len(files[n]) for n in manifests) > MAX_BYTES:
        raise ValueError("Too much manifest or workflow data to inspect.")
    hashes = {n: sha256(files[n]).hexdigest() if _content(n) else True for n in inputs}
    # New application files are normal edits. Pin policy inputs, not the file count.
    digest = sha256(json.dumps({k:hashes[k] for k in manifests}, sort_keys=True).encode()).hexdigest()
    facts, required, external, warnings, blocked = set(), [], [], [], []
    workflows = [n for n in manifests if WORKFLOW.fullmatch(n)]
    ci = "\n".join(files[n].decode("utf8", "replace") for n in workflows)
    evidence = workflow_evidence(ci)
    if workflows:
        facts.add("GitHub Actions")
    if any("Dockerfile" in n for n in inputs) or re.search(r"\bdocker (?:build|run)\b", ci):
        facts.add("Docker")
    if re.search(r"\bpostgres:18(?:[.\s'-]|$)", ci):
        facts.add("PostgreSQL 18")
    if "image" in evidence:
        external.append("image")
    if re.search(r"(?im)^\s*(?:deploy|publish):|\bdocker push\b|\bpnpm (?:\S+:)?publish\b", ci):
        warnings.append("Publishing and deployment stay outside Foundry.")
    for name, label in (("pyproject.toml", "Python"), ("requirements.txt", "Python"),
                        ("go.mod", "Go"), ("Cargo.toml", "Rust"), ("package-lock.json", "npm"),
                        ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "Yarn")):
        if name in files:
            facts.add(label)
    try:
        pkg = json.loads(files.get("package.json", b"{}"))
        if not isinstance(pkg, dict) or not isinstance(pkg.get("scripts", {}), dict):
            raise ValueError()
    except (ValueError, TypeError, RecursionError):
        pkg = {}
        blocked.append("Invalid package.json or scripts object.")
    scripts = pkg.get("scripts", {})
    foundry = slug.casefold() == FOUNDRY_SLUG.casefold()
    static = (not voice and not hokm and not foundry and "public/index.html" in inputs
              and not any(n.rsplit("/", 1)[-1] in BUILD_INPUTS for n in inputs))
    if "package.json" in files:
        facts.add("Node.js")
    elif not static and not foundry:
        blocked.append("Expected a root package.json or a standalone static site under public/index.html.")
    deps = set()
    for field in ("dependencies", "devDependencies", "optionalDependencies"):
        group = pkg.get(field, {})
        if not isinstance(group, dict):
            blocked.append("Invalid dependency manifest.")
        else:
            deps.update(group)
    for key, fact in (("fastify", "Fastify"), ("typescript", "TypeScript"), ("vitest", "Vitest"),
                      ("playwright", "Playwright"), ("playwright-core", "Playwright"),
                      ("eslint", "ESLint"), ("pg", "PostgreSQL"), ("twilio", "Twilio"), ("redis", "Redis")):
        if key in deps and not (key == "pg" and "PostgreSQL 18" in facts):
            facts.add(fact)
    if scripts.get("test") == "node --test":
        facts.add("Node test runner")
    if "tsconfig.json" in files:
        facts.add("TypeScript")
    manager = pkg.get("packageManager","")
    manager = manager if isinstance(manager,str) and re.fullmatch(r"(pnpm|npm|yarn)@\d{1,3}\.\d{1,3}\.\d{1,3}",manager) else ""
    engines = pkg.get("engines")
    engine = engines.get("node") if isinstance(engines,dict) else None
    engine = engine if isinstance(engine,str) and re.fullmatch(r"[~^<>=0-9.x |*-]{1,48}",engine) else ""
    if engine and not re.fullmatch(r"(?:[~^]?24(?:\.(?:\d+|x)){0,2}|>=\s*(?:1[0-9]|2[0-4])(?:\.0){0,2}|\*)",engine):
        blocked.append("Confirm that the declared Node.js range supports the Node 24 runner.")
    if len({"pnpm-lock.yaml","package-lock.json","yarn.lock"}.intersection(files)) > 1:
        blocked.append("Conflicting lockfiles. Review the package manager.")
    install = voice or bool(deps) or scripts.get("test") == "vitest run"
    if hokm:
        if (manager != "pnpm@10.32.1" or "pnpm-workspace.yaml" in files
                or any(hashes.get(name) != pin for name, pin in HOKM_INPUTS.items())):
            blocked.append("Review Hokm dependency changes and rebuild its isolated cache.")
        if not {"tsconfig.json", "server/index.ts", "vite.config.ts", "deploy/test-deploy.sh",
                "deploy/deploy.sh"}.issubset(files):
            blocked.append("Missing Hokm typecheck, build or rollback inputs.")
    elif install and (not files.get("pnpm-lock.yaml") or manager != "pnpm@"+PNPM):
        blocked.append("Dependencies require a reviewed pnpm@"+PNPM+" manifest and lockfile.")
    if locks and any(hashes.get(n) != value for n,value in locks.items()):
        blocked.append("Dependency inputs changed. Review the Windows worker pins.")
    if "package.json" in files:
        required = ["node24"] + (["install"] if install else [])
    if voice:
        for name, expected in VOICE.items():
            if scripts.get(name) != expected:
                blocked.append("Review the VoiceOS "+name+" script.")
        if not any(re.fullmatch(r"public/(workshop/)?[^/]+\.js", n) for n in inputs):
            blocked.append("Missing VoiceOS browser scripts.")
        if not {"scripts/prompts.ts","tsconfig.build.json","pnpm-workspace.yaml"}.issubset(files):
            blocked.append("Missing VoiceOS prompt, build or workspace inputs.")
        if windows:
            if (scripts.get("test:e2e") != "vitest run --mode e2e" or not set(BROWSER_TESTS).issubset(files)
                    or not {"deploy/test-talk.sh","deploy/configure-talk.py"}.issubset(files)):
                blocked.append("Review the VoiceOS browser and rollback fixtures.")
            facts.add("Chromium")
            required = list(WINDOWS_STEPS)
        else:
            required += ["typecheck", "lint", "prompts", "browser"]
            required += ["vitest"] if unit_only else ["database","integration"]
            required.append("build")
            external.extend(["e2e","rollback","syntax"])
            if unit_only:
                warnings.append("Unit-only mode excludes the database suite.")
    elif hokm:
        required = list(HOKM_STEPS)
        for package, label in (("react", "React"), ("vite", "Vite"), ("express", "Express"),
                               ("socket.io", "Socket.IO"), ("@playwright/test", "Playwright")):
            if package in deps:
                facts.add(label)
        for command, step in (("pnpm test", "vitest"), ("sh deploy/test-deploy.sh", "rollback")):
            if re.search(r"(?m)^[ \t]*-?[ \t]*run:[ \t]*"+re.escape(command)+r"[ \t]*$", ci):
                evidence = sorted(set(evidence) | {step})
        warnings.append("Browser tests, image publishing and live deployment are separate from these checks.")
    elif foundry:
        facts.update(("Python", "Node.js", "Node test runner"))
        if not FOUNDRY_INPUTS.issubset(files):
            blocked.append("The Foundry app, worker and test sources must be present in this revision.")
        required = list(FOUNDRY_STEPS)
        warnings.append("The worker runs isolated Python and Node.js suites. Browser and nested sandbox checks run separately.")
    elif static:
        required = list(STATIC_STEPS)
        facts.add("HTML")
        if any(n.startswith("public/") and n.endswith(".css") for n in inputs):
            facts.add("CSS")
        if any(n.startswith("public/") and n.endswith((".js", ".mjs", ".cjs")) for n in inputs):
            facts.add("JavaScript")
    elif "package.json" in files:
        test = scripts.get("test")
        if test not in ("node --test", "vitest run"):
            blocked.append("Review the test script. Only node --test and vitest run have approved runners.")
        if test == "vitest run" and "vitest" not in deps:
            blocked.append("Vitest must be declared as a dependency.")
        for key in EXTRAS:
            if key not in scripts:
                continue
            tool = "eslint" if key == "lint" else "typescript"
            if scripts[key] == VOICE[key] and tool in deps and (key != "build" or "tsconfig.build.json" in files):
                required.append(key)
            else:
                warnings.append("Custom "+key+" script needs review and will not run.")
        if test in ("node --test", "vitest run"):
            required.append("node-test" if test == "node --test" else "vitest")
            if "build" in required:
                required.remove("build")
                required.append("build")
        if "test:ci" in scripts or "test:e2e" in scripts:
            warnings.append("Additional CI or browser tests require a reviewed runner.")
    if any(k in scripts for k in ("prepare","preinstall","install","postinstall","pretest","posttest")):
        warnings.append("Lifecycle hooks are excluded from the sandbox.")
    profile = "voiceos" if voice else ("node" if "package.json" in files else "unsupported")
    return dict(schema=1, repo=slug, revision=revision, fingerprint=digest,
                profile="foundry" if foundry else ("static" if static else profile),
                runner="windows" if windows else ("vps" if hokm or static or foundry else "factory"),
                detected=sorted(facts), manager=manager,
                node=engine, workflows=len(workflows), ci=evidence, required=required, external=external,
                warnings=warnings, blockers=blocked)


def require_ready(plan):
    if plan["blockers"]:
        raise ValueError(" ".join(plan["blockers"]))
    return plan


def public_plan(plan):
    """Add human-readable labels without copying raw commands or repository text."""
    return {**plan, "labels": {k:LABELS[k] for k in plan["required"]+plan["external"]}}


def worker_summary(plan):
    """The worker can report facts. It cannot supply labels, executable text or a shorter gate."""
    require_ready(plan)
    if plan["runner"] != "windows" or plan["required"] != list(WINDOWS_STEPS):
        raise ValueError("Expected the complete Windows profile.")
    return {k: plan[k] for k in ("schema","revision","fingerprint","detected","workflows","external","node","manager","ci")}


def validate_summary(data, revision):
    if (not isinstance(data, dict) or set(data) != {"schema","revision","fingerprint","detected",
            "workflows","external","node","manager","ci"} or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["ci"],list) or not all(isinstance(k,str) and k in LABELS for k in data["ci"])
            or sorted(set(data["ci"])) != data["ci"]
            or not revision or data["revision"] != revision or not isinstance(data["fingerprint"],str)
            or not re.fullmatch("[0-9a-f]{64}", data["fingerprint"]) or type(data["workflows"]) is not int
            or not 0 <= data["workflows"] <= 96 or not isinstance(data["detected"],list)
            or not all(isinstance(k,str) and k in FACTS for k in data["detected"])
            or sorted(set(data["detected"])) != data["detected"] or data["external"] not in ([], ["image"])
            or data["manager"] != "pnpm@"+PNPM or not isinstance(data["node"],str)
            or not re.fullmatch("[~^<>=0-9.x |*-]{0,48}", data["node"])):
        raise ValueError("Invalid VoiceOS profile summary.")
    return public_plan(dict(data, repo=VOICE_SLUG, profile="voiceos", runner="windows",
                            required=list(WINDOWS_STEPS), warnings=["Publishing and deployment stay outside Foundry."], blockers=[]))


def missing_steps(plan, steps):
    passed = {item["name"] for item in steps if item["status"] == "passed"}
    return [LABELS[k] for k in plan["required"] if LABELS[k] not in passed]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    rev, files = inspect_git(args.checkout,args.ref)
    plan = analyse(args.repo,rev,files)
    print(json.dumps(public_plan(plan),indent=2))
    return int(bool(plan["blockers"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc))
