"""Explicit, online first-time provisioning for a reviewed pnpm lock. Never called by the queue."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import factory as f
import repository
import repo_checks

CLOUD = f.ROOT / ".cloud"


def approved_files(p, revision):
    if p["repository"].get("check_profile", {}).get("runner") == "vps":
        raise f.Problem("This repository uses its own offline VPS image. Leave the shared cache unchanged.")
    files = repository.snapshot(p)
    if f.digest(files) != revision:
        raise f.Problem("Review the current repository revision before provisioning dependencies.")
    install, _ = repo_checks.validate(p, files)
    if not install:
        raise f.Problem("This repository has no dependency setup step.")
    lock = files["pnpm-lock.yaml"]
    if re.search(rb"(?:https?://|git\+|tarball:|(?<![\w-])(?:file|link|patch|directory):|git@)", lock, re.I):
        raise f.Problem("Only reviewed registry-only locks are supported.")
    # The online step receives no scripts, .npmrc, pnpmfile, source or arbitrary workspace config.
    data = {"pnpm-lock.yaml": lock}
    workspace = files.get("pnpm-workspace.yaml")
    if workspace:
        allowed = (rb"(?:allowBuilds:|  esbuild: true|minimumReleaseAgeExclude:|"
                   rb"  - '?[@a-zA-Z0-9._/-]+@[0-9.]+'?)")
        if not all(re.fullmatch(allowed, line) for line in workspace.splitlines() if line):
            raise f.Problem("Review unsupported workspace settings before enabling online fetch.")
        data["pnpm-workspace.yaml"] = workspace
    return data


def provision(p, revision):
    data = approved_files(p, revision)
    CLOUD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CLOUD) as temp:
        temp = Path(temp)
        tools = temp / "toolchain"
        cache = temp / "pnpm-cache"
        store = temp / "pnpm-store"
        cache.mkdir()
        env = {k: v for k, v in os.environ.items() if k.lower() in
               ("path", "https_proxy", "http_proxy", "no_proxy", "ssl_cert_file", "node_extra_ca_certs")}
        env.update(HOME=str(temp), CI="true")
        shutil.copytree(f.ROOT / "toolchain", tools, ignore=shutil.ignore_patterns("node_modules"))
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--ignore-scripts"],
                       cwd=tools, env=env, timeout=150, check=True)
        pg = tools / "node_modules/@embedded-postgres/linux-x64/native"
        for pair in json.loads((pg / "pg-symlinks.json").read_text()):
            source, target = [pg.parent / pair[k] for k in ("source", "target")]
            if not (source.resolve().is_relative_to(pg) and target.resolve().is_relative_to(pg)):
                raise f.Problem("Unexpected PostgreSQL library layout.")
            target.symlink_to(os.path.relpath(source, target.parent))
        subprocess.run([pg / "bin/postgres", "--version"], env=env, timeout=10, check=True)
        for name, content in data.items():
            (temp / name).write_bytes(content)
            (cache / name).write_bytes(content)
        subprocess.run(["node", tools / "node_modules/pnpm/bin/pnpm.cjs", "fetch",
                        "--frozen-lockfile", "--ignore-scripts", "--ignore-pnpmfile",
                        "--store-dir", store, "--cache-dir", cache],
                       cwd=temp, env=env, timeout=300, check=True)
        if not (cache / "lockfile-verified.jsonl").is_file():
            raise f.Problem("Missing supply-chain policy verification. No cache was installed.")
        with f.locked():
            if f.digest(repository.snapshot(f.load(p["id"]))) != revision:
                raise f.Problem("Source changed during provisioning.")
            if any(row.get("run") and row["run"]["state"] == "active" for row in f.listing()):
                raise f.Problem("Wait for active jobs before switching the offline dependency cache.")
            old = Path(tempfile.mkdtemp(prefix="previous-tools-", dir=CLOUD))
            for part, source in [("pg18", pg), ("pnpm-store", store), ("pnpm-cache", cache), ("toolchain", tools)]:
                target = CLOUD / part
                if target.exists():
                    target.rename(old / part)
                source.rename(target)
            print("Installed the toolchain and frozen cache. Previous tools are in", old)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project")
    cli.add_argument("--revision", required=True)
    args = cli.parse_args()
    try:
        provision(f.load(args.project), args.revision)
    except (ValueError, KeyError, f.Problem, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

