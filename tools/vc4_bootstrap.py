"""Prepare repository-local build dependencies without installing host packages."""

import hashlib
import http.client
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request


BSP_VERSION = "0.1.0"
BSP_URL = f"https://github.com/LILYGO-UI/CM0BspBuilder/releases/download/{BSP_VERSION}/cm0_sdk.tar.gz"
BSP_SHA256 = "095b1e18e338ad297717f6454675081deff17997704c7460cd0fe8bdcef2a5ee"
# This Debian snapshot matches the exact zlib1g runtime in CM0 BSP 0.1.0.
ZLIB_URL = ("https://snapshot.debian.org/archive/debian/20241103T025904Z/pool/main/z/zlib/"
            "zlib1g-dev_1.3.dfsg+really1.3.1-1+b1_arm64.deb")
ZLIB_SHA256 = "745ebcf1fa115e230af76216355d7290a24f1790fe3780249b519c0e4d30534f"


def find_python(root):
    if sys.version_info >= (3, 12):
        return sys.executable
    for name in (str(root / ".venv/bin/python"), "python3.13", "python3.12", "python3.14", "python3"):
        python = shutil.which(name)
        if python and subprocess.run([python, "-c", "import sys; sys.exit(sys.version_info < (3, 12))"]).returncode == 0:
            return python
    raise ValueError("Python >= 3.12 required; put a suitable Python on PATH")


def ready_python(python):
    if not all(os.access(python.with_name(name), os.X_OK) for name in ("python", "meson", "ninja")):
        return False
    probe = "import sys, mako, yaml, packaging.version; sys.exit(sys.version_info < (3, 12))"
    return subprocess.run([python, "-c", probe], stderr=subprocess.DEVNULL).returncode == 0


def build_python(root, cache):
    # A manually prepared .venv is read-only to this workflow. Never run pip
    # against the interpreter hosting LPM or an activated user environment.
    local = root / ".venv/bin/python"
    if ready_python(local):
        return str(local)

    requirements = root / "requirements-build.txt"
    stamp = digest(requirements)
    env = cache / "venv"
    python = env / "bin/python"
    marker = env / ".requirements-sha256"
    if env.is_symlink() or marker.is_symlink():
        raise ValueError(f"Refusing to manage a symlinked build environment: {env}")
    if marker.is_file() and marker.read_text().strip() == stamp and ready_python(python):
        return str(python)

    print(f"Preparing Python build environment in {env}", flush=True)
    uv = shutil.which("uv")
    create = [find_python(root), "-m", "venv"]
    if uv:
        create.append("--without-pip")
    # Scripts contain absolute shebangs. Create at the final path, preserving a
    # previous managed environment until the replacement is usable.
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        previous = Path(scratch) / "previous"
        if env.exists():
            if not marker.is_file():
                raise ValueError(f"Refusing to replace unmanaged environment: {env}; move it aside or set python in .lpm/vc4.toml")
            env.rename(previous)
        try:
            subprocess.run([*create, env], check=True)
            if uv:
                install = [uv, "pip", "install", "--python", python, "--cache-dir", cache / "uv"]
            else:
                install = [python, "-m", "pip", "install", "--disable-pip-version-check", "--cache-dir", cache / "pip"]
            subprocess.run([*install, "-r", requirements], check=True)
            if not ready_python(python):
                raise ValueError(f"Incomplete Python build environment: {env}; check {requirements}")
            marker.write_text(stamp + "\n")
        except BaseException:
            if env.exists():
                env.rename(Path(scratch) / "incomplete")
            if previous.exists():
                previous.rename(env)
            raise
    return str(python)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(directory, url, expected, *, local=None):
    archive = directory / url.rsplit("/", 1)[-1]
    if archive.is_file() and digest(archive) == expected:
        return archive
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        partial = Path(scratch) / archive.name
        if local and local.is_file() and digest(local) == expected:
            shutil.copyfile(local, partial)
        else:
            print(f"Downloading {url}", flush=True)
            try:
                with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as target:
                    shutil.copyfileobj(response, target, length=1024 * 1024)
            except (OSError, http.client.HTTPException) as error:
                raise ValueError(f"Cannot download {url}: {error}; retry or place the verified file at {archive}") from error
        if digest(partial) != expected:
            raise ValueError(f"SHA-256 checksum mismatch for {url}")
        partial.replace(archive)
    return archive


def check_sysroot(sdk):
    multiarch = sdk / "usr/lib/aarch64-linux-gnu"
    for required in (sdk / "usr/include/zlib.h", sdk / "usr/include/zconf.h",
                     sdk / "usr/include/aarch64-linux-gnu", multiarch / "pkgconfig/libdrm.pc",
                     multiarch / "pkgconfig/zlib.pc", multiarch / "libdrm.so", multiarch / "libz.so"):
        if not required.exists():
            raise ValueError(f"Incomplete sysroot: {required}; expected AArch64 libdrm-dev and zlib1g-dev")


def cm0_sysroot(cache, dpkg_deb):
    directory = cache / "cm0-bsp" / BSP_VERSION
    sdk = directory / "sysroot"
    marker = sdk / ".vc4-inputs"
    stamp = f"{BSP_SHA256}\n{ZLIB_SHA256}\n"
    if sdk.is_symlink() or (sdk.exists() and not marker.is_file()):
        raise ValueError(f"Refusing to replace unmanaged sysroot: {sdk}; set sysroot in .lpm/vc4.toml or move it aside")
    if marker.is_file() and marker.read_text() == stamp:
        try:
            check_sysroot(sdk)
            return sdk
        except ValueError:
            pass  # Restore incomplete managed trees from verified archives.

    bsp = download(directory, BSP_URL, BSP_SHA256)
    zlib = download(directory, ZLIB_URL, ZLIB_SHA256)
    print(f"Preparing CM0 BSP {BSP_VERSION} with arm64 zlib1g-dev in {sdk}", flush=True)
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        stage = Path(scratch) / "sysroot"
        stage.mkdir()
        with tarfile.open(bsp) as bundle:
            bundle.extractall(stage, filter="data")
        subprocess.run([dpkg_deb, "-x", zlib, stage], check=True)
        check_sysroot(stage)
        (stage / marker.name).write_text(stamp)
        previous = Path(scratch) / "previous"
        if sdk.exists():
            sdk.rename(previous)
        try:
            stage.rename(sdk)
        except OSError:
            if previous.exists():
                previous.rename(sdk)
            raise
    return sdk
