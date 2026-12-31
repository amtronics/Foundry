"""Fixed offline suites for the Foundry checkout. Never execute the candidate on the host."""
import re
import subprocess


# These tests use temporary repositories and in-memory APIs. Browser, subscription
# crypto and nested user-namespace tests require separate developer environments.
CORE = ("tests.test_check_profiles", "tests.test_owner_login",
        "tests.test_project_imports.ImportTests.test_links_and_reserved_paths",
        "tests.test_project_imports.ImportTests.test_error_retry_and_recovery",
        "tests.test_project_imports.ImportTests.test_rollback_and_wrong_origin",
        "tests.test_project_imports.ImportTests.test_missing_runner_never_fakes_success",
        "tests.test_project_imports.ImportTests.test_static_site_and_collision",
        "tests.test_project_imports.ImportTests.test_http_origin_token_duplicate_and_dismiss",
        "tests.test_github_review", "tests.test_pr_status", "tests.test_voiceos",
        "tests.test_foundry_source")
WORKER = ("test_backend", "test_service", "test_github_import", "test_project_tasks",
          "test_templates_worker", "test_plan_handoffs", "test_voice_worker",
          "test_foundry_remote", "test_foundry_checks")
PYTHON = r"""set -eu
tar -xf -
python3 -B -m compileall -q -f .
export PYTHONPATH=/task:/task/worker
exec python3 -B -m unittest "$@" 2>&1
"""
JAVASCRIPT = r"""set -eu
tar -xf -
node --version | grep -q '^v24[.]'
node --check ui/app.js
exec node --test --test-reporter=tap tests/dashboard.test.cjs tests/static_check.test.mjs 2>&1
"""


def result(group, code, output):
    import factory as f
    import check_profiles as profiles
    if group == "foundry-ui":
        summary = re.search(rb"^# pass ([1-9]\d{0,5})\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n", output, re.M)
    else:
        summary = re.search(rb"^Ran ([1-9]\d{0,5}) tests? in [\d.]+s\n\nOK\n\Z", output, re.M)
    if code != 0 or not summary:
        raise f.Problem(profiles.LABELS[group] + " failed, skipped tests or returned no complete result. "
                        "Run the corresponding isolated suite to inspect the failure.")
    return int(summary[1])


def verify(files, box, python_image, node_image):
    import factory as f
    import check_profiles as profiles
    import image
    groups = (
        ("foundry-core", python_image, PYTHON, CORE),
        ("foundry-worker", python_image, PYTHON, WORKER),
        ("foundry-ui", node_image, JAVASCRIPT, ()),
    )
    steps = []
    total = 0
    archive = image.archive(files)
    for group, runtime, script, suite in groups:
        args = ["--tmpfs=/task:rw,nosuid,nodev,size=128m,uid=10001,gid=10001",
                "-e", "HOME=/tmp", "-e", "NO_COLOR=1", "-w", "/task",
                runtime, "sh", "-ec", script, "foundry", *suite]
        try:
            with box(args, 160) as child:
                output, _ = child.communicate(archive, timeout=170)
                count = result(group, child.returncode, output)
        except subprocess.TimeoutExpired as exc:
            raise f.Problem(profiles.LABELS[group] + " timed out.") from exc
        total += count
        steps.append(dict(name=profiles.LABELS[group], status="passed", summary=f"{count} tests passed"))
    return dict(passed=True, count=total, revision=f.digest(files), steps=steps, skipped=[],
                log="\n".join(s["name"] + " · " + s["summary"] for s in steps))
