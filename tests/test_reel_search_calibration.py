import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import licensed_media as media
from stock_media import StockCandidate


def source(id, title, real=True):
    return StockCandidate("coverr", "video", title, f"https://coverr.co/videos/{id}",
                          f"https://cdn.coverr.co/{id}.mp4", "Free", "Author",
                          duration=9, width=1920, height=1080, origin_verified=real)


class SearchCalibrationTests(unittest.TestCase):
    scene = dict(role="ending", subjects=["tracks"], context=["empty"],
                 setting=[], exclude=["subway"], people=False)

    def lookup(self, rows, enabled):
        with tempfile.TemporaryDirectory() as work, \
             patch.object(media, "_cache_api", return_value=(rows, False)), \
             patch.object(media, "select_license", return_value="https://coverr.co/license"), \
             patch.object(media, "download_stock_file", return_value=(Path(work)/"clip", "hash", 100)) as download:
            stock = SimpleNamespace(pexels_key="", pixabay_key="", used_urls=set(), used_hashes=set(), session=Mock())
            try:
                clips, trace = media.acquire_verified(stock, ["empty tracks"], "video", work, Mock(),
                    scenes={"empty tracks": self.scene}, provider_priority=("coverr",), video_limit=1,
                    allow_incomplete_metadata=enabled)
            except media.SourceExhausted as exc:
                clips, trace = exc.candidates, exc.searches
            return clips, trace, download.call_count

    def test_incomplete_description_is_provisional_only_when_enabled(self):
        clip = source("plausible", "Sunset over train tracks")
        self.assertEqual(self.lookup([clip], False)[2], 0)
        clips, trace, downloads = self.lookup([clip], True)
        self.assertEqual((len(clips), downloads), (1, 1))
        self.assertEqual(trace[0]["candidates"][0]["selection_basis"], "frames_required")

    def test_fallback_respects_explicit_exclusion_and_camera_provenance(self):
        rows = [source("excluded", "Subway tracks"), source("unrelated", "Empty road"),
                source("origin", "Sunset over tracks", real=False)]
        self.assertEqual(self.lookup(rows, True)[2], 0)

    def test_confirmed_description_precedes_provisional(self):
        loose = source("loose", "Sunset over train tracks")
        strict = source("strict", "Empty train tracks")
        clips, _, downloads = self.lookup([loose, strict], True)
        self.assertEqual((clips[0].page_url, downloads), (strict.page_url, 1))

    def test_owner_phrase_blocks_strict_and_provisional_matches_only_in_scope(self):
        clip = source("glass", "Tea by a window in a glass-cup")
        base = dict(role="opening", subjects=["tea"], context=[], setting=[], exclude=[], people=False)
        scoped = dict(base, owner_exclusions=["glass cup", "espresso"])
        self.assertTrue(media.matches_scene(clip, base))
        self.assertFalse(media.matches_scene(clip, scoped))
        self.assertFalse(media.warrants_frame_review(clip, scoped))
        vertical_or_horizontal = source("ceramic", "Tea in a ceramic cup by a glass window")
        self.assertTrue(media.matches_scene(vertical_or_horizontal, scoped))
        self.assertTrue(media.warrants_frame_review(vertical_or_horizontal, scoped))

    def test_require_key_object_before_action_even_for_provisional_match(self):
        steam = source("plant", "Steam leaving an industrial plant")
        tea = source("cup", "Steam rises from a cup of tea")
        cup = source("provisional", "Tea in a ceramic teacup")
        scene = dict(role="ending", subjects=["steam"], context=["steam"], setting=[],
                     exclude=[], people=False,
                     required_object_metadata=[["tea", "teacup"], ["cup", "teacup"]])
        self.assertFalse(media.matches_scene(steam, scene))
        self.assertFalse(media.warrants_frame_review(steam, scene))
        self.assertTrue(media.matches_scene(tea, scene))
        self.assertFalse(media.matches_scene(cup, scene))
        self.assertTrue(media.warrants_frame_review(cup, scene))
