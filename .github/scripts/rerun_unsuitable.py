"""Rerun a workflow run whose only failures are machines that cannot run 32-bit ARM programs.

Not every ubuntu-24.04-arm machine can (#28). The 32-bit jobs check that first (the step CHECK
below) and stop there. A rerun gives the jobs that failed new machines.

    rerun_unsuitable.py check <run id>   print "true" if the run failed only there so far and
                                         has attempts left, else "false"
    rerun_unsuitable.py rerun <run id>   rerun the failed jobs for as long as that is so

Needs `gh` with GH_TOKEN, and GH_REPO (owner/name).
"""

import json
import os
import subprocess
import sys
import time

CHECK = "Check that this machine runs 32-bit ARM programs"
LAST_ATTEMPT = 8  # reached: somebody has to look
POLL_S = 60


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def only_unsuitable(jobs: list[dict]) -> bool:
    """Whether some job failed, and every one that failed did so at the machine check."""
    failed = [j for j in jobs if j["conclusion"] not in (None, "success", "skipped")]
    return bool(failed) and all(
        any(s["name"] == CHECK and s["conclusion"] == "failure" for s in j["steps"]) for j in failed
    )


def run_state(run: str) -> dict:
    return json.loads(gh("api", f"repos/{os.environ['GH_REPO']}/actions/runs/{run}"))


def worth_a_rerun(run: str) -> bool:
    """Judged on the run's latest attempt; jobs that passed in an earlier one are listed with it."""
    attempt = run_state(run)["run_attempt"]
    url = f"repos/{os.environ['GH_REPO']}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"
    jobs = [
        json.loads(line) for line in gh("api", "--paginate", url, "--jq", ".jobs[]").splitlines()
    ]
    return attempt < LAST_ATTEMPT and only_unsuitable(jobs)


def rerun(run: str) -> None:
    while worth_a_rerun(run):
        before = run_state(run)["run_attempt"]
        print(
            f"attempt {before} failed only at the machine check: rerunning its failed jobs",
            flush=True,
        )
        gh(
            "api",
            "-X",
            "POST",
            f"repos/{os.environ['GH_REPO']}/actions/runs/{run}/rerun-failed-jobs",
        )
        while True:
            time.sleep(POLL_S)
            state = run_state(run)
            if state["run_attempt"] > before and state["status"] == "completed":
                break
    state = run_state(run)
    print(f"attempt {state['run_attempt']} ended: {state['conclusion']}")


if __name__ == "__main__":
    command, run_id = sys.argv[1:]
    if command == "check":
        print(json.dumps(worth_a_rerun(run_id)))
    elif command == "rerun":
        rerun(run_id)
    else:
        sys.exit(__doc__)
