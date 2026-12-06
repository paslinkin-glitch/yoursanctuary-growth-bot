import unittest
import tempfile
import io
from pathlib import Path
from unittest.mock import patch
from production_queue import ProductionQueue, FOUNDATIONS
from production_storage import ProductionStorage

class FakeS3:
    def __init__(self):
        self.objects = {}
    def put_object(self, **kw):
        self.objects[kw["Key"]] = kw["Body"]
    def get_object(self, **kw):
        return {"Body": io.BytesIO(self.objects[kw["Key"]])}

class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.q = ProductionQueue(self.root / "queue.db")
        self.brief = dict.fromkeys(("concept","photo_prompt","video_prompt","copy_brief","reference","rights"), "fixture")
        self.brief["foundations"] = list(FOUNDATIONS)
        self.photo = self.root / "photo.jpg"
        self.video = self.root / "video.mp4"
        self.photo.write_bytes(b"fixture photo")
        self.video.write_bytes(b"fixture video")
    def test_duplicate_and_claim(self):
        job = self.q.enqueue(self.brief)
        self.assertEqual(job, self.q.enqueue(self.brief))
        self.assertEqual(self.q.claim()[0], job)
        self.assertIsNone(self.q.claim())
    def test_lease_recovery(self):
        job = self.q.enqueue(self.brief)
        with patch("production_queue.time.time", return_value=100):
            old = self.q.claim(1)[2]
        with patch("production_queue.time.time", return_value=102):
            new = self.q.claim(10)[2]
            with self.assertRaises(ValueError):
                self.q.fail(job, old)
            self.q.submit(job, str(self.photo), str(self.video), "текст", new)
        self.assertIsNone(self.q.claim())
    def test_incomplete(self):
        job = self.q.enqueue(self.brief)
        lease = self.q.claim()[2]
        with self.assertRaises(ValueError):
            self.q.submit(job, str(self.photo), "missing.mp4", "текст", lease)
    def test_storage(self):
        client = FakeS3()
        store = ProductionStorage(client, "test")
        keys = store.store_package("a"*64, self.photo, self.video, "текст", "2026-12-06")
        self.assertEqual(set(keys), {"photo","video","copy"})
        for key in keys.values():
            self.assertTrue(key.startswith("marketing/growth-v2/2026-12-06/"))
            self.assertTrue(key.split("/")[-1].startswith("2026-12-06_"))
        self.assertEqual(client.objects[keys["copy"]], "текст".encode())
    def test_checksum_failure(self):
        client = FakeS3()
        with patch.object(client, "get_object", return_value={"Body":io.BytesIO(b"wrong")}):
            with self.assertRaises(IOError):
                ProductionStorage(client,"test").store("a"*64,"copy.txt",b"right","text/plain","2026-12-06")

if __name__ == "__main__":
    unittest.main()
