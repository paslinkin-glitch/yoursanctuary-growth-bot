import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent_runner as ar
from operator_contract import load_contract
from qa_gate import deterministic_text_checks, media_caption_policy
from reel_brief import (DEFAULT_CAPTION, DEFAULT_PLOT, DEFAULT_TITLE,
                        parse_short_reel_brief, requested_reel_title)


ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "agent" / "brief-templates.md"


class ShortReelBriefTests(unittest.TestCase):
    def test_short_example_replaces_plot_title_and_caption(self):
        brief = parse_short_reel_brief(
            "Reels: утренняя спешка. Титр: Куда ты спешишь? "
            "Подпись: Куда ты весь день спешишь? Не знаю, я просто не могу остановиться"
        )
        self.assertIsNotNone(brief)
        self.assertTrue(brief.supplied_plot)
        self.assertTrue(brief.supplied_title)
        self.assertTrue(brief.supplied_caption)
        self.assertEqual(brief.plot, "утренняя спешка")
        self.assertEqual(brief.title, "Куда ты спешишь?")
        self.assertEqual(brief.caption, "Куда ты весь день спешишь? Не знаю, я просто не могу остановиться")
        self.assertIn("Рекламный Reels, 8–12 секунд, 2–8 планов, без публикации.", brief.prompt)
        self.assertIn("в финале название «Твое пространство» кириллицей", brief.prompt)
        self.assertIn("Титр на кадре (обязателен, читаемый на мобильном): «Куда ты спешишь?»", brief.prompt)
        self.assertIn("Подпись: Куда ты весь день спешишь? Не знаю, я просто не могу остановиться", brief.prompt)
        self.assertIn("Без CTA и ссылок в подписи", brief.prompt)
        self.assertIn("не повторять отклонённые наборы", brief.prompt)
        self.assertIn("после двух поисковых циклов", brief.prompt)
        self.assertIn("атмосферный монтаж", brief.prompt)

    def test_missing_fields_use_template_defaults(self):
        brief = parse_short_reel_brief("Reels: вечер у воды")
        self.assertIsNotNone(brief)
        self.assertEqual(brief.plot, "вечер у воды")
        self.assertTrue(brief.supplied_plot)
        self.assertFalse(brief.supplied_title)
        self.assertFalse(brief.supplied_caption)
        self.assertEqual(brief.title, DEFAULT_TITLE)
        self.assertEqual(brief.caption, DEFAULT_CAPTION)
        self.assertIn("Подпись: " + DEFAULT_CAPTION, brief.prompt)

    def test_empty_short_order_uses_all_defaults(self):
        brief = parse_short_reel_brief("Reels:")
        self.assertIsNotNone(brief)
        self.assertEqual(brief.plot, DEFAULT_PLOT)
        self.assertEqual(brief.title, DEFAULT_TITLE)
        self.assertEqual(brief.caption, DEFAULT_CAPTION)
        self.assertFalse(brief.supplied_plot)
        self.assertFalse(brief.supplied_title)
        self.assertFalse(brief.supplied_caption)

    def test_title_quotes_and_caption_punctuation_are_preserved(self):
        brief = parse_short_reel_brief(
            "Рилс: утро. Титр на кадре: «Куда ты спешишь?» Подпись: «Утро. Не знаю»"
        )
        self.assertIsNotNone(brief)
        self.assertEqual(brief.title, "Куда ты спешишь?")
        self.assertEqual(brief.caption, "Утро. Не знаю")

    def test_expanded_title_parser_handles_parenthetical(self):
        brief = parse_short_reel_brief("Reels: утренняя спешка. Титр: Куда ты спешишь?")
        self.assertEqual(requested_reel_title(brief.prompt), "Куда ты спешишь?")
        self.assertEqual(media_caption_policy(brief.prompt, "video")["cta"], "owner_context")
        self.assertEqual(deterministic_text_checks(brief.caption, max_chars=600), [])

    def test_template_marker_is_not_caption_text(self):
        brief = parse_short_reel_brief(
            "Reels: по пути домой, поездка, природа за окном. Титр: Пока едет поезд. "
            "Подпись: Дорога домой всегда приятная\n→ R11"
        )
        self.assertEqual(brief.template_id, "R11")
        self.assertEqual(brief.caption, "Дорога домой всегда приятная")
        self.assertEqual(brief.plot, "по пути домой, поездка, природа за окном")
        self.assertNotIn("→ R11", brief.prompt)
        self.assertNotIn("R11", brief.prompt)

    def test_named_template_marker_is_removed_even_after_caption(self):
        brief = parse_short_reel_brief(
            "Reels: утром за окном. Титр: Первый свет. Подпись: Утро пришло.\nШаблон: R04"
        )
        self.assertEqual(brief.template_id, "R04")
        self.assertEqual(brief.caption, "Утро пришло.")
        self.assertNotIn("Шаблон", brief.prompt)

    def test_owner_caption_is_repaired_only_for_language_qa(self):
        failed = SimpleNamespace(
            passed=False,
            checks={"deterministic": {"issues": []}, "ai_qa": {"status": "pass", "issues": ["грамматика"]}},
            issues=["грамматика"], fix_hint="приятна",
        )
        passed = SimpleNamespace(
            passed=True,
            checks={"deterministic": {"issues": []}, "ai_qa": {"status": "pass", "issues": []}},
            issues=[], fix_hint="",
        )
        runner = object.__new__(ar.InstantAgentRunner)
        runner.router = SimpleNamespace(tracker=SimpleNamespace(remaining_run_tokens=lambda: 10000))
        with patch.object(ar, "audit_text", side_effect=[failed, passed]) as audit, \
                patch.object(ar, "rewrite_copy", return_value="Дорога домой приятна") as rewrite, \
                patch.object(ar, "media_checkpoint", return_value=None):
            caption, result = runner.repair_short_caption(
                "Рекламный Reels: по пути домой", "Дорога домой всегда приятная", "video"
            )
        self.assertEqual(caption, "Дорога домой приятна")
        self.assertTrue(result.passed)
        self.assertEqual(audit.call_count, 2)
        self.assertEqual(rewrite.call_args.args[1], "Дорога домой всегда приятная")

    def test_hard_manifest_issue_is_not_silently_rewritten(self):
        hard = SimpleNamespace(
            passed=False,
            checks={"deterministic": {"issues": ["Устаревшее латинское имя бренда"]},
                    "ai_qa": {"status": "skipped", "issues": []}},
            issues=["Устаревшее латинское имя бренда"], fix_hint="",
        )
        runner = object.__new__(ar.InstantAgentRunner)
        runner.router = SimpleNamespace(tracker=SimpleNamespace(remaining_run_tokens=lambda: 10000))
        with patch.object(ar, "audit_text", return_value=hard) as audit, \
                patch.object(ar, "rewrite_copy") as rewrite, \
                patch.object(ar, "media_checkpoint", return_value=None):
            caption, result = runner.repair_short_caption("Рекламный Reels", "YOURSANCTUARY", "video")
        self.assertEqual(caption, "YOURSANCTUARY")
        self.assertFalse(result.passed)
        self.assertEqual(audit.call_count, 1)
        rewrite.assert_not_called()

    def test_non_short_prompt_is_left_alone(self):
        self.assertIsNone(parse_short_reel_brief("Сделай рекламный Reels 8–12 секунд."))

    def test_template_file_contains_defaults_and_fixed_policy(self):
        text = TEMPLATE.read_text(encoding="utf-8")
        for value in (DEFAULT_PLOT, DEFAULT_TITLE, DEFAULT_CAPTION):
            self.assertIn(value, text)
        for phrase in ("8–12 секунд", "2–8 планов", "без публикации", "титр", "Твое пространство",
                       "без CTA", "по смысловым темам", "не повторять ранее отклонённые наборы",
                       "после двух поисковых циклов", "атмосферный монтаж"):
            self.assertIn(phrase, text)

    def test_operator_states_short_brief_rule(self):
        text = "\n".join(load_contract().sections.values())
        self.assertIn("Короткое поручение вида", text)
        self.assertIn("agent/brief-templates.md", text)
        self.assertIn("заменяют соответствующие значения шаблона", text)


if __name__ == "__main__":
    unittest.main()
