"""Exercise cache creation and recovery without a network or host toolchain."""

import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vc4_bootstrap as bootstrap


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="vc4 cache ")))
        self.cache = self.root / ".cache"
        self.cache.mkdir()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.fetch = self.enterContext(patch.object(bootstrap.urllib.request, "urlopen",
                                                   side_effect=AssertionError("Unexpected network access")))

    def test_interrupted_or_unverified_download_is_not_published(self):
        self.fetch.side_effect = [TimeoutError("disconnected"), io.BytesIO(b"wrong"), io.BytesIO(b"ok")]
        checksum = hashlib.sha256(b"ok").hexdigest()
        for error in ("Cannot download", "SHA-256"):
            with self.assertRaisesRegex(ValueError, error):
                bootstrap.download(self.cache, bootstrap.BSP_URL, checksum)
            self.assertEqual(list(self.cache.iterdir()), [])
        path = bootstrap.download(self.cache, bootstrap.BSP_URL, checksum)
        self.assertEqual(path.read_bytes(), b"ok")
        self.assertEqual(bootstrap.download(self.cache, bootstrap.BSP_URL, checksum), path)
        self.assertEqual(self.fetch.call_count, 3)

    def test_verified_legacy_archive_replaces_corrupt_cache_without_network(self):
        old = self.root / "old.tar.xz"
        old.write_bytes(b"verified")
        cached = self.cache / "source.tar.xz"
        cached.write_bytes(b"corrupt")
        result = bootstrap.download(self.cache, "https://example.invalid/source.tar.xz",
                                    bootstrap.digest(old), local=old)
        self.assertEqual(result, cached)
        self.assertEqual(cached.read_bytes(), b"verified")
        self.assertEqual(old.read_bytes(), b"verified")

    def test_unmanaged_sysroot_is_not_replaced(self):
        sdk = self.cache / "cm0-bsp" / bootstrap.BSP_VERSION / "sysroot"
        sdk.mkdir(parents=True)
        (sdk / "mine").touch()
        with self.assertRaisesRegex(ValueError, "unmanaged sysroot"):
            bootstrap.cm0_sysroot(self.cache, "dpkg-deb")
        self.assertTrue((sdk / "mine").exists())

    def test_pinned_bsp_and_zlib_are_staged_then_reused_and_repaired_offline(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
            include = tarfile.TarInfo("usr/include/aarch64-linux-gnu")
            include.type = tarfile.DIRTYPE
            bundle.addfile(include)
            for name in ("pkgconfig/libdrm.pc", "libdrm.so", "libz.so.1"):
                bundle.addfile(tarfile.TarInfo("usr/lib/aarch64-linux-gnu/" + name))
        deb = b"fixture zlib1g-dev"
        self.enterContext(patch.object(bootstrap, "BSP_SHA256", hashlib.sha256(archive.getvalue()).hexdigest()))
        self.enterContext(patch.object(bootstrap, "ZLIB_SHA256", hashlib.sha256(deb).hexdigest()))
        self.fetch.side_effect = [io.BytesIO(archive.getvalue()), io.BytesIO(deb)]

        def extract(command, *, check):
            self.assertTrue(check)
            self.assertEqual(command[:2], ["/custom/dpkg-deb", "-x"])
            self.assertEqual(command[2].read_bytes(), deb)
            stage = command[3]
            (stage / "usr/include/zlib.h").touch()
            (stage / "usr/include/zconf.h").touch()
            libs = stage / "usr/lib/aarch64-linux-gnu"
            (libs / "libz.so").symlink_to("libz.so.1")
            (libs / "pkgconfig/zlib.pc").touch()

        unpack = self.enterContext(patch.object(subprocess, "run", side_effect=extract))
        sdk = bootstrap.cm0_sysroot(self.cache, "/custom/dpkg-deb")
        self.assertEqual([call.args[0] for call in self.fetch.call_args_list],
                         [bootstrap.BSP_URL, bootstrap.ZLIB_URL])
        self.assertEqual(bootstrap.cm0_sysroot(self.cache, "/custom/dpkg-deb"), sdk)
        self.assertEqual(unpack.call_count, 1)
        header = sdk / "usr/include/zlib.h"
        header.unlink()
        unpack.side_effect = subprocess.CalledProcessError(1, "dpkg-deb")
        with self.assertRaises(subprocess.CalledProcessError):
            bootstrap.cm0_sysroot(self.cache, "/custom/dpkg-deb")
        self.assertTrue((sdk / "usr/include/zconf.h").is_file())
        unpack.side_effect = extract
        self.assertEqual(bootstrap.cm0_sysroot(self.cache, "/custom/dpkg-deb"), sdk)
        self.assertTrue(header.is_file())
        self.assertEqual(self.fetch.call_count, 2)

    def test_managed_venv_is_reused_and_restored_after_failed_refresh(self):
        requirements = self.root / "requirements-build.txt"
        requirements.write_text("meson==1.12.0\n")
        env = self.cache / "venv"
        python = env / "bin/python"
        marker = env / ".requirements-sha256"
        self.enterContext(patch.object(bootstrap.shutil, "which", return_value="/fixture/uv"))
        ready = self.enterContext(patch.object(bootstrap, "ready_python", side_effect=lambda p: p.is_file()))

        def install(command, *, check):
            self.assertTrue(check)
            if "venv" in command:
                self.assertEqual(command[-1], env)
                python.parent.mkdir(parents=True)
                python.touch()
            else:
                self.assertEqual(command[:5], ["/fixture/uv", "pip", "install", "--python", python])
                self.assertEqual(command[-2:], ["-r", requirements])

        run = self.enterContext(patch.object(subprocess, "run", side_effect=install))
        self.assertEqual(bootstrap.build_python(self.root, self.cache), str(python))
        self.assertEqual(bootstrap.build_python(self.root, self.cache), str(python))
        self.assertEqual(run.call_count, 2)
        ready.side_effect = [False, False, True]  # local missing, managed broken, rebuilt OK
        self.assertEqual(bootstrap.build_python(self.root, self.cache), str(python))
        self.assertEqual(run.call_count, 4)
        previous_hash = marker.read_text()
        requirements.write_text("meson==1.11.0\n")
        ready.side_effect = [False]
        run.side_effect = subprocess.CalledProcessError(1, "venv")
        with self.assertRaises(subprocess.CalledProcessError):
            bootstrap.build_python(self.root, self.cache)
        self.assertEqual(marker.read_text(), previous_hash)
        self.assertTrue(python.exists())


if __name__ == "__main__":
    unittest.main()
