import re
from pathlib import Path

import pytest

from fpgatools import debianize, version
from fpgatools.cli import FpgatoolsError
from fpgatools.pins import load

from .conftest import FIXTURE_PINS

DATE = "Tue, 22 Sep 2026 10:00:00 +0930"


@pytest.fixture
def pins():
    return load(FIXTURE_PINS)


def test_package_names():
    assert debianize.package_name("openfpgaloader", "stable") == "openfpgaloader-fpgasonline"
    assert debianize.package_name("openfpgaloader", "master") == "openfpgaloader-fpgasonline-git"
    assert debianize.package_name("openocd", "stable") == "openocd-fpgasonline"
    assert debianize.package_name("openocd", "master") == "openocd-fpgasonline-git"
    with pytest.raises(FpgatoolsError):
        debianize.package_name("gcc", "stable")
    with pytest.raises(FpgatoolsError):
        debianize.package_name("openocd", "beta")


def test_siblings_conflict():
    assert debianize.sibling_packages("openocd", "stable") == ["openocd-fpgasonline-git"]
    assert debianize.sibling_packages("openocd", "master") == ["openocd-fpgasonline"]


@pytest.mark.parametrize(
    "tool,track,expect_pkg,expect_ver,expect_toolver",
    [
        ("openfpgaloader", "stable", "openfpgaloader-fpgasonline",
         "1.1.1+fpgasonline.0.0.post12", "v1.1.1+fpgasonline.0.0.post12"),
        ("openfpgaloader", "master", "openfpgaloader-fpgasonline-git",
         "1.1.1.post173+fpgasonline.0.0.post12",
         "v1.1.1.post173+fpgasonline.0.0.post12"),
        ("openocd", "stable", "openocd-fpgasonline",
         "0.12.0+fpgasonline.0.0.post12", "+fpgasonline.0.0.post12"),
        ("openocd", "master", "openocd-fpgasonline-git",
         "0.12.0.post1701+fpgasonline.0.0.post12",
         "-01701-gb04ccfef+fpgasonline.0.0.post12"),
    ],
)
def test_render(tmp_path: Path, pins, tool, track, expect_pkg, expect_ver, expect_toolver):
    debian = debianize.render(tool, track, pins, "0.0.post12", tmp_path, date_rfc2822=DATE)
    control = (debian / "control").read_text()
    assert f"Source: {expect_pkg}\n" in control
    assert f"Package: {expect_pkg}\n" in control
    sibling = debianize.sibling_packages(tool, track)[0]
    assert f"Conflicts: {tool}, {tool}-rp1pio, {sibling}\n" in control
    assert "@" not in control.replace("me@mith.ro", "")
    rules = (debian / "rules").read_text()
    assert expect_toolver in rules
    assert (debian / "rules").stat().st_mode & 0o111
    assert (debian / "source" / "format").read_text() == "3.0 (native)\n"
    changelog = (debian / "changelog").read_text()
    assert changelog.splitlines()[0] == f"{expect_pkg} ({expect_ver}) unstable; urgency=medium"
    assert changelog.rstrip().endswith(DATE)
    assert "control.in" not in {p.name for p in debian.iterdir()}


@pytest.mark.parametrize("track", ["stable", "master"])
def test_openfpgaloader_ships_the_fomu_dfu_rule(tmp_path: Path, pins, track):
    """fpga-tools #33: the pi user (plugdev) must be able to open the Fomu's
    DFU bootloader, 1209:5bf0, which upstream's 99-openfpgaloader.rules lacks.
    Our own rules file carries it, installed next to upstream's unchanged one,
    with the same mode and group as upstream's lines."""
    debian = debianize.render("openfpgaloader", track, pins, "0.0.post12", tmp_path,
                              date_rfc2822=DATE)
    ours = (debian / "99-openfpgaloader-fpgasonline.rules").read_text()
    lines = [ln for ln in ours.splitlines() if ln and not ln.startswith("#")]
    assert ('ATTRS{idVendor}=="1209", ATTRS{idProduct}=="5bf0", '
            'MODE="664", GROUP="plugdev", TAG+="uaccess"') in lines
    # Upstream's own guards, with a label of our own: every GOTO lands.
    assert lines[0].startswith('ACTION!="add|change", GOTO="openfpgaloader_fpgasonline_rules_end"')
    assert lines[-1] == 'LABEL="openfpgaloader_fpgasonline_rules_end"'
    rules = (debian / "rules").read_text()
    assert ("install -D -m 0644 debian/99-openfpgaloader-fpgasonline.rules \\\n"
            "\t\tdebian/openfpgaloader-fpgasonline"
            + ("-git" if track == "master" else "")
            + "/usr/lib/udev/rules.d/99-openfpgaloader-fpgasonline.rules") in rules
    # Upstream's file is still installed as it is, not replaced by ours.
    assert "install -D -m 0644 99-openfpgaloader.rules \\" in rules


def test_render_takes_the_shared_version(tmp_path: Path, pins):
    """CI passes the shared deb-version.py's version: fpgatools' own plus the
    suite and pull request suffixes. It goes into the changelog as it is; the
    binary's own version string stays the unsuffixed one."""
    v = "1.1.1+fpgasonline.0.0.post12~deb13~pr7"
    debian = debianize.render("openfpgaloader", "stable", pins, "0.0.post12", tmp_path,
                              date_rfc2822=DATE, version=v)
    first = (debian / "changelog").read_text().splitlines()[0]
    assert first == f"openfpgaloader-fpgasonline ({v}) unstable; urgency=medium"
    assert "v1.1.1+fpgasonline.0.0.post12" in (debian / "rules").read_text()


@pytest.mark.parametrize(
    "given",
    [
        "1.1.1+fpgasonline.0.0.post13~deb13",  # another repo version
        "1.1.2+fpgasonline.0.0.post12",  # another upstream version
        "1.1.1+fpgasonline.0.0.post12.1",  # not a ~ suffix
    ],
)
def test_render_refuses_a_version_that_disagrees(tmp_path: Path, pins, given):
    with pytest.raises(FpgatoolsError, match="disagree"):
        debianize.render("openfpgaloader", "stable", pins, "0.0.post12", tmp_path,
                         date_rfc2822=DATE, version=given)


def test_render_library_takes_the_shared_version(tmp_path: Path, pins):
    upstream = version.library_upstream_version("rp1jtag", pins)
    v = f"{upstream}+fpgasonline.0.0.post43~deb12"
    debian = debianize.render_library("rp1jtag", pins, "0.0.post43",
                                      _lib_tree(tmp_path, "rp1jtag"), date_rfc2822=DATE,
                                      version=v)
    first = (debian / "changelog").read_text().splitlines()[0]
    assert first == f"rp1-jtag-fpgasonline ({v}) unstable; urgency=medium"
    with pytest.raises(FpgatoolsError, match="disagree"):
        debianize.render_library("rp1jtag", pins, "0.0.post43",
                                 _lib_tree(tmp_path / "again", "rp1jtag"), date_rfc2822=DATE,
                                 version=f"{upstream}+fpgasonline.0.0.post44")


def test_unsubstituted_token_is_an_error(tmp_path: Path, pins):
    templates = tmp_path / "templates" / "openocd"
    templates.mkdir(parents=True)
    (templates / "control.in").write_text("Package: @PACKAGE@\nX: @UPSTREAM_REF@ @TOOL_VERSION@\n")
    (templates / "weird").write_text("@VERSION@ ok but @CONFLICTS@ and @PACKAGE@ fine\n")
    out = tmp_path / "tree"
    debianize.render("openocd", "stable", pins, "0.0", out,
                     templates_root=tmp_path / "templates", date_rfc2822=DATE)
    assert "@" not in (out / "debian" / "weird").read_text()
    (templates / "bad").write_text("@TRACK@ and @NOPE@\n")
    # A token nothing substitutes is a template typo: refuse to render.
    with pytest.raises(FpgatoolsError, match="@NOPE@"):
        debianize.render("openocd", "stable", pins, "0.0", out,
                         templates_root=tmp_path / "templates", date_rfc2822=DATE)
    # An e-mail address is not a token.
    (templates / "bad").write_text("Maintainer: Someone <me@mith.ro>\n")
    debianize.render("openocd", "stable", pins, "0.0", out,
                     templates_root=tmp_path / "templates", date_rfc2822=DATE)


def _lib_tree(tmp_path: Path, name: str) -> Path:
    """A stand-in for the copy of a fetched library tree, with the upstream
    debian/ rp1-jtag carries (which the rendered one must replace)."""
    tree = tmp_path / name
    (tree / "debian").mkdir(parents=True)
    (tree / "debian" / "librp1jtag0.install").write_text("usr/lib/*/librp1jtag.so.*\n")
    (tree / "debian" / "upstream-only").write_text("x\n")
    (tree / "CMakeLists.txt").write_text("project(rp1-jtag VERSION 0.1.0 LANGUAGES C)\n")
    return tree


@pytest.mark.parametrize(
    "name,source,packages,version_re",
    [
        ("rp1jtag", "rp1-jtag-fpgasonline", ["librp1jtag0", "librp1jtag-dev"],
         r"0\.0\.post\d+\+fpgasonline\.0\.0\.post43"),
        ("piolib", "piolib-fpgasonline", ["libpio0", "libpio-dev"],
         r"20\d{6}\+fpgasonline\.0\.0\.post43"),
    ],
)
def test_render_library(tmp_path: Path, pins, name, source, packages, version_re):
    tree = _lib_tree(tmp_path, name)
    debian = debianize.render_library(name, pins, "0.0.post43", tree, date_rfc2822=DATE)
    control = (debian / "control").read_text()
    assert f"Source: {source}\n" in control
    for pkg in packages:
        assert f"Package: {pkg}\n" in control
    assert "@" not in control.replace("me@mith.ro", "")
    # rp1-jtag's own debian/ is gone, not merged with ours.
    assert not (debian / "upstream-only").exists()
    assert (debian / "rules").stat().st_mode & 0o111
    assert (debian / "source" / "format").read_text() == "3.0 (native)\n"
    first = (debian / "changelog").read_text().splitlines()[0]
    assert re.fullmatch(rf"{source} \({version_re}\) unstable; urgency=medium", first), first


def test_render_rp1jtag_exports_only_its_api(tmp_path: Path, pins):
    debian = debianize.render_library("rp1jtag", pins, "0.0", _lib_tree(tmp_path, "rp1jtag"),
                                      date_rfc2822=DATE)
    script = (debian / "librp1jtag.map").read_text()
    assert "global: rp1_jtag_*;" in script
    assert "local: *;" in script
    assert "librp1jtag.map" in (debian / "rules").read_text()


def test_render_library_rejects_unknown(tmp_path: Path, pins):
    with pytest.raises(FpgatoolsError, match="unknown library"):
        debianize.render_library("openocd", pins, "0.0", tmp_path, date_rfc2822=DATE)
