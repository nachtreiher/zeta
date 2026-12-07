"""CDN: the patch list must match the bundle files that the server hosts."""
import os
import unittest

CDN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cdn", "live")


class TestPatchList(unittest.TestCase):
    def test_patch_list_matches_files(self):
        patch_dir = os.path.join(CDN, "patch", "1.5.2.0")
        with open(os.path.join(patch_dir, "_patch.txt"), "rb") as f:
            data = f.read()
        # TextParser drops the last character of a file without a final newline.
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(lines[0], "1.5.2.0")
        listed = {}
        for line in lines[1:]:
            name, size = line.split("\t")
            listed[name] = int(size)
        on_disk = {n: os.path.getsize(os.path.join(patch_dir, n))
                   for n in os.listdir(patch_dir) if n.endswith(".ld")}
        self.assertEqual(listed, on_disk)
        self.assertEqual(len(listed), 314)

    def test_version_list(self):
        with open(os.path.join(CDN, "patch", "patch.txt"), "rb") as f:
            self.assertEqual(f.read(), b"1520\t1.5.2.0\n")


if __name__ == "__main__":
    unittest.main()
