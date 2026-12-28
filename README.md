# fpgas.online-fpga-tools

Patched builds of [openFPGALoader](https://github.com/trabucayre/openFPGALoader)
and [OpenOCD](https://openocd.org/) for the [fpgas.online](https://fpgas.online)
Raspberry Pi images. Functionality that is not upstream yet lives in
[mithro/openFPGALoader](https://github.com/mithro/openFPGALoader) for
openFPGALoader (one feature branch per feature, merged into an integration
branch per track) and in a maintained **patch series** here for OpenOCD.
This repository pins those sources and builds the result as Debian packages
(a signed apt repository on GitHub Pages) and as static binaries (GitHub
Releases), on two tracks:

| Track | Upstream base | Debian packages |
|---|---|---|
| `stable` | latest upstream release tag (openFPGALoader: the fork's [`fpgas-online/v1.2.0`](https://github.com/mithro/openFPGALoader/tree/fpgas-online/v1.2.0)) | `openfpgaloader-fpgasonline`, `openocd-fpgasonline` |
| `master` | upstream default branch, pinned to a commit (openFPGALoader: the fork's [`fpgas-online/master`](https://github.com/mithro/openFPGALoader/tree/fpgas-online/master)) | `openfpgaloader-fpgasonline-git`, `openocd-fpgasonline-git` |

The exact pins are in [`upstreams.toml`](upstreams.toml).

## What the builds add

| Feature | openFPGALoader | OpenOCD | Upstream status |
|---|---|---|---|
| **RP1 PIO JTAG** on a Raspberry Pi 5: the RP1's PIO block shifts data instead of bit-banging PCIe-attached GPIOs (rp1-jtag's README, for a 3.8 MB Artix-7 bitstream on a Pi 5: about 39 s with librp1jtag as shipped, against about 75 s for libgpiod bit-bang; its ~5.9 s streaming DMA path is not on its `main`) | `rp1pio` cable ([`feature/rp1pio-cable`](https://github.com/mithro/openFPGALoader/tree/feature/rp1pio-cable)) | `rp1_pio_jtag` adapter, `interface/raspberrypi-rp1-pio.cfg` | not upstream; the drivers come from the ones [mithro/rp1-jtag](https://github.com/mithro/rp1-jtag) ships (OpenOCD master's `rp1_pio_jtag.c` is its copy unchanged; OpenOCD stable's and the openFPGALoader cable are adapted from it); they call librp1jtag (the `librp1jtag0` package here, linked in statically in the static binaries) |
| **Kosagi NeTV2** on a Pi header, old-style (Pi 1-4 `bcm2835gpio`) and new-style (Pi 5 RP1 PIO), plus `linuxgpiod`, a picker and a jtagspi flash variant | `netv2`, `netv2_100` boards with GPIO cable auto-detection | `board/netv2-rpi*.cfg` | openFPGALoader: [`feature/netv2-board`](https://github.com/mithro/openFPGALoader/tree/feature/netv2-board), and boards in [PR #643](https://github.com/trabucayre/openFPGALoader/pull/643) open |
| **Tiny Tapeout FPGA Demo Board** (iCE40UP5K behind an RP2040/RP2350 running MicroPython) | `tt_fpga` board, `tt_micropython` cable | | not upstream ([`feature/tt-fpga`](https://github.com/mithro/openFPGALoader/tree/feature/tt-fpga)) |
| **iCE40 SRAM load over Raspberry Pi GPIO, untested on hardware** (SPI slave, TN-02001 Appendix A) for the Fomu EVT on a Pi header: the bitstream bit-banged on GPIO9 (SPI_SI, the Pi's MISO pin, which its SPI hardware cannot drive), CDONE checked before and after, the flash put in Deep Power-down and never written. On a Raspberry Pi 1-4 (`/proc/device-tree/compatible` names `brcm,bcm2835`, `2836`, `2837` or `2711`) the GPIO registers are written through `/dev/gpiomem`, with each pin's function saved and put back on every way out; the load stops loud, with no fall-back to libgpiod, if `/dev/gpiomem` is absent or closed to the user. Anywhere else (a Pi 5, `-d /dev/gpiochipN`) libgpiod drives the lines. **libgpiod cannot do it on a Pi 3 Model B+:** a trial on 17 Oct 2026 measured 0.440 MHz, under the iCE40's 1 MHz minimum slave configuration clock, so the load stopped and the board booted its flash again. The `/dev/gpiomem` path is not yet measured on hardware. A load that ends by error, SIGINT, SIGTERM, SIGHUP, SIGQUIT or SIGPIPE puts the pins back and leaves the board booting its flash, unless a pin does not read back: then CRESET_B stays low, the load says so and gives the recovery below. **Any other exit leaves the pins driven** (CRESET_B low, the iCE40 held in reset, SPI lines out), because `/dev/gpiomem` has no kernel cleanup: SIGKILL, SIGSEGV/SIGBUS, SIGABRT, `abort()`, `std::terminate()`, `exit()`/`_exit()` from elsewhere. To recover: (1) put every line the load drives back to an input, which lets CRESET_B go and the board's pull-up boot the iCE40 from its flash: for `fomu_evt_header` (SS 8, SI 9, SO 10, SCK 11, /HOLD 25, CRESET 27) two commands, the bus lines first so that they are inputs before the iCE40 leaves reset: `pinctrl set 8,9,10,11,25 ip`, then `pinctrl set 27 ip` (`raspi-gpio set <n> ip` on older images, one pin at a time; with `--pins`, the pins given, then CRESET_B); (2) check CDONE is high again, `pinctrl get 17`, after which `fomu_header_id.py` (fpgas.online-test-designs) can read the flash's JEDEC ID and unique ID (it drives nothing while CDONE is low); it does not check foboot, which the fleet's verify check finds on USB after its reset; (3) if CDONE stays low, power-cycle the board (on the fleet, the operator's PoE cycle). The two commands in (1) are the advice of the fork's [`doc/vendors/lattice.rst`](https://github.com/mithro/openFPGALoader/blob/2e5bcf3b2c853de075daf4ac4cb0bb7133008779/doc/vendors/lattice.rst?plain=1#L131-L140), and the load itself prints the same when a pin does not read back: "Recover with two commands, the bus lines first" ([`src/gpiomemIce40Spi.cpp`](https://github.com/mithro/openFPGALoader/blob/2e5bcf3b2c853de075daf4ac4cb0bb7133008779/src/gpiomemIce40Spi.cpp#L248-L250)); we hold no record of a run of them. The next load refuses to start while a line is an output, and names it. The padding assumes posted register writes and is sized from cpufreq (the load stops before it drives anything if cpufreq cannot be read); the hardware trial measures the real edge spacing | `fomu_evt_header` board, `libgpiod` cable in SPI mode | | not upstream ([`feature/ice40-spi-sram`](https://github.com/mithro/openFPGALoader/tree/feature/ice40-spi-sram)) |
| **SPI flash info and unique ID**: JEDEC id, SFDP parameters, factory unique id, machine-readable output | `--flash-info`, `--flash-info-json` | | not upstream ([`feature/flash-info`](https://github.com/mithro/openFPGALoader/tree/feature/flash-info)) |
| **Device DNA / TraceID**: die-level identifiers | `--read-dna` (upstream) | `fpga/xilinx-dna.cfg` (upstream), `fpga/lattice-ecp5-traceid.cfg` (patch) | DNA is upstream in both; ECP5 TraceID is a patch |
| Version strings that name this build | `--Version` prints `v<version>` ([`feature/cmake-version-override`](https://github.com/mithro/openFPGALoader/tree/feature/cmake-version-override)) | `openocd -v` prints the fpgas.online suffix | packaging glue |

Known limitation of the `stable` OpenOCD track: the 0.12.0 release only
supports libgpiod 1.x, so on trixie and sid (libgpiod 2.x) and in the arm64
static build the `linuxgpiod` adapter is left out. `rp1_pio_jtag` (Pi 5) and
`bcm2835gpio` (Pi 1-4) are unaffected; bookworm and the 32-bit static builds
keep `linuxgpiod`; the `master` track has it everywhere.

openFPGALoader: each feature is a branch of one to three patches on upstream
master, kept rebased, with a backport on the latest release; the integration
branches [`fpgas-online/master`](https://github.com/mithro/openFPGALoader/tree/fpgas-online/master) and
[`fpgas-online/v1.2.0`](https://github.com/mithro/openFPGALoader/tree/fpgas-online/v1.2.0) merge them all, and their
README lists every feature with its branches. The build checks out the
pinned integration commit as it is (`fpgatools apply openfpgaloader <track>`
fetches it from the fork just before building); there is no openFPGALoader
patch series here.

OpenOCD: series [`patches/openocd/`](patches/openocd). Both tracks carry the
same series; where the code differs between the upstream release and master
(a moved Tcl file, an older adapter table) the two copies differ in content
but never in what they do.

## Versioning

Every version says which upstream it is and that it is the fpgas.online
build, and orders correctly for `apt`:

| Track | Format | Example |
|---|---|---|
| stable | `<upstream release>+fpgasonline.<patchset>` | `1.1.1+fpgasonline.0.0.post12` |
| master | `<last release>.post<N>+fpgasonline.<patchset>` | `1.1.1.post173+fpgasonline.0.0.post12` |

Both parts follow `git describe`. On master, `1.1.1.post173` is upstream's
commit 173 after its `v1.1.1` tag (`.post0` on the tag itself, so master
never looks like stable). `<patchset>` is this repository's own version from
`git describe` against its `vX.Y` series tags: `0.0.post12` is twelve
commits after `v0.0`. It is
the same string in the package version, in `openFPGALoader --Version`
(`v1.1.1+fpgasonline.0.0.post12`), in `openocd -v`
(`Open On-Chip Debugger 0.12.0+fpgasonline.0.0.post12`, or
`0.12.0+dev-01701-gb04ccfef+fpgasonline.0.0.post12` on master) and in the
static binary filenames.

The Debian packages add the suite they were built for, so each suite's
package is its own and an upgrade to a newer Debian release moves to its
build: `~deb12` for bookworm and raspbian-bookworm, `~deb13` for trixie,
`~deb14` for forky, nothing for sid
(`1.1.1+fpgasonline.0.0.post12~deb13`). A pull request's preview packages
end in `~pr<N>` as well, so they sort below the next build of `main`. These
are apt-repo-action's shared versions
([packaging.md](https://github.com/mithro/apt-repo-action/blob/main/docs/packaging.md#versions),
its patch series form): the build gives its `scripts/deb-version.py` the
upstream part from `fpgatools version --upstream`, and `fpgatools debianize`
checks the result is its own version plus those suffixes. The binaries
report the version without them.

## Install

### Debian packages (arm64, armhf)

One flat apt repository per suite, signed with this repository's key. The
suites are bookworm, trixie, forky and sid (arm64 and armhf), and
raspbian-bookworm, raspbian-trixie and raspbian-forky (32-bit Raspberry Pi
OS, ARMv6 armhf). Put your suite's name in place of `trixie` below: on
64-bit Raspberry Pi OS, or Debian, that is the codename (`bookworm` on the
fpgas.online Pi NFS root); on 32-bit Raspberry Pi OS it is
`raspbian-<codename>`.

```bash
sudo install -d -m0755 /etc/apt/keyrings
curl -fsSL https://fpgas.online/fpgas.online-fpga-tools/fpgas.online-fpga-tools.gpg | sudo tee /etc/apt/keyrings/fpgas.online-fpga-tools.gpg > /dev/null
echo "deb [signed-by=/etc/apt/keyrings/fpgas.online-fpga-tools.gpg] https://fpgas.online/fpgas.online-fpga-tools/trixie/ ./" \
  | sudo tee /etc/apt/sources.list.d/fpgas.online-fpga-tools.list
sudo apt update
sudo apt install openfpgaloader-fpgasonline openocd-fpgasonline   # or the -git pair
```

The repository's signing key is
`A0F3 76D2 174A 0A54 C6F1  3AAA 02E0 6C05 92A2 EA30`
(`gpg --show-keys /etc/apt/keyrings/fpgas.online-fpga-tools.gpg` shows it).

The packages `Provide`/`Conflict`/`Replace` Debian's `openfpgaloader` and
`openocd` (and the earlier `openfpgaloader-rp1pio` / `openocd-rp1pio` from
mithro/rp1-jtag), so one `apt install` swaps them in place.

Both depend on two shared libraries:

| Package | Library | Where it comes from |
|---|---|---|
| `librp1jtag0` | RP1 PIO JTAG ([mithro/rp1-jtag](https://github.com/mithro/rp1-jtag)); exports the `rp1_jtag_*` API only | this repository, every suite. Its version (`0.0.post<N>+fpgasonline.<patchset>`, from rp1-jtag's `git describe`) continues the `0.0.postN` packages mithro/rp1-jtag published under the same name and sorts above them, so it upgrades them in place |
| `libpio0` | PIOLib, the `/dev/pio0` user-space API ([raspberrypi/utils](https://github.com/raspberrypi/utils) `piolib/`) | **bookworm, trixie (and raspbian-bookworm, raspbian-trixie): Raspberry Pi's archive** (`archive.raspberrypi.com`, which every Raspberry Pi OS install has configured). forky, sid and raspbian-forky, which it doesn't have: this repository, versioned `<YYYYMMDD>+fpgasonline.<patchset>`, date-first like Raspberry Pi's own (raspberrypi/utils has no tags to describe against) |

So on bookworm or trixie the packages install on Raspberry Pi OS, or on any
Debian with Raspberry Pi's archive added; plain Debian without it has no
`libpio0`. The static binaries below have no such dependency.

### Static binaries (arm64, armv7, armv6)

On the [Releases](https://github.com/fpgas-online/fpgas.online-fpga-tools/releases)
page, on the rolling release of the current series, named by version:

- `openFPGALoader-<version>-linux-<arch>.tar.gz`: `bin/openFPGALoader` plus
  `share/openFPGALoader/` (the spiOverJtag bridge bitstreams). The bridges
  are runtime data: every SPI-flash access on a JTAG-attached FPGA loads one,
  so a bare binary cannot even read a flash id. The binary looks in
  `/usr/share/openFPGALoader` unless `OPENFPGALOADER_SOJ_DIR` (upstream
  behaviour) points at the unpacked `share/openFPGALoader`.
- `openocd-<version>-linux-<arch>.tar.gz`: `bin/openocd` plus
  `share/openocd/scripts`. OpenOCD needs its Tcl tree; run it as
  `OPENOCD_SCRIPTS=<dir>/share/openocd/scripts bin/openocd ...` or with `-s`.
- `latest.json`: `{"series": "vX.Y", "latest": {track: {tool: {arch: {asset, version}}}}}` for scripts.

Every tarball has a `.sha256` beside it.

### Everything a build produced

Each build on `main` also has its own release, `build-<version>` (for
example `build-0.0.post62`), holding its complete output: the static
tarballs above and every Debian package for every suite and architecture,
named `<suite>_<package>_<version>_<arch>.deb`, debug symbols included. The
apt repository is the easy way to install the same packages; it leaves out
`-dbgsym` packages over 10 MB (openFPGALoader's, ~20 MB each) so the site has
room to keep earlier versions. Install one of those with
`apt install ./<file>.deb` next to the matching package version.

The `libgpiod` backends (openFPGALoader's `-c libgpiod` cable, OpenOCD's
`linuxgpiod` adapter) speak the kernel's GPIO character device, and the
rule is the libgpiod each build links: **a build linking libgpiod 2.x
needs Linux 5.10 or newer**, because that is where the v2 chardev
interface arrived. On an older kernel libgpiod 2 does not report the
missing interface, it aborts on an assertion in
`gpiod_line_request_set_values_subset`.

Today that means the arm64 builds (libgpiod 2.x, so a Pi 4 or 5 on any
current Raspberry Pi OS) and the armv7/armv6 builds (libgpiod 1.x, which
works on the much older kernels those Pis run — a Pi 3 on stretch, say).
The `rp1pio` and `bcm2835gpio` backends do not use libgpiod and are
unaffected on any kernel.

## Using the additions

```bash
# Pi 5, NeTV2: detect and read the Device DNA over the RP1 PIO
sudo openFPGALoader -c rp1pio --pins 27:22:4:17 --detect      # --pins is TDI:TDO:TCK:TMS
sudo openFPGALoader -b netv2_100 --read-dna                    # cable picked automatically
sudo openocd -f board/netv2-rpi.cfg -f fpga/xilinx-dna.cfg -c init \
    -c "xilinx_print_dna [xc7_get_dna xc7.tap]" -c shutdown     # xilinx-dna.cfg is upstream's

# Any Pi, NeTV2: board/netv2-rpi.cfg picks bcm2835gpio on a Pi 1-4 (Alphamax wiring),
# rp1_pio_jtag on a Pi 5 with /dev/pio0, linuxgpiod on a Pi 5 without.
# PLD naming differs per track: `pld load xc7.pld design.bit` on the git track,
# `pld load 0 design.bit` on the 0.12.0 release (which addresses PLDs by index).

# SPI flash identification (loads the spiOverJtag bridge into the FPGA)
sudo openFPGALoader -b netv2_100 --detect -f --flash-info --flash-info-json flash.json

# Tiny Tapeout FPGA Demo Board over USB
openFPGALoader -b tt_fpga design.bin

# Fomu EVT on a Raspberry Pi header: iCE40 SRAM load over GPIO (the GPIO
# registers through /dev/gpiomem on a Pi 1-4, libgpiod elsewhere; the log
# names the backend). Needs /dev/gpiomem open to the user (the gpio group).
# Not yet measured on hardware; stops if the clock leaves 1 to 25 MHz.
# A time limit must end it with SIGTERM, never SIGKILL (which leaves the
# iCE40 unconfigured and, on /dev/gpiomem, its pins driven):
sudo timeout -k 30 120 openFPGALoader -b fomu_evt_header design.bin
```

## Repository layout

```
upstreams.toml            pinned inputs: openFPGALoader (our fork), OpenOCD, librp1jtag, piolib
patches/openocd/<track>/  git format-patch series (OpenOCD only)
fpgatools/                stdlib-only CLI: fetch, apply, export, compare, version, debianize, bump, changes
packaging/debian/<name>/  debhelper templates rendered by `fpgatools debianize`
                          (the two tools, and the libraries rp1jtag and piolib)
packaging/static/         Alpine (musl) static build scripts
packaging/build-libs.sh   builds librp1jtag0 (and libpio0 where Raspberry Pi has none)
packaging/build-deb.sh    what the deb workflow runs inside debian:<suite> (or Raspbian)
packaging/install-test.sh installs a built tool into a clean container and runs it
packaging/libpio.sh       which suites take libpio0 from Raspberry Pi's archive
packaging/keys/           Raspberry Pi's archive keyring, for the build containers
packaging/release.py      uploads static assets to the series release
.github/workflows/        deb.yml, static.yml, daily.yml; the build matrices
                          themselves are build-debs.yml and build-static.yml
.github/apt-packaging.toml  how this repository is packaged (apt-repo-action's
                          declaration: suites, architectures, exceptions)
docs/superpowers/         design spec and implementation plan
```

## Working on the patches

openFPGALoader changes are made in
[mithro/openFPGALoader](https://github.com/mithro/openFPGALoader): on the
feature branch (and its backport), then the integration branches are rebuilt;
the daily bump picks the new heads up. Nothing here changes for them. The
procedure (rebasing on upstream, a new upstream release, adding a feature) is
on the fork's [`fpgas-online/restack`](https://github.com/mithro/openFPGALoader/tree/fpgas-online/restack)
branch.

OpenOCD: never edit a `.patch` by hand; each series is the export of a git branch.

```bash
uv run fpgatools apply openocd master   # pinned upstream + series in build/src/openocd-master
# ... edit, `git commit --amend`, `git rebase -i`, add commits in that tree ...
uv run fpgatools export openocd master  # rewrite patches/openocd/master/
uv run fpgatools apply openocd stable   # then the same for the other track
uv run fpgatools compare openocd        # both tracks must carry the same series
```

### Building locally

Everything CI does runs in plain containers, so it runs on a developer box
with Docker:

```bash
# a Debian package, native architecture; builds librp1jtag0 (and libpio0
# where Raspberry Pi's archive has none) first, into built-libs/
docker run --rm -v "$PWD:/work" -w /work -e REPO=/work -e SUITE=trixie debian:trixie \
  sh -ec 'packaging/build-deb.sh openocd stable'          # -> built-debs/*.deb

# a static binary
uv run fpgatools fetch piolib && uv run fpgatools fetch rp1jtag && uv run fpgatools apply openfpgaloader stable
docker run --rm -v "$PWD:/work" -w /work -e REPO=/work alpine:3.21 \
  sh -ec "packaging/static/openfpgaloader.sh stable $(uv run fpgatools version openfpgaloader stable)"
```

`uv run pytest -q` and `uv run ruff check` cover the tooling;
`shellcheck packaging/*.sh packaging/static/*.sh packaging/tests/*.sh` the scripts.

### Following upstream

`daily.yml` is scheduled every day at 05:23 UTC (`cron: "23 5 * * *"`) and
needs nobody:

1. `fpgatools bump` moves the `master` pins to the upstream heads, the
   `stable` pins to the newest release tag and the librp1jtag and PIOLib
   pins to their heads, and re-applies every series. openFPGALoader's pins
   move to the heads of the fork's integration branches instead; if
   upstream has released a newer tag than `fpgas-online/v<release>` is built
   on, the run fails with a RESTACK line until the fork's backports are
   rebuilt on it.
2. The whole deb matrix and the whole static matrix build against those
   candidate pins, on a branch, publishing nothing.
3. Only if every one of those builds passed and a pin actually moved does
   main fast-forward to the candidate, which builds again and publishes.
4. Any failure — a series that stopped applying, a build that broke — leaves
   the pins alone and opens (or updates) one issue naming what broke.

So `openocd-fpgasonline-git` follows upstream OpenOCD's master within a day.
`openfpgaloader-fpgasonline-git` follows the fork's `fpgas-online/master`
within a day, and that branch moves to a newer upstream only when the fork
is restacked (the run's bump report says how many commits behind upstream it
is). A day when upstream breaks us is a red issue rather than a broken publish. When no pin
moved the matrix still runs, which catches rot in the base images and
toolchains rather than only upstream changes.

**When things change.** Only the schedule is fixed: GitHub often
starts the run hours after 05:23 UTC, and the builds take as long as they
take (a bump day builds
twice). On a day a pin moved, the packages and release assets change when
the publishing runs that the daily run starts finish. On any other day
nothing is published unless someone merges a pull request. A fleet-wide
read that must not see a tool change mid-way should look at the day's runs
first: [Daily upstream bump](https://github.com/fpgas-online/fpgas.online-fpga-tools/actions/workflows/daily.yml),
then [Debian packages](https://github.com/fpgas-online/fpgas.online-fpga-tools/actions/workflows/deb.yml)
and [Static binaries](https://github.com/fpgas-online/fpgas.online-fpga-tools/actions/workflows/static.yml).

A series marked ❌ in the issue needs a rebase in a build tree, as above.
`uv run fpgatools bump --dry-run` reproduces the report locally.

mithro/rp1-jtag also starts the same run (`workflow_dispatch`) when its main
moves, so a librp1jtag change is published the same day. The window above
does not apply to those runs. Only a run on `main` promotes pins or opens the
red-day issue; dispatching `daily.yml` on another branch builds and verifies
the candidate and stops there.

## Publishing

Only `main` publishes. `deb.yml` signs and deploys the apt repository to
GitHub Pages through [mithro/apt-repo-action](https://github.com/mithro/apt-repo-action)'s
`publish-apt.yml@main`, following its
[packaging conventions](https://github.com/mithro/apt-repo-action/blob/main/docs/packaging.md)
(secret `APT_GPG_PRIVATE_KEY`, per-repository signing key); `static.yml`
uploads to the series prerelease with the repository's own token. Pull
requests build everything and publish nothing.

## Licence

The tooling in this repository is Apache-2.0. The patches are contributions
to their upstream projects and carry those licences: openFPGALoader
Apache-2.0, OpenOCD GPL-2.0-or-later. librp1jtag (Apache-2.0) and PIOLib
(BSD-3-Clause) are shared libraries in the Debian packages and linked in
statically in the static binaries.

Design: [`docs/superpowers/specs/2026-09-22-fpga-tools-design.md`](docs/superpowers/specs/2026-09-22-fpga-tools-design.md).
