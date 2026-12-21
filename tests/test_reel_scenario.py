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
from reel_scenario import SCHEMA, edit_plan, scene_search
from stock_media import StockCandidate


def scenario():
    def scene(query, seconds):
        return {"cue": "Волна на закате", "query": query, "fallback_query": "ocean sunset",
                "people": False, "seconds_hint": seconds, "exclude": [],
                "subject": "sea", "subject_synonym": "wave", "context": "", "context_synonym": ""}

    return {"concept": "Вечер у моря", "visual_title": "Последний луч",
            "visual_subtitle": "", "brand_connection": "",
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

    def test_new_scenario_receives_persistent_owner_feedback(self):
        classify_prompt("Собери рилс про реку. Без титров.", self.router)
        task = self.router.complete.call_args.args[2]
        self.assertIn("Без титров.", task)
        self.assertIn("visual_grounding", task)
        self.assertIn("не заменяя текущий бриф", task)

    def test_api_receives_strict_schema_only_for_scenario(self):
        client = ModelRouter(openai_key="test", deepseek_key="", gemini_key="", session=Mock())
        client.session.post.return_value.status_code = 200
        client.session.post.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps(scenario())}}]}
        classify_prompt("Рилс про море, волны, закат", client)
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
        with self.assertRaisesRegex(RuntimeError, "сценарий"):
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

    def test_ambiguous_text_uses_owner_router_regardless_of_punctuation(self):
        for text in ("Горы вечер романтика", "Горы, вечер, романтика", "Спасибо, всё, хорошо"):
            self.router.complete.reset_mock()
            self.router.complete.return_value.text = '{"kind":"text"}'
            self.assertEqual(classify_prompt(text, self.router)["kind"], "text")
            self.router.complete.assert_called_once()
        self.router.complete.side_effect = [Mock(text='{"kind":"video"}'), Mock(text=json.dumps(scenario()))]
        self.assertEqual(len(classify_prompt("Горы, вечер, романтика", self.router)["scenes"]), 3)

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

    def test_individual_queries_and_weights_for_each_requested_shot(self):
        for count in range(2, 9):
            with self.subTest(count=count):
                data = scenario()
                if count == 2:
                    del data["bridging"]
                for i in range(2, count - 1):
                    data[f"bridging_{i}"] = dict(data["bridging"], query="sea detail " + chr(96+i))
                self.router.complete.return_value.text = json.dumps(data)
                shots = classify_prompt(f"Рилс про море, {count} планов", self.router)["scenes"]
                schema = self.router.complete.call_args.kwargs["response_schema"]
                self.assertEqual(set(schema["required"]), set(data))
                self.assertEqual(len(edit_plan(shots)), count)
                self.assertEqual((shots[0]["role"], shots[-1]["role"]), ("opening", "ending"))
                self.assertEqual(len(set(scene_search(shots, 0, [])[0])), count)
                self.assertEqual(len({s["role"] for s in shots}), count)
                missing, _ = scene_search(shots, 1, [s["role"] for s in shots if s != shots[-2]])
                self.assertEqual(len(missing), 1)

    def test_incomplete_plan_and_out_of_range_count(self):
        with self.assertRaisesRegex(RuntimeError, "сценарий"):
            classify_prompt("Рилс про море, 4 плана", self.router)
        self.router.complete.reset_mock()
        for count in (0, 1, 9):
            with self.assertRaisesRegex(RuntimeError, "2–8"):
                classify_prompt(f"Рилс про море, {count} планов", self.router)
        self.router.complete.assert_not_called()

    def test_required_subject_and_context_cannot_replace_each_other(self):
        data = scenario()
        data["opening"].update(query="couple hands beach", subject="couple", subject_synonym="lovers",
                               context="beach", context_synonym="shore", people=True, fallback_query="hands walking")
        self.router.complete.return_value.text = json.dumps(data)
        shots = classify_prompt("Рилс про пару на пляже", self.router)["scenes"]
        for title in ("Empty beach", "Hands typing on a laptop", "Couple in a kitchen", "Couple walking in a park"):
            candidate = clip("opening", title)
            candidate.tags = "couple hands beach lovers"
            self.assertFalse(matches_scene(candidate, shots[0], retry=True))
        for title in ("Couple walking on the beach", "Two lovers on the shore"):
            self.assertTrue(matches_scene(clip("opening", title), shots[0]))
        retry, _ = scene_search(shots, 1, ["bridging", "ending"])
        self.assertIn("couple", retry[0])
        self.assertIn("beach", retry[0])

    def test_unrequested_setting_does_not_block_results(self):
        data = scenario()
        data.update(setting_source="winter", setting=["winter", "snow"])
        self.router.complete.return_value.text = json.dumps(data)
        self.assertFalse(classify_prompt("Рилс о море", self.router)["scenes"][0]["setting"])

    def test_retry_keeps_shared_location_without_repeating_original_query(self):
        shots = classify_prompt("Рилс про море на закате", self.router)["scenes"]
        for shot, query in zip(shots, ("couple holding hands beach", "couple walking beach", "footprints beach")):
            shot.update(query=query, subjects=["couple"], context=["beach"], fallback_query="holding hands")
        queries, scenes = scene_search(shots, 1, ["bridging", "ending"])
        self.assertIn("couple", queries[0])
        self.assertIn("beach", queries[0])
        self.assertEqual(scenes[queries[0]]["role"], "opening")

    def test_search_tries_an_unused_synonym_for_the_missing_scene(self):
        shots = classify_prompt("Рилс про море на закате", self.router)["scenes"]
        shots[-1]["subjects"] = ["sea", "wave", "ocean"]
        queries, _ = scene_search(shots, 1, ["opening", "bridging"])
        self.assertEqual(queries, ["ocean sunset"])
        queries, _ = scene_search(shots, 2, ["opening", "bridging"], {"ocean sunset", "sea sunset"})
        self.assertEqual(queries, ["wave sunset"])

    def test_last_search_can_drop_details_without_loosening_the_filter(self):
        shots = classify_prompt("Рилс про море на закате", self.router)["scenes"]
        shots[-1].update(query="sea coast sunset", fallback_query="sea coast",
                         subjects=["sea"], context=["coast"])
        queries, scenes = scene_search(shots, 2, ["opening", "bridging"], {"sea coast"})
        self.assertEqual(queries, ["sea"])
        self.assertFalse(matches_scene(clip("ending", "Sea sunset"), scenes["sea"], retry=True))
        self.assertTrue(matches_scene(clip("ending", "Sea coast sunset"), scenes["sea"], retry=True))

    @patch("licensed_media.download_stock_file")
    @patch("licensed_media._cache_api")
    def test_downloads_follow_scenes_and_skip_used_sources(self, search, download):
        data = scenario()
        data["bridging_2"] = dict(data["bridging"], query="sea sunset sailboat")
        self.router.complete.return_value.text = json.dumps(data)
        route = classify_prompt("Видео про море и закат, 4 плана", self.router)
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
            download.side_effect = [(Path(work, str(i)), str(i), 100) for i in range(4)]
            clips, _ = acquire_verified(stock, queries, "video", work, Mock(), scenes=scenes)
        self.assertEqual([c.scene_role for c in clips], ["opening", "bridging", "bridging_2", "ending"])
        self.assertEqual(download.call_count, 4)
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

    def test_pixabay_prioritizes_main_tags_over_incidental_mentions(self):
        waves = clip("bridging", "beach, pebble, sea, wave, sunset, couple, walking, backlight")
        couple = clip("bridging", "couple, beach, ocean, palm, wave, walking")
        waves.provider = couple.provider = "pixabay"
        found = rank_video_candidates([waves, couple], "couple walking beach back view waves", scene=True)
        self.assertIs(found[0], couple)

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
        for text in ("Горы вечер романтика", "Горы, вечер, романтика", "Спасибо, всё, хорошо"):
            self.assertEqual(requested_kind(text), "text")
        self.assertEqual(requested_kind("Горы, вечер, романтика видео"), "video")
        self.assertEqual(requested_kind("Напиши пост про море, волны, закат"), "text")
        brief = parse_short_reel_brief("Рилс: горы. Титр: Вершина", generate_copy=True)
        self.assertEqual(brief.title, "Вершина")
        self.assertEqual(brief.caption, "")
        self.assertNotIn("спешишь", brief.prompt)
        title_only = parse_short_reel_brief("Рилс: Титр: Вершина", generate_copy=True)
        self.assertNotIn("спешка", title_only.prompt)
