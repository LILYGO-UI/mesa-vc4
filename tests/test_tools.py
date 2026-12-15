"""Exercise the release tools without a network connection or cross compiler.

The fixtures contain deliberately minimal ELF placeholders. Only external tool
execution is mocked; staging, archive checks, CLI parsing, dependency decisions,
documentation, and release metadata use the production code.
"""

import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_VERSION = tomllib.loads((ROOT / "lpm.toml").read_text())["project"]["version"]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_tool = load_tool("build-mesa-vc4")
package_tool = load_tool("package-mesa-vc4")


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vc4-package-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / "stage"
        self.lib = self.stage / "usr/lib/lilygo-ui/mesa-vc4/lib"
        self.lib.mkdir(parents=True)
        self.source = self.root / "source"
        (self.source / "licenses").mkdir(parents=True)
        (self.source / "docs").mkdir()
        (self.source / "VERSION").write_text("26.2.0\n")
        (self.source / "licenses/MIT.txt").write_text("fixture upstream license\n")
        (self.source / "docs/license.rst").write_text("fixture upstream license overview\n")
        (self.source / "example.c").write_text("/* Copyright 2026 Fixture author. */\n")
        self.build = self.root / "build"
        self.build.mkdir()
        (self.build / "generated.c").write_text("/* Copyright 2026 Fixture generator. */\n")
        self.archive = self.root / "mesa.tar.xz"
        self.archive.write_bytes(b"fixture source archive\n")
        self.archive_hash = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.output = self.root / f"release/lilygo-ui-mesa-vc4_{PACKAGE_VERSION}_arm64.deb"
        for name in package_tool.REQUIRED:
            path = self.lib / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\x7fELF fixture " + name.encode())
        (self.lib / "libgbm.so.1").symlink_to("libgbm.so.1.0.0")
        (self.lib / "libgbm.so").symlink_to("libgbm.so.1")
        self.header = "  Machine:                           AArch64\n"
        self.dynamic = " 0x00000001 (NEEDED) Shared library: [libc.so.6]\n"
        self.versions = "Name: GLIBC_2.38\nName: GLIBCXX_3.4.29\n"
        self.packaged_files = {}
        self.packaged_links = {}
        self.commands = []

    def readelf(self, argv, **kwargs):
        self.assertEqual(argv[0], "/fixture/readelf")
        self.assertTrue(Path(argv[-1]).is_file())
        return {"-h": self.header, "-d": self.dynamic, "-V": self.versions}[argv[1]]

    def run_external(self, argv, **kwargs):
        self.commands.append(argv)
        if argv[0] == "/fixture/dpkg-deb":
            self.assertIn("--root-owner-group", argv)
            package_root = Path(argv[-2])
            for path in package_root.rglob("*"):
                relative = path.relative_to(package_root).as_posix()
                if path.is_symlink():
                    self.packaged_links[relative] = os.readlink(path)
                elif path.is_file():
                    self.packaged_files[relative] = path.read_bytes()
            Path(argv[-1]).write_bytes(b"fixture debian package\n")
        else:
            self.assertEqual(argv[:2], ["/fixture/strip", "--strip-unneeded"])
            library = Path(argv[-1])
            library.write_bytes(library.read_bytes() + b" stripped")
        return subprocess.CompletedProcess(argv, 0)

    @contextlib.contextmanager
    def invocation(self, *, verified_archive=True):
        argv = ["package-mesa-vc4.py", "--stage", str(self.stage), "--source", str(self.source),
                "--build-dir", str(self.build), "--source-archive", str(self.archive),
                "--output", str(self.output), "--strip", "strip", "--readelf", "readelf",
                "--dpkg-deb", "dpkg-deb"]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", argv))
            stack.enter_context(patch.object(package_tool, "tool", side_effect=lambda name: f"/fixture/{name}"))
            stack.enter_context(patch.object(package_tool.subprocess, "run", side_effect=self.run_external))
            stack.enter_context(patch.object(package_tool.subprocess, "check_output", side_effect=self.readelf))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            if verified_archive:
                stack.enter_context(patch.object(package_tool, "SOURCE_SHA256", self.archive_hash))
            yield

    def assert_rejected(self, pattern):
        with self.invocation(), self.assertRaisesRegex(ValueError, pattern):
            package_tool.main()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.packaged_files, "Invalid input must not reach dpkg-deb")

    def test_existing_artifacts_are_never_replaced(self):
        self.output.parent.mkdir()
        for suffix in (".deb", ".elf.txt", ".manifest.json", ".release.json", ".sha256"):
            with self.subTest(suffix=suffix):
                path = self.output.with_suffix(suffix)
                path.write_text("keep existing artifact\n")
                with self.invocation(), self.assertRaisesRegex(ValueError, "[Ee]xists"):
                    package_tool.main()
                self.assertEqual(path.read_text(), "keep existing artifact\n")
                self.assertFalse(self.commands)
                path.unlink()

    def test_dangling_artifact_symlinks_are_not_followed(self):
        self.output.parent.mkdir()
        target = self.root / "must-not-be-written.deb"
        for suffix in (".deb", ".elf.txt", ".manifest.json", ".release.json", ".sha256"):
            with self.subTest(suffix=suffix):
                path = self.output.with_suffix(suffix)
                path.symlink_to(target)
                with self.invocation(), self.assertRaisesRegex(ValueError, "[Ee]xists|[Ss]ymlink"):
                    package_tool.main()
                self.assertTrue(path.is_symlink())
                self.assertFalse(target.exists())
                self.assertFalse(self.commands)
                path.unlink()

    def test_official_source_hash_is_required(self):
        with self.invocation(verified_archive=False), self.assertRaisesRegex(ValueError, "SHA-256|checksum"):
            package_tool.main()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.commands)

    def test_missing_upstream_licenses_are_rejected(self):
        (self.source / "docs/license.rst").unlink()
        self.assert_rejected("license")

    def test_missing_required_runtime_is_rejected(self):
        (self.lib / "libEGL.so.1.0.0").unlink()
        self.assert_rejected("Missing staged runtime")

    def test_broken_and_external_runtime_symlinks_are_rejected(self):
        external = self.root / "outside.so"
        external.write_bytes(b"\x7fELF outside staged runtime")
        for target in ("missing.so", str(external)):
            with self.subTest(target=target):
                link = self.lib / "bad-runtime.so"
                link.symlink_to(target)
                self.assert_rejected("Invalid runtime symlink")
                link.unlink()

    def test_non_elf_file_is_rejected(self):
        (self.lib / "unexpected.txt").write_text("not a runtime library\n")
        self.assert_rejected("non-ELF")

    def test_non_arm64_library_is_rejected(self):
        self.header = "Machine: Advanced Micro Devices X86-64\n"
        self.assert_rejected("architecture")

    def test_llvm_dependency_is_rejected(self):
        self.dynamic += " (NEEDED) Shared library: [libLLVM.so.20.1]\n"
        self.assert_rejected("dependencies.*libLLVM")

    def test_embedded_loader_search_paths_are_rejected(self):
        for tag in ("RPATH", "RUNPATH"):
            with self.subTest(tag=tag):
                self.dynamic = f" ({tag}) Library runpath: [/host/build/private]\n"
                self.assert_rejected("search path")

    def test_unknown_cpp_abi_requires_dependency_review(self):
        self.versions = "Name: GLIBCXX_3.4.99\n"
        self.assert_rejected("Review libstdc")

    def test_release_contains_runtime_licenses_and_verifiable_metadata(self):
        (self.lib / "pkgconfig").mkdir()
        (self.lib / "pkgconfig/gbm.pc").write_text("development metadata\n")
        (self.lib / "libprivate.a").write_bytes(b"development archive\n")
        self.versions = "Name: GLIBC_2.39\nName: GLIBCXX_3.4.33\nName: GLIBC_2.17\n"
        staged_contents = {path: path.read_bytes() for path in self.lib.rglob("*") if path.is_file()}
        with self.invocation():
            package_tool.main()
        for path, contents in staged_contents.items():
            self.assertEqual(path.read_bytes(), contents, "Packaging must not strip or modify the input stage")
        control = self.packaged_files["DEBIAN/control"].decode()
        self.assertIn("Package: lilygo-ui-mesa-vc4\n", control)
        self.assertIn(f"Version: {PACKAGE_VERSION}\n", control)
        self.assertIn("Architecture: arm64\n", control)
        self.assertIn("libc6 (>= 2.39)", control)
        self.assertIn("libstdc++6 (>= 14)", control)
        self.assertNotIn("lilygo-ui-appkit", control)
        doc_prefix = "usr/share/doc/lilygo-ui-mesa-vc4/"
        self.assertEqual(self.packaged_files[doc_prefix + "licenses/MIT.txt"], b"fixture upstream license\n")
        notices = gzip.decompress(self.packaged_files[doc_prefix + "upstream-notices.txt.gz"]).decode()
        self.assertIn("Copyright 2026 Fixture author.", notices)
        self.assertIn("upstream/example.c", notices)
        self.assertIn("Copyright 2026 Fixture generator.", notices)
        self.assertIn("generated/generated.c", notices)
        packaged_script = next(name for name in self.packaged_files if name.endswith("/package-mesa-vc4.py"))
        self.assertIn(str(Path(packaged_script).with_name("mesa_vc4.py")), self.packaged_files)
        self.assertIn(doc_prefix + "tools/vc4_bootstrap.py", self.packaged_files)
        self.assertEqual(self.packaged_links["usr/lib/lilygo-ui/mesa-vc4/lib/libgbm.so.1"], "libgbm.so.1.0.0")
        self.assertFalse(any("pkgconfig" in name or name.endswith(".a") for name in self.packaged_files))
        self.assertFalse(any(name.startswith("etc/") or name.startswith("usr/lib/systemd/") for name in self.packaged_files))
        manifest = json.loads(self.output.with_suffix(".manifest.json").read_text())
        for name, contents in self.packaged_files.items():
            self.assertEqual(manifest[name]["sha256"], hashlib.sha256(contents).hexdigest())
            self.assertEqual(manifest[name]["size"], len(contents))
        release = json.loads(self.output.with_suffix(".release.json").read_text())
        self.assertEqual(release["schema_version"], 1)
        self.assertEqual(release["package"], "lilygo-ui-mesa-vc4")
        self.assertEqual(release["version"], PACKAGE_VERSION)
        self.assertEqual(release["architecture"], "arm64")
        self.assertEqual(release["file"], self.output.name)
        self.assertEqual(release["size"], self.output.stat().st_size)
        self.assertEqual(release["sha256"], hashlib.sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(release["source"]["version"], "26.2.0")
        self.assertEqual(release["source"]["url"], "https://archive.mesa3d.org/mesa-26.2.0.tar.xz")
        self.assertEqual(release["source"]["sha256"], self.archive_hash)
        checksum = self.output.with_suffix(".sha256").read_text().split()
        self.assertEqual(checksum, [release["sha256"], self.output.name])


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vc4-build-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sdk = self.root / "sysroot"
        for name in ("usr/include/zlib.h", "usr/include/zconf.h",
                     "usr/lib/aarch64-linux-gnu/libdrm.so", "usr/lib/aarch64-linux-gnu/libz.so",
                     "usr/lib/aarch64-linux-gnu/pkgconfig/libdrm.pc",
                     "usr/lib/aarch64-linux-gnu/pkgconfig/zlib.pc"):
            path = self.sdk / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (self.sdk / "usr/include/aarch64-linux-gnu").mkdir()
        self.work = self.root / "work"
        self.archive = self.root / "mesa.tar.xz"
        with tarfile.open(self.archive, "w:xz") as archive:
            payload = b"26.2.0\n"
            member = tarfile.TarInfo("mesa-26.2.0/VERSION")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        self.archive_hash = hashlib.sha256(self.archive.read_bytes()).hexdigest()

    @contextlib.contextmanager
    def invocation(self, *extra, verified_archive=True):
        argv = ["build-mesa-vc4.py", "--sysroot", str(self.sdk), "--work-dir", str(self.work),
                "--source-archive", str(self.archive), *extra]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", argv))
            stack.enter_context(patch.object(build_tool, "tool", side_effect=lambda name:
                                           name if Path(name).is_absolute() else f"/fixture/{name}"))
            stack.enter_context(patch.object(build_tool.shutil, "which", side_effect=lambda name: name))
            stack.enter_context(patch.object(build_tool.subprocess, "check_output", return_value="bison (GNU Bison) 3.8.2\n"))
            run = stack.enter_context(patch.object(build_tool.subprocess, "run"))
            stack.enter_context(patch.object(urllib.request, "urlopen", side_effect=AssertionError("Unexpected network access")))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            if verified_archive:
                stack.enter_context(patch.object(build_tool, "SOURCE_SHA256", self.archive_hash))
            yield run

    def test_work_directory_cannot_modify_sysroot(self):
        self.work = self.sdk / "nested-build"
        with self.invocation("--configure-only"), self.assertRaisesRegex(ValueError, "outside.*sysroot"):
            build_tool.main()
        self.assertFalse(self.work.exists())

    def test_incomplete_custom_sysroot_does_not_fall_back_to_cm0(self):
        missing = self.sdk / "usr/include/zlib.h"
        missing.unlink()
        with self.invocation("--cache-dir", str(self.root / ".cache")) as run, \
                self.assertRaisesRegex(ValueError, "Incomplete sysroot.*zlib.h"):
            build_tool.main()
        self.assertFalse(run.called)
        self.assertFalse(missing.exists())

    def test_macos_skips_old_bison_but_respects_explicit_choice(self):
        with patch.object(sys, "platform", "darwin"), patch.object(build_tool.shutil, "which", side_effect=lambda n: n), \
                patch.object(build_tool.subprocess, "check_output", side_effect=["bison 2.3", "bison 3.8", "bison 2.3"]):
            path, _ = build_tool.select_bison(None)
            self.assertEqual(path, "/opt/homebrew/opt/bison/bin/bison")
            with self.assertRaisesRegex(ValueError, "Bison >= 3"):
                build_tool.select_bison("/custom/bison")

    def test_source_hash_failure_stops_before_extract_or_configure(self):
        with self.invocation("--configure-only", verified_archive=False) as run:
            with self.assertRaisesRegex(ValueError, "checksum"):
                build_tool.main()
        self.assertFalse((self.work / "mesa-26.2.0").exists())
        self.assertFalse(any("setup" in call.args[0] for call in run.call_args_list))

    def test_unmarked_source_tree_is_not_reused(self):
        source = self.work / "mesa-26.2.0"
        source.mkdir(parents=True)
        (source / "local-edit.c").write_text("preserve user source edit\n")
        with self.invocation("--configure-only"), self.assertRaisesRegex(ValueError, "matching archive marker"):
            build_tool.main()
        self.assertEqual((source / "local-edit.c").read_text(), "preserve user source edit\n")

    def test_default_output_uses_lpm_package_version(self):
        with self.invocation() as run:
            build_tool.main()
        packaging = [call.args[0] for call in run.call_args_list
                     if any(str(arg).endswith("/package-mesa-vc4.py") for arg in call.args[0])]
        self.assertEqual(len(packaging), 1)
        command = packaging[0]
        self.assertEqual(Path(command[command.index("--output") + 1]).name,
                         f"lilygo-ui-mesa-vc4_{PACKAGE_VERSION}_arm64.deb")
        self.assertEqual(command[command.index("--source-archive") + 1], str(self.archive.resolve()))

    def test_selected_bison_is_used_by_meson_and_build_subprocesses(self):
        bison = "/opt/fixture/bison3/bin/bison"
        with patch.dict(os.environ, {"PATH": "/host/system/bin"}), \
                self.invocation("--configure-only", "--bison", bison) as run:
            build_tool.main()
        for name in ("cross-aarch64.ini", "native.ini"):
            self.assertIn(f"bison = '{bison}'", (self.work / name).read_text())
        setup = next(call for call in run.call_args_list if "setup" in call.args[0])
        search_path = setup.kwargs["env"]["PATH"].split(os.pathsep)
        self.assertLess(search_path.index(str(Path(bison).parent)), search_path.index("/host/system/bin"))

    def test_configuration_is_private_and_clears_host_pkg_config(self):
        host_env = {"PKG_CONFIG_PATH": "/host/lib/pkgconfig", "PKG_CONFIG_LIBDIR": "/host/metadata",
                    "PKG_CONFIG_SYSROOT_DIR": "/host/root"}
        with patch.dict(os.environ, host_env), self.invocation("--configure-only") as run:
            build_tool.main()
        setup = [call for call in run.call_args_list if "setup" in call.args[0]]
        self.assertEqual(len(setup), 1)
        command = setup[0].args[0]
        self.assertEqual(command[command.index("--prefix") + 1], "/usr/lib/lilygo-ui/mesa-vc4")
        self.assertIn("-Dgallium-drivers=vc4", command)
        self.assertIn("-Dllvm=disabled", command)
        self.assertIn("-Dgles2=enabled", command)
        self.assertIn("-Dvulkan-drivers=[]", command)
        for name in host_env:
            self.assertNotIn(name, setup[0].kwargs["env"])
        cross = (self.work / "cross-aarch64.ini").read_text()
        self.assertIn("cpu_family = 'aarch64'", cross)
        self.assertIn(str(self.sdk), cross)
        self.assertNotIn("/host/", cross)
        self.assertTrue((self.work / "build-recipe.json").is_file())
        self.assertFalse((self.work / "stage").exists())


if __name__ == "__main__":
    unittest.main()
