#!/usr/bin/env python3
"""Cross-build a private Mesa VC4 runtime without changing the host or target OS."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request


from mesa_vc4 import (
    ARCHITECTURE, OPTIONS, PACKAGE, PACKAGE_VERSION, PREFIX, SOURCE_SHA256, SOURCE_URL,
    UPSTREAM_VERSION as VERSION,
)



def tool(value):
    result = shutil.which(value)
    if not result:
        raise ValueError(f"Required host tool not found: {value}")
    return str(Path(result).absolute())


def quoted(value):
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def meson_list(values):
    return "[" + ", ".join(quoted(value) for value in values) + "]"


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sysroot", type=Path, required=True,
                        help="Read-only AArch64 Debian sysroot with libdrm-dev and zlib1g-dev")
    parser.add_argument("--work-dir", type=Path, required=True, help="Isolated build and staging directory")
    parser.add_argument("--source-archive", type=Path, help="Use this archive instead of downloading; SHA-256 is checked")
    parser.add_argument("--cc", default="aarch64-linux-gnu-gcc")
    parser.add_argument("--cxx", default="aarch64-linux-gnu-g++")
    parser.add_argument("--ar", default="aarch64-linux-gnu-ar")
    parser.add_argument("--strip", default="aarch64-linux-gnu-strip")
    parser.add_argument("--readelf", default="aarch64-linux-gnu-readelf")
    parser.add_argument("--pkg-config", default="pkg-config")
    parser.add_argument("--meson", default="meson")
    parser.add_argument("--ninja", default="ninja")
    parser.add_argument("--bison", default="bison", help="Bison >= 3; macOS system Bison 2.3 is too old")
    parser.add_argument("--python", default=sys.executable, help="Python >= 3.12 with Mako, PyYAML and packaging")
    parser.add_argument("--dpkg-deb", default="dpkg-deb")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    parser.add_argument("--no-package", action="store_true", help="Stop after local DESTDIR installation")
    parser.add_argument("--configure-only", action="store_true")
    parser.add_argument("--output", type=Path, help=f"New DEB path; default WORK_DIR/{PACKAGE}_{PACKAGE_VERSION}_{ARCHITECTURE}.deb")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    return args


def main():
    args = arguments()
    if sys.version_info < (3, 12):
        raise ValueError("Python >= 3.12 is required for filtered archive extraction")
    sdk = args.sysroot.resolve()
    work = args.work_dir.resolve()
    if work.is_relative_to(sdk):
        raise ValueError("--work-dir must be outside the read-only sysroot")
    multiarch = sdk / "usr/lib/aarch64-linux-gnu"
    for required in [sdk / "usr/include/zlib.h", sdk / "usr/include/zconf.h",
                     sdk / "usr/include/aarch64-linux-gnu", multiarch / "pkgconfig/libdrm.pc",
                     multiarch / "pkgconfig/zlib.pc"]:
        if not required.exists():
            raise ValueError(f"Incomplete sysroot: {required}; prepare development packages in the sysroot first")
    names = ["cc", "cxx", "ar", "strip", "pkg_config", "meson", "ninja", "bison", "python"]
    if not args.no_package and not args.configure_only:
        names += ["readelf", "dpkg_deb"]
    tools = {name: tool(getattr(args, name)) for name in names}
    bison_version = subprocess.check_output([tools["bison"], "--version"], text=True).splitlines()[0]
    match = re.search(r"(\d+)\.(\d+)", bison_version)
    if not match or int(match.group(1)) < 3:
        raise ValueError(f"Bison >= 3 required, found {bison_version}")
    subprocess.run([tools["python"], "-c", "import mako, yaml; import packaging.version"], check=True)
    output = args.output or work / f"{PACKAGE}_{PACKAGE_VERSION}_{ARCHITECTURE}.deb"
    if output.is_symlink():
        raise ValueError(f"Package output must not be a symlink: {output}")
    output = output.resolve()
    if not args.no_package and not args.configure_only and output.exists():
        raise ValueError(f"Package output already exists; choose a new --output: {output}")
    work.mkdir(parents=True, exist_ok=True)
    archive = args.source_archive.resolve() if args.source_archive else work / f"mesa-{VERSION}.tar.xz"
    if not archive.exists():
        if args.source_archive:
            raise ValueError(f"Source archive not found: {archive}")
        partial = archive.with_suffix(archive.suffix + ".part")
        print(f"Downloading {SOURCE_URL}", flush=True)
        with urllib.request.urlopen(SOURCE_URL, timeout=60) as response, partial.open("wb") as target:
            shutil.copyfileobj(response, target)
        if digest(partial) != SOURCE_SHA256:
            raise ValueError(f"Source checksum mismatch: {partial}")
        partial.replace(archive)
    if digest(archive) != SOURCE_SHA256:
        raise ValueError(f"Source checksum mismatch: {archive}")
    source = work / f"mesa-{VERSION}"
    marker = source / ".lilygo-source-sha256"
    if source.exists():
        if not marker.is_file() or marker.read_text().strip() != SOURCE_SHA256:
            raise ValueError("Existing source tree has no matching archive marker; choose a clean --work-dir")
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(work, filter="data")
        marker.write_text(SOURCE_SHA256 + "\n")
    runtime_dirs = list((sdk / "usr/lib/gcc/aarch64-linux-gnu").glob("*"))
    runtime_dirs = [path for path in runtime_dirs if path.is_dir()]
    runtime_dirs.sort(key=lambda path: tuple(int(n) for n in re.findall(r"\d+", path.name)), reverse=True)
    compile_args = [f"--sysroot={sdk}", "-isystem", str(sdk / "usr/include/aarch64-linux-gnu"), "-mcpu=cortex-a53"]
    link_args = [f"--sysroot={sdk}", f"-B{multiarch}/", f"-L{multiarch}", f"-Wl,-rpath-link,{multiarch}"]
    if runtime_dirs:
        link_args.insert(2, f"-B{runtime_dirs[0]}/")
    cross = work / "cross-aarch64.ini"
    cross.write_text("\n".join([
        "[binaries]", f"c = {quoted(tools['cc'])}", f"cpp = {quoted(tools['cxx'])}",
        f"ar = {quoted(tools['ar'])}", f"strip = {quoted(tools['strip'])}",
        f"bison = {quoted(tools['bison'])}",
        f"pkg-config = {quoted(tools['pkg_config'])}", "", "[host_machine]",
        "system = 'linux'", "cpu_family = 'aarch64'", "cpu = 'cortex-a53'", "endian = 'little'",
        "", "[properties]", "needs_exe_wrapper = true", f"sys_root = {quoted(sdk)}",
        f"pkg_config_libdir = {meson_list([multiarch / 'pkgconfig', sdk / 'usr/lib/pkgconfig', sdk / 'usr/share/pkgconfig'])}",
        "", "[built-in options]", f"c_args = {meson_list(compile_args)}", f"cpp_args = {meson_list(compile_args)}",
        f"c_link_args = {meson_list(link_args)}", f"cpp_link_args = {meson_list(link_args)}", "",
    ]))
    native = work / "native.ini"
    native.write_text(f"[binaries]\nbison = {quoted(tools['bison'])}\npython = {quoted(tools['python'])}\n")
    env = os.environ.copy()
    for name in ["PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR"]:
        env.pop(name, None)
    # Mesa discovers native code generators through both machine files and PATH.
    # Keep --bison effective even when the host has an older system Bison.
    env["PATH"] = os.pathsep.join([str(Path(tools['bison']).parent),
                                    str(Path(tools['python']).parent), str(Path(tools['meson']).parent),
                                    str(Path(tools['ninja']).parent), env.get("PATH", "")])
    env["NINJA"] = tools["ninja"]
    build = work / "build"
    setup = [tools["meson"], "setup", str(build), str(source), "--cross-file", str(cross),
             "--native-file", str(native), "--prefix", PREFIX, "--libdir", "lib",
             "--buildtype", "release", "--wrap-mode", "nofallback", *OPTIONS]
    if (build / "meson-private/coredata.dat").exists():
        setup.append("--reconfigure")
    (work / "build-recipe.json").write_text(json.dumps({"source_url": SOURCE_URL,
        "source_sha256": SOURCE_SHA256, "package_version": PACKAGE_VERSION,
        "architecture": ARCHITECTURE, "prefix": PREFIX, "configure": setup,
        "tools": tools, "bison": bison_version}, indent=2) + "\n")
    subprocess.run(setup, env=env, check=True)
    if args.configure_only:
        return
    subprocess.run([tools["ninja"], "-C", str(build), f"-j{args.jobs}"], env=env, check=True)
    stage = work / "stage"
    subprocess.run([tools["meson"], "install", "-C", str(build), "--no-rebuild", "--destdir", str(stage)], env=env, check=True)
    if not args.no_package:
        subprocess.run([tools["python"], str(Path(__file__).with_name("package-mesa-vc4.py")),
            "--stage", str(stage), "--source", str(source), "--build-dir", str(build),
            "--source-archive", str(archive), "--output", str(output), "--strip", tools["strip"],
            "--readelf", tools["readelf"], "--dpkg-deb", tools["dpkg_deb"]], check=True)
    print(f"Private Mesa staging: {stage}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"build-mesa-vc4: {error}") from error
