import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from agent_runner import ROUTER_SYSTEM
from licensed_media import VIDEO_PROVIDERS, select_license
from media_production import (VIDEO_COMPLEMENTARY_RULE, PlanReviewRejected, choose_video_plan, next_video_queries,
                              source_batch_key, video_search_blocker, video_search_themes)
from operator_contract import load_contract
from reel_control import shot_count
from stock_media import (PUBLIC_VIDEO_PROVIDERS, StockAggregator, StockCandidate,
                         enrich_video_candidate, video_pre_download_issues)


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

    def test_rush_query_pool_is_expanded_for_motion(self):
        themes = video_search_themes(BRIEF, "спешка")
        self.assertIn("hurried commuter morning city", themes["hook"])
        self.assertIn("motion blur pedestrians walking", themes["transition"])
        self.assertIn("quiet pause morning city", themes["resolution"])

    def test_blocker_reports_the_failed_quality_condition(self):
        inspections = {
            0: {"quality_rejected": True, "kind": "video", "provider": "coverr",
                "source_url": "https://coverr.co/videos/walk", "width": 640, "height": 360,
                "duration": 6.0, "quality_condition": "разрешение 640×360; короткая сторона < 540"},
        }
        detail = video_search_blocker([SimpleNamespace()], inspections, 2, [{"query": "walk"}])
        self.assertIn("брак до осмотра", detail)
        self.assertIn("разрешение", detail)
        self.assertIn("640×360", detail)

    def test_router_requires_semantic_themes_for_all_reels(self):
        for phrase in ("смысловых запроса", "комплементарные кадры", "Не зацикливайся",
                       "после двух поисковых циклов", "атмосферный монтаж"):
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
        with self.assertRaises(PlanReviewRejected) as ctx:
            choose_video_plan(reviewer, [], rows, [0, 1], [(0, 1)],
                              ["frame-A", "frame-B"], "owner brief\n" + VIDEO_COMPLEMENTARY_RULE,
                              "history", "reference", "ad")
        self.assertEqual(ctx.exception.stage, "plan_review")
        self.assertEqual(ctx.exception.review["reason"], "fixture rejection")
        self.assertIn("комплементарная последовательность", reviewer.prompt)
        self.assertIn(VIDEO_COMPLEMENTARY_RULE, reviewer.prompt)
        self.assertIn("causality_links", reviewer.prompt)
        self.assertIn("318525818", reviewer.prompt)

    def test_operator_regulation_states_general_theme_rule(self):
        text = "\n".join(load_contract().sections.values())
        self.assertIn("Правило общее для всех Reels", text)
        self.assertIn("Не зацикливаться на одном сюжете", text)
        self.assertIn("Unsplash", text)
        self.assertIn("атмосферный монтаж", text)
        self.assertIn("после двух поисковых циклов", text)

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


class ProviderVariantTests(unittest.TestCase):
    def aggregator(self, text):
        session = Mock()
        session.get.return_value = Mock(status_code=200, text=text)
        return StockAggregator(session=session, pixabay_key="", pexels_key="", unsplash_key="")

    def test_pixabay_uses_large_only_when_medium_cannot_fill_reel(self):
        stock = self.aggregator("")
        stock.pixabay_key = "test"
        def video(width, height):
            return {"width": width, "height": height, "url": f"https://cdn.pixabay.com/{width}.mp4"}
        def hit(i, medium):
            return {"type": "film", "pageURL": f"https://pixabay.com/videos/{i}", "duration": 12,
                    "videos": {"medium": medium, "large": video(1920, 1080)}}
        stock.session.get.return_value.json.return_value = {
            "hits": [hit(1, video(1280, 720)), hit(2, video(720, 1280))]}
        clips = stock._search_pixabay("waterfall", "video")
        self.assertEqual([c.width for c in clips], [1920, 720])
        stock.session.get.assert_called_once()

    def test_coverr_uses_mp4download_instead_of_preview_and_filters_ai(self):
        hits = [
            {"slug": "real-walk", "title": "Morning walk", "isAiGenerated": False,
             "isVertical": False, "duration": "12.4", "aspectRatio": "16:9",
             "maxWidth": 1920, "maxHeight": 1080, "tags": ["walking", "city"],
             "urls": {"mp4Download": "https://cdn.coverr.co/videos/real-walk/1080p.mp4?download=true",
                      "mp4": "https://cdn.coverr.co/videos/real-walk/1080p.mp4",
                      "mp4Preview": "https://cdn.coverr.co/videos/real-walk/360p.mp4"}},
            {"slug": "ai-walk", "title": "AI walk", "isAiGenerated": True,
             "maxWidth": 1080, "maxHeight": 1920,
             "urls": {"mp4Download": "https://cdn.coverr.co/videos/ai-walk/1080p.mp4",
                      "mp4Preview": "https://cdn.coverr.co/videos/ai-walk/360p.mp4"}},
            {"slug": "user-ai-generation-abc", "title": "AI slug", "isAiGenerated": False,
             "maxWidth": 1080, "maxHeight": 1920,
             "urls": {"mp4Download": "https://cdn.coverr.co/videos/user-ai-generation-abc/1080p.mp4"}},
            {"slug": "preview-only", "title": "Preview only", "isAiGenerated": False,
             "maxWidth": 1920, "maxHeight": 1080,
             "urls": {"mp4Preview": "https://cdn.coverr.co/videos/preview-only/360p.mp4"}},
        ]
        state = {"search_coverr_videos": {"hits": hits}}
        html = '<html><script id="ng-state" type="application/json">' + json.dumps(state) + '</script></html>'
        stock = self.aggregator(html)
        found = stock._search_coverr("morning walk", "video")
        self.assertEqual(len(found), 1)
        candidate = found[0]
        self.assertEqual(candidate.download_url, "https://cdn.coverr.co/videos/real-walk/1080p.mp4?download=true")
        self.assertNotIn("360p", candidate.download_url)
        self.assertEqual((candidate.width, candidate.height), (1920, 1080))
        self.assertEqual(candidate.duration, 12.4)
        self.assertEqual(candidate.orientation, "landscape")
        self.assertEqual(candidate.page_url, "https://coverr.co/videos/real-walk")
        self.assertTrue(candidate.origin_verified)
        self.assertFalse(candidate.ai_generated)

    def test_mixkit_uses_high_resolution_free_item_and_skips_restricted(self):
        videos = [
            {"@type": "VideoObject", "@id": "https://mixkit.co/free-stock-video/walk-111/#video",
             "name": "City walk", "copyrightNotice": "Free", "isAccessibleForFree": True,
             "license": "https://mixkit.co/license/#videoFree", "encodingFormat": "video/mp4",
             "contentUrl": "https://assets.mixkit.co/videos/111/111-1080.mp4", "duration": "PT0M12S"},
            {"@type": "VideoObject", "@id": "https://mixkit.co/free-stock-video/restricted-222/#video",
             "name": "Restricted", "copyrightNotice": "Mixkit Restricted License",
             "isAccessibleForFree": True, "license": "https://mixkit.co/license/#videoFree",
             "encodingFormat": "video/mp4", "contentUrl": "https://assets.mixkit.co/videos/222/222-720.mp4",
             "duration": "PT0M10S"},
        ]
        html = (
            '<script type="application/ld+json">' + json.dumps({"@graph": videos}) + '</script>'
            '<div class="item-grid-card" data-algolia-analytics-object-id="video-111">'
            '<img src="x" width="460" height="259">'
            '<a href="/free-stock-video/walk-111/">City walk</a></div>'
            '<video src="https://assets.mixkit.co/videos/111/111-360.mp4"></video>'
        )
        stock = self.aggregator(html)
        found = stock._search_mixkit("city walk", "video")
        self.assertEqual(len(found), 1)
        candidate = found[0]
        self.assertTrue(candidate.download_url.endswith("/111-1080.mp4"))
        self.assertNotIn("360", candidate.download_url)
        self.assertGreaterEqual(min(candidate.width, candidate.height), 540)
        self.assertEqual(candidate.orientation, "landscape")
        self.assertEqual(candidate.duration, 12.0)
        self.assertEqual(candidate.page_url, "https://mixkit.co/free-stock-video/walk-111/")
        self.assertTrue(candidate.origin_verified)

    def test_mixkit_detail_metadata_is_read_before_download(self):
        detail = (
            '<script type="application/ld+json">' + json.dumps({"@type": "VideoObject",
            "@id": "https://mixkit.co/free-stock-video/walk-111/#video", "name": "City walk",
            "copyrightNotice": "Free", "isAccessibleForFree": True,
            "contentUrl": "https://assets.mixkit.co/videos/111/111-1080.mp4",
            "duration": "PT0M11S"}) + '</script>'
        )
        session = Mock()
        session.get.return_value = Mock(status_code=200, text=detail)
        candidate = StockCandidate(
            "mixkit", "video", "City walk", "https://mixkit.co/free-stock-video/walk-111/",
            "https://assets.mixkit.co/videos/111/111-1080.mp4", "Mixkit Stock Video Free License",
            "mixkit", width=1920, height=1080, origin_verified=True,
        )
        enrich_video_candidate(candidate, session)
        self.assertEqual(candidate.duration, 11.0)

    def test_pre_download_rejects_ai_and_360p(self):
        candidate = StockCandidate(
            "coverr", "video", "Morning walk", "https://coverr.co/videos/walk",
            "https://cdn.coverr.co/videos/walk/1080p.mp4", "Coverr Free License", "Coverr",
            width=1920, height=1080, duration=5.0, origin_verified=True,
        )
        self.assertEqual(video_pre_download_issues(candidate), [])
        candidate.ai_generated = True
        self.assertTrue(any("AI" in issue for issue in video_pre_download_issues(candidate)))
        candidate.ai_generated = False
        candidate.download_url = "https://cdn.coverr.co/videos/walk/360p.mp4"
        self.assertTrue(any("разрешение" in issue for issue in video_pre_download_issues(candidate)))
        candidate.download_url = "https://cdn.coverr.co/videos/user-ai-generation-abc/1080p.mp4"
        self.assertTrue(any("AI" in issue for issue in video_pre_download_issues(candidate)))

    def test_pexels_requests_portrait_orientation(self):
        session = Mock()
        response = Mock(status_code=200)
        response.json.return_value = {"videos": [{
            "duration": 8, "url": "https://www.pexels.com/video/walk-1/",
            "user": {"name": "Fixture Author"},
            "video_files": [{"file_type": "video/mp4", "width": 720, "height": 1280,
                             "link": "https://videos.pexels.com/video-files/1/1-720x1280.mp4"}],
        }]}
        session.get.return_value = response
        stock = StockAggregator(session=session, pixabay_key="", pexels_key="key", unsplash_key="")
        found = stock._search_pexels("walking", "video")
        self.assertEqual(session.get.call_args.kwargs["params"]["orientation"], "portrait")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].orientation, "portrait")
        self.assertEqual((found[0].width, found[0].height), (720, 1280))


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
