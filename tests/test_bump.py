import subprocess
import tomllib
from pathlib import Path

import pytest

from fpgatools import REPO, bump
from fpgatools.cli import FpgatoolsError
from fpgatools.pins import Pin, load
from tests.conftest import FIXTURE_PINS, git


def test_describe_skips_release_candidates(tmp_path: Path):
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    git(up, "tag", "-a", "v0.12.0", "-m", "v0.12.0")
    (up / "f").write_text("2\n")
    git(up, "commit", "-q", "-am", "two")
    git(up, "tag", "-a", "v0.13.0-rc1", "-m", "rc")
    (up / "f").write_text("3\n")
    git(up, "commit", "-q", "-am", "three")
    head = git(up, "rev-parse", "HEAD")
    assert bump.describe(up, head).startswith("v0.12.0-2-g")


def test_newest_release_tag():
    tags = ["v1.0.0", "v1.1.1", "v2.0.0-rc1", "nightly", "v0.9", "v1.1.0", "v0.13.1"]
    assert bump.newest_release_tag(tags) == "v1.1.1"
    assert bump.newest_release_tag(["v0.12.0", "v0.12.0-rc3", "v0.11.0-rc2"]) == "v0.12.0"
    assert bump.newest_release_tag(["nightly"]) is None
    # numeric, not lexicographic
    assert bump.newest_release_tag(["v0.9.0", "v0.10.0"]) == "v0.10.0"


def _update(pins, name, track, **changes):
    old = pins.pin(name, track)
    new = Pin(ref=changes.get("ref", old.ref), commit=changes.get("commit", old.commit),
              describe=changes.get("describe", old.describe), date=changes.get("date", old.date),
              subdir=old.subdir)
    return bump.PinUpdate(name, track, old, new)


def test_rewrite_pins_real_file():
    text = (REPO / "upstreams.toml").read_text()
    pins = load()
    updates = [
        _update(pins, "openfpgaloader", "master", commit="a" * 40,
                describe="v1.1.1-200-gaaaaaaa", date="2026-10-01"),
        _update(pins, "openfpgaloader", "stable", commit="b" * 40, describe="v1.2.0"),
        _update(pins, "openocd", "master"),  # unchanged
        _update(pins, "rp1jtag", None, commit="c" * 40),
    ]
    out = bump.rewrite_pins(text, updates)
    data = tomllib.loads(out)
    assert data["openfpgaloader"]["master"]["commit"] == "a" * 40
    assert data["openfpgaloader"]["master"]["describe"] == "v1.1.1-200-gaaaaaaa"
    assert data["openfpgaloader"]["master"]["date"] == "2026-10-01"
    assert data["openfpgaloader"]["stable"] == {
        "ref": pins.pin("openfpgaloader", "stable").ref, "commit": "b" * 40,
        "describe": "v1.2.0"}
    assert data["openocd"]["master"] == tomllib.loads(text)["openocd"]["master"]
    assert data["rp1jtag"]["commit"] == "c" * 40
    assert data["rp1jtag"]["ref"] == "main"
    # comments and everything else survive
    assert out.count("#") == text.count("#")
    assert out.splitlines()[0] == text.splitlines()[0]
    bump.verify_rewrite(out, updates)


def test_rewrite_pins_missing_table_or_line():
    pins = load()
    u = _update(pins, "openocd", "stable", commit="d" * 40)
    with pytest.raises(FpgatoolsError):
        bump.rewrite_pins("[other]\nref = \"x\"\n", [u])
    with pytest.raises(FpgatoolsError):
        bump.rewrite_pins("[openocd.stable]\nref = \"v0.12.0\"\n", [u])


def test_markdown_report():
    pins = load(FIXTURE_PINS)
    r = bump.BumpReport(updates=[_update(pins, "openocd", "master", commit="e" * 40,
                                         describe="v0.12.0-1800-geeeeeee", date="2026-10-05")])
    r.applied[("openocd", "master")] = "OK"
    r.applied[("openocd", "stable")] = "CONFLICT: 0002-foo.patch"
    md = r.markdown()
    assert "openocd.master: b04ccfe -> eeeeeee (v0.12.0-1800-geeeeeee, 2026-10-05)" in md
    assert "✅ `openocd/master`: OK" in md
    assert "❌ `openocd/stable`: CONFLICT: 0002-foo.patch" in md
    assert r.changed


def test_markdown_report_library_pins():
    pins = load(FIXTURE_PINS)
    rp1 = _update(pins, "rp1jtag", None, commit="f" * 40, describe="v0.0-96-gfffffff")
    pio = _update(pins, "piolib", None, commit="e" * 40, date="2026-10-05")
    assert rp1.describe_change().endswith("-> fffffff (v0.0-96-gfffffff)")
    assert pio.describe_change().endswith("-> eeeeeee (2026-10-05)")


def test_bump_against_local_upstreams(tmp_path: Path):
    """End to end with file:// upstreams: pins move to the new head and tag."""
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    git(up, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
    first = git(up, "rev-parse", "HEAD").strip()
    (up / "f").write_text("2\n")
    git(up, "commit", "-q", "-am", "two")
    git(up, "tag", "-a", "v1.1.0", "-m", "v1.1.0")
    (up / "f").write_text("3\n")
    git(up, "commit", "-q", "-am", "three")
    head = git(up, "rev-parse", "HEAD").strip()
    date = git(up, "log", "-1", "--format=%cd", "--date=short").strip()

    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "main")
    (lib / "g").write_text("x\n")
    git(lib, "add", "g")
    git(lib, "commit", "-q", "-m", "lib")
    git(lib, "tag", "-a", "v0.0", "-m", "v0.0")
    (lib / "g").write_text("y\n")
    git(lib, "commit", "-q", "-am", "lib two")
    libhead = git(lib, "rev-parse", "HEAD").strip()
    libdate = git(lib, "log", "-1", "--format=%cd", "--date=short").strip()

    pins_file = tmp_path / "upstreams.toml"
    pins_file.write_text(f"""# test pins
[openfpgaloader]
url = "file://{up}"
[openfpgaloader.stable]
ref = "v1.0.0"
commit = "{first}"
[openfpgaloader.master]
ref = "master"
commit = "{first}"
describe = "v1.0.0"
date = "2020-01-01"

[openocd]
url = "file://{up}"
[openocd.stable]
ref = "v1.0.0"
commit = "{first}"
[openocd.master]
ref = "master"
commit = "{first}"
describe = "v1.0.0"
date = "2020-01-01"

[rp1jtag]
url = "file://{lib}"
ref = "main"
commit = "{'0' * 40}"
describe = "v0.0"

[piolib]
url = "file://{lib}"
ref = "main"
commit = "{libhead}"
date = "{libdate}"
subdir = "piolib"
""")
    report = bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)
    assert report.changed
    data = tomllib.loads(pins_file.read_text())
    assert data["openfpgaloader"]["master"]["commit"] == head
    assert data["openfpgaloader"]["master"]["describe"].startswith("v1.1.0-1-g")
    assert data["openfpgaloader"]["master"]["date"] == date
    v110 = git(up, "rev-parse", "v1.1.0^{commit}")
    assert data["openfpgaloader"]["stable"] == {"ref": "v1.1.0", "commit": v110}
    assert data["rp1jtag"]["commit"] == libhead
    # each library pin keeps the one field its version uses
    assert data["rp1jtag"]["describe"].startswith("v0.0-1-g")  # librp1jtag0 0.0.post1
    assert "date" not in data["rp1jtag"]
    assert data["piolib"]["commit"] == libhead  # unchanged, still correct
    assert data["piolib"]["date"] == libdate and "describe" not in data["piolib"]
    # a second run is a no-op
    report2 = bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)
    assert not report2.changed


def test_report_conflicts_lists_only_failed_series():
    r = bump.BumpReport(updates=[])
    r.applied[("openocd", "master")] = "OK"
    r.applied[("openocd", "stable")] = "CONFLICT: 0002-foo.patch"
    r.applied[("openfpgaloader", "master")] = "CONFLICT: 0031-bar.patch"
    assert r.conflicts() == ["openfpgaloader/master: CONFLICT: 0031-bar.patch",
                             "openocd/stable: CONFLICT: 0002-foo.patch"]


def test_report_conflicts_empty_when_every_series_applies():
    r = bump.BumpReport(updates=[])
    r.applied[("openocd", "master")] = "OK"
    assert r.conflicts() == []


def test_bump_forked_tool(tmp_path: Path):
    """A forked tool follows its fork's integration branches; describe is the upstream base."""
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    git(up, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
    (up / "f").write_text("2\n")
    git(up, "commit", "-q", "-am", "two")
    base = git(up, "rev-parse", "HEAD")
    base_date = git(up, "log", "-1", "--format=%cd", "--date=short")
    (up / "f").write_text("3\n")
    git(up, "commit", "-q", "-am", "three")  # upstream moved on: the fork is 1 behind

    fork = tmp_path / "fork"
    git(tmp_path, "clone", "-q", str(up), str(fork))
    git(fork, "checkout", "-q", "-b", "ours/master", base)
    (fork / "g").write_text("feature\n")
    git(fork, "add", "g")
    git(fork, "commit", "-q", "-m", "feature")
    master_head = git(fork, "rev-parse", "HEAD")
    git(fork, "checkout", "-q", "-b", "ours/v1.0.0", "v1.0.0")
    (fork / "g").write_text("backport\n")
    git(fork, "add", "g")
    git(fork, "commit", "-q", "-m", "backport")
    stable_head = git(fork, "rev-parse", "HEAD")

    pins_file = tmp_path / "upstreams.toml"
    pins_file.write_text(f"""[openfpgaloader]
url = "file://{fork}"
upstream = "file://{up}"
[openfpgaloader.stable]
ref = "ours/v1.0.0"
commit = "{'0' * 40}"
describe = "v1.0.0"
[openfpgaloader.master]
ref = "ours/master"
commit = "{'0' * 40}"
describe = "v1.0.0"
date = "2020-01-01"
""")
    report = bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)
    data = tomllib.loads(pins_file.read_text())
    assert data["openfpgaloader"]["master"] == {
        "ref": "ours/master", "commit": master_head,
        "describe": git(up, "describe", "--tags", base), "date": base_date}
    assert data["openfpgaloader"]["master"]["describe"].startswith("v1.0.0-1-g")
    assert data["openfpgaloader"]["stable"] == {
        "ref": "ours/v1.0.0", "commit": stable_head, "describe": "v1.0.0"}
    assert report.conflicts() == []
    assert "1 commits behind upstream" in report.markdown()

    # upstream releases v1.1.0: the stable integration branch is now stale
    git(up, "tag", "-a", "v1.1.0", "-m", "v1.1.0")
    report = bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)
    assert report.conflicts() == [
        "openfpgaloader/stable: RESTACK: ours/v1.0.0 is built on v1.0.0, upstream released "
        "v1.1.0: restack the fork's backports on v1.1.0"]
    assert "❌ `openfpgaloader/stable`" in report.markdown()


def _fork_fixture(tmp_path: Path, *, unrelated_master: bool = False, stable_tag: bool = True,
                  fork_tag: str | None = None):
    """An upstream with v1.0.0 and a fork with ours/master and ours/stable."""
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    git(up, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
    fork = tmp_path / "fork"
    git(tmp_path, "clone", "-q", str(up), str(fork))
    if unrelated_master:
        git(fork, "checkout", "-q", "--orphan", "ours/master")
        git(fork, "rm", "-q", "-rf", ".")
    else:
        git(fork, "checkout", "-q", "-b", "ours/master", "master")
    (fork / "g").write_text("feature\n")
    git(fork, "add", "g")
    git(fork, "commit", "-q", "-m", "feature")
    if stable_tag:
        git(fork, "checkout", "-q", "-b", "ours/stable", "v1.0.0")
    else:
        git(fork, "checkout", "-q", "--orphan", "ours/stable")
        git(fork, "rm", "-q", "-rf", ".")
    (fork / "g").write_text("backport\n")
    git(fork, "add", "g")
    git(fork, "commit", "-q", "-m", "backport")
    if fork_tag:  # the fork's branches are fetched without their tags: tag it upstream
        stable = git(fork, "rev-parse", "HEAD")
        git(up, "fetch", "-q", str(fork), "ours/stable")
        git(up, "tag", "-a", fork_tag, "-m", fork_tag, stable)
    pins_file = tmp_path / "upstreams.toml"
    pins_file.write_text(f"""[openfpgaloader]
url = "file://{fork}"
upstream = "file://{up}"
[openfpgaloader.stable]
ref = "ours/stable"
commit = "{'0' * 40}"
describe = "v1.0.0"
[openfpgaloader.master]
ref = "ours/master"
commit = "{'0' * 40}"
describe = "v1.0.0"
date = "2020-01-01"
""")
    return pins_file


def test_bump_forked_missing_branch_fails(tmp_path: Path):
    pins_file = _fork_fixture(tmp_path)
    pins_file.write_text(pins_file.read_text().replace('ref = "ours/master"', 'ref = "ours/gone"'))
    with pytest.raises(FpgatoolsError, match="has no branch ours/gone"):
        bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)


def test_bump_forked_master_without_upstream_history_fails(tmp_path: Path):
    pins_file = _fork_fixture(tmp_path, unrelated_master=True)
    with pytest.raises(FpgatoolsError, match="shares no history"):
        bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)


def test_bump_forked_stable_not_on_a_release_fails(tmp_path: Path):
    # nearest tag "v1" matches describe's v[0-9]* but is no release tag
    pins_file = _fork_fixture(tmp_path, stable_tag=False, fork_tag="v1")
    with pytest.raises(FpgatoolsError, match="not a release tag"):
        bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)


def test_compare_url():
    old, new = "a" * 40, "b" * 40
    assert bump.compare_url("https://github.com/openocd-org/openocd.git", old, new) == (
        f"https://github.com/openocd-org/openocd/compare/{old}...{new}")
    assert bump.compare_url("https://github.com/mithro/rp1-jtag", old, new) == (
        f"https://github.com/mithro/rp1-jtag/compare/{old}...{new}")
    assert bump.compare_url("file:///somewhere/up", old, new) is None
    assert bump.compare_url("https://gitlab.com/a/b.git", old, new) is None


def test_history_counts_the_commits_a_pin_move_brings(tmp_path: Path):
    """The bump PR says how many commits each moved pin brings in, or why it cannot."""
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    first = git(up, "rev-parse", "HEAD")
    for n in ("2", "3", "4"):
        (up / "f").write_text(n + "\n")
        git(up, "commit", "-q", "-am", n)
    head = git(up, "rev-parse", "HEAD")
    git(up, "checkout", "-q", "-b", "side", first)
    (up / "g").write_text("x\n")
    git(up, "add", "g")
    git(up, "commit", "-q", "-m", "side")
    side = git(up, "rev-parse", "HEAD")
    url = "https://github.com/example/up.git"

    def update(old: str, new: str) -> bump.PinUpdate:
        return bump.history(bump.PinUpdate("openocd", "master", Pin(ref="master", commit=old),
                                           Pin(ref="master", commit=new)), up, url)

    moved = update(first, head)
    assert moved.commits == 3 and moved.history_note is None
    assert moved.compare == f"https://github.com/example/up/compare/{first}...{head}"
    assert f"— 3 commits [compare]({moved.compare})" in moved.describe_change()

    # a rewritten branch: the new pin does not contain the old one
    rewritten = update(side, head)
    assert rewritten.commits == 3
    assert rewritten.history_note == "the old pin is not an ancestor of the new one"

    # the old pin is gone (a force-pushed fork branch): no count, and it says so
    gone = update("0" * 40, head)
    assert gone.commits is None
    assert gone.history_note == ("count unknown: the old pin 0000000 is no longer on a branch "
                                 f"or tag of {url}")
    assert "count unknown" in gone.describe_change()

    # an unmoved pin gets nothing added
    same = update(head, head)
    assert (same.commits, same.history_note, same.compare) == (None, None, None)
    assert same.describe_change() == f"openocd.master: unchanged (master {head[:7]})"

    one = update(git(up, "rev-parse", f"{head}~1"), head)
    assert "— 1 commit " in one.describe_change() + " "


def test_bump_report_counts_end_to_end(tmp_path: Path):
    """bump() fills in the counts for every moved pin, through new_pins."""
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    git(up, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
    first = git(up, "rev-parse", "HEAD")
    (up / "f").write_text("2\n")
    git(up, "commit", "-q", "-am", "two")
    (up / "f").write_text("3\n")
    git(up, "commit", "-q", "-am", "three")
    pins_file = tmp_path / "upstreams.toml"
    pins_file.write_text(f"""[openocd]
url = "file://{up}"
[openocd.stable]
ref = "v1.0.0"
commit = "{first}"
[openocd.master]
ref = "master"
commit = "{first}"
describe = "v1.0.0"
date = "2020-01-01"
""")
    report = bump.bump(pins_file, meta_root=tmp_path / "meta", apply_series=False)
    master = next(u for u in report.updates if u.track == "master")
    stable = next(u for u in report.updates if u.track == "stable")
    assert master.commits == 2 and master.compare is None  # file://: no compare page
    assert "— 2 commits" in report.markdown()
    assert not stable.changed and stable.commits is None


def test_history_does_not_fetch_a_missing_old_pin(tmp_path: Path):
    """The metadata clone is blobless, so `git cat-file -e` on a commit it lacks
    would quietly fetch it from `origin`. For a forked tool `origin` is the
    upstream, not the fork, so the answer would come from the wrong repository.
    The probe looks only at what the clone has."""
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "master")
    git(up, "config", "uploadpack.allowFilter", "true")
    git(up, "config", "uploadpack.allowAnySHA1InWant", "true")
    (up / "f").write_text("1\n")
    git(up, "add", "f")
    git(up, "commit", "-q", "-m", "one")
    head = git(up, "rev-parse", "HEAD")
    (up / "f").write_text("2\n")
    git(up, "commit", "-q", "-am", "two")
    dropped = git(up, "rev-parse", "HEAD")
    git(up, "reset", "-q", "--hard", head)  # `dropped` is on no branch any more
    meta = bump.meta_repo("up", f"file://{up}", tmp_path / "meta")
    url = "https://github.com/example/up.git"
    u = bump.history(bump.PinUpdate("openocd", "master", Pin(ref="master", commit=dropped),
                                    Pin(ref="master", commit=head)), meta, url)
    assert u.commits is None
    assert u.history_note == (f"count unknown: the old pin {dropped[:7]} is no longer on a "
                              f"branch or tag of {url}")
    # and it was not fetched behind our back
    probe = subprocess.run(["git", "--no-lazy-fetch", "cat-file", "-e", f"{dropped}^{{commit}}"],
                           cwd=meta, capture_output=True, text=True)
    assert probe.returncode != 0
