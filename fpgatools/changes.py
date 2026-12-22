"""`fpgatools changes`: what a publish carries since the last successful one.

deb.yml and static.yml publish "everything since the last successful
publish" on every green push to main, so a failed or cancelled publish in
between is carried by the next one unannounced (issue 35). This prints that
range: this repository's commits, the per-pin moves of `upstreams.toml` with
commit counts and compare links, the `patches/` and `packaging/` diffstat and
each package's version before and after. It warns loudly (a `::warning::`
annotation and a note at the top of the report) when the publish carries more
than the change under test.

The marker, the commit of the last successful publish, is found from the
Actions API: the newest completed run of the workflow on main whose publish
job succeeded. `--marker` overrides that. The marker must be an ancestor of
HEAD; anything else fails the run, it is never guessed.

Every `gh` call goes through `run_gh`, which tests replace.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from fpgatools import REPO
from fpgatools.bump import compare_url
from fpgatools.cli import FpgatoolsError
from fpgatools.gitutil import git_output, run_git
from fpgatools.pins import Pin, Pins
from fpgatools.version import library_version, package_version, repo_version

RUNS_PER_PAGE = 50
JOBS_PER_PAGE = 100
MAX_PAGES = 3
# Annotation text is one line; this many subjects is plenty there.
ANNOTATION_SUBJECTS = 10

# (package name, tool, track) and (package name, library, note).
TOOL_PACKAGES = (
    ("openfpgaloader-fpgasonline", "openfpgaloader", "stable"),
    ("openfpgaloader-fpgasonline-git", "openfpgaloader", "master"),
    ("openocd-fpgasonline", "openocd", "stable"),
    ("openocd-fpgasonline-git", "openocd", "master"),
)
LIB_PACKAGES = (
    ("librp1jtag0", "rp1jtag", ""),
    ("libpio0", "piolib", " (ours only on forky, sid and raspbian-forky)"),
)


class GhError(FpgatoolsError):
    """A `gh` call failed."""


def run_gh(args: list[str]) -> str:
    """Run `gh <args>` and return its stdout. The one place `gh` is called."""
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise GhError("gh is not installed or not on PATH") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GhError(f"gh {' '.join(args)} failed (exit {result.returncode}): {detail}")
    return result.stdout


def _gh_json(path: str):
    out = run_gh(["api", path])
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise GhError(f"gh api {path} returned something that is not JSON: {exc}") from None


# --- the marker ---------------------------------------------------------------------


@dataclass(frozen=True)
class Marker:
    sha: str
    url: str | None  # the publishing run's page; None when given with --marker


def find_marker(repo: str, workflow: str, publish_job: str, exclude_run: int | None) -> Marker:
    """The head commit of the newest completed run on main whose publish job succeeded."""
    seen = 0
    for page in range(1, MAX_PAGES + 1):
        data = _gh_json(
            f"repos/{repo}/actions/workflows/{workflow}/runs"
            f"?branch=main&per_page={RUNS_PER_PAGE}&page={page}"
        )
        runs = data.get("workflow_runs", [])
        for run in runs:  # newest first
            seen += 1
            if exclude_run is not None and run["id"] == exclude_run:
                continue
            if run.get("status") != "completed":
                continue
            for job in _run_jobs(repo, run["id"]):
                if job.get("name") == publish_job and job.get("conclusion") == "success":
                    return Marker(run["head_sha"], run.get("html_url"))
        if len(runs) < RUNS_PER_PAGE:
            break
    raise FpgatoolsError(
        f"no successful publish found: none of the last {seen} runs of {workflow} on main "
        f"has a successful job named {publish_job!r}; pass --marker SHA to name one"
    )


def _run_jobs(repo: str, run_id: int) -> list[dict]:
    """Every job of a run: deb.yml's matrix is ~60 jobs today, and a run with more
    than one page must not hide its publish job on the second."""
    jobs: list[dict] = []
    page = 1
    while True:
        data = _gh_json(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page={JOBS_PER_PAGE}"
                        f"&page={page}")
        batch = data.get("jobs", [])
        jobs += batch
        if len(batch) < JOBS_PER_PAGE:
            return jobs
        page += 1


# --- git ----------------------------------------------------------------------------


def _rev(rev: str, cwd: Path) -> str:
    r = run_git(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd, check=False)
    if r.returncode != 0:
        raise FpgatoolsError(
            f"commit {rev} is not in this clone (is the checkout complete? use fetch-depth: 0)"
        )
    return r.stdout.strip()


def is_ancestor(a: str, b: str, cwd: Path) -> bool:
    r = run_git(["merge-base", "--is-ancestor", a, b], cwd, check=False)
    if r.returncode not in (0, 1):
        raise FpgatoolsError(f"git merge-base --is-ancestor {a} {b} failed: {r.stderr}")
    return r.returncode == 0


def check_ancestor(marker: str, head: str, cwd: Path) -> None:
    r = run_git(["merge-base", "--is-ancestor", marker, head], cwd, check=False)
    if r.returncode == 1:
        raise FpgatoolsError(
            f"the last published commit {marker[:7]} is not an ancestor of {head[:7]}: "
            "history was rewritten or this is not a descendant of main; refusing to guess "
            "what the publish carries"
        )
    if r.returncode != 0:
        raise FpgatoolsError(f"git merge-base --is-ancestor {marker} {head} failed: {r.stderr}")


def _pins_at(rev: str, cwd: Path) -> Pins:
    text = git_output(["show", f"{rev}:upstreams.toml"], cwd)
    try:
        return Pins.from_dict(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:
        raise FpgatoolsError(f"upstreams.toml at {rev[:7]}: {exc}") from None


def _log(span: str, cwd: Path) -> list[tuple[str, str]]:
    out = git_output(["log", "--first-parent", "--format=%h%x09%s", span], cwd)
    rows = []
    for line in out.splitlines():
        sha, _, subject = line.partition("\t")
        rows.append((sha, subject))
    return rows


# --- pins ---------------------------------------------------------------------------


def _owner_name(url: str) -> str | None:
    m = re.match(r"^https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None


def _label(name: str, track: str | None) -> str:
    return name if track is None else f"{name}/{track}"


def _count(url: str, old: str, new: str) -> str:
    on = _owner_name(url)
    if on is None:
        return f"count unknown: {url} is not a GitHub repository"
    try:
        total = run_gh(["api", f"repos/{on}/compare/{old}...{new}", "--jq", ".total_commits"])
    except FpgatoolsError as exc:
        return f"count unknown: {exc}"
    total = total.strip()
    if not total.isdigit():
        return f"count unknown: the compare API gave {total!r}"
    return _commits(total)


def _describe_pin(pin: Pin) -> str:
    bits = [f"`{pin.commit[:7]}`"]
    if pin.describe:
        bits.append(pin.describe)
    if pin.date:
        bits.append(pin.date)
    return ", ".join(bits)


def pin_changes(old: Pins, new: Pins) -> list[str]:
    """Markdown bullets, one per entry whose pin differs, was added or removed."""
    lines: list[str] = []
    for key in sorted(set(old.entries) | set(new.entries), key=lambda k: (k[0], k[1] or "")):
        name, track = key
        label = _label(name, track)
        a, b = old.entries.get(key), new.entries.get(key)
        if a is None and b is not None:
            lines.append(f"- {label}: added at {_describe_pin(b)}")
        elif b is None and a is not None:
            lines.append(f"- {label}: removed (was {_describe_pin(a)})")
        elif a is not None and b is not None and a != b:
            url = new.url(name)
            text = f"- {label}: `{a.commit[:7]}` -> `{b.commit[:7]}`"
            if a.ref != b.ref:
                text += f", ref {a.ref} -> {b.ref}"
            if b.describe:
                text += f", now {b.describe}"
            if b.date:
                text += f" ({b.date})"
            if a.commit != b.commit:
                text += f"; {_count(url, a.commit, b.commit)}"
                link = compare_url(url, a.commit, b.commit)
                if link:
                    text += f"; [compare]({link})"
            else:
                text += " (same commit; only the recorded fields changed)"
            lines.append(text)
    return lines


# --- versions -----------------------------------------------------------------------


def _versions(pins: Pins, r: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for pkg, tool, track in TOOL_PACKAGES:
        try:
            out[pkg] = package_version(tool, track, pins, r)
        except FpgatoolsError as exc:
            out[pkg] = f"n/a ({exc})"
    for pkg, lib, _note in LIB_PACKAGES:
        try:
            out[pkg] = library_version(lib, pins, r)
        except FpgatoolsError as exc:
            out[pkg] = f"n/a ({exc})"
    return out


def version_lines(old: Pins, old_r: str, new: Pins, new_r: str) -> list[str]:
    before, after = _versions(old, old_r), _versions(new, new_r)
    notes = {pkg: note for pkg, _l, note in LIB_PACKAGES}
    lines = []
    for pkg in [*(p for p, _t, _k in TOOL_PACKAGES), *(p for p, _l, _n in LIB_PACKAGES)]:
        note = notes.get(pkg, "")
        if before[pkg] == after[pkg]:
            lines.append(f"- {pkg}: `{after[pkg]}` (unchanged){note}")
        else:
            lines.append(f"- {pkg}: `{before[pkg]}` -> `{after[pkg]}`{note}")
    return lines


# --- the report ---------------------------------------------------------------------


def _commits(n: int | str) -> str:
    return f"{n} commit" + ("" if str(n) == "1" else "s")


def _annotation_escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def build_report(
    marker: Marker, head: str, cwd: Path, on_pr: bool = False
) -> tuple[str, str | None]:
    """The Markdown report and, when the publish widens, the annotation line."""
    mshort, hshort = marker.sha[:7], head[:7]
    where = f"[`{mshort}`]({marker.url})" if marker.url else f"`{mshort}` (given with --marker)"
    lines = [f"## Publish changes: {where} -> `{hshort}`", ""]
    annotation = None

    if marker.sha == head:
        lines += [f"The last successful publish was `{hshort}` itself: this publish "
                  "carries nothing new.", ""]
        return "\n".join(lines) + "\n", None

    parents = git_output(["rev-list", "--parents", "-n", "1", head], cwd).split()[1:]
    first_parent = parents[0] if parents else None
    if first_parent and first_parent != marker.sha:
        n = int(git_output(["rev-list", "--count", f"{marker.sha}..{first_parent}"], cwd))
        skipped = _log(f"{marker.sha}..{first_parent}", cwd)
        # The list is first-parent (what landed on main: merges and direct pushes);
        # the commits inside merged pull requests are counted, not listed.
        count = f"{_commits(len(skipped))} on main"
        if n != len(skipped):
            count += f" ({n} in all, with the commits of the merged pull requests)"
        verb = "merging this PR would also publish" if on_pr else "this publish also carries"
        shown = skipped[:ANNOTATION_SUBJECTS]
        subjects = "; ".join(f"{s} {t}" for s, t in shown)
        if len(skipped) > len(shown):
            subjects += f"; and {len(skipped) - len(shown)} more"
        text = f"{verb} {count} from runs that did not publish: {subjects}"
        annotation = f"::warning title=This publish widens::{_annotation_escape(text)}"
        lines += [
            f"> **WARNING: this publish widens.** {verb[0].upper() + verb[1:]} {count} "
            "from runs that did not publish (failed, cancelled or still queued), on top of "
            "its own change:",
            ">",
            *[f"> - `{s}` {t}" for s, t in skipped],
            "",
        ]

    commits = _log(f"{marker.sha}..{head}", cwd)
    lines += [f"### This repository: {_commits(len(commits))} (first-parent) since the marker", ""]
    lines += [f"- `{s}` {t}" for s, t in commits] or ["- none"]
    lines.append("")

    old, new = _pins_at(marker.sha, cwd), _pins_at(head, cwd)
    lines += ["### Upstream pins", ""]
    lines += pin_changes(old, new) or ["No pin moved."]
    lines.append("")

    stat = git_output(["diff", "--stat", marker.sha, head, "--", "patches", "packaging"], cwd)
    lines += ["### patches/ and packaging/", ""]
    lines += ["```", stat, "```"] if stat else ["No change."]
    lines.append("")

    lines += ["### Versions", ""]
    lines += version_lines(old, repo_version(cwd, marker.sha), new, repo_version(cwd, head))
    lines += [
        "",
        "Published versions also carry `~deb<N>` (the suite) and, on a pull request, `~pr<P>`.",
        "",
    ]
    return "\n".join(lines) + "\n", annotation


def older_report(marker: Marker, head: str) -> tuple[str, str]:
    """The report for a run whose commit is behind the last successful publish."""
    mshort, hshort = marker.sha[:7], head[:7]
    where = f"[`{mshort}`]({marker.url})" if marker.url else f"`{mshort}` (given with --marker)"
    text = (f"this run's commit {hshort} is older than the last successful publish {mshort}: "
            "if it publishes, it puts an older state back")
    lines = [f"## Publish changes: {where} -> `{hshort}`", "",
             f"> **WARNING: this run is behind the last publish.** {text[0].upper() + text[1:]} "
             "(a re-run of an older run?).", ""]
    return "\n".join(lines) + "\n", f"::warning title=Older than the last publish::{text}"


def run_changes(
    repo: str,
    workflow: str,
    publish_job: str,
    exclude_run: int | None = None,
    head: str = "HEAD",
    marker: str | None = None,
    cwd: Path = REPO,
    summary_path: str | None = None,
    on_pr: bool = False,
    out=None,
) -> int:
    out = out if out is not None else sys.stdout
    head_sha = _rev(head, cwd)
    if marker is not None:
        found = Marker(_rev(marker, cwd), None)
    else:
        m = find_marker(repo, workflow, publish_job, exclude_run)
        found = Marker(_rev(m.sha, cwd), m.url)
    if head_sha != found.sha and is_ancestor(head_sha, found.sha, cwd):
        # A re-run of an older run after a newer one published: nothing is wrong
        # with this run, but its publish would put an older state back.
        report, annotation = older_report(found, head_sha)
    else:
        check_ancestor(found.sha, head_sha, cwd)
        report, annotation = build_report(found, head_sha, cwd, on_pr)
    if annotation:
        print(annotation, file=out)
    print(report, file=out, end="")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(report)
    return 0


# --- CLI ----------------------------------------------------------------------------


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "changes",
        help="print what a publish carries since the last successful one",
        description="Compare HEAD with the commit of the last successful publish of a "
        "workflow and print the commits, pin moves, diffstat and version changes. "
        "Warns when the publish carries commits from runs that did not publish. "
        "Appends to $GITHUB_STEP_SUMMARY when set.",
    )
    p.add_argument("--repo", required=True, help="OWNER/NAME of this repository on GitHub")
    p.add_argument("--workflow", required=True, help="workflow file: deb.yml or static.yml")
    p.add_argument(
        "--publish-job", required=True, help="name of the job whose success means published"
    )
    p.add_argument("--exclude-run", type=int, help="the current run id, never the marker")
    p.add_argument("--head", default="HEAD", help="the commit to describe (default HEAD)")
    p.add_argument("--marker", help="use this commit as the last publish; skips the lookup")
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    return run_changes(
        repo=args.repo,
        workflow=args.workflow,
        publish_job=args.publish_job,
        exclude_run=args.exclude_run,
        head=args.head,
        marker=args.marker,
        summary_path=os.environ.get("GITHUB_STEP_SUMMARY"),
        on_pr=os.environ.get("GITHUB_EVENT_NAME") == "pull_request",
    )
