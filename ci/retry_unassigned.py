"""Rerun Nix CI when GitHub cancelled jobs because no runner was available."""

import json
import os
from pathlib import Path
import urllib.parse

from ci.automerge import GitHub, REPOSITORY


# Waiting for a runner takes at least 15 minutes, which spaces out attempts.
MAX_ATTEMPTS = 8
UNASSIGNED = "was not acquired by Runner"


def unassigned(api, job):
    return not job["steps"] and any(
        UNASSIGNED in (annotation["message"] or "")
        for annotation in api.pages(f"check-runs/{job['id']}/annotations")
    )


def superseded(api, run):
    # Rerunning an old run would cancel a newer one in its concurrency group.
    query = urllib.parse.urlencode({"branch": run["head_branch"], "per_page": 100})
    is_pr = run["event"] == "pull_request"
    runs = api.request(f"actions/workflows/{run['workflow_id']}/runs?{query}")["workflow_runs"]
    return any(
        other["id"] > run["id"] and (other["event"] == "pull_request") == is_pr
        for other in runs
    )


def retry(api, run):
    attempt = run["run_attempt"]
    if run["conclusion"] not in ("failure", "cancelled"):
        return False
    jobs = api.pages(f"actions/runs/{run['id']}/attempts/{attempt}/jobs", "jobs")
    cancelled = [job for job in jobs if job["conclusion"] == "cancelled"]
    # Partial reruns copy the other jobs, without annotations, into the new
    # attempt. Only jobs from this attempt show whether someone cancelled it.
    current = [job for job in cancelled if job["completed_at"] >= run["run_started_at"]]
    if not cancelled or not all(unassigned(api, job) for job in current):
        print("No retry: no job was left without a runner, or the run was cancelled deliberately")
        return False
    if attempt >= MAX_ATTEMPTS:
        print(f"::warning::No retry: still without runners after {attempt} attempts")
        return False
    if superseded(api, run):
        print("No retry: a newer run exists")
        return False

    # Rerun everything: evaluation omits outputs which are already cached, so
    # only the missing ones are scheduled again.
    api.request(f"actions/runs/{run['id']}/rerun", "POST")
    print(f"Started attempt {attempt + 1}: {len(cancelled)} jobs never got a runner")
    return True


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if os.environ["GITHUB_REPOSITORY"] == REPOSITORY:
        retry(GitHub(os.environ["GH_TOKEN"]), event["workflow_run"])


if __name__ == "__main__":
    main()
