import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import content_models


class ContentModelTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        path_patcher = patch.object(
            content_models,
            "CONTENT_MODELS_FILE",
            str(Path(self.temp_dir.name) / "nested" / "models.json"),
        )
        path_patcher.start()
        self.addCleanup(path_patcher.stop)

    def test_models_are_ordered_and_isolated_by_user_and_account(self):
        content_models.add_content_model(10, "page-1", "ریلز آموزشی")
        content_models.add_content_model(10, "page-1", "پست اسلایدی")
        content_models.add_content_model(10, "page-1", "رضایت مراجع")
        content_models.add_content_model(10, "page-2", "ریلز")
        content_models.add_content_model(20, "page-1", "آموزشی")

        self.assertEqual(
            content_models.get_content_models(10, "page-1"),
            ["ریلز آموزشی", "پست اسلایدی", "رضایت مراجع"],
        )
        self.assertEqual(content_models.get_content_models(10, "page-2"), ["ریلز"])
        self.assertEqual(content_models.get_content_models(20, "page-1"), ["آموزشی"])

    def test_models_can_be_renamed_reordered_and_removed(self):
        content_models.add_content_model(10, "page-1", "اول")
        content_models.add_content_model(10, "page-1", "دوم")
        content_models.add_content_model(10, "page-1", "سوم")

        content_models.move_content_model(10, "page-1", 2, -1)
        content_models.rename_content_model(10, "page-1", 1, "سوم جدید")
        content_models.remove_content_model(10, "page-1", 0)

        self.assertEqual(
            content_models.get_content_models(10, "page-1"),
            ["سوم جدید", "دوم"],
        )

    def test_rejects_duplicate_names_and_invalid_move_or_delete(self):
        content_models.add_content_model(10, "page-1", "ریلز")
        with self.assertRaises(content_models.ContentModelError):
            content_models.add_content_model(10, "page-1", " ریلز ")
        with self.assertRaises(content_models.ContentModelError):
            content_models.move_content_model(10, "page-1", 0, 0)
        with self.assertRaises(content_models.ContentModelError):
            content_models.remove_content_model(10, "page-1", 1)


if __name__ == "__main__":
    unittest.main()
