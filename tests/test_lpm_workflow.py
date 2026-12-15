"""Exercise LPM's repository adapter through its real command-line interface.

Each fixture is a standalone repository in a path containing spaces. Its build
entry point records arguments instead of needing a compiler or reaching the
network, and its test directory contains only small, deliberately chosen tests.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


class LpmWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vc4 lpm workflow ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "independent runtime repository"
        self.tools = self.root / "tools"
        self.tools.mkdir(parents=True)
        self.tests = self.root / "tests"
        self.tests.mkdir()
        for name in ("lpm-workflow.py", "mesa_vc4.py", "vc4_bootstrap.py"):
            shutil.copyfile(ROOT / "tools" / name, self.tools / name)
        shutil.copyfile(ROOT / "lpm.toml", self.root / "lpm.toml")
        # Make the CLI fixture independent of a host pip, network or actual Mesa
        # dependencies. Exercise the real bootstrap separately in test_bootstrap.
        (self.tools / "mako.py").touch()
        (self.tools / "yaml.py").touch()
        (self.tools / "packaging").mkdir()
        (self.tools / "packaging/__init__.py").touch()
        (self.tools / "packaging/version.py").touch()
        self.log = self.root / "build invocation.json"
        (self.tools / "build-mesa-vc4.py").write_text(textwrap.dedent("""\
            import json
            import os
            from pathlib import Path
            import sys
            Path(os.environ["VC4_TEST_BUILD_LOG"]).write_text(json.dumps({
                "argv": sys.argv[1:], "executable": sys.executable,
                "cwd": os.getcwd(),
            }))
            raise SystemExit(int(os.environ.get("VC4_TEST_BUILD_EXIT", "0")))
            """))
        self.sysroot = self.root / "local toolchain" / "sysroot"
        self.sysroot.mkdir(parents=True)
        self.output = self.root / "release output"
        self.report = self.root / "test reports" / "junit.xml"
        self.env = os.environ.copy()
        # These tests exercise machine configuration, independently of the
        # caller's local sysroot selection or custom Python module paths.
        self.env.pop("LILYGO_UI_MESA_SYSROOT", None)
        self.env["VC4_TEST_BUILD_LOG"] = str(self.log)
        self.env["PYTHONPATH"] = str(self.tools)
        self.cwd = Path(self.temp.name) / "unrelated working directory"
        self.cwd.mkdir()

    def config(self, body):
        path = self.root / ".lpm" / "vc4.toml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(body)

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, str(self.tools / "lpm-workflow.py"), *args],
            cwd=self.cwd, env=self.env, text=True, capture_output=True,
            timeout=20,
        )

    def pack(self):
        return self.invoke("pack", "--output-dir", str(self.output))

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def options(self):
        invocation = json.loads(self.log.read_text())
        argv = invocation["argv"]
        self.assertEqual(len(argv) % 2, 0, argv)
        self.assertTrue(all(arg.startswith("--") for arg in argv[::2]), argv)
        return dict(zip(argv[::2], argv[1::2]))

    def fixture_test(self, source):
        (self.tests / "test_fixture.py").write_text(textwrap.dedent(source))

    def junit(self):
        self.assertTrue(self.report.is_file(), "Test execution must create JUnit XML")
        root = ET.parse(self.report).getroot()
        return root, list(root.iter("testcase"))

    def test_pack_uses_repo_relative_paths_and_shared_package_version(self):
        self.config(f'sysroot = "local toolchain/sysroot"\npython = {json.dumps(sys.executable)}\n')
        (self.root / "lpm.toml").write_text(
            'schema_version = 1\n[project]\nkind = "runtime"\npackage = "lilygo-ui-mesa-vc4"\nversion = "3.4.5"\n'
        )
        result = self.pack()
        self.assert_success(result)
        options = self.options()
        self.assertEqual(options["--sysroot"], str(self.sysroot))
        self.assertEqual(options["--work-dir"], str(self.root / "build" / "mesa-vc4"))
        expected = self.output / "lilygo-ui-mesa-vc4_3.4.5_arm64.deb"
        self.assertEqual(options["--output"], str(expected))
        self.assertEqual(options["--python"], sys.executable)
        self.assertNotIn("launcher", " ".join(options.values()).lower())

    def test_pack_forwards_all_configured_paths_tools_and_jobs(self):
        self.config(textwrap.dedent(f"""\
            sysroot = "local toolchain/sysroot"
            work_dir = "scratch build"
            source_archive = "downloads/mesa source.tar.xz"
            python = {json.dumps(sys.executable)}
            meson = "host tools/meson"
            ninja = "host tools/ninja"
            bison = "host tools/bison"
            cc = "cross tools/gcc"
            cxx = "cross tools/g++"
            ar = "cross tools/ar"
            strip = "cross tools/strip"
            readelf = "cross tools/readelf"
            pkg_config = "host tools/pkg-config"
            dpkg_deb = "host tools/dpkg-deb"
            jobs = 3
            """))
        self.assert_success(self.pack())
        options = self.options()
        expected = {
            "--work-dir": "scratch build",
            "--source-archive": "downloads/mesa source.tar.xz",
            "--meson": "host tools/meson", "--ninja": "host tools/ninja",
            "--bison": "host tools/bison", "--cc": "cross tools/gcc",
            "--cxx": "cross tools/g++", "--ar": "cross tools/ar",
            "--strip": "cross tools/strip", "--readelf": "cross tools/readelf",
            "--pkg-config": "host tools/pkg-config", "--dpkg-deb": "host tools/dpkg-deb",
        }
        for key, relative in expected.items():
            with self.subTest(option=key):
                self.assertEqual(options[key], str(self.root / relative))
        self.assertEqual(options["--jobs"], "3")

    def test_pack_prefers_repository_virtualenv_and_its_build_tools(self):
        binary_dir = self.root / ".venv" / "bin"
        binary_dir.mkdir(parents=True)
        (binary_dir / "python").symlink_to(sys.executable)
        for name in ("meson", "ninja"):
            (binary_dir / name).write_text("fixture command\n")
            (binary_dir / name).chmod(0o755)
        self.config('sysroot = "local toolchain/sysroot"\n')
        self.assert_success(self.pack())
        options = self.options()
        for name in ("python", "meson", "ninja"):
            self.assertEqual(options[f"--{name}"], str(binary_dir / name))

    def test_pack_preserves_bare_tool_command_for_path_lookup(self):
        self.config(f'python = {json.dumps(sys.executable)}\ncc = "custom-aarch64-gcc"\n')
        self.assert_success(self.pack())
        self.assertEqual(self.options()["--cc"], "custom-aarch64-gcc")

    def test_explicit_relative_python_preserves_virtualenv_symlink(self):
        binary_dir = self.root / "build environment" / "bin"
        binary_dir.mkdir(parents=True)
        (binary_dir / "python").symlink_to(sys.executable)
        for name in ("meson", "ninja"):
            (binary_dir / name).write_text("fixture command\n")
            (binary_dir / name).chmod(0o755)
        self.config('sysroot = "local toolchain/sysroot"\n'
                    'python = "build environment/bin/python"\n')
        self.assert_success(self.pack())
        options = self.options()
        for name in ("python", "meson", "ninja"):
            self.assertEqual(options[f"--{name}"], str(binary_dir / name))

    def test_pack_without_lpm_uses_managed_cm0_and_isolated_work_tree(self):
        binary_dir = self.root / ".venv/bin"
        binary_dir.mkdir(parents=True)
        (binary_dir / "python").symlink_to(sys.executable)
        for name in ("meson", "ninja"):
            (binary_dir / name).touch(mode=0o755)
        self.assert_success(self.pack())
        options = self.options()
        self.assertEqual(options["--cache-dir"], str(self.root / ".cache"))
        self.assertEqual(options["--work-dir"], str(self.root / "build/mesa-vc4/cm0"))
        self.assertNotIn("--sysroot", options)
        self.assertFalse((self.root / ".lpm").exists())

    def test_partial_config_overrides_only_specified_values(self):
        self.config(f'jobs = 3\npython = {json.dumps(sys.executable)}\n')
        self.assert_success(self.pack())
        self.assertEqual(self.options()["--jobs"], "3")
        self.assertNotIn("--sysroot", self.options())

    def test_existing_output_stops_before_bootstrap(self):
        self.output.mkdir()
        project = tomllib.loads((self.root / "lpm.toml").read_text())["project"]
        path = self.output / f"{project['package']}_{project['version']}_arm64.release.json"
        path.write_text("preserve me")
        result = self.pack()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lpm pack --output", result.stderr)
        self.assertEqual(path.read_text(), "preserve me")
        self.assertFalse(self.log.exists())

    def test_pack_rejects_invalid_machine_configuration_before_building(self):
        cases = (
            'sysroot = [',
            'sysroot = 123\n',
            'sysroot = ""\n',
            'sysroot = "local toolchain/sysroot"\njobs = 0\n',
            'sysroot = "local toolchain/sysroot"\njobs = true\n',
            'sysroot = "local toolchain/sysroot"\npython = ["python3"]\n',
            'sysroot = "local toolchain/sysroot"\nwork_dri = "typo"\n',
        )
        for config in cases:
            with self.subTest(config=config):
                self.config(config)
                result = self.pack()
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(self.log.exists(), "Invalid configuration invoked the build")

    def test_pack_returns_build_command_failure(self):
        self.config(f'python = {json.dumps(sys.executable)}\n')
        self.env["VC4_TEST_BUILD_EXIT"] = "17"
        result = self.pack()
        self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
        self.assertTrue(self.log.is_file())

    def test_pack_missing_executable_is_a_clear_failure(self):
        self.config('sysroot = "local toolchain/sysroot"\npython = "missing/bin/python"\n')
        result = self.pack()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("python", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.log.exists())

    def test_tests_write_detailed_junit_without_machine_configuration(self):
        self.fixture_test('''\
            import unittest
            class Fixture(unittest.TestCase):
                def test_ok(self):
                    self.assertEqual(2 + 2, 4)
                @unittest.skip("fixture skip reason")
                def test_skip(self):
                    pass
            ''')
        result = self.invoke("test", "--report", str(self.report))
        self.assert_success(result)
        _, cases = self.junit()
        self.assertEqual({case.get("name").rsplit(".", 1)[-1] for case in cases},
                         {"test_ok", "test_skip"})
        self.assertTrue(all(case.get("classname") for case in cases))
        for case in cases:
            self.assertGreaterEqual(float(case.get("time", "-1")), 0)
        skipped = next(case for case in cases if case.get("name").endswith("test_skip"))
        self.assertIsNotNone(skipped.find("skipped"))
        self.assertIn("fixture skip reason", ET.tostring(skipped, encoding="unicode"))
        self.assertFalse(self.log.exists())

    def test_tests_report_failure_and_error_and_return_nonzero(self):
        self.fixture_test('''\
            import unittest
            class Fixture(unittest.TestCase):
                def test_failure(self):
                    self.fail("fixture assertion detail <failure>")
                def test_error(self):
                    raise RuntimeError("fixture error detail & diagnostic")
            ''')
        result = self.invoke("test", "--report", str(self.report))
        self.assertNotEqual(result.returncode, 0)
        _, cases = self.junit()
        self.assertEqual(len(cases), 2)
        failures = [item for case in cases for item in case.findall("failure")]
        errors = [item for case in cases for item in case.findall("error")]
        self.assertEqual(len(failures), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("fixture assertion detail <failure>", "".join(failures[0].itertext()))
        self.assertIn("fixture error detail & diagnostic", "".join(errors[0].itertext()))

    def test_tests_record_import_errors_in_junit(self):
        self.fixture_test('raise ImportError("fixture dependency missing")\n')
        result = self.invoke("test", "--report", str(self.report))
        self.assertNotEqual(result.returncode, 0)
        _, cases = self.junit()
        self.assertGreaterEqual(len(cases), 1)
        self.assertTrue(any(case.find("error") is not None for case in cases))
        self.assertIn("fixture dependency missing", self.report.read_text())

    def test_empty_test_directory_does_not_report_success(self):
        result = self.invoke("test", "--report", str(self.report))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("test", result.stdout + result.stderr)

    def test_tests_record_class_setup_errors_in_junit(self):
        self.fixture_test('''\
            import unittest
            class Fixture(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise RuntimeError("fixture class setup failed")
                def test_never_runs(self):
                    pass
            ''')
        result = self.invoke("test", "--report", str(self.report))
        self.assertNotEqual(result.returncode, 0)
        _, cases = self.junit()
        self.assertTrue(any(case.find("error") is not None for case in cases))
        self.assertIn("fixture class setup failed", self.report.read_text())

    def test_tests_record_class_setup_skips_in_junit(self):
        self.fixture_test('''\
            import unittest
            class Fixture(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise unittest.SkipTest("fixture class unavailable")
                def test_never_runs(self):
                    pass
            ''')
        result = self.invoke("test", "--report", str(self.report))
        self.assert_success(result)
        _, cases = self.junit()
        self.assertTrue(any(case.find("skipped") is not None for case in cases))
        self.assertIn("fixture class unavailable", self.report.read_text())


if __name__ == "__main__":
    unittest.main()
