import tempfile
import unittest
from pathlib import Path

from minitorrent.metadata import (
    create_metadata, load_metadata, reassemble_file, validate_metadata, verify_chunk,
)
from minitorrent.peer import Peer


class ChunkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sample.bin"
        self.path.write_bytes(b"abcde")
        self.meta = self.manifest()

    def manifest(self):
        return load_metadata(create_metadata(self.path, "localhost:5000", 3))

    def test_round_trip(self):
        for data in (b"", b"x", b"abcdef", bytes(range(256))):
            self.path.write_bytes(data)
            meta = self.manifest()
            chunks = {i // 3: data[i:i+3] for i in reversed(range(0, len(data), 3))}
            result = reassemble_file(meta, chunks, self.path.parent / "out")
            self.assertEqual(Path(result).read_bytes(), data)

    def test_integrity(self):
        self.assertEqual(self.meta["hashes"][0], "a9993e364706816aba3e25717850c26c9cd0d89d")
        self.assertTrue(verify_chunk(self.meta, 1, b"de"))
        for i, data in [(0, b"abd"), (1, b"def"), (-1, b"de"), (2, b"abc")]:
            self.assertFalse(verify_chunk(self.meta, i, data))
        self.assertFalse(verify_chunk(dict(self.meta, size=6), 1, b"de"))

    def test_failed_download_preserves_existing_file(self):
        for chunks in ({0: b"abc"}, {0: b"abc", 1: b"xx"}):
            with self.assertRaises(ValueError):
                reassemble_file(self.meta, chunks, self.path.parent)
            self.assertEqual(self.path.read_bytes(), b"abcde")

    def test_invalid_metadata(self):
        for change in (dict(name="../bad"), dict(chunk_size=0), dict(num_chunks=1),
                       dict(hashes=["bad", "bad"]), dict(tracker="host:0")):
            with self.assertRaises(ValueError):
                validate_metadata(dict(self.meta, **change))

    def test_changed_source(self):
        self.path.write_bytes(b"abcxx")
        with self.assertRaises(ValueError):
            Peer(6000).share(self.meta, self.path)
