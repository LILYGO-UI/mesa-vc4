#!/usr/bin/env python3
"""Package a staged private VC4 Mesa build; no installation or activation is performed."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


from mesa_vc4 import (
    ARCHITECTURE, PACKAGE, PACKAGE_VERSION, PREFIX, SOURCE_SHA256, SOURCE_URL,
    UPSTREAM_VERSION as VERSION,
)


REQUIRED = ("libgbm.so.1.0.0", "libEGL.so.1.0.0", "libGLESv2.so.2.0.0",
            f"libgallium-{VERSION}.so", "gbm/dri_gbm.so")
ALLOWED_NEEDED = {f"libgallium-{VERSION}.so", "libgbm.so.1", "libEGL.so.1", "libGLESv2.so.2",
                  "libdrm.so.2", "libz.so.1", "libstdc++.so.6", "libm.so.6", "libgcc_s.so.1",
                  "libc.so.6", "libpthread.so.0", "librt.so.1", "libdl.so.2", "ld-linux-aarch64.so.1"}


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def tool(value):
    result = shutil.which(value)
    if not result:
        raise ValueError(f"Required tool not found: {value}")
    return result


def upstream_notices(source, build):
    notices = {}
    extensions = {".c", ".h", ".cpp", ".hpp", ".cc", ".S", ".y", ".yy", ".l", ".ll", ".py"}
    comments = re.compile(r"/\*.*?\*/|(?:(?://[^\n]*|\#[^\n]*)\n)+", re.S)
    for base, label in [(source, "upstream"), (build, "generated")]:
        for path in sorted(base.rglob("*")):
            if path.is_symlink() or not path.is_file() or path.suffix not in extensions:
                continue
            with path.open("r", errors="replace") as stream:
                text = stream.read(65536)
            for block in comments.findall(text):
                if "copyright" in block.lower() or "SPDX-License-Identifier:" in block:
                    notices.setdefault(block.strip(), []).append(f"{label}/{path.relative_to(base)}")
    return "\n\n".join("Files: " + ", ".join(paths) + "\n" + block for block, paths in sorted(notices.items()))


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True, help="Mesa meson install DESTDIR")
    parser.add_argument("--source", type=Path, required=True, help="Mesa source tree, for version and license notices")
    parser.add_argument("--build-dir", type=Path, required=True, help="Mesa build tree, for generated-source notices")
    parser.add_argument("--source-archive", type=Path, required=True, help="Official Mesa archive; pinned SHA-256 is verified")
    parser.add_argument("--output", type=Path, required=True, help="New .deb output file; existing files are never replaced")
    parser.add_argument("--strip", default="aarch64-linux-gnu-strip")
    parser.add_argument("--readelf", default="aarch64-linux-gnu-readelf")
    parser.add_argument("--dpkg-deb", default="dpkg-deb")
    return parser.parse_args()


def main():
    args = arguments()
    if args.output.is_symlink():
        raise ValueError(f"Package output must not be a symlink: {args.output}")
    output = args.output.resolve()
    report_path = output.with_suffix(".elf.txt")
    manifest_path = output.with_suffix(".manifest.json")
    release_path = output.with_suffix(".release.json")
    checksum_path = output.with_suffix(".sha256")
    for path in (output, report_path, manifest_path, release_path, checksum_path):
        if path.exists() or path.is_symlink():
            raise ValueError(f"Output exists; choose a new --output: {path}")
    source, build = args.source.resolve(), args.build_dir.resolve()
    if (source / "VERSION").read_text().strip() != VERSION:
        raise ValueError(f"Expected Mesa {VERSION} source")
    if digest(args.source_archive) != SOURCE_SHA256:
        raise ValueError("Source archive SHA-256 does not match the pinned official archive")
    if not build.is_dir():
        raise ValueError(f"Build directory not found: {build}")
    for path in (source / "licenses", source / "docs/license.rst"):
        if not path.exists():
            raise ValueError(f"Missing upstream license material: {path}")
    staged_lib = args.stage.resolve() / PREFIX.lstrip("/") / "lib"
    for name in REQUIRED:
        if not (staged_lib / name).is_file():
            raise ValueError(f"Missing staged runtime: {staged_lib / name}")
    strip, readelf, dpkg = tool(args.strip), tool(args.readelf), tool(args.dpkg_deb)
    output.parent.mkdir(parents=True, exist_ok=True)
    reports = []
    glibc_versions = {(2, 38)}
    glibcxx_versions = {(3, 4, 29)}
    with tempfile.TemporaryDirectory(prefix="lilygo-mesa-package-", dir=output.parent) as scratch:
        root = Path(scratch) / "root"
        lib = root / PREFIX.lstrip("/") / "lib"
        shutil.copytree(staged_lib, lib, symlinks=True, ignore=shutil.ignore_patterns("pkgconfig", "*.a"))
        for path in sorted(lib.rglob("*")):
            if path.is_symlink():
                if not path.resolve().is_relative_to(lib) or not path.resolve().exists():
                    raise ValueError(f"Invalid runtime symlink: {path}")
                continue
            if not path.is_file():
                continue
            with path.open("rb") as stream:
                if stream.read(4) != b"\x7fELF":
                    raise ValueError(f"Unexpected non-ELF runtime file: {path}")
            subprocess.run([strip, "--strip-unneeded", str(path)], check=True)
            header = subprocess.check_output([readelf, "-h", str(path)], text=True)
            if not re.search(r"Machine:\s+AArch64", header):
                raise ValueError(f"Unexpected ELF architecture: {path}")
            dynamic = subprocess.check_output([readelf, "-d", str(path)], text=True)
            needed = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", dynamic))
            if needed - ALLOWED_NEEDED:
                raise ValueError(f"Unexpected dependencies in {path}: {sorted(needed - ALLOWED_NEEDED)}")
            if re.search(r"\((?:RPATH|RUNPATH)\)", dynamic):
                raise ValueError(f"Unexpected ELF search path: {path}")
            versions = subprocess.check_output([readelf, "-V", str(path)], text=True)
            for version in re.findall(r"Name: GLIBC_(\d+(?:\.\d+)+)", versions):
                glibc_versions.add(tuple(map(int, version.split("."))))
            for version in re.findall(r"Name: GLIBCXX_(\d+(?:\.\d+)+)", versions):
                glibcxx_versions.add(tuple(map(int, version.split("."))))
            reports.append(f"{path.relative_to(root)} ({path.stat().st_size} bytes)\n{dynamic}\n{versions}")
        glibc = ".".join(map(str, max(glibc_versions)))
        cxx_minima = {(3, 4, 29): "11", (3, 4, 30): "12", (3, 4, 31): "13",
                      (3, 4, 32): "13.2", (3, 4, 33): "14", (3, 4, 34): "15"}
        if max(glibcxx_versions) not in cxx_minima:
            raise ValueError(f"Review libstdc++ package dependency for GLIBCXX {max(glibcxx_versions)}")
        docs = root / "usr/share/doc" / PACKAGE
        docs.mkdir(parents=True)
        shutil.copytree(source / "licenses", docs / "licenses")
        shutil.copyfile(source / "docs/license.rst", docs / "upstream-license.rst")
        with (docs / "upstream-notices.txt.gz").open("wb") as target:
            with gzip.GzipFile(filename="", fileobj=target, mode="wb", mtime=0) as compressed:
                compressed.write(upstream_notices(source, build).encode())
        (docs / "copyright").write_text(f"""Upstream-Name: Mesa {VERSION}
Source: {SOURCE_URL}
Source-SHA256: {SOURCE_SHA256}

Mesa is primarily MIT-licensed. Individual files retain their original
copyrights and licenses. See upstream-license.rst, licenses/, and
upstream-notices.txt.gz for the original texts and source-file notices.
The notices conservatively include source components beyond this runtime's
enabled features. Generated Bison skeleton notices are included; build tools
are not shipped. Mesa 26.2.0 has no top-level COPYING file.
""")
        repository = Path(__file__).resolve().parent.parent
        shutil.copyfile(repository / "README.md", docs / "README.md")
        shutil.copytree(repository / "docs", docs / "docs")
        shutil.copytree(repository / "examples", docs / "examples")
        shutil.copytree(repository / "config", docs / "config")
        shutil.copyfile(repository / "lpm.toml", docs / "lpm.toml")
        shutil.copyfile(repository / "requirements-build.txt", docs / "requirements-build.txt")
        (docs / "tools").mkdir()
        for script in ("build-mesa-vc4.py", "package-mesa-vc4.py", "mesa_vc4.py", "lpm-workflow.py",
                       "vc4_bootstrap.py"):
            shutil.copyfile(repository / "tools" / script, docs / "tools" / script)
        for record in [build.parent / "build-recipe.json", build / "meson-info/intro-buildoptions.json"]:
            if record.is_file():
                shutil.copyfile(record, docs / record.name)
        control = root / "DEBIAN"
        control.mkdir()
        size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())
        (control / "control").write_text(f"""Package: {PACKAGE}
Version: {PACKAGE_VERSION}
Section: libs
Priority: optional
Architecture: {ARCHITECTURE}
Maintainer: LILYGO <support@lilygo.cc>
Installed-Size: {(size + 1023) // 1024}
Depends: libc6 (>= {glibc}), libdrm2 (>= 2.4.123), libgcc-s1, libstdc++6 (>= {cxx_minima[max(glibcxx_versions)]}), zlib1g (>= 1:1.2.3)
Homepage: https://mesa3d.org/
Description: Private Mesa VC4 graphics runtime for LILYGO UI
 Isolated GBM, EGL and GLES2 libraries with the VC4 driver and without LLVM.
 Leaves system Mesa untouched; application-specific activation is required.
""")
        manifest = {}
        for path in sorted(root.rglob("*")):
            relative = str(path.relative_to(root))
            if path.is_symlink():
                manifest[relative] = {"symlink": os.readlink(path)}
            elif path.is_file():
                path.chmod(0o644)
                manifest[relative] = {"size": path.stat().st_size, "sha256": digest(path)}
            elif path.is_dir():
                path.chmod(0o755)
        subprocess.run([dpkg, "--root-owner-group", "-Zxz", "--build", str(root), str(output)], check=True)
    report_path.write_text("\n".join(reports))
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    checksum = digest(output)
    release = {
        "schema_version": 1,
        "package": PACKAGE,
        "version": PACKAGE_VERSION,
        "architecture": ARCHITECTURE,
        "file": output.name,
        "size": output.stat().st_size,
        "sha256": checksum,
        "source": {"version": VERSION, "url": SOURCE_URL, "sha256": SOURCE_SHA256},
    }
    release_path.write_text(json.dumps(release, indent=2) + "\n")
    checksum_path.write_text(f"{checksum}  {output.name}\n")
    print(f"Package: {output}\nSHA-256: {checksum}\nELF report: {report_path}"
          f"\nManifest: {manifest_path}\nRelease record: {release_path}\nChecksum: {checksum_path}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"package-mesa-vc4: {error}") from error
