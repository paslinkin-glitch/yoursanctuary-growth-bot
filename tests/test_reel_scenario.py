"""Регрессии поиска и монтажа по сценам владельца."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent_execution import requested_kind
from agent_runner import classify_prompt, compact_media_caption
from ai_client import ModelRouter, TokenBudgetExceeded
from licensed_media import acquire_verified, matches_scene, rank_video_candidates
from manual_media_preview import _rank_reels
from media_pipeline import reel_timeline
from reel_brief import parse_short_reel_brief
from operator_contract import photo_no_text_exception
from reel_scenario import SCHEMA, edit_plan, scene_search, shot_scenes
from stock_media import StockCandidate


def scenario():
    def scene(query, seconds):
        return {"cue": "Волна на закате", "query": query, "fallback_query": "ocean sunset",
                "people": False, "seconds_hint": seconds, "exclude": []}

    return {"concept": "Вечер у моря", "visual_title": "Последний луч",
            "visual_subtitle": "", "brand_connection": "", "subjects": ["sea", "wave"],
            "setting_source": "закат", "setting": ["sunset", "dusk"],
            "ending": scene("sea sunset horizon", 5),
            "opening": scene("waves sunset", 3),
            "bridging": scene("sea foam sunset", 2)}


def clip(role, title="Waves at sunset"):
    return StockCandidate("coverr", "video", title, "", "", "", "author",
                          duration=9, scene_role=role, sha256=role)


class ReelScenarioTests(unittest.TestCase):
    def setUp(self):
        self.router = Mock(has_text_model=True)
        self.router.complete.return_value.text = json.dumps(scenario())

    def test_order_does_not_depend_on_json_order_or_card(self):
        route = classify_prompt("Сделай рилс про море и закат, вертикальное видео", self.router)
        self.router.complete.assert_called_once()
        self.assertIs(self.router.complete.call_args.kwargs["response_schema"], SCHEMA)
        self.assertNotIn("template_id", route)
        self.assertEqual(route["stock_queries"], ["waves sunset", "sea foam sunset", "sea sunset horizon"])
        shots = route["scenes"]
        self.assertEqual(scene_search(shots, 0, [])[0], route["stock_queries"])
        timeline = reel_timeline([("clip", 7)] * 3, 10, edit_plan(shots))
        self.assertEqual([row["frames"] for row in timeline], [90, 60, 150])

    def test_api_receives_strict_schema_only_for_scenario(self):
        client = ModelRouter(openai_key="test", deepseek_key="", gemini_key="", session=Mock())
        client.session.post.return_value.status_code = 200
        client.session.post.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps(scenario())}}]}
        classify_prompt("море, волны, закат", client)
        fmt = client.session.post.call_args.kwargs["json"]["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertTrue(fmt["json_schema"]["strict"])
        self.assertEqual(fmt["json_schema"]["schema"], SCHEMA)
        client.complete("route", "Тест", "Текст", response_json=True)
        self.assertEqual(client.session.post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})

    def test_repair_once_without_unrelated_fallback(self):
        bad = scenario()
        bad["opening"]["query"] = " SEA  FOAM SUNSET "
        self.router.complete.return_value.text = json.dumps(bad)
        with self.assertRaisesRegex(RuntimeError, "три разные сцены"):
            classify_prompt("Рилс про море", self.router)
        self.assertEqual(self.router.complete.call_count, 2)
        self.router.complete.side_effect = [Mock(text="{}"), Mock(text=json.dumps(scenario()))]
        self.assertEqual(classify_prompt("Рилс про море", self.router)["kind"], "video")

    def test_action_and_place_fit_without_merging_words(self):
        data = scenario()
        data["opening"]["query"] = "couple holding hands on beach"
        data["bridging"]["query"] = "close up hands on beach"
        self.router.complete.return_value.text = json.dumps(data)
        result = classify_prompt("Рилс про пару на берегу", self.router)
        self.assertEqual(result["stock_queries"][0], "couple holding hands on beach")
        self.assertEqual(result["stock_queries"][1], "hands on beach")

    def test_budget_error_is_not_retried(self):
        self.router.complete.side_effect = TokenBudgetExceeded("limit")
        with self.assertRaises(TokenBudgetExceeded):
            classify_prompt("Собери рилс", self.router)
        self.router.complete.assert_called_once()

    def test_role_binding_and_missing_scene(self):
        shots = classify_prompt("Видео про море", self.router)["scenes"]
        clips = [clip("ending"), clip("opening"), clip("bridging")]
        with tempfile.TemporaryDirectory() as work:
            ordered, _ = next(_rank_reels(clips, shots, 10, Path(work), "море"))
            self.assertEqual([c.scene_role for c in ordered], ["opening", "bridging", "ending"])
            clips[0].scene_role = "opening"
            self.assertFalse(list(_rank_reels(clips, shots, 10, Path(work), "море")))
        queries, scenes = scene_search(shots, 1, ["opening", "bridging"])
        self.assertEqual(len(queries), 1)
        self.assertEqual(scenes[queries[0]]["role"], "ending")
        for count in range(2, 9):
            expanded = shot_scenes(shots, count)
            self.assertEqual(len(edit_plan(expanded)), count)
            self.assertEqual((expanded[0]["role"], expanded[-1]["role"]), ("opening", "ending"))

    def test_retry_keeps_shared_location_without_repeating_original_query(self):
        shots = classify_prompt("Рилс про море на закате", self.router)["scenes"]
        for shot, query in zip(shots, ("couple holding hands beach", "couple walking beach", "footprints beach")):
            shot.update(query=query, subjects=["couple", "beach", "hands"], fallback_query="holding hands")
        queries, scenes = scene_search(shots, 1, ["bridging", "ending"])
        self.assertEqual(queries, ["holding hands beach"])
        self.assertEqual(scenes[queries[0]]["role"], "opening")

    def test_search_tries_an_unused_synonym_for_the_missing_scene(self):
        shots = classify_prompt("Рилс про море на закате", self.router)["scenes"]
        queries, _ = scene_search(shots, 1, ["opening", "bridging"])
        self.assertEqual(queries, ["ocean sunset"])
        queries, _ = scene_search(shots, 2, ["opening", "bridging"], {"ocean sunset", "sea sunset"})
        self.assertEqual(queries, ["wave sunset"])

    @patch("licensed_media.download_stock_file")
    @patch("licensed_media._cache_api")
    def test_downloads_follow_scenes_and_skip_used_sources(self, search, download):
        route = classify_prompt("Видео про море и закат", self.router)
        queries, scenes = scene_search(route["scenes"], 0, [])
        used = "https://coverr.co/videos/used"
        stock = Mock(used_urls={used}, used_hashes=set())

        def results(stock, provider, query, kind):
            if provider != "coverr":
                return [], False
            def source(url, title):
                return StockCandidate(provider, kind, title, url, "https://cdn.coverr.co/movie.mp4",
                                      "Free", "Coverr", duration=8, origin_verified=True)
            return [source(used, "Sea waves at sunset"), source(used + "-bad", "Waves at night"),
                    source(used + "-" + scenes[query]["role"], "Sea at dusk")], False

        search.side_effect = results
        with tempfile.TemporaryDirectory() as work:
            download.side_effect = [(Path(work, str(i)), str(i), 100) for i in range(3)]
            clips, _ = acquire_verified(stock, queries, "video", work, Mock(), scenes=scenes)
        self.assertEqual([c.scene_role for c in clips], ["opening", "bridging", "ending"])
        self.assertEqual(download.call_count, 3)
        self.assertTrue(all(c.page_url.endswith(c.scene_role) for c in clips))

    def test_shared_negation_applies_to_titles_not_caption(self):
        for text in ("Без людей и титров", "Без музыки, людей и надписей", "без звука или текста"):
            self.assertTrue(photo_no_text_exception(text))
        for text in ("Без людей и с титрами", "Без звука, титр «Вечер»", "Без людей и текста в подписи"):
            self.assertFalse(photo_no_text_exception(text))

    @patch("licensed_media.download_stock_file")
    @patch("licensed_media._cache_api")
    def test_two_replacements_from_one_page_only(self, search, download):
        scene = classify_prompt("Рилс про море на закате", self.router)["scenes"][-1]
        stock = Mock(used_urls=set(), used_hashes=set(), pexels_key="", pixabay_key="key")
        search.return_value = ([StockCandidate("pixabay", "video", "Sea sunset", f"https://pixabay.com/videos/{i}",
                                               f"https://cdn.pixabay.com/{i}.mp4", "Free", "Author",
                                               duration=9, origin_verified=True) for i in range(4)], False)
        with tempfile.TemporaryDirectory() as work:
            download.side_effect = [(Path(work, str(i)), str(i), 100) for i in range(2)]
            clips, _ = acquire_verified(stock, ["sea sunset"], "video", work, Mock(), search_round=1,
                                        scenes={"sea sunset": scene}, compare=True)
        self.assertEqual([c.scene_role for c in clips], ["ending", "ending"])
        self.assertEqual(download.call_count, 2)
        search.assert_called_once()

    def test_exact_action_beats_scattered_words(self):
        sugar = clip("bridging", "Pouring sugar in a cup of coffee")
        coffee = clip("bridging", "Pouring coffee into a cup")
        found = rank_video_candidates([sugar, coffee], "pouring coffee cup", scene=True)
        self.assertIs(found[0], coffee)

    def test_same_series_preferred_for_related_shots(self):
        other = clip("ending", "Couple walking beach")
        same = clip("ending", "Couple walking")
        same.series_id = "first"
        found = rank_video_candidates([other, same], "couple walking beach", scene=True, series_id="first")
        self.assertIs(found[0], same)

    def test_real_title_required(self):
        opening = classify_prompt("Рилс про море и закат", self.router)["scenes"][0]
        for title in ("Young man by the sea at sunset", "Car in rain", "Seagulls flying",
                      "Ocean waves at night", "Tree reflection in the water at dusk"):
            candidate = clip("opening", title)
            candidate.tags = "waves sunset"
            self.assertFalse(matches_scene(candidate, opening))
        self.assertFalse(matches_scene(clip("opening", "Sea at noon"), opening))
        self.assertTrue(matches_scene(clip("opening"), opening))
        beach = clip("opening", "Beach at sunset")
        beach.tags = "waves wave"
        self.assertFalse(matches_scene(beach, opening, retry=True))
        beach.tags = "sea waves"
        self.assertTrue(matches_scene(beach, opening, retry=True))
        beach.title = "Beach at night"
        self.assertFalse(matches_scene(beach, opening, retry=True))
        candidate = clip("opening", "Waves")
        candidate.description = "Slow waves reaching the shore at dusk"
        self.assertTrue(matches_scene(candidate, opening))
        candidate.description = "A photographer shooting waves at sunset"
        self.assertFalse(matches_scene(candidate, opening))

    def test_only_requested_light_is_mandatory_and_finished_action_can_be_excluded(self):
        data = scenario()
        data["ending"]["exclude"] = ["sea", "sailing"]
        self.router.complete.return_value.text = json.dumps(data)
        ending = classify_prompt("Рилс про море", self.router)["scenes"][-1]
        self.assertEqual(ending["setting"], [])
        self.assertTrue(matches_scene(clip("ending", "Sea at noon"), ending))
        self.assertFalse(matches_scene(clip("ending", "Sailing at sea"), ending))
        ending["exclude"] = ["pouring"]
        self.assertFalse(matches_scene(clip("ending", "Water poured into the sea"), ending))

    def test_short_topic_and_explicit_copy(self):
        self.assertEqual(compact_media_caption("CAPTION_BEGIN  \nМоре.\n CAPTION_END"), "Море.")
        self.assertEqual(compact_media_caption("Море."), "Море.")
        self.assertEqual(requested_kind("море, волны, закат"), "video")
        self.assertEqual(requested_kind("Напиши пост про море, волны, закат"), "text")
        brief = parse_short_reel_brief("Рилс: горы. Титр: Вершина", generate_copy=True)
        self.assertEqual(brief.title, "Вершина")
        self.assertEqual(brief.caption, "")
        self.assertNotIn("спешишь", brief.prompt)
        title_only = parse_short_reel_brief("Рилс: Титр: Вершина", generate_copy=True)
        self.assertNotIn("спешка", title_only.prompt)
