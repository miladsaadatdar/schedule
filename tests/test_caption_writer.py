import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import caption_writer


class CaptionWriterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.templates_path = Path(self.temp_dir.name) / "nested" / "templates.json"
        self.path_patcher = patch.object(
            caption_writer, "TEMPLATES_FILE", str(self.templates_path)
        )
        self.path_patcher.start()
        self.addCleanup(self.path_patcher.stop)

    def test_templates_are_isolated_by_user_and_account(self):
        caption_writer.set_caption_template(10, "page-1", 0, "لحن رسمی")
        caption_writer.set_caption_template(10, "page-1", 1, "لحن دوستانه")
        caption_writer.set_caption_template(20, "page-1", 0, "لحن کوتاه")

        self.assertEqual(
            caption_writer.get_caption_template(10, "page-1", 0), "لحن رسمی"
        )
        self.assertEqual(
            caption_writer.get_caption_template(10, "page-1", 1), "لحن دوستانه"
        )
        self.assertEqual(
            caption_writer.get_caption_template(20, "page-1", 0), "لحن کوتاه"
        )

    def test_delete_removes_only_selected_account_template(self):
        caption_writer.set_caption_template(10, "page-1", 0, "لحن رسمی")
        caption_writer.set_caption_template(10, "page-2", 0, "لحن دوستانه")

        caption_writer.delete_caption_template(10, "page-1", 0)

        self.assertEqual(caption_writer.get_caption_template(10, "page-1", 0), "")
        self.assertEqual(
            caption_writer.get_caption_template(10, "page-2", 0), "لحن دوستانه"
        )

    @patch.object(caption_writer, "OPENAI_API_KEY", "test-api-key")
    @patch.object(caption_writer.requests, "post")
    def test_generation_uses_the_selected_page_template_and_topic(self, post):
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": "کپشن پیشنهادی"}}]
        }

        result = caption_writer.generate_caption("معرفی محصول", "لحن صمیمی")

        self.assertEqual(result, "کپشن پیشنهادی")
        request = post.call_args.kwargs
        self.assertEqual(request["headers"]["Authorization"], "Bearer test-api-key")
        prompt = request["json"]["messages"][1]["content"]
        self.assertIn("لحن صمیمی", prompt)
        instructions = request["json"]["messages"][0]["content"]
        self.assertIn("نمونه واقعی", instructions)
        self.assertIn("عیناً کپی نکن", instructions)
        self.assertIn("معرفی محصول", prompt)
        self.assertEqual(request["json"]["model"], caption_writer.OPENAI_MODEL)

    @patch.object(caption_writer, "OPENAI_API_KEY", "test-api-key")
    @patch.object(caption_writer.requests, "post")
    def test_revision_prompt_includes_previous_caption_and_requested_changes(self, post):
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": "نسخهٔ اصلاح‌شده"}}]
        }

        result = caption_writer.generate_caption(
            "معرفی محصول",
            "نمونه کپشن",
            previous_caption="کپشن پیشنهادی قبلی",
            revision_instructions="اسم محصول را ابتدای متن بیاور",
        )

        self.assertEqual(result, "نسخهٔ اصلاح‌شده")
        messages = post.call_args.kwargs["json"]["messages"]
        self.assertEqual(messages[2]["content"], "کپشن پیشنهادی قبلی")
        self.assertIn("اسم محصول را ابتدای متن بیاور", messages[3]["content"])
        self.assertIn("اصلاح کن", messages[3]["content"])

    @patch.object(caption_writer, "OPENAI_API_KEY", "test-api-key")
    def test_revision_requires_a_previous_caption(self):
        with self.assertRaisesRegex(caption_writer.CaptionWriterError, "قبلی"):
            caption_writer.generate_caption(
                "موضوع",
                "نمونه کپشن",
                revision_instructions="تغییرش بده",
            )

    @patch.object(caption_writer, "OPENAI_API_KEY", None)
    def test_generation_requires_api_key(self):
        with self.assertRaisesRegex(caption_writer.CaptionWriterError, "OPENAI_API_KEY"):
            caption_writer.generate_caption("موضوع", "الگو")

    @patch.object(caption_writer, "OPENAI_API_KEY", "test-api-key")
    @patch.object(caption_writer.requests, "post")
    def test_generation_rejects_caption_over_instagram_limit(self, post):
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": "x" * 2201}}]
        }

        with self.assertRaisesRegex(caption_writer.CaptionWriterError, "۲۲۰۰"):
            caption_writer.generate_caption("موضوع", "الگو")


if __name__ == "__main__":
    unittest.main()
