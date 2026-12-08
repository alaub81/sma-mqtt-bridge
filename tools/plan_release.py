"""Select one stable release and require its latest trusted exact-commit CI attempt."""

import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

STABLE = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PENDING = {"queued", "in_progress", "waiting", "pending", "requested"}


def command(*args):
    return subprocess.check_output(args, text=True, timeout=60).strip()


def select_tag(tags, event, ref_type, ref_name):
    """Scheduled runs ignore the event ref and never select prereleases or old tags."""
    stable = [tag for tag in tags if STABLE.fullmatch(tag)]
    if event == "schedule":
        return max(stable, key=lambda tag: tuple(map(int, tag[1:].split("."))), default=None)
    if event not in {"push", "workflow_dispatch"} or ref_type != "tag" or ref_name not in stable:
        raise ValueError("Select an existing stable vMAJOR.MINOR.PATCH tag")
    return ref_name


def api(endpoint):
    """Use read-only gh requests; auth, transport and malformed responses fail closed."""
    return json.loads(command("gh", "api", "--paginate", "--slurp", endpoint))


def fetch_runs(repository, sha, branch):
    query = urlencode({"head_sha": sha, "branch": branch, "event": "push", "per_page": 100})
    pages = api(f"repos/{repository}/actions/workflows/ci.yml/runs?{query}")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Missing CI response")
    runs = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("workflow_runs"), list):
            raise ValueError("Invalid CI response")
        runs.extend(page["workflow_runs"])
    if any(
        type(page.get("total_count")) is not int or page["total_count"] > len(runs)
        for page in pages
    ):
        raise ValueError("Incomplete CI response")
    return runs


def latest_ci(runs, repository, sha, branch):
    if not isinstance(runs, list) or any(not isinstance(run, dict) for run in runs):
        raise ValueError("Invalid CI runs")
    trusted = []
    for run in runs:
        if (
            run.get("head_sha") != sha
            or run.get("event") != "push"
            or run.get("head_branch") != branch
            or run.get("head_repository", {}).get("full_name", "").lower() != repository.lower()
            or run.get("path") != ".github/workflows/ci.yml"
        ):
            continue
        if any(
            type(run.get(key)) is not int or run[key] < 1
            for key in ("id", "run_number", "run_attempt")
        ):
            raise ValueError("Invalid CI run identity")
        if run.get("status") not in PENDING | {"completed"}:
            raise ValueError("Invalid CI status")
        trusted.append(run)
    return max(trusted, key=lambda run: (run["run_number"], run["run_attempt"]), default=None)


def require_jobs(repository, run):
    """Require the aggregate check from this attempt, never an older successful attempt."""
    pages = api(
        f"repos/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
    )
    if not isinstance(pages, list) or not pages:
        raise ValueError("Missing CI jobs")
    jobs = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("jobs"), list):
            raise ValueError("Invalid CI jobs")
        jobs.extend(page["jobs"])
    if any(
        type(page.get("total_count")) is not int or page["total_count"] > len(jobs)
        for page in pages
    ):
        raise ValueError("Incomplete CI jobs")
    required = [job for job in jobs if job.get("name") == "CI required"]
    if len(required) != 1 or any(
        required[0].get(key) != value
        for key, value in {
            "status": "completed",
            "conclusion": "success",
            "head_sha": run["head_sha"],
        }.items()
    ):
        raise ValueError("The latest CI attempt has no successful CI required check")


def wait_for_ci(
    fetch,
    verify_jobs,
    repository,
    sha,
    branch,
    *,
    timeout=2700,
    interval=30,
    clock=time.monotonic,
    sleep=time.sleep,
):
    """Wait up to 45 minutes for registration/completion; errors never permit a build."""
    deadline = clock() + timeout
    while True:
        run = latest_ci(fetch(), repository, sha, branch)
        if clock() >= deadline:
            raise ValueError("CI wait budget expired")
        if run is not None and run["status"] == "completed":
            if run.get("conclusion") != "success":
                raise ValueError("The latest exact-commit CI attempt did not succeed")
            verify_jobs(run)
            # A rerun may have started while jobs were queried. Recheck the latest attempt.
            current = latest_ci(fetch(), repository, sha, branch)
            if current == run and clock() < deadline:
                return run
            continue
        print(f"Waiting for exact-commit CI of {sha} ...", flush=True)
        sleep(max(0, min(interval, deadline - clock())))


def main():
    tag = select_tag(
        command("git", "tag", "--list").splitlines(),
        os.environ["GITHUB_EVENT_NAME"],
        os.environ["GITHUB_REF_TYPE"],
        os.environ["GITHUB_REF_NAME"],
    )
    output = Path(os.environ["GITHUB_OUTPUT"])
    if tag is None:
        with output.open("a") as stream:
            stream.write("has_release=false\n")
        print("No stable tag; no image will be built or published.")
        return
    sha = command("git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid release commit")
    # Current supported releases use this context. Never substitute default-branch sources.
    command("git", "cat-file", "-e", f"{sha}:resources/sma-mqtt-bridge/Dockerfile")
    repository = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ["SMAB_DEFAULT_BRANCH"]
    run = wait_for_ci(
        lambda: fetch_runs(repository, sha, branch),
        lambda run: require_jobs(repository, run),
        repository,
        sha,
        branch,
    )
    with output.open("a") as stream:
        stream.write(f"has_release=true\ntag={tag}\nsha={sha}\nversion={tag[1:]}\n")
    summary = f"Release source: {tag} ({sha}); CI run {run['id']}, attempt {run['run_attempt']}.\n"
    print(summary)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as stream:
        stream.write(summary)


if __name__ == "__main__":
    main()
