import unittest

from media_production import forbidden_capture_request


class MediaRequestGuardNegationTest(unittest.TestCase):
    def test_negative_logo_and_screen_do_not_block(self):
        prompt = (
            "Сделай рилс. В финале название «Твое пространство» (кириллицей, "
            "без старого логотипа). Экран приложения не снимать, только "
            "существующий разрешённый материал или титр."
        )
        self.assertFalse(forbidden_capture_request(prompt))

    def test_negative_interface_does_not_block(self):
        self.assertFalse(forbidden_capture_request("Не показывать интерфейс; титр на кадре."))
        self.assertFalse(forbidden_capture_request("Интерфейс не показывать."))

    def test_bare_negated_logo_does_not_block(self):
        self.assertFalse(forbidden_capture_request("Без логотипа."))

    def test_positive_logo_still_blocks(self):
        self.assertTrue(forbidden_capture_request("Добавь новый логотип."))
        self.assertTrue(forbidden_capture_request("Покажи старый логотип."))

    def test_positive_screen_still_blocks(self):
        self.assertTrue(forbidden_capture_request("Покажи экран приложения."))
        self.assertTrue(forbidden_capture_request("Сделай скринкаст."))
        self.assertTrue(forbidden_capture_request("Сними экран."))

    def test_negation_does_not_mask_a_later_positive_request(self):
        self.assertTrue(forbidden_capture_request("Без старого логотипа, но добавь новый логотип."))
        self.assertTrue(forbidden_capture_request("Не снимать экран, но покажи интерфейс."))


if __name__ == "__main__":
    unittest.main()
