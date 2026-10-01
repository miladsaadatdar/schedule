import unittest
from unittest.mock import Mock

import requests

from ai_caption import (
    CaptionConfigurationError,
    CaptionGenerationError,
    generate_caption,
    load_caption_templates,
)


class CaptionTemplateTests(unittest.TestCase):
    def test_loads_templates_by_account_id(self):
        templates = load_caption_templates(
            '{"account-123":{"tone":"friendly","cta":"DM us","structure":"hook, body, CTA","example":"Sample caption"}}'
        )

        self.assertEqual(templates["account-123"]["cta"], "DM us")
        self.assertEqual(templates["account-123"]["example"], "Sample caption")

    def test_example_is_optional_and_must_be_text(self):
        templates = load_caption_templates(
            '{"account-123":{"tone":"friendly","cta":"DM us","structure":"hook, body, CTA"}}'
        )
        self.assertNotIn("example", templates["account-123"])

        with self.assertRaises(CaptionConfigurationError):
            load_caption_templates(
                '{"account-123":{"tone":"friendly","cta":"DM us","structure":"hook, body, CTA","example":123}}'
            )

    def test_rejects_invalid_template_shape(self):
        with self.assertRaises(CaptionConfigurationError):
            load_caption_templates('{"account-123":{"tone":"friendly"}}')

    def test_generation_requires_account_template(self):
        with self.assertRaisesRegex(CaptionConfigurationError, "قالب کپشن"):
            generate_caption(
                "موضوع پست",
                "missing-account",
                api_key="test-key",
                templates={},
            )


class CaptionGenerationTests(unittest.TestCase):
    def test_sends_topic_and_selected_account_template_to_provider(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "choices": [{"message": {"content": "کپشن پیشنهادی"}}]
        }
        post = Mock(return_value=response)

        caption = generate_caption(
            "معرفی محصول جدید",
            "account-123",
            api_key="test-key",
            base_url="https://ai.example/v1/",
            model="caption-model",
            templates={
                "account-123": {
                    "tone": "دوستانه",
                    "cta": "برای خرید پیام بده.",
                    "structure": "هوک، معرفی، CTA",
                    "example": "نمونه: معرفی محصول با لحن صمیمی و دعوت به خرید.",
                },
                "account-456": {
                    "tone": "رسمی",
                    "cta": "با ما تماس بگیرید.",
                    "structure": "عنوان و نکته‌ها",
                },
            },
            post=post,
        )

        self.assertEqual(caption, "کپشن پیشنهادی")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://ai.example/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(kwargs["json"]["model"], "caption-model")
        prompt = kwargs["json"]["messages"][0]["content"]
        self.assertIn("دوستانه", prompt)
        self.assertIn("برای خرید پیام بده.", prompt)
        self.assertIn("نمونه: معرفی محصول با لحن صمیمی و دعوت به خرید.", prompt)
        self.assertIn("Adapt the example to the new topic", prompt)
        self.assertIn("do not reuse topic-specific claims", prompt)
        self.assertIn("fixed CTA above must still be included verbatim", prompt)
        self.assertNotIn("با ما تماس بگیرید.", prompt)
        self.assertIn("معرفی محصول جدید", kwargs["json"]["messages"][1]["content"])

    def test_missing_api_key_has_configuration_error(self):
        with self.assertRaisesRegex(CaptionConfigurationError, "CAPTION_AI_API_KEY"):
            generate_caption(
                "موضوع",
                "account-123",
                api_key="",
                templates={
                    "account-123": {
                        "tone": "دوستانه",
                        "cta": "",
                        "structure": "هوک و توضیح",
                    }
                },
            )

    def test_provider_failure_is_reported_without_response_details(self):
        post = Mock(side_effect=requests.Timeout("sensitive provider details"))
        with self.assertRaises(CaptionGenerationError) as raised:
            generate_caption(
                "موضوع",
                "account-123",
                api_key="test-key",
                templates={
                    "account-123": {
                        "tone": "دوستانه",
                        "cta": "",
                        "structure": "هوک و توضیح",
                    }
                },
                post=post,
            )
        self.assertNotIn("sensitive provider details", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
