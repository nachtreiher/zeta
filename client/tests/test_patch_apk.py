"""Tests for the client patcher (client/patch_apk.py)."""
import contextlib
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

CLIENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CLIENT)

import patch_apk  # noqa: E402

ORIGINAL_APK = os.path.join(CLIENT, "LINEZETA_1.5.2.0.apk")
ZETA_LINES = b"\\nZETA - A private server implementation for LINEZETA\\nhttps://github.com/nachtreiher/zeta\\n"


def tools_available():
    try:
        patch_apk.find_build_tool("zipalign", None)
        patch_apk.find_build_tool("apksigner", None)
        patch_apk.find_keytool()
        return True
    except patch_apk.PatchError:
        return False


class PatcherTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.apk = zipfile.ZipFile(ORIGINAL_APK)

    @classmethod
    def tearDownClass(cls):
        cls.apk.close()


class TestEdits(PatcherTest):
    def test_base_url(self):
        self.assertEqual(patch_apk.base_url("10.0.2.2", 80), "http://10.0.2.2")
        self.assertEqual(patch_apk.base_url("zeta.example.org", 8080), "http://zeta.example.org:8080")
        for bad in ["http://x", "a:1", "a/b", "", "a b", "fe80::1"]:
            with self.assertRaises(patch_apk.PatchError, msg=bad):
                patch_apk.base_url(bad, 80)
        with self.assertRaises(patch_apk.PatchError) as e:
            patch_apk.base_url("a-very-long-host-name.example.org", 80)
        self.assertIn("33", str(e.exception))

    def test_text_asset_round_trip(self):
        asset = self.apk.read(patch_apk.SERVERLIST)
        self.assertEqual(patch_apk.write_text_asset(asset, patch_apk.read_text_asset(asset)), asset)
        new = patch_apk.write_text_asset(asset, b"x" * 1001)
        self.assertEqual(patch_apk.read_text_asset(new), b"x" * 1001)
        self.assertEqual(struct.unpack_from(">I", new, 4)[0], len(new))  # file size in the header

    def test_server_list(self):
        text = patch_apk.read_text_asset(self.apk.read(patch_apk.SERVERLIST))
        out = patch_apk.server_list(text, "10.0.2.2", 8080)
        self.assertEqual(
            out,
            b"index\tlogin\tgame\tpatch\r\n"
            b"0\thttp://10.0.2.2\thttp://10.0.2.2\thttp://10.0.2.2:8080/live/\r\n"
            b"1\thttp://10.0.2.2\thttp://10.0.2.2\thttp://10.0.2.2:8080/live/\r\n")

    def test_add_copyright_all_packs(self):
        self.assertEqual(len(patch_apk.LANGUAGE_PACKS), 7)
        for path in patch_apk.LANGUAGE_PACKS:
            text = patch_apk.read_text_asset(self.apk.read(path))
            out = patch_apk.add_copyright(text)
            old_line = [ln for ln in text.split(b"\n") if ln.startswith(b"512\t")][0].rstrip(b"\r")
            new_line = [ln for ln in out.split(b"\n") if ln.startswith(b"512\t")][0].rstrip(b"\r")
            self.assertEqual(new_line, old_line + ZETA_LINES, path)
            self.assertEqual(len(out), len(text) + len(ZETA_LINES), path)  # nothing else changed

    def test_patch_dll(self):
        dll = self.apk.read(patch_apk.DLL)
        out = patch_apk.patch_dll(dll, "http://10.0.2.2/live")
        self.assertEqual(len(out), len(dll))
        new = "http://10.0.2.2/live".encode("utf-16-le")
        self.assertEqual(out.find(bytes([len(new) + 1]) + new + b"\x00"), 1955852)
        old = "http://download.linezeta.com/live".encode("utf-16-le")
        self.assertNotIn(b"\x43" + old + b"\x00", out)
        self.assertIn("http://download.linezeta.com/live_kakao".encode("utf-16-le"), out)  # other entries kept


class TestUnsignedApk(PatcherTest):
    def test_check_input(self):
        patch_apk.check_input(patch_apk.DEFAULT_APK)  # the original passes
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "x.apk")
            shutil.copy(patch_apk.DEFAULT_APK, bad)
            with open(bad, "ab") as f:
                f.write(b"x")
            with self.assertRaises(patch_apk.PatchError):
                patch_apk.check_input(bad)

    def test_write_unsigned(self):
        changes = patch_apk.changed_files(self.apk, "10.0.2.2", 80)
        self.assertEqual(set(changes),
                         {patch_apk.SERVERLIST, patch_apk.DLL, "classes.dex", *patch_apk.LANGUAGE_PACKS})
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "u.apk")
            patch_apk.write_unsigned(patch_apk.DEFAULT_APK, out, changes)
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                self.assertFalse([n for n in names if n.startswith("META-INF/")])
                self.assertEqual(set(names), {n for n in self.apk.namelist() if not n.startswith("META-INF/")})
                for info in z.infolist():
                    old = self.apk.getinfo(info.filename)
                    self.assertEqual(info.compress_type, old.compress_type, info.filename)
                    expected = changes.get(info.filename) or self.apk.read(old)
                    self.assertEqual(z.read(info), expected, info.filename)


class TestCommandLine(PatcherTest):
    def test_bad_host_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.apk")
            self.assertEqual(patch_apk.main(["--host", "a-very-long-host-name.example.org", "--out", out]), 1)
            self.assertEqual(os.listdir(d), [])

    def test_bad_cdn_port(self):
        for port in (0, -5, 65536, 80800):
            with self.assertRaises(patch_apk.PatchError, msg=port):
                patch_apk.base_url("10.0.2.2", port)

    def test_missing_input_apk(self):
        with tempfile.TemporaryDirectory() as d:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = patch_apk.main(["--host", "10.0.2.2", "--apk", os.path.join(d, "nothere.apk"),
                                       "--out", os.path.join(d, "o.apk")])
            self.assertEqual(code, 1)
            self.assertIn("not found", err.getvalue())

    def test_missing_output_folder(self):
        with tempfile.TemporaryDirectory() as d:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = patch_apk.main(["--host", "10.0.2.2", "--out", os.path.join(d, "no", "o.apk")])
            self.assertEqual(code, 1)
            self.assertIn("does not exist", err.getvalue())

    def test_run_reports_a_tool_that_cannot_start(self):
        with self.assertRaises(patch_apk.PatchError):
            patch_apk._run([os.path.join(CLIENT, "no-such-tool.exe")])

    def test_run_survives_undecodable_output(self):
        cmd = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([0x81, 0xff])); sys.exit(1)"]
        with self.assertRaises(patch_apk.PatchError):
            patch_apk._run(cmd)

    def test_missing_build_tools(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {
                "ANDROID_HOME": d, "ANDROID_SDK_ROOT": d, "LOCALAPPDATA": d, "HOME": d, "USERPROFILE": d,
                "PATH": ""}):
            with self.assertRaises(patch_apk.PatchError) as e:
                patch_apk.find_build_tool("zipalign", None)
        self.assertIn("zipalign", str(e.exception))
        self.assertIn("--build-tools", str(e.exception))

    def test_default_paths_follow_script(self):
        here = os.path.dirname(os.path.abspath(patch_apk.__file__))
        self.assertEqual(os.path.dirname(patch_apk.DEFAULT_APK), here)
        self.assertEqual(os.path.dirname(patch_apk.KEYSTORE), here)

    @unittest.skipUnless(tools_available(), "JDK or Android build-tools not found")
    def test_failed_tool_leaves_nothing(self):
        real_run = subprocess.run

        def fake_run(cmd, *a, **k):
            if "apksigner" in os.path.basename(cmd[0]) and "sign" in cmd:
                open(cmd[cmd.index("--out") + 1], "wb").close()  # a half-made output
                return subprocess.CompletedProcess(cmd, 1, "", "boom")
            return real_run(cmd, *a, **k)

        with tempfile.TemporaryDirectory() as d, mock.patch("subprocess.run", fake_run):
            out = os.path.join(d, "o.apk")
            self.assertEqual(patch_apk.main(["--host", "10.0.2.2", "--out", out]), 1)
            self.assertEqual(os.listdir(d), [])

    @unittest.skipUnless(tools_available(), "JDK or Android build-tools not found")
    def test_failed_build_keeps_old_output(self):
        real_run = subprocess.run

        def fake_run(cmd, *a, **k):
            if "apksigner" in os.path.basename(cmd[0]) and "sign" in cmd:
                open(cmd[cmd.index("--out") + 1], "wb").close()
                return subprocess.CompletedProcess(cmd, 1, "", "boom")
            return real_run(cmd, *a, **k)

        with tempfile.TemporaryDirectory() as d, mock.patch("subprocess.run", fake_run):
            out = os.path.join(d, "o.apk")
            with open(out, "wb") as f:
                f.write(b"old")
            self.assertEqual(patch_apk.main(["--host", "10.0.2.2", "--out", out]), 1)
            with open(out, "rb") as f:
                self.assertEqual(f.read(), b"old")

    @unittest.skipUnless(tools_available(), "JDK or Android build-tools not found")
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "LINEZETA_zeta.apk")
            cwd = os.getcwd()
            os.chdir(d)
            try:
                self.assertEqual(patch_apk.main(["--host", "10.0.2.2", "--out", out]), 0)
            finally:
                os.chdir(cwd)
            self.assertEqual(os.listdir(d), ["LINEZETA_zeta.apk"])  # no temporary files left
            with zipfile.ZipFile(out) as z:
                self.assertIn(b"http://10.0.2.2/live/", patch_apk.read_text_asset(z.read(patch_apk.SERVERLIST)))
                self.assertTrue(any(n.startswith("META-INF/") and n.endswith(".RSA") for n in z.namelist()))


if __name__ == "__main__":
    unittest.main()
