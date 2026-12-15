# Repository conventions

This is the independent `lilygo-ui-mesa-vc4` runtime repository. It must build
and package without a Launcher or AppKit source checkout. Keep Mesa sources,
build trees, staged binaries and generated packages outside version control.

- Keep the published Debian package name `lilygo-ui-mesa-vc4` and private
  prefix `/usr/lib/lilygo-ui/mesa-vc4` stable. CM0 is a product profile, not part
  of the package identity.
- Keep the package name and `x.x.x` package version in `lpm.toml`. Keep the
  upstream version, source URL/hash, architecture, installation prefix and
  build options in `tools/mesa_vc4.py`. Changing the package version must not
  change Mesa's upstream library names.
- Preserve the VC4-only GBM/EGL/GLES2 profile unless an explicit requirement
  calls for a different runtime. Do not add a dependency on LLVM, Vulkan,
  X11, Wayland or another application repository implicitly.
- Retain pinned source verification, AArch64 ELF/dependency checks and
  upstream license material in every package. Do not invent a blanket
  license grant for upstream Mesa or repository code.
- Packaging must not install onto the host, overwrite existing outputs,
  modify system Mesa, activate services or contact a target board.
- Product repositories own service activation and pi-gen configuration.
  Keep examples optional and keep release metadata suitable for locking a
  package by version, architecture, size and SHA-256.
- Run relevant tests after changes. Report packaging/build validation
  separately from hardware results; a successful package build does not
  prove GPU functionality or application-switching performance.

See [README.md](README.md), [docs/build.md](docs/build.md) and
[docs/pi-gen.md](docs/pi-gen.md) for the supported workflows.
