import tempfile
import unittest
from pathlib import Path
from production_queue import ProductionQueue
from director_inbox import scan_inbox

class DirectorInboxTests(unittest.TestCase):
    def test_real_motion_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = ProductionQueue(Path(tmp) / "queue.sqlite")
            root = Path(__file__).parent / "director-inbox"
            first = scan_inbox(queue, root)
            second = scan_inbox(queue, root)
            self.assertEqual(first, second)
            motion = next(x for x in first if x["path"].endswith("motion-test-01.json"))
            self.assertIn("job_id", motion)
            with queue.connect() as db:
                row = db.execute("SELECT status FROM production_jobs WHERE id=?", (motion["job_id"],)).fetchone()
                self.assertEqual(row, ("queued",))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM production_jobs WHERE id=?", (motion["job_id"],)).fetchone()[0], 1)
