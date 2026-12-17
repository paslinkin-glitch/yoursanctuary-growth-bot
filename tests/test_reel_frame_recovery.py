import subprocess
import unittest
from unittest.mock import Mock, patch
from cloud_visual_qa import (CloudVisualReviewer, ReviewServiceUnavailable,
                             VideoReviewRejected, review_temporal_packet)
from reel_frame_recovery import ReelReviewer


def reply(ids, status="clear"):
    return {"frames": [{"frame": i, "status": status, "observation": "В кадре видны волны у берега."}
                       for i in ids]}, {"reviewer_ref": "test"}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.r = ReelReviewer(None, None, Mock())
        self.r.temporal_journal = {}
        self.r.request = Mock()
        self.cpu = patch.object(CloudVisualReviewer, "fallback_frame").start()
        self.addCleanup(patch.stopall)

    def inspect(self):
        return review_temporal_packet(self.r, "check", list("abcde"), label="group", numbers=[10,20,30,40,50])

    def test_timeout(self):
        err = ReviewServiceUnavailable()
        err.__cause__ = subprocess.TimeoutExpired("test", 420)
        self.cpu.side_effect = err
        self.r.request.side_effect = [reply([1,2,4,5]), reply([]), reply([1],"unknown"), reply([1])]
        result, proof = self.inspect()
        self.assertTrue(result["passed"])
        self.assertEqual(len(proof["frame_proofs"]), 5)
        self.assertEqual([x.args[1] for x in self.r.request.call_args_list[1:]], [["c"]]*3)
        self.assertTrue(self.r.cpu_timed_out)
        self.inspect()
        self.assertEqual(self.r.request.call_count, 4)

    def test_cloud_recovery(self):
        self.r.request.side_effect = [reply([1,2,4,5]), reply([]), reply([1])]
        self.assertTrue(self.inspect()[0]["passed"])
        self.cpu.assert_not_called()

    def test_defect(self):
        self.r.request.side_effect = [reply([1,2,4,5]), reply([]), reply([1],"defect")]
        with self.assertRaises(VideoReviewRejected) as error:
            self.inspect()
        self.assertEqual(error.exception.frame_number, 30)
        self.cpu.assert_not_called()

    def test_unknown(self):
        self.r.request.return_value = reply([1],"unknown")
        self.cpu.return_value = reply([])
        with self.assertRaises(ReviewServiceUnavailable):
            self.inspect()
        self.assertEqual(self.r.request.call_count, 4)

    def test_pause(self):
        self.r.request.side_effect = [reply([1,2,4,5]), reply([])]
        self.r.checkpoint.side_effect = RuntimeError("paused")
        with self.assertRaisesRegex(RuntimeError, "paused"):
            self.inspect()
        self.cpu.assert_not_called()
