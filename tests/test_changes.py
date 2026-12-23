"""fpgatools changes: no network; `gh` is replaced by a fake."""

import io
import json
import tomllib

import pytest

from fpgatools import changes
from fpgatools.cli import FpgatoolsError, main
from tests.conftest import commit_file, git, make_repo

PINS = """\
[openocd]
url = "https://github.com/openocd-org/openocd.git"

[openocd.stable]
ref = "v0.12.0"
commit = "{stable}"

[openocd.master]
ref = "master"
commit = "{master}"
describe = "{describe}"
date = "2026-12-18"

[rp1jtag]
url = "https://github.com/mithro/rp1-jtag.git"
ref = "main"
commit = "{rp1}"
describe = "v0.0-{rp1n}-g1234567"

[piolib]
url = "https://github.com/raspberrypi/utils.git"
ref = "master"
commit = "{pio}"
date = "{piodate}"
subdir = "piolib"
"""
FOUR = {"stable": "1" * 40, "rp1": "3" * 40, "pio": "4" * 40}


def pins_text(master="2" * 40, n=100, rp1n=10, piodate="2026-12-01", extra=""):
    return (
        PINS.format(
            master=master, describe=f"v0.12.0-{n}-gaaaaaaa", rp1n=rp1n, piodate=piodate, **FOUR
        )
        + extra
    )


@pytest.fixture
def repo(tmp_path):
    """c0 (pins A) -> c1 (pins A, a docs file) -> c2 (pins B, packaging change) -> c3."""
    r = make_repo(tmp_path / "r")
    commit_file(r, "upstreams.toml", pins_text(), "c0 initial")
    git(r, "tag", "v0.0")
    commit_file(r, "notes.txt", "x\n", "c1 notes")
    (r / "packaging").mkdir()
    (r / "packaging" / "a.sh").write_text("echo\n")
    git(r, "add", "packaging/a.sh")
    (r / "upstreams.toml").write_text(pins_text(master="9" * 40, n=105, rp1n=13))
    git(r, "add", "upstreams.toml")
    git(r, "commit", "-q", "-m", "c2 bump")
    commit_file(r, "notes.txt", "y\n", "c3 more notes")
    return r


@pytest.fixture
def shas(repo):
    """c0..c3, oldest first."""
    return git(repo, "rev-list", "--reverse", "main").split()


class FakeGh:
    def __init__(self, runs=None, jobs=None, compare=None):
        self.runs = runs or []
        self.jobs = jobs or {}
        self.compare = compare if compare is not None else {}
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        path = args[1]
        if "/actions/workflows/" in path:
            page = int(path.rsplit("page=", 1)[1])
            size = changes.RUNS_PER_PAGE
            chunk = self.runs[(page - 1) * size : page * size]
            return json.dumps({"workflow_runs": chunk})
        if "/actions/runs/" in path:
            run_id = int(path.split("/runs/")[1].split("/")[0])
            page = int(path.rsplit("page=", 1)[1])
            size = changes.JOBS_PER_PAGE
            return json.dumps({"jobs": self.jobs[run_id][(page - 1) * size : page * size]})
        if "/compare/" in path:
            key = path.split("/compare/")[1]
            value = self.compare[key]
            if isinstance(value, Exception):
                raise value
            return f"{value}\n"
        raise AssertionError(f"unexpected gh call {args}")


def run(id_, sha, status="completed"):
    return {"id": id_, "head_sha": sha, "status": status, "html_url": f"https://x/runs/{id_}"}


def job(conclusion, name="release"):
    return [{"name": "build", "conclusion": "success"}, {"name": name, "conclusion": conclusion}]


@pytest.fixture
def gh(monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(changes, "run_gh", fake)
    return fake


# --- marker lookup ---------------------------------------------------------------------


def test_marker_skips_excluded_incomplete_failed_and_skipped(gh):
    gh.runs = [
        run(10, "a" * 40),  # the current run: excluded
        run(9, "b" * 40, status="in_progress"),
        run(8, "c" * 40),  # failed
        run(7, "d" * 40),  # publish skipped
        run(6, "e" * 40),  # the one
        run(5, "f" * 40),
    ]
    gh.jobs = {
        8: job("failure"),
        7: job("skipped"),
        6: job("success"),
        5: job("success"),
    }
    marker = changes.find_marker("o/r", "deb.yml", "release", exclude_run=10)
    assert marker == changes.Marker("e" * 40, "https://x/runs/6")
    assert not any("/runs/10/" in c[1] or "/runs/9/" in c[1] for c in gh.calls)


def test_marker_matches_publish_job_name_exactly(gh):
    name = "upload to the series release"
    gh.runs = [run(2, "a" * 40), run(1, "b" * 40)]
    gh.jobs = {2: job("success", name="release"), 1: job("success", name=name)}
    assert changes.find_marker("o/r", "static.yml", name, None).sha == "b" * 40


def test_marker_reads_a_second_page(gh):
    gh.runs = [run(1000 - i, f"{i:040x}") for i in range(changes.RUNS_PER_PAGE)]
    gh.runs.append(run(1, "f" * 40))
    gh.jobs = {r["id"]: job("failure") for r in gh.runs}
    gh.jobs[1] = job("success")
    assert changes.find_marker("o/r", "deb.yml", "release", None).sha == "f" * 40


def test_marker_reads_the_second_page_of_a_runs_jobs(gh, monkeypatch):
    monkeypatch.setattr(changes, "JOBS_PER_PAGE", 2)
    gh.runs = [run(1, "a" * 40)]
    gh.jobs = {1: [{"name": "b1", "conclusion": "success"}, {"name": "b2", "conclusion": "success"},
                   {"name": "release", "conclusion": "success"}]}
    assert changes.find_marker("o/r", "deb.yml", "release", None).sha == "a" * 40


def test_no_successful_publish_is_an_error(gh):
    gh.runs = [run(2, "a" * 40), run(1, "b" * 40)]
    gh.jobs = {2: job("failure"), 1: job("cancelled")}
    with pytest.raises(FpgatoolsError, match="no successful publish found"):
        changes.find_marker("o/r", "deb.yml", "release", None)


def test_no_runs_at_all_is_an_error(gh):
    with pytest.raises(FpgatoolsError, match="no successful publish found"):
        changes.find_marker("o/r", "deb.yml", "release", None)


# --- ancestry --------------------------------------------------------------------------


def test_marker_not_an_ancestor_fails(repo, shas, gh):
    git(repo, "checkout", "-q", "-b", "side", shas[0])
    other = commit_file(repo, "other.txt", "o\n", "side commit")
    git(repo, "checkout", "-q", "main")
    gh.runs = [run(1, other)]
    gh.jobs = {1: job("success")}
    with pytest.raises(FpgatoolsError, match="not an ancestor"):
        changes.run_changes("o/r", "deb.yml", "release", cwd=repo)


def test_a_rerun_behind_the_last_publish_warns_and_passes(repo, shas, gh):
    text = report(repo, shas[3], head=shas[1])
    first = text.splitlines()[0]
    assert first.startswith("::warning title=Older than the last publish::")
    assert f"{shas[1][:7]} is older than the last successful publish {shas[3][:7]}" in first
    assert "Upstream pins" not in text


def test_marker_unknown_commit_fails(repo):
    with pytest.raises(FpgatoolsError, match="not in this clone"):
        changes.run_changes("o/r", "deb.yml", "release", marker="a" * 40, cwd=repo)


# --- the report ------------------------------------------------------------------------


def report(repo, marker, head="HEAD", **kw):
    out = io.StringIO()
    changes.run_changes(
        "o/r", "deb.yml", "release", head=head, marker=marker, cwd=repo, out=out, **kw
    )
    return out.getvalue()


def test_pin_diff_with_counts_and_a_failed_count(repo, shas, gh):
    gh.compare = {
        f"{'2' * 40}...{'9' * 40}": 105,
        f"{'3' * 40}...{'3' * 40}": 0,
    }
    text = report(repo, shas[0])
    # openocd/master has a count and a compare link; rp1jtag differs only in describe.
    assert "- openocd/master: `2222222` -> `9999999`, now v0.12.0-105-gaaaaaaa" in text
    assert "105 commits" in text
    link = f"https://github.com/openocd-org/openocd/compare/{'2' * 40}...{'9' * 40}"
    assert f"[compare]({link})" in text
    assert "openocd/stable" not in text
    assert "- rp1jtag: `3333333` -> `3333333`, now v0.0-13-g1234567" in text
    assert "same commit; only the recorded fields changed" in text


def test_pin_diff_failed_count_does_not_fail(repo, shas, monkeypatch):
    def broken(args):
        raise changes.GhError("gh api failed (exit 1): HTTP 404")

    monkeypatch.setattr(changes, "run_gh", broken)
    text = report(repo, shas[0])
    assert "count unknown: gh api failed (exit 1): HTTP 404" in text
    assert "[compare](" in text


def test_pin_added_and_removed():
    old = changes.Pins.from_dict(tomllib.loads(pins_text()))
    extra = f'\n[fx]\nurl = "https://github.com/a/b.git"\nref = "main"\ncommit = "{"5" * 40}"\n'
    gone = pins_text().split("[piolib]")[0] + extra
    new = changes.Pins.from_dict(tomllib.loads(gone))
    lines = changes.pin_changes(old, new)
    assert any(line.startswith("- fx: added") for line in lines)
    assert any(line.startswith("- piolib: removed") for line in lines)


def test_diffstat_and_no_change(repo, shas, gh):
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    text = report(repo, shas[0])
    assert "packaging/a.sh" in text
    # c2..c3 touched neither patches/ nor packaging/
    assert "No change." in report(repo, shas[2])


def test_versions_at_both_commits(repo, shas, gh):
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    text = report(repo, shas[0])
    # R is 0.0 at the tag c0 and 0.0.post3 at c3; master moved .post100 -> .post105.
    assert (
        "- openocd-fpgasonline-git: `0.12.0.post100+fpgasonline.0.0` -> "
        "`0.12.0.post105+fpgasonline.0.0.post3`"
    ) in text
    assert (
        "- librp1jtag0: `0.0.post10+fpgasonline.0.0` -> `0.0.post13+fpgasonline.0.0.post3`"
    ) in text
    assert "- libpio0: `20261201+fpgasonline.0.0`" in text
    assert "ours only on forky, sid and raspbian-forky" in text
    assert "`~deb<N>`" in text and "`~pr<P>`" in text


# --- widening --------------------------------------------------------------------------


def test_no_warning_when_marker_is_the_first_parent(repo, shas, gh):
    gh.compare = {}
    text = report(repo, shas[2])
    assert "widens" not in text and "::warning" not in text


def test_warning_when_marker_is_older(repo, shas, gh):
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    text = report(repo, shas[0])
    first = text.splitlines()[0]
    assert first.startswith(
        "::warning title=This publish widens::this publish also carries 2 commits"
    )
    assert "c1 notes" in first and "c2 bump" in first and "c3" not in first
    assert "WARNING: this publish widens" in text
    assert "carries 2 commits" in text


def test_warning_wording_on_a_pull_request(repo, shas, gh):
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    text = report(repo, shas[0], on_pr=True)
    assert "merging this PR would also publish 2 commits" in text.splitlines()[0]


def test_marker_equals_head_carries_nothing_new(repo, shas, gh):
    text = report(repo, shas[3])
    assert "carries nothing new" in text
    assert "::warning" not in text and "Upstream pins" not in text


def test_merge_head_uses_its_first_parent(repo, shas, gh):
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    git(repo, "checkout", "-q", "-b", "pr", shas[3])
    pr = commit_file(repo, "pr.txt", "p\n", "pr change")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge pr", pr)
    # main's tip is the first parent of the merge: marker c3 is it, no widening
    assert "::warning" not in report(repo, shas[3])
    # marker c2 is two behind the first parent
    assert "carries 1 commit" in report(repo, shas[2])


def test_warning_lists_main_and_counts_merged_pr_commits(repo, shas, gh):
    gh.compare = {}
    git(repo, "checkout", "-q", "-b", "pr", shas[3])
    commit_file(repo, "pr1.txt", "1\n", "pr one")
    pr = commit_file(repo, "pr2.txt", "2\n", "pr two")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge pr", pr)
    commit_file(repo, "last.txt", "l\n", "c5 last")
    # marker c3: main since then is the merge (first parent of HEAD); 3 commits in all
    first = report(repo, shas[3]).splitlines()[0]
    assert "carries 1 commit on main (3 in all, with the commits of the merged" in first
    assert "merge pr" in first and "pr one" not in first


# --- summary file and CLI --------------------------------------------------------------


def test_summary_file_is_appended(repo, shas, gh, tmp_path):
    summary = tmp_path / "summary.md"
    summary.write_text("earlier\n")
    gh.compare = {f"{'2' * 40}...{'9' * 40}": 105}
    text = report(repo, shas[0], summary_path=str(summary))
    body = summary.read_text()
    assert body.startswith("earlier\n## Publish changes")
    assert "::warning" not in body  # the annotation is stdout only
    assert body.removeprefix("earlier\n") in text


def test_cli_registered_and_passes_arguments(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(changes, "run_changes", lambda **kw: seen.update(kw) or 0)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert main(
        ["changes", "--repo", "o/r", "--workflow", "deb.yml", "--publish-job", "release",
         "--exclude-run", "7", "--marker", "abc"]
    ) == 0
    assert seen["exclude_run"] == 7 and seen["marker"] == "abc" and seen["head"] == "HEAD"
    assert seen["summary_path"] == str(tmp_path / "s.md") and seen["on_pr"] is True
