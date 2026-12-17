import unittest
from types import SimpleNamespace

from agent_runner import ROUTER_SYSTEM
from licensed_media import VIDEO_PROVIDERS, SourceExhausted, select_license
from media_production import (VIDEO_COMPLEMENTARY_RULE, choose_video_plan, next_video_queries,
                              source_batch_key, video_search_blocker, video_search_themes)
from operator_contract import load_contract
from reel_control import shot_count
from stock_media import PUBLIC_VIDEO_PROVIDERS, StockCandidate


BRIEF = (
    "Новое поручение. Рекламный Reels, 8–12 секунд, 2–8 планов, без публикации.\n"
    "Сюжет: девушка с телефоном спешит на работу.\n"
    "Титр на кадре: «Куда ты спешишь?»\n"
    "Эмоция: спешка и желание остановиться. Финал самостоятельный.\n"
    "Интерфейс продукта не показывать."
)


class SemanticVideoSearchTests(unittest.TestCase):
    def test_range_of_plans_is_not_forced_to_the_upper_bound(self):
        self.assertIsNone(shot_count(BRIEF))
        self.assertEqual(shot_count("Сделай 3 плана."), 3)

    def test_theme_queries_cover_rush_morning_city_and_motion(self):
        themes = video_search_themes(BRIEF, "спешка")
        self.assertEqual(set(themes), {"hook", "transition", "resolution"})
        joined = " ".join(sum(themes.values(), []))
        self.assertIn("morning", joined)
        self.assertIn("city", joined)
        self.assertTrue(any(word in joined for word in ("person", "woman", "walking", "rushing")))

    def test_first_round_uses_literal_and_semantic_queries(self):
        queries = next_video_queries(["girl with phone"], 0, {}, prompt=BRIEF, concept="спешка")
        self.assertEqual(queries[0], "girl with phone")
        self.assertTrue(any("morning" in q and "city" in q for q in queries))
        self.assertTrue(any("person" in q or "woman" in q for q in queries))
        self.assertEqual(len(queries), 3)

    def test_retry_never_repeats_a_previous_query(self):
        first = next_video_queries(["girl with phone"], 0, {}, prompt=BRIEF, concept="спешка")
        second = next_video_queries(["girl with phone"], 1, {}, prompt=BRIEF, concept="спешка",
                                    used_queries=first)
        self.assertEqual(len(second), 3)
        self.assertFalse({q.casefold() for q in first} & {q.casefold() for q in second})
        third = next_video_queries(["girl with phone"], 2, {}, prompt=BRIEF, concept="спешка",
                                   used_queries=first + second)
        self.assertEqual(len(third), 3)
        self.assertFalse({q.casefold() for q in first + second} & {q.casefold() for q in third})

    def test_general_nature_reel_gets_semantic_themes(self):
        themes = video_search_themes("Спокойный Reels: природа, вода, утро", "покой")
        self.assertEqual(set(themes), {"hook", "transition", "resolution"})
        joined = " ".join(sum(themes.values(), []))
        self.assertIn("nature", joined)
        self.assertIn("water", joined)
        self.assertIn("light", joined)

    def test_router_requires_semantic_themes_for_all_reels(self):
        for phrase in ("смысловых запроса", "комплементарные кадры", "Не зацикливайся"):
            self.assertIn(phrase, ROUTER_SYSTEM)

    def test_plan_prompt_allows_theme_complement_not_missing_literal_object(self):
        class Reviewer:
            def request(self, prompt, images):
                self.prompt = prompt
                return {"decision": "reject", "reason": "fixture rejection"}, {"reviewer_ref": "fixture"}

        reviewer = Reviewer()
        rows = {
            0: {"roles": ["hook"], "observation": "Visible movement fixture."},
            1: {"roles": ["resolution"], "observation": "Visible landscape fixture."},
        }
        with self.assertRaises(SourceExhausted):
            choose_video_plan(reviewer, [], rows, [0, 1], [(0, 1)],
                              ["frame-A", "frame-B"], "owner brief\n" + VIDEO_COMPLEMENTARY_RULE,
                              "history", "reference", "ad")
        self.assertIn("комплементарная последовательность", reviewer.prompt)
        self.assertIn(VIDEO_COMPLEMENTARY_RULE, reviewer.prompt)

    def test_operator_regulation_states_general_theme_rule(self):
        text = "\n".join(load_contract().sections.values())
        self.assertIn("Правило общее для всех Reels", text)
        self.assertIn("Не зацикливаться на одном сюжете", text)
        self.assertIn("Unsplash", text)

    def test_exhausted_source_batch_key_is_stable(self):
        rows = [SimpleNamespace(sha256="b" * 64), SimpleNamespace(sha256="a" * 64)]
        self.assertEqual(source_batch_key(rows), ("a" * 64, "b" * 64))
        self.assertEqual(source_batch_key(list(reversed(rows))), source_batch_key(rows))

    def test_three_cycle_blocker_names_roles_and_requested_plan_count(self):
        inspections = {
            0: {"usable": True, "real_camera": True, "third_party_rights_risk": False, "roles": ["hook"]},
            1: {"usable": True, "real_camera": True, "third_party_rights_risk": False, "roles": ["hook"]},
        }
        detail = video_search_blocker([SimpleNamespace(), SimpleNamespace()], inspections, 8,
                                      [{"query": "morning city light wide"}])
        self.assertIn("осмотрено 2", detail)
        self.assertIn("пригодно 2", detail)
        self.assertIn("hook=2", detail)
        self.assertIn("transition=0", detail)
        self.assertIn("resolution=0", detail)
        self.assertIn("нужно планов: 8", detail)
        self.assertIn("morning city light wide", detail)


class OpenVideoSourceTests(unittest.TestCase):
    CASES = {
        "mixkit": ("https://mixkit.co/free-stock-video/morning/",
                   "https://assets.mixkit.co/videos/preview/mixkit-test.mp4"),
        "coverr": ("https://coverr.co/s?q=city", "https://cdn.coverr.co/videos/coverr-test.mp4"),
        "vidsplay": ("https://www.vidsplay.com/?s=city", "https://www.vidsplay.com/wp-content/uploads/test.mp4"),
        "dareful": ("https://dareful.com/?s=city", "https://dareful.com/wp-content/uploads/test.mp4"),
        "beachfront": ("https://www.beachfrontbroll.com/search?q=city", "https://www.beachfrontbroll.com/test.mp4"),
        "nps": ("https://www.nps.gov/yose/learn/photosmultimedia/videos.htm",
                "https://www.nps.gov/yose/learn/photosmultimedia/upload/test.mp4"),
    }

    def test_open_video_providers_are_explicitly_enabled(self):
        self.assertTrue(set(PUBLIC_VIDEO_PROVIDERS) <= set(VIDEO_PROVIDERS))
        self.assertEqual(set(PUBLIC_VIDEO_PROVIDERS), set(self.CASES))

    def test_each_open_source_has_an_official_license_url(self):
        for provider, (page, download) in self.CASES.items():
            with self.subTest(provider=provider):
                candidate = StockCandidate(
                    provider, "video", "morning city", page, download,
                    "open license", provider, origin_verified=True,
                )
                self.assertTrue(select_license(candidate).startswith("https://"))

    def test_unsplash_is_allowed_for_photo_not_video(self):
        self.assertNotIn("unsplash", VIDEO_PROVIDERS)
        candidate = StockCandidate(
            "unsplash", "photo", "soft window light", "https://unsplash.com/photos/abc",
            "https://images.unsplash.com/photo-abc", "Unsplash License", "Author",
        )
        self.assertEqual(select_license(candidate), "https://unsplash.com/license")


if __name__ == "__main__":
    unittest.main()
