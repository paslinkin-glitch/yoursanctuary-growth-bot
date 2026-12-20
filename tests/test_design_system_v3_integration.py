"""Offline checks for advisory MDS 3.0 Reels and photo templates.

No network, Telegram, queue, production runner or external reviewer is used.
Real project photographs are rendered locally; video checks use local FFmpeg
fixtures only.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

import design_reference as dr
import media_pipeline as mp
import media_production as prod
from cloud_visual_qa import exact_hash, image_uri
from stock_media import StockCandidate

ROOT = Path(__file__).resolve().parent.parent
SAFE_LAYOUTS = {"upper_left", "upper_right", "upper_center", "middle_left", "center", "lower_left", "lower_right"}


def _photo_candidate(path, index):
    return StockCandidate(
        "pexels", "photo", "Fixture", f"https://www.pexels.com/photo/fixture-{index}/",
        f"https://images.pexels.com/fixture-{index}.jpg", "Pexels", "Fixture Author",
        local_path=str(path), sha256=exact_hash(path),
    )


def _video_candidate(path, index):
    return StockCandidate(
        "pexels", "video", "Fixture clip", f"https://www.pexels.com/video/fixture-{index}/",
        f"https://videos.pexels.com/fixture-{index}.mp4", "Pexels", "Fixture Author",
        width=1080, height=1920, duration=6.0, local_path=str(path), sha256=exact_hash(path),
        orientation="portrait", origin_verified=True,
    )


def _photo_plan():
    return {
        "passed": True, "same_artistic_language": True, "no_duplicate_story_or_scene": True,
        "selected_source_ids": ["A"], "crop_anchor": "center", "color_grade": "neutral",
        "feasible_plan": "Visible quiet foreground with a protected subject; vertical crop keeps it.",
        "catalog_comparison": "Different event and composition from the recorded history.",
    }


class CatalogueTests(unittest.TestCase):
    def test_reel_selection_reads_index_and_only_the_selected_card(self):
        opened = []
        original = dr._read_json

        def read(path):
            opened.append(Path(path))
            return original(path)

        with patch.object(dr, "_read_json", side_effect=read):
            card = dr.select_reel_template("organic", "Убежище от дождя у окна. Титр: Вид за стеклом", archive_only=True)
        self.assertIsNotNone(card)
        self.assertEqual(card["mode"], "organic")
        self.assertTrue(card["advisory_only"])
        cards = [path for path in opened if path.parent.name == "cards"]
        self.assertEqual([path.stem for path in cards], [card["id"]])
        self.assertEqual(card["style"]["profile"], "literary")

    def test_image_selection_respects_mode_and_event(self):
        organic = dr.select_image_template("organic", "Фото после дождя: лужа и отражение дома")
        ad = dr.select_image_template("ad", "Рекламное фото: телефон лежит дисплеем вниз на столе, полоса света к окну")
        self.assertEqual((organic["id"], organic["mode"]), ("P02", "organic"))
        self.assertEqual((ad["id"], ad["mode"]), ("P10", "ad"))
        self.assertEqual(ad["brand_line"], "Твое пространство")

    def test_missing_catalogue_keeps_the_standard_flow(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            self.assertIsNone(dr.select_reel_template("organic", "Убежище у окна", base=base, archive_only=True))
            self.assertIsNone(dr.select_image_template("organic", "Фото после дождя", base=base))
        self.assertEqual(dr.prompt_reference(None, "video"), "")
        self.assertEqual(dr.queries_for_missing_roles(None, ["hook", "transition"]), [])

    def test_archived_template_queries_do_not_reach_production(self):
        template = {"beats": [
            {"role": "opening", "query": "opening query"},
            {"role": "bridge", "query": "bridge query"},
            {"role": "ending", "query": "ending query"},
        ]}
        self.assertEqual(dr.queries_for_missing_roles(template, ["transition"]), ["bridge query"])
        self.assertEqual(dr.queries_for_missing_roles(template, ["hook", "resolution"]),
                         ["opening query", "ending query"])
        inspections = {
            0: {"usable": True, "real_camera": True, "third_party_rights_risk": False, "roles": ["hook"]},
            1: {"usable": True, "real_camera": True, "third_party_rights_risk": False, "roles": ["resolution"]},
        }
        queries = prod.next_video_queries(["owner query"], 1, inspections, template=template)
        self.assertNotIn("bridge query", queries)
        self.assertNotIn("opening query", queries)
        self.assertNotIn("ending query", queries)
        present = {
            0: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                "roles": ["hook", "transition", "resolution"]},
        }
        self.assertNotIn("bridge query", prod.next_video_queries(["owner query"], 1, present, template=template))

    def test_new_reels_selector_blocks_even_explicit_card(self):
        self.assertIsNone(dr.select_reel_template("organic", "Убежище от дождя у окна"))
        self.assertIsNone(dr.select_reel_template("ad", "Короткое поручение", template_id="R01"))

    def test_explicit_archive_lookup_overrides_lexical_selection(self):
        explicit = dr.select_reel_template("ad", "Короткое поручение без совпадений", template_id="R01", archive_only=True)
        self.assertEqual(explicit["id"], "R01")
        self.assertEqual(explicit["mode"], "organic")
        fallback = dr.select_reel_template("ad", "До следующего звонка, рабочая пауза", template_id="R99", archive_only=True)
        self.assertIsNotNone(fallback)
        self.assertNotEqual(fallback["id"], "R99")

    def test_prompt_reference_does_not_carry_example_titles_or_brand_line(self):
        reel = dr.select_reel_template("organic", "Убежище от дождя у окна", archive_only=True)
        reel_prompt = dr.prompt_reference(reel, "video")
        self.assertIn("Справочная карта", reel_prompt)
        self.assertNotIn(reel["title_hint"], reel_prompt)
        image = dr.select_image_template("ad", "Рекламное фото: телефон на столе, свет к окну")
        image_prompt = dr.prompt_reference(image, "image")
        self.assertIn("Справочная карта", image_prompt)
        self.assertNotIn(image["title"], image_prompt)
        self.assertNotIn(image["brand_line"], image_prompt)


class ReelIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.card = dr.select_reel_template("organic", "Убежище от дождя у окна", archive_only=True)
        self.assertIsNotNone(self.card)

    def test_plan_keeps_cuts_and_example_independence_after_inspection(self):
        class Review:
            def __init__(self):
                self.prompts = []

            def request(self, prompt, images):
                self.prompts.append(prompt)
                return {
                    "decision": "accept", "sequence_id": "S1",
                    "concept": "Капля на стекле открывает двор после дождя; тихий самостоятельный финал.",
                    "brand_connection": "Пауза у окна отсылает к спокойствию в приложении, без показа экрана.",
                    "feasible_plan": "Крупный план капли движется к открытому светлому берегу после дождя.",
                    "catalog_comparison": "Новое событие: после дождя у окна, а не прежняя комната.",
                    "same_artistic_language": True, "no_duplicate_story_or_scene": True,
                    "causality_links": [{"link": "Движение капли ведёт к открытию вида на двор.", "strength": "strong"}],
                }, {"reviewer_ref": "fixture"}

        reviewer = Review()
        by = {
            0: {"roles": ["hook"], "observation": "Капля на стекле, в центре резкий рисунок воды."},
            1: {"roles": ["resolution"], "observation": "Двор после дождя, зелень и туман, устойчивый свет."},
        }
        result, _, selected = prod.choose_video_plan(
            reviewer, [], by, [0, 1], [(0, 1)], ["frame-A", "frame-B"],
            "Убежище от дождя у окна. Владелец явно просит окно.",
            "history", "reference", "organic", advisory_template=self.card,
        )
        self.assertEqual(selected, [0, 1])
        self.assertEqual(result["edit_plan"],
                         [{"id": "A", "weight": 3, "start_fraction": 0},
                          {"id": "B", "weight": 7, "start_fraction": .25}])
        self.assertNotIn("advisory_template", result)
        self.assertIn("Владелец явно просит окно", reviewer.prompts[0])
        self.assertNotIn("Справочная карта MDS 3.0", reviewer.prompts[0])
        self.assertEqual(len(result["edit_plan"]), 2)

    def test_planner_prompt_fits_visual_worker_limit(self):
        by = {
            index: {"observation": "Длинное видимое наблюдение " * 80,
                    "roles": ["hook", "transition", "resolution"]}
            for index in range(6)
        }
        selectable = list(range(6))
        feasible = [(0, 5), (0, 1, 5), (0, 2, 5), (0, 3, 5), (0, 4, 5)]
        uri = image_uri(Image.new("RGB", (16, 16), (40, 40, 40)), (16, 16))
        images = [uri] * 6
        task = "Обязательное поручение владельца: " + ("Длинный бриф " * 300)
        history = "H" * 5000
        ref = "R" * 5000
        card = dr.select_reel_template("ad", "До следующего звонка, рабочая пауза", archive_only=True)

        class Capture:
            def request(self, prompt, images):
                self.prompt = prompt
                raise RuntimeError("STOP")

        reviewer = Capture()
        with self.assertRaisesRegex(RuntimeError, "STOP"):
            prod.choose_video_plan(
                reviewer, [], by, selectable, feasible, images, task, history, ref, "ad",
                plan_title="Тихий вечер", plan_subtitle="Длинный подзаголовок " * 50,
                plan_brand="Твое пространство", planning_feedback="Длинный отзыв " * 200,
                advisory_template=card,
            )
        self.assertLessEqual(len(reviewer.prompt), 13900)
        self.assertNotIn("Справочная карта MDS 3.0", reviewer.prompt)
        self.assertIn("Длинный бриф", reviewer.prompt)

    def test_incomplete_plan_retry_keeps_same_packet_without_card(self):
        class Review:
            def __init__(self):
                self.calls = []

            def request(self, prompt, images):
                self.calls.append((prompt, list(images)))
                return {"decision": "unknown", "reason": "No complete answer."}, {"reviewer_ref": "fixture"}

        reviewer = Review()
        by = {0: {"roles": ["hook"], "observation": "Капля на стекле."},
              1: {"roles": ["resolution"], "observation": "Туманный берег."}}
        with self.assertRaisesRegex(prod.ReviewServiceUnavailable, "сценарный допуск"):
            prod.choose_video_plan(reviewer, [], by, [0, 1], [(0, 1)], ["frame-A", "frame-B"],
                                   "Убежище от дождя у окна", "history", "reference", "organic",
                                   advisory_template=self.card)
        self.assertEqual(len(reviewer.calls), 2)
        self.assertEqual(reviewer.calls[0][1], reviewer.calls[1][1])
        self.assertNotIn("Справочная карта MDS 3.0", reviewer.calls[0][0])
        self.assertNotIn("Справочная карта MDS 3.0", reviewer.calls[1][0])

    def test_art_reviewer_and_preview_ignore_archived_card(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            board = work / "board.png"
            title = work / "title.png"
            Image.new("RGB", (600, 900), "blue").save(board)
            Image.new("RGB", (540, 960), "green").save(title)
            pre = {
                "concept": "Видимое событие после осмотра.", "brand_connection": "Связь с паузой.",
                "feasible_plan": "Два плана со связующим движением.", "catalog_comparison": "Другая сцена.",
                "edit_plan": [{"weight": 3, "start_fraction": 0}, {"weight": 7, "start_fraction": .5}],
                "causality_links": [{"link": "Движение продолжается.", "strength": "strong"}],
                "advisory_template": self.card,
            }
            candidates = [SimpleNamespace(local_path=str(work / "a")), SimpleNamespace(local_path=str(work / "b"))]
            seen = {}

            def preview(clip_paths, plan, out_dir, **kwargs):
                seen["title"] = kwargs["title"]
                seen["style"] = {k: kwargs.get(k) for k in ("title_profile", "color_look", "text_position", "text_ink")}
                return {"storyboard": str(board), "title": str(title)}

            def final(reviewer, prompt, images, *args, **kwargs):
                seen["prompt"] = prompt
                return {"decision_stage": "plan"}, {"reviewer_ref": "fixture"}, 8.0

            with patch.object(prod, "reel_plan_preview", side_effect=preview), \
                    patch.object(prod, "final_reel_review", side_effect=final):
                art, evidence = prod.review_reel_plan_art(
                    object(), pre, candidates, [0, 1], work, "brief", "caption",
                    "history", "reference", "Владелецский титр", "", "",
                )
            self.assertEqual(art["decision_stage"], "plan")
            self.assertTrue(evidence["plan_sha256"])
            self.assertEqual(seen["title"], "Владелецский титр")
            self.assertIsNone(seen["style"]["title_profile"])
            self.assertIsNone(seen["style"]["color_look"])
            self.assertIsNone(seen["style"]["text_position"])
            self.assertIsNone(seen["style"]["text_ink"])
            self.assertNotIn(self.card["title_hint"], seen["prompt"])
            self.assertNotIn("advisory_template", seen["prompt"])

    def test_four_profiles_and_both_inks_keep_the_safe_area(self):
        samples = []
        for tone in (240, 200, 80, 30):
            frame = Image.new("L", (90, 160), tone)
            draw = ImageDraw.Draw(frame)
            draw.rectangle((0, 30, 90, 60), fill=255 - tone)
            samples.append(frame)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for profile in ("quiet", "direct", "literary", "diary"):
                for ink in ("light", "dark"):
                    with self.subTest(profile=profile, ink=ink):
                        path = mp._render_title_overlay_png(
                            root / f"{profile}-{ink}.png", "Свет у порога",
                            "Тихое утро", "Твое пространство",
                            samples=samples, title_profile=profile, text_ink=ink,
                        )
                        with Image.open(path) as overlay:
                            bbox = overlay.getchannel("A").point(lambda a: 255 if a > 160 else 0).getbbox()
                        self.assertTrue(bbox)
                        self.assertTrue(92 <= bbox[0] < bbox[2] <= 910)
                        self.assertTrue(270 <= bbox[1] < bbox[3] <= 1520)

    def test_long_owner_title_falls_back_without_truncation(self):
        samples = [Image.new("L", (90, 160), 230), Image.new("L", (90, 160), 45)]
        with tempfile.TemporaryDirectory() as td:
            path = mp._render_title_overlay_png(
                Path(td) / "long.png", "Вечер медленно опускается на тихую воду",
                brand_line="", samples=samples, title_profile="literary", text_ink="light",
            )
            with Image.open(path) as overlay:
                bbox = overlay.getchannel("A").point(lambda a: 255 if a > 160 else 0).getbbox()
            self.assertTrue(92 <= bbox[0] < bbox[2] <= 910 and 270 <= bbox[1] < bbox[3] <= 1520)

    def test_rights_risk_clip_is_not_offered_for_the_template_plan(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            candidates = []
            for index in range(3):
                path = work / f"clip{index}.bin"
                path.write_bytes(f"fixture-{index}".encode())
                candidates.append(_video_candidate(path, index))
            cached = {
                0: {"usable": True, "real_camera": True, "third_party_rights_risk": True,
                    "roles": ["hook"], "source_sha256": candidates[0].sha256,
                    "observation": "RISK_MARKER clip must never be offered."},
                1: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                    "roles": ["hook"], "source_sha256": candidates[1].sha256,
                    "observation": "Safe hook with visible rain on glass."},
                2: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                    "roles": ["resolution"], "source_sha256": candidates[2].sha256,
                    "observation": "Safe resolution with an open view after rain."},
            }

            class Reviewer:
                def request(self, prompt, images):
                    self.prompt = prompt
                    return {
                        "decision": "accept", "sequence_id": "S1",
                        "concept": "Дождь за стеклом открывает тихий вид после дождя.",
                        "brand_connection": "Пауза у окна передаёт спокойствие приложения.",
                        "feasible_plan": "Капля на стекле, затем светлый двор после дождя.",
                        "catalog_comparison": "Новая сцена дождливого двора, не повторение истории.",
                        "same_artistic_language": True, "no_duplicate_story_or_scene": True,
                        "causality_links": [{"link": "Движение воды ведёт к открытию вида.", "strength": "strong"}],
                    }, {"reviewer_ref": "fixture"}

            reviewer = Reviewer()
            with patch.object(prod, "source_view", return_value="fixture-packet"):
                _, _, _, _, selected = prod.preflight(
                    reviewer, candidates, "Reels: убежище от дождя у окна", "history", "reference",
                    work, "video", "organic", cached_inspections=cached,
                )
        self.assertEqual(selected, [1, 2])
        self.assertNotIn("RISK_MARKER", reviewer.prompt)

    def test_explicit_archived_template_does_not_reach_preflight(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            candidates = []
            for index in range(2):
                path = work / f"clip{index}.bin"
                path.write_bytes(f"fixture-{index}".encode())
                candidates.append(_video_candidate(path, index))
            cached = {
                0: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                    "roles": ["hook"], "source_sha256": candidates[0].sha256,
                    "observation": "Видимая капля на стекле."},
                1: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                    "roles": ["resolution"], "source_sha256": candidates[1].sha256,
                    "observation": "Видимый двор после дождя."},
            }

            class Reviewer:
                def request(self, prompt, images):
                    return {
                        "decision": "accept", "sequence_id": "S1",
                        "concept": "Капля на стекле открывает двор после дождя.",
                        "brand_connection": "Пауза у окна передаёт спокойствие приложения.",
                        "feasible_plan": "Капля на стекле, затем светлый двор.",
                        "catalog_comparison": "Новая сцена дождливого двора.",
                        "same_artistic_language": True, "no_duplicate_story_or_scene": True,
                        "causality_links": [{"link": "Движение воды ведёт к открытию вида.", "strength": "strong"}],
                    }, {"reviewer_ref": "fixture"}

            with patch.object(prod, "source_view", return_value="fixture-packet"):
                review, _, _, _, selected = prod.preflight(
                    Reviewer(), candidates, "Убежище от дождя у окна", "history", "reference",
                    work, "video", "organic", cached_inspections=cached, template_id="R11",
                )
        self.assertEqual(selected, [0, 1])
        self.assertNotIn("advisory_template", review)

    def test_look_selection_and_original_skip_grade(self):
        self.assertEqual(mp._reel_look("original"), (None, "original"))
        self.assertEqual(mp._reel_look("mist")[0], (1.02, 0.95, 0.006))
        self.assertEqual(mp._reel_look("unknown")[0], tuple(mp.REEL["grade"]))
        self.assertEqual(mp._reel_look(None)[0], tuple(mp.REEL["grade"]))

    def test_build_reel_with_profile_look_and_safe_title(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            clips = []
            for index, color in enumerate(("0x405060", "0x706050")):
                clip = work / f"clip{index}.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                                f"color=c={color}:s=270x480:r=30:d=6", "-an", "-c:v", "libx264", str(clip)], check=True)
                clips.append(clip)
            output = work / "out.mp4"
            meta = mp.build_video_reel(
                clips, output, work / "edit", title="Вид за стеклом", subtitle="Тихий дождь",
                brand_line="Твое пространство", total_seconds=8, title_profile="literary",
                color_look="original", text_position=62, text_ink="light",
            )
            self.assertEqual(meta["width"], 1080)
            self.assertEqual(meta["height"], 1920)
            self.assertEqual(meta["style_recipe"]["look"], "original")
            self.assertIsNone(meta["style_recipe"]["grade"])
            self.assertEqual(meta["style_recipe"]["title_profile"], "literary")
            [x, y, width, height] = meta["title_bbox_pct"]
            self.assertTrue(x >= 0 and y >= 0 and x + width <= 100 and y + height <= 100)
            self.assertGreater(width, 0)


class ImageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.scenes = sorted((ROOT / "assets/scenes").glob("*.jpg"))
        self.assertTrue(self.scenes)

    def candidates(self):
        result = []
        for index in range(2):
            path = self.work / f"source{index}.png"
            Image.new("RGB", (1000, 1200), (80 + index * 20, 90, 100)).save(path)
            result.append(_photo_candidate(path, index))
        return result

    def test_preflight_advisory_card_can_be_replaced_by_actual_scene(self):
        candidates = self.candidates()
        cached = {
            index: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                    "observation": "Видимая фактура и свет, подходящие для вертикального кадра.",
                    "source_sha256": candidate.sha256}
            for index, candidate in enumerate(candidates)
        }

        class Reviewer:
            def __init__(self):
                self.prompts = []

            def request(self, prompt, images):
                self.prompts.append(prompt)
                return _photo_plan(), {"reviewer_ref": "fixture", "model": "mock", "usage": {}}

        reviewer = Reviewer()
        review, _, by, usable, selected = prod.preflight(
            reviewer, candidates, "Рекламное фото: телефон лежит на столе, полоса света к окну",
            "history", "reference", self.work, "photo", "ad", cached_inspections=cached,
        )
        self.assertEqual(selected, [0])
        self.assertEqual(review["advisory_template"]["mode"], "ad")
        self.assertEqual(review["advisory_template"]["id"], "P10")
        self.assertIn("Справочная карта MDS 3.0", reviewer.prompts[0])
        self.assertNotIn(review["advisory_template"]["title"], reviewer.prompts[0])
        self.assertEqual([row["usable"] for row in by.values()], [True, True])

    def test_no_card_keeps_the_photo_prompt_unchanged(self):
        candidates = self.candidates()
        cached = {index: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                          "observation": "Видимый свет и фактура.", "source_sha256": c.sha256}
                  for index, c in enumerate(candidates)}

        class Reviewer:
            def request(self, prompt, images):
                self.prompt = prompt
                return _photo_plan(), {"reviewer_ref": "fixture"}

        reviewer = Reviewer()
        with patch.object(prod, "select_image_template", return_value=None):
            prod.preflight(reviewer, candidates, "Фото после дождя", "history", "reference", self.work,
                           "photo", "organic", cached_inspections=cached)
        self.assertNotIn("Справочная карта", reviewer.prompt)

    def test_real_photos_with_templates_and_adaptive_layout(self):
        cards = [dr.select_image_template("organic", text) for text in (
            "Фото свет на лестнице", "Фото после дождя", "Фото тёплая кухня",
            "Фото дальний берег", "Фото первый мороз", "Фото поворот реки",
        )]
        self.assertTrue(all(cards))
        for index, (scene, card) in enumerate(zip(self.scenes, cards)):
            with self.subTest(photo=scene.name):
                before = exact_hash(scene)
                output = self.work / f"real-{index}.png"
                info = mp.render_editorial_photo(
                    scene, output, size=(1080, 1350), title=card["title"],
                    subtitle="Тихое наблюдение" if index == 0 else "",
                    brand_line="Твое пространство" if card["mode"] == "ad" else "",
                    crop_anchor=card["crop_anchor"], color_grade=card["color_grade"],
                    layout_hints=card["layout_hints"],
                )
                self.assertEqual(exact_hash(scene), before)
                self.assertEqual(info["width"], 1080)
                self.assertEqual(info["height"], 1350)
                self.assertEqual(info["authored_title"], card["title"])
                self.assertIsNotNone(info["title_bbox_pct"])
                self.assertIn(info["type_layout"], SAFE_LAYOUTS)
                self.assertTrue(all(value >= 3 for value in info["text_contrast_p10"]))
                self.assertEqual(info["sha256"], exact_hash(output))

    def test_rights_risk_photo_is_not_offered_for_planning(self):
        candidates = self.candidates()
        cached = {
            0: {"usable": True, "real_camera": True, "third_party_rights_risk": True,
                "observation": "RISK_MARKER photo must never be offered.",
                "source_sha256": candidates[0].sha256},
            1: {"usable": True, "real_camera": True, "third_party_rights_risk": False,
                "observation": "Safe photo with visible quiet light and texture.",
                "source_sha256": candidates[1].sha256},
        }

        class Reviewer:
            def request(self, prompt, images):
                self.prompt = prompt
                plan = _photo_plan()
                plan["selected_source_ids"] = ["B"]
                return plan, {"reviewer_ref": "fixture"}

        reviewer = Reviewer()
        _, _, _, _, selected = prod.preflight(
            reviewer, candidates, "Фото после дождя", "history", "reference", self.work,
            "photo", "organic", cached_inspections=cached,
        )
        self.assertEqual(selected, [1])
        self.assertNotIn("RISK_MARKER", reviewer.prompt)

    def test_layout_hint_prefers_a_valid_zone_only_as_a_recommendation(self):
        source = self.work / "uniform.png"
        Image.new("RGB", (1080, 1350), (200, 200, 200)).save(source)
        hinted = mp.render_editorial_photo(source, self.work / "hinted.png", title="Свет",
                                           layout_hints=["lower_right"])
        other = mp.render_editorial_photo(source, self.work / "other.png", title="Свет",
                                          layout_hints=["upper_center"])
        plain = mp.render_editorial_photo(source, self.work / "plain.png", title="Свет")
        self.assertEqual(hinted["type_layout"], "lower_right")
        self.assertEqual(other["type_layout"], "upper_center")
        self.assertIn(plain["type_layout"], SAFE_LAYOUTS)
        self.assertNotEqual(hinted["type_layout"], plain["type_layout"])

    def test_real_photo_without_text_explicit_exception(self):
        output = self.work / "no-text.png"
        info = mp.render_editorial_photo(self.scenes[0], output, size=(1080, 1350), title="", brand_line="")
        self.assertIsNone(info["title_bbox_pct"])
        self.assertIsNone(info["type_layout"])
        with Image.open(output) as image:
            self.assertEqual(image.size, (1080, 1350))

    def test_real_photo_literal_title_and_ad_brand_line(self):
        card = dr.select_image_template("ad", "Рекламное фото: телефон на столе, свет к окну")
        output = self.work / "ad.png"
        exact_title = "Между звонками"
        info = mp.render_editorial_photo(
            self.scenes[3], output, size=(1080, 1920), title=exact_title,
            brand_line="Твое пространство", crop_anchor=card["crop_anchor"],
            color_grade=card["color_grade"], layout_hints=card["layout_hints"],
        )
        self.assertEqual(info["authored_title"], exact_title)
        self.assertEqual(info["authored_brand"], "Твое пространство")
        self.assertEqual(info["width"], 1080)
        self.assertEqual(info["height"], 1920)
        self.assertIsNotNone(info["title_bbox_pct"])


if __name__ == "__main__":
    unittest.main()
