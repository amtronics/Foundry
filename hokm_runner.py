"""On-demand Foundry checks for amtronics/Hokm. Run on the trusted Docker host.

The web container owns Git and project state. Each executable check receives
only regular files through stdin, no mounts, credentials, Docker socket or network.
"""
import argparse
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_profiles as profiles

IMAGE = "sha256:f35298d78c5285ac6f90efe332d8b00ff668ebc0fc22abeda669120c07ba8a4f"
WEB = "foundry-owner-web-1"
INSTALL = r"""
test "$(node -p 'process.versions.node.split(".")[0]')" = 24
test "$(pnpm --version)" = 10.32.1
mkdir /tmp/src
cd /tmp/src
tar xf -
cp -R /store /tmp/store
pnpm install --frozen-lockfile --offline --ignore-scripts --ignore-pnpmfile \
    --store-dir=/tmp/store --fetch-retries=0 --package-import-method=copy --reporter=silent
"""
COMMANDS = {
    "typecheck": "node node_modules/typescript/bin/tsc --noEmit",
    "vitest": ("node node_modules/vitest/vitest.mjs run --maxWorkers=2 --reporter=json "
               "--outputFile=/tmp/results.json >/dev/null && cat /tmp/results.json"),
    "rollback": "sh deploy/test-deploy.sh",
    "build": """node node_modules/vite/bin/vite.js build
node_modules/.bin/esbuild server/index.ts --bundle --platform=node --format=esm --packages=external --outfile=dist/server/index.js
test -s dist/client/index.html && test -s dist/server/index.js""",
}


def archive(files):
    buf = io.BytesIO()
    with tarfile.open(mode="w", fileobj=buf) as output:
        for path, data in sorted(files.items()):
            if ("\\" in path or "\0" in path or any(part in ("", ".", "..", ".git", "node_modules")
                                                      for part in path.split("/"))):
                raise ValueError("Unsafe archive input.")
            item = tarfile.TarInfo(path)
            item.size = len(data)
            output.addfile(item, io.BytesIO(data))
    return buf.getvalue()


def run_step(key, source):
    cmd = ["docker", "run", "--rm", "--init", "-i", "--pull=never", "--network=none",
           "--read-only", "--user=1000:1000", "--cap-drop=ALL", "--security-opt=no-new-privileges",
           "--pids-limit=256", "--cpus=2", "--memory=2g", "--memory-swap=2g", "--log-driver=none",
           "--ulimit", "fsize=67108864:67108864", "--tmpfs", "/tmp:rw,nosuid,nodev,exec,size=1g",
           "--entrypoint=/usr/bin/timeout", IMAGE, "180", "sh", "-ec", INSTALL+COMMANDS[key]]
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(cmd, input=source, stdout=output, stderr=subprocess.DEVNULL, timeout=210)
        if result.returncode:
            raise ValueError(f"Hokm {key} failed in the offline container (exit {result.returncode}).")
        if key == "vitest":
            output.seek(0)
            report = output.read(8_000_001)
            if len(report) > 8_000_000:
                raise ValueError("Oversized Vitest report.")
            return report


def verify(files, plan):
    import factory as f
    import repo_checks
    if not shutil.which("docker"):
        raise f.Problem("Run hokm_runner.py on the Foundry host. The dashboard has no Docker socket.")
    if (plan["repo"].casefold()!=profiles.HOKM_SLUG.casefold() or plan["runner"]!="vps" or
            plan["required"]!=["node24","install",*COMMANDS]):
        raise f.Problem("Unexpected Hokm checks.")
    source = archive(files)
    count = 0
    for key in COMMANDS:
        try:
            result = run_step(key, source)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise f.Problem(f"Isolated Hokm check failed at {key}. {error}") from None
        if key == "vitest":
            count, skipped = repo_checks._vitest(result)
            if skipped:
                raise f.Problem("Hokm requires all Vitest cases to pass without skips.")
    steps = [dict(name=profiles.LABELS[k], status="passed") for k in plan["required"]]
    log = "\n".join("PASS  "+s["name"] for s in steps)
    return dict(passed=True, revision=f.digest(files), count=count, steps=steps, skipped=[],
                log=f"{log}\n{count} tests passed, 0 failed, 0 skipped.\nOffline Node 24 and pnpm 10.32.1.")


# Run only this fixed data exchange in the web container. No repository code runs there.
EXCHANGE = """
import base64, json, sys
import factory as f, repository, repo_checks, check_profiles as cp
key, prior, result = json.load(sys.stdin)
with f.locked():
    p = f.load(key)
    cfg = p["repository"]
    if cfg["slug"].casefold()!=cp.HOKM_SLUG.casefold():
        raise f.Problem("Expected amtronics/Hokm.")
    files, changes = repository.snapshot(p, details=True)
    repo_checks.validate(p, files)
    current = f.status(p)
    if current.get("error") or current["revision"]!=f.digest(files):
        raise f.Problem("Cannot verify a changing project.")
    if prior is None:
        print(json.dumps([current["version"], cfg, {n:base64.b64encode(b).decode() for n,b in files.items()}]))
    else:
        if current["version"] != prior:
            raise f.Problem("Project changed during verification.")
        if result is not None:
            run = p["run"]
            if (changes or run["state"]!="paused" or run["used"] or p.get("check") or p.get("pull_request")
                    or result["revision"]!=current["revision"] or result["passed"] is not True
                    or type(result["count"]) is not int or result["count"]<1 or result["skipped"]
                    or cp.missing_steps(cfg["check_profile"], result["steps"])):
                raise f.Problem("Only a clean, unstarted, paused project can receive a baseline.")
            p["check"] = result
            f.record(p, "verified", "Imported from "+cfg["slug"]+" at "+cfg["commit"][:12]+
                     ". All "+str(result["count"])+" tests passed. Work remains paused.")
        print(json.dumps({"id":key, "commit":cfg["commit"], "branch":cfg["branch"],
                          "state":(p.get("run") or {}).get("state"), "files":len(files), "changes":len(changes)}))
"""


def exchange(key, previous=None, result=None):
    proc = subprocess.run(["docker", "exec", "-i", WEB, "python3", "-B", "-c", EXCHANGE],
                          input=json.dumps([key,previous,result]).encode(), capture_output=True, timeout=75)
    if proc.returncode:
        raise ValueError("Foundry could not confirm the project or snapshot. No baseline was accepted.")
    return json.loads(proc.stdout)


def main():
    import repo_checks
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--record-baseline", action="store_true")
    args = parser.parse_args()
    version, cfg, encoded = exchange(args.project)
    files = {n:base64.b64decode(data, validate=True) for n,data in encoded.items()}
    result = repo_checks.check({"repository":cfg}, files)
    summary = exchange(args.project, version, result if args.record_baseline else None)
    print(json.dumps(dict(summary, check=result), indent=2))


if __name__ == "__main__":
    main()
