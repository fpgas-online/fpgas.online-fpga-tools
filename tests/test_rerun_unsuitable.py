"""A run is rerun only when its failed jobs all stopped at the machine check (#28)."""

import importlib.util
from pathlib import Path

import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[1] / ".github"
spec = importlib.util.spec_from_file_location(
    "rerun_unsuitable", GITHUB / "scripts/rerun_unsuitable.py"
)
rerun_unsuitable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rerun_unsuitable)


def job(conclusion, *failed_steps):
    steps = [{"name": "Set up job", "conclusion": "success"}]
    return {
        "conclusion": conclusion,
        "steps": steps + [{"name": s, "conclusion": "failure"} for s in failed_steps],
    }


UNSUITABLE = job("failure", rerun_unsuitable.CHECK)
PASSED, SKIPPED, RUNNING = job("success"), job("skipped"), job(None)


@pytest.mark.parametrize(
    "jobs, expected",
    [
        ([PASSED, SKIPPED, UNSUITABLE, UNSUITABLE, RUNNING], True),
        ([PASSED, SKIPPED], False),
        ([PASSED, UNSUITABLE, job("failure", "Build")], False),
        ([UNSUITABLE, job("cancelled")], False),
        ([UNSUITABLE, job("timed_out")], False),
    ],
)
def test_only_the_machine_check_is_worth_a_rerun(jobs, expected):
    assert rerun_unsuitable.only_unsuitable(jobs) is expected


class Run:
    """A run on GitHub: the jobs of each attempt, one attempt more per rerun."""

    def __init__(self, *attempts):
        self.attempts, self.now = attempts, 1

    def state(self, run):
        return {"run_attempt": self.now, "status": "completed", "conclusion": "-"}

    def gh(self, *args):
        if "POST" in args:
            assert args[-1] == "repos/o/r/actions/runs/7/rerun-failed-jobs"
            self.now += 1
            return ""
        assert f"/runs/7/attempts/{self.now}/jobs" in args[2]
        return "\n".join(map(rerun_unsuitable.json.dumps, self.attempts[self.now - 1]))


@pytest.mark.parametrize(
    "attempts, ends_at",
    [
        ([[UNSUITABLE], [UNSUITABLE, PASSED], [PASSED]], 3),
        ([[UNSUITABLE], [job("failure", "Build")]], 2),
        ([[UNSUITABLE]] * 20, rerun_unsuitable.LAST_ATTEMPT),
    ],
)
def test_it_reruns_until_the_machines_are_not_the_problem(monkeypatch, attempts, ends_at):
    run = Run(*attempts)
    monkeypatch.setenv("GH_REPO", "o/r")
    monkeypatch.setattr(rerun_unsuitable, "POLL_S", 0)
    monkeypatch.setattr(rerun_unsuitable, "gh", run.gh)
    monkeypatch.setattr(rerun_unsuitable, "run_state", run.state)
    rerun_unsuitable.rerun("7")
    assert run.now == ends_at


def workflow(name):
    return yaml.safe_load((GITHUB / "workflows" / name).read_text())


@pytest.mark.parametrize("name", ["build-debs.yml", "build-static.yml"])
def test_every_job_on_an_arm_machine_checks_it_first(name):
    jobs = [j for j in workflow(name)["jobs"].values() if "arm" in j["runs-on"]]
    assert jobs
    for j in jobs:
        assert j["steps"][0]["name"] == rerun_unsuitable.CHECK


def test_the_rerun_workflow_names_the_workflows_that_build():
    names = {workflow(f)["name"] for f in ("deb.yml", "static.yml", "daily.yml")}
    on = workflow("rerun.yml")[True]  # YAML reads the key `on` as true
    assert set(on["workflow_run"]["workflows"]) == names
