"""CDN: the patch list must match the bundle files that the server hosts."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_server  # noqa: E402

CDN =os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cdn", "live")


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


class ChunkRecorder(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.chunks = []

    def write(self, b):
        self.chunks.append(len(b))
        return super().write(b)


class TestPacedWrite(unittest.TestCase):
    def test_writes_all_bytes_in_small_chunks(self):
        data = os.urandom(200_000)
        out = ChunkRecorder()
        run_server.write_paced(out, data, pause=0)
        self.assertEqual(out.getvalue(), data)
        self.assertEqual(len(out.chunks), 4)
        self.assertTrue(all(n <= 65536 for n in out.chunks))


if __name__ == "__main__":
    unittest.main()
