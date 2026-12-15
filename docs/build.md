# Building the private Mesa VC4 runtime

The independent `lilygo-ui-mesa-vc4` repository supplies a small Mesa build
for the VC4 GPU, with CM0 as its first product profile. It targets applications
using DRM, GBM, EGL and GLES2. It does not replace the distribution's Mesa
packages or change their configuration. No Launcher or AppKit checkout is
required to build or package it.

The target distribution's general Gallium library loads LLVM and Z3 even for
VC4. A fresh application process must load and relocate those dependencies.
This profile removes the unused drivers and LLVM dependencies. It complements
Launcher display retention: retaining Launcher resources improves its return
path, while a smaller driver stack addresses initialization in each new app.
Startup time and memory improvements must be measured on the target; library
file size alone is not a measure of physical memory use or UI latency.

## Source and build profile

The build uses unmodified upstream Mesa **26.2.0**. Set the independent Debian
package version in [`lpm.toml`](../lpm.toml) (`project.version`, one digit per
component). The source and library versions in
[`tools/mesa_vc4.py`](../tools/mesa_vc4.py) remain unchanged when packaging
changes. All `x.x.x` versions sort below the old `26.2.0-2` package. Do not
rely on automatic upgrades from that series. The pinned source is:

```text
https://archive.mesa3d.org/mesa-26.2.0.tar.xz
SHA-256: efd4bb08cdb7c365a812cd4e6c9202ab55b2f22cdcd13c7d6c4f9647b799a4ef
```

Both tools check the pinned archive hash. The build recipe does not include
distribution-specific RPi patches, so it must be tested alongside the target's
kernel and applications before activation.

Enabled: VC4, DRM/GBM, surfaceless EGL, GLES2, zlib and the disk shader cache.
Disabled: LLVM, all other Gallium drivers, Vulkan, desktop OpenGL, GLX, X11,
Wayland, video codecs, OpenCL, expat and XML configuration. Mesa's built-in
driver defaults remain available without XML configuration. This package is
not a general desktop graphics stack or a video-codec implementation.

`build-mesa-vc4.py` records the full configure command and selected tools in
`build-recipe.json`. It uses a private installation prefix:

```text
/usr/lib/lilygo-ui/mesa-vc4/lib/
  libgbm.so.1.0.0
  libEGL.so.1.0.0
  libGLESv2.so.2.0.0
  libgallium-26.2.0.so
  gbm/dri_gbm.so
```

SONAME and unversioned loader symlinks are included. This GLES-only Mesa 26.2
build emits no separate `libglapi` or legacy `lib/dri` directory.

## Build with LPM

Use an LPM with the `runtime` project kind and `script` backend. From a fresh
checkout on Linux or macOS, run `lpm pack`. There is no required machine
configuration, adjacent checkout or prebuilt sysroot. The host needs:

- Python 3.12+ with `venv` and either `uv` or `pip` (LPM itself may use 3.11);
- Flex, Bison 3+, native C/C++ compilers and `pkg-config`;
- AArch64 Linux GCC, G++, `ar`, `strip`, `readelf` and host `dpkg-deb`.

The first build needs internet access. The workflow uses a ready project
`.venv` if available. Otherwise it creates `.cache/venv` and installs the
versions in `requirements-build.txt` using `uv pip` or the venv's `pip`.
It never installs packages into the LPM or global Python environment. On macOS
it also checks Homebrew's Apple Silicon and Intel Bison paths if `bison` on
PATH is missing or too old.

[`vc4_bootstrap.py`](../tools/vc4_bootstrap.py) pins the CM0 SDK release and
the matching Debian snapshot of `zlib1g-dev`. It verifies both SHA-256 hashes
before extracting them into a private sysroot with `dpkg-deb -x` for the
development package. No Debian package is installed. For an offline build,
keep the prepared cache, or provide a ready `.venv` plus these archives:

```text
.cache/cm0-bsp/0.1.0/cm0_sdk.tar.gz
.cache/cm0-bsp/0.1.0/zlib1g-dev_1.3.dfsg+really1.3.1-1+b1_arm64.deb
.cache/mesa/mesa-26.2.0.tar.xz
```

The managed sysroot is `.cache/cm0-bsp/0.1.0/sysroot`. The default CM0 build
uses `build/mesa-vc4/cm0` so that an older Meson configuration pointing into
`.lpm` is not reused. The previous `build/mesa-vc4/mesa-26.2.0.tar.xz` is
imported after verification if available. Deleting `.lpm` or `build` does not
remove the cache. A fresh cache can be populated online. Outputs under `dist/`
are never overwritten: use `lpm pack --output dist/rebuild` for another run.

Only create `.lpm/vc4.toml` for overrides (see the
[example](../config/vc4.example.toml)). All keys are optional; paths are
repository-relative unless absolute. An explicit `python` must be provisioned
by the caller. An explicit `sysroot` bypasses BSP and zlib preparation and
uses `build/mesa-vc4` by default. Use a separate `work_dir` when changing a
custom toolchain or sysroot. `source_archive` overrides the Mesa download but
not the checksum. `lpm test` runs offline and requires no build dependencies.

## Manual build requirements

Use Linux or macOS with:

- Python 3.12 or newer, with Mako, PyYAML and `packaging`;
- Meson 1.4 or newer, Ninja, Flex and **Bison 3 or newer**;
- a native C/C++ compiler for build-time helpers;
- an AArch64 Linux GCC/G++ toolchain, `ar`, `strip`, `readelf` and `pkg-config`;
- `dpkg-deb` if creating a Debian package.

The macOS system Bison 2.3 cannot parse Mesa's grammars. Supply a newer Bison
using `--bison /path/to/bison`; a locally installed Bison 3.8.2 was used for the
initial build. The tools do not install or update global host packages. Python
tools can be prepared in a dedicated virtual environment, for example:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
```

The sysroot must contain target libc/C++ headers and libraries, libdrm
development files, and zlib development files, including their `.pc` files.
With a Debian sysroot these are normally provided by `libdrm-dev` and
`zlib1g-dev`. Use target packages matching the sysroot rather than macOS
headers. The build reads the supplied sysroot without changing it. Missing
development files produce an error; prepare an isolated sysroot copy first if
the BSP needs supplementation.

## Build without LPM

From the `lilygo-ui-mesa-vc4` repository root:

```sh
.venv/bin/python tools/build-mesa-vc4.py \
  --sysroot /path/to/aarch64-sysroot \
  --work-dir /path/to/mesa-vc4-work \
  --meson "$PWD/.venv/bin/meson" \
  --ninja "$PWD/.venv/bin/ninja" \
  --bison /path/to/bison-3/bin/bison
```

The default compiler commands are `aarch64-linux-gnu-gcc`,
`aarch64-linux-gnu-g++`, `aarch64-linux-gnu-ar`,
`aarch64-linux-gnu-strip` and `aarch64-linux-gnu-readelf`. Override them with
`--cc`, `--cxx`, `--ar`, `--strip` and `--readelf` when necessary. Other useful
arguments are `--jobs`, `--pkg-config`, `--source-archive`, `--configure-only`
and `--no-package`. An existing local source archive is still checksum-checked.

The work directory contains the source, generated Meson cross/native files,
build tree, local `stage/` DESTDIR, and package. Only sources extracted by this
tool with a matching archive marker can be reused. Existing package outputs
are never replaced; use a new `--output` for another package candidate.

The default output is
`WORK_DIR/lilygo-ui-mesa-vc4_0.1.0_arm64.deb` for package version `0.1.0`.
No board connection is needed. No service is stopped or started by either tool.

## Package an existing staged build

`package-mesa-vc4.py` can package an already built and staged runtime without
recompilation:

```sh
python3 tools/package-mesa-vc4.py \
  --stage /path/to/mesa-vc4-work/stage \
  --source /path/to/mesa-vc4-work/mesa-26.2.0 \
  --build-dir /path/to/mesa-vc4-work/build \
  --source-archive /path/to/mesa-vc4-work/mesa-26.2.0.tar.xz \
  --output /path/to/packages/lilygo-ui-mesa-vc4_0.1.0_arm64.deb
```

The package contains runtime libraries and documentation, not development
headers, static libraries or pkg-config files. It checks AArch64 ELF headers,
rejects dependencies outside the private graphics stack and standard runtime
libraries, and rejects RPATH/RUNPATH. Thus a candidate accidentally pulling
LLVM, Z3, X11 or Vulkan is rejected. ELF-derived libc and libstdc++ symbol
requirements are reflected in Debian dependencies. The package requires at
least `libc6 >= 2.38` and `libdrm2 >= 2.4.123`; additional dependency minima
are recorded in the generated DEB. Build against the intended image's sysroot
and inspect `dpkg-deb -f PACKAGE.deb Depends` before selecting an image base.

For a DEB named `lilygo-ui-mesa-vc4_0.1.0_arm64.deb`, the tool also writes:

| File suffix | Contents |
| --- | --- |
| `.elf.txt` | ELF dynamic dependencies and symbol-version report |
| `.manifest.json` | Packaged file sizes, hashes and symlink targets |
| `.release.json` | Schema version, package identity, version, architecture, DEB filename, size, SHA-256 and source metadata |
| `.sha256` | DEB checksum in `sha256sum` format |

These suffixes replace `.deb`. Commit the selected `.release.json` to the
product image repository as a package lock; see [pi-gen integration](pi-gen.md).
The file manifest describes package contents, while the release metadata
identifies the complete DEB used by image builders.

The package has no maintainer scripts, `ld.so` changes, system-library
replacements or automatic service activation. Installation alone does not
select the private driver.

## Test without replacing system Mesa

Arrange exclusive DRM access using the project's existing hardware-test
workflow, then extract the candidate to a temporary directory:

```sh
dpkg-deb -x lilygo-ui-mesa-vc4_0.1.0_arm64.deb /tmp/lilygo-mesa-candidate
```

Run the test application with both library paths scoped to that process:

```sh
env \
  LD_LIBRARY_PATH=/tmp/lilygo-mesa-candidate/usr/lib/lilygo-ui/mesa-vc4/lib \
  GBM_BACKENDS_PATH=/tmp/lilygo-mesa-candidate/usr/lib/lilygo-ui/mesa-vc4/lib/gbm \
  /path/to/test-application --display drm --drm /dev/dri/card0
```

`LIBGL_DRIVERS_PATH` is not needed. Use the entire private GBM/EGL/GLES2/Gallium
stack together; Mesa internal driver interfaces from different builds must not
be mixed. For an installed package, use the same two variables with the
`/usr/lib/lilygo-ui/mesa-vc4` prefix. Production service activation belongs to
the product configuration and is deliberately outside this package.

## Activation and target validation

On a target with `lilygo-ui-launcher` installed, an administrator can select
the private runtime by copying the optional
[systemd drop-in](../examples/systemd/50-vc4-runtime.conf) from this repository:

```sh
sudo install -d /etc/systemd/system/lilygo-ui-launcher.service.d
sudo install -m 0644 examples/systemd/50-vc4-runtime.conf \
  /etc/systemd/system/lilygo-ui-launcher.service.d/50-vc4-runtime.conf
sudo systemctl daemon-reload
sudo systemctl restart lilygo-ui-launcher.service

systemctl is-active lilygo-ui-launcher.service
launcher_pid=$(systemctl show lilygo-ui-launcher.service -p MainPID --value)
sudo grep -F '/usr/lib/lilygo-ui/mesa-vc4/' "/proc/$launcher_pid/maps"
```

The drop-in selects the private libraries for Launcher and child applications.
Other services need their own product-owned configuration. Existing
`LD_LIBRARY_PATH` customizations must be combined with the example as needed.

Verify the actual VC4 renderer and loaded library paths, first-frame timing,
normal and abnormal application returns, repeated portrait/landscape
transitions, input gestures, visual output, and combined memory use. Any child
process inherits the selection, so every graphics application in that process
tree must be compatible with this GLES-only profile. Removing the two
environment overrides and restarting that process tree returns to system
Mesa; uninstalling the private package alone does not undo external service
configuration. For this example, remove only
`/etc/systemd/system/lilygo-ui-launcher.service.d/50-vc4-runtime.conf`, then run
`systemctl daemon-reload` and restart the service.

Record target tests against the exact DEB SHA-256. A package version change
or successful host build is not evidence that the new DEB has been tested on
the board.

## Licensing

Mesa is primarily MIT-licensed, with individual files under their own
licenses. Mesa 26.2.0 has no top-level `COPYING` file. The package preserves
`docs/license.rst`, the upstream `licenses/` directory, and source-file
copyright/license notices, including generated Bison skeleton notices.
The notices bundle conservatively includes components outside the enabled
profile. Build tools are not shipped. The exact source URL and SHA-256 are
recorded under `/usr/share/doc/lilygo-ui-mesa-vc4/`.
