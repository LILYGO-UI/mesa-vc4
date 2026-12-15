#!/usr/bin/env python3
"""Run the VC4 repository's local test and package workflows for LPM."""

import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time
import tomllib
import unittest
import xml.etree.ElementTree as ET

from mesa_vc4 import ARCHITECTURE, PACKAGE, PACKAGE_VERSION
from vc4_bootstrap import build_python, find_python

ROOT = Path(__file__).resolve().parent.parent
TOOL_KEYS = ("python", "meson", "ninja", "bison", "cc", "cxx", "ar", "strip",
             "readelf", "pkg_config", "dpkg_deb")
PATH_KEYS = ("sysroot", "work_dir", "source_archive")


class JUnitResult(unittest.TextTestResult):
    """Keep unittest's console output and record each case for LPM's report."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []
        self.current = None
        self.started = 0.0

    def startTest(self, test):
        super().startTest(test)
        self.started = time.monotonic()
        self.current = ET.Element("testcase", {
            "classname": test.__class__.__module__ + "." + test.__class__.__qualname__,
            "name": test.id(),
        })
        self.cases.append(self.current)

    def stopTest(self, test):
        self.current.set("time", f"{time.monotonic() - self.started:.6f}")
        super().stopTest(test)
        self.current = None

    def outcome_case(self, test):
        # Module/class setup and teardown can fail or skip without startTest.
        if self.current is not None:
            return self.current
        case = ET.Element("testcase", {"classname": test.__class__.__module__,
                                      "name": test.id(), "time": "0"})
        self.cases.append(case)
        return case

    def record_error(self, kind, test, error):
        ET.SubElement(self.outcome_case(test), kind, {"message": str(error[1])}).text = self._exc_info_to_string(error, test)

    def addError(self, test, error):
        super().addError(test, error)
        self.record_error("error", test, error)

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record_error("failure", test, error)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        ET.SubElement(self.outcome_case(test), "skipped", {"message": reason})

    def addExpectedFailure(self, test, error):
        super().addExpectedFailure(test, error)
        ET.SubElement(self.outcome_case(test), "skipped", {"message": "expected failure"})

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        ET.SubElement(self.outcome_case(test), "failure", {"message": "unexpected success"})

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self.record_error("failure" if issubclass(error[0], test.failureException) else "error", subtest, error)


def run_tests(report):
    if sys.version_info < (3, 12):
        return subprocess.call([find_python(ROOT), __file__, "test", "--report", report])
    suite = unittest.TestLoader().discover(str(ROOT / "tests"))
    if suite.countTestCases() == 0:
        raise ValueError(f"No tests found under {ROOT / 'tests'}")
    started = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2, resultclass=JUnitResult).run(suite)
    xml = ET.Element("testsuite", {
        "name": PACKAGE,
        "tests": str(len(result.cases)),
        "failures": str(sum(len(case.findall("failure")) for case in result.cases)),
        "errors": str(sum(len(case.findall("error")) for case in result.cases)),
        "skipped": str(sum(len(case.findall("skipped")) for case in result.cases)),
        "time": f"{time.monotonic() - started:.6f}",
    })
    xml.extend(result.cases)
    report.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(xml).write(report, encoding="utf-8", xml_declaration=True)
    return 0 if result.wasSuccessful() else 1


def read_build_config():
    path = ROOT / ".lpm" / "vc4.toml"
    if not path.exists() and not path.is_symlink():
        return {}
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    unknown = set(config) - set(TOOL_KEYS + PATH_KEYS + ("jobs",))
    if unknown:
        raise ValueError(f"Unknown .lpm/vc4.toml keys: {', '.join(sorted(unknown))}")
    for key in TOOL_KEYS + PATH_KEYS:
        if key in config and (not isinstance(config[key], str) or not config[key].strip()):
            raise ValueError(f"{key} must be a non-empty string in .lpm/vc4.toml")
    jobs = config.get("jobs")
    if jobs is not None and (type(jobs) is not int or jobs < 1):
        raise ValueError("jobs must be a positive integer in .lpm/vc4.toml")
    return config


def local_path(value):
    path = Path(value).expanduser()
    return os.path.abspath(ROOT / path)


def tool_argument(value):
    return local_path(value) if "/" in value else value


def pack(output_dir):
    config = read_build_config()
    output = output_dir / f"{PACKAGE}_{PACKAGE_VERSION}_{ARCHITECTURE}.deb"
    cache = ROOT / ".cache"
    cache.mkdir(exist_ok=True)
    # Both the managed dependencies and the Meson work tree are shared by packs.
    with (cache / "vc4.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for suffix in (".deb", ".elf.txt", ".manifest.json", ".release.json", ".sha256"):
            path = output.with_suffix(suffix)
            if path.exists() or path.is_symlink():
                raise ValueError(f"Output exists: {path}; choose a new directory with lpm pack --output DIR")
        return run_build(config, cache, output)


def run_build(config, cache, output):
    python = tool_argument(config["python"]) if "python" in config else build_python(ROOT, cache)
    python_dir = Path(python).parent
    # Meson remembers compiler flags and SDK paths from the first configuration.
    # Do not reuse a previous custom (in particular .lpm-based) build for CM0.
    default_work = "build/mesa-vc4" if "sysroot" in config else "build/mesa-vc4/cm0"
    command = [python, str(ROOT / "tools" / "build-mesa-vc4.py"),
               "--cache-dir", str(cache), "--work-dir", local_path(config.get("work_dir", default_work)),
               "--output", str(output)]
    if "sysroot" in config:
        command.extend(["--sysroot", local_path(config["sysroot"])])
    if "source_archive" in config:
        command.extend(["--source-archive", local_path(config["source_archive"])])
    for key in TOOL_KEYS:
        value = config.get(key)
        if key == "python":
            value = python
        elif value is None and key in ("meson", "ninja"):
            sibling = python_dir / key
            value = str(sibling) if sibling.is_file() else key
        if value is not None:
            command.extend(["--" + key.replace("_", "-"), tool_argument(value)])
    if "jobs" in config:
        command.extend(["--jobs", str(config["jobs"])])
    result = subprocess.run(command, cwd=ROOT, check=False)
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    tests = subcommands.add_parser("test", help="Run repository unittests and write JUnit XML")
    tests.add_argument("--report", type=Path, required=True)
    packages = subcommands.add_parser("pack", help="Build for CM0 with optional .lpm/vc4.toml overrides")
    packages.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "test":
            return run_tests(args.report.resolve())
        return pack(args.output_dir.resolve())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"vc4-workflow: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
