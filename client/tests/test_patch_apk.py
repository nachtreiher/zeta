"""Tests for the client patcher (client/patch_apk.py)."""
import os
import struct
import sys
import unittest
import zipfile

CLIENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CLIENT)

import patch_apk  # noqa: E402

ORIGINAL_APK = os.path.join(CLIENT, "LINEZETA_1.5.2.0.apk")
ZETA_LINES = b"\\nZETA - A private server implementation for LINEZETA\\nhttps://github.com/nachtreiher/zeta\\n"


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


if __name__ == "__main__":
    unittest.main()
