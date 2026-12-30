import importlib
import sys
import types as python_types
import unittest
from datetime import datetime
from unittest.mock import ANY, Mock, patch


class FakeBot:
    def __init__(self, token):
        self.cleared_chats = []
        self.sent_messages = []
        self.next_steps = []
        self.answered_callbacks = []
        self.edited_markups = []

    def message_handler(self, *args, **kwargs):
        return lambda handler: handler

    def callback_query_handler(self, *args, **kwargs):
        return lambda handler: handler

    def clear_step_handler_by_chat_id(self, chat_id):
        self.cleared_chats.append(chat_id)

    def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((chat_id, text, kwargs))
        return python_types.SimpleNamespace(message_id=len(self.sent_messages))

    def delete_message(self, chat_id, message_id):
        pass

    def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edited_markups.append((chat_id, message_id, reply_markup))

    def register_next_step_handler(self, message, handler, *args):
        self.next_steps.append((message, handler, args))

    def answer_callback_query(self, callback_id, text=None, **kwargs):
        self.answered_callbacks.append((callback_id, text, kwargs))


class FakeInlineKeyboardButton:
    def __init__(self, text, callback_data=None):
        self.text = text
        self.callback_data = callback_data


class FakeInlineKeyboardMarkup:
    def __init__(self):
        self.keyboard = []

    def add(self, *buttons):
        self.keyboard.append(list(buttons))


class ImmediateThread:
    def __init__(self, target, args=(), kwargs=None, **_):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


def load_bot_module():
    telebot_module = python_types.ModuleType("telebot")
    telebot_module.TeleBot = FakeBot
    telebot_module.types = python_types.SimpleNamespace(
        InlineKeyboardButton=FakeInlineKeyboardButton,
        InlineKeyboardMarkup=FakeInlineKeyboardMarkup,
    )
    pyrogram_module = python_types.ModuleType("pyrogram")
    pyrogram_module.__version__ = "test"
    dotenv_module = python_types.ModuleType("dotenv")
    dotenv_module.load_dotenv = lambda: None
    database_module = python_types.ModuleType("database")
    database_module.save_post = lambda *args, **kwargs: None
    database_module.get_user_posts = lambda *args, **kwargs: []
    database_module.get_user_post = lambda *args, **kwargs: {"status": "uploading"}
    database_module.get_uploading_story_posts = lambda: []
    database_module.cancel_post = lambda *args, **kwargs: True
    database_module.update_post_fields = lambda *args, **kwargs: True
    database_module.update_post_status = lambda *args, **kwargs: True
    zernio_module = python_types.ModuleType("zernio")
    class ZernioScheduleOutcomeUnknown(Exception):
        def __init__(self, user_message="request outcome is unknown"):
            self.user_message = user_message
            super().__init__(user_message)

    zernio_module.ZernioScheduleOutcomeUnknown = ZernioScheduleOutcomeUnknown
    zernio_module.schedule_post_on_zernio = lambda *args, **kwargs: (True, {})
    zernio_module.get_scheduled_post_status = lambda *args, **kwargs: ("published", None)
    zernio_module.find_scheduled_post = lambda *args, **kwargs: None
    zernio_module.update_scheduled_post = lambda *args, **kwargs: (True, "HTTP 200")
    zernio_module.upload_media = lambda *args, **kwargs: ("url", None)
    zernio_module.get_zernio_accounts = lambda: []
    zernio_module.ZERNIO_API_KEYS = []
    zernio_module._shared_config = lambda *args, **kwargs: None
    stubs = {
        "telebot": telebot_module,
        "pyrogram": pyrogram_module,
        "dotenv": dotenv_module,
        "database": database_module,
        "zernio": zernio_module,
    }
    with patch.dict(sys.modules, stubs):
        sys.modules.pop("bot", None)
        return importlib.import_module("bot")


bot = load_bot_module()


class BotFlowTests(unittest.TestCase):
    def setUp(self):
        bot.user_data.clear()
        bot.post_edit_data.clear()
        bot.media_feedback_timers.clear()
        bot.bot.cleared_chats.clear()
        bot.bot.sent_messages.clear()
        bot.bot.next_steps.clear()
        bot.bot.answered_callbacks.clear()
        bot.bot.edited_markups.clear()

    def message(
        self, user_id, text=None, photo=None, video=None, document=None, caption=None
    ):
        return python_types.SimpleNamespace(
            chat=python_types.SimpleNamespace(id=user_id),
            text=text,
            photo=photo,
            video=video,
            document=document,
            caption=caption,
            message_id=1,
        )

    def test_start_collection_clears_previous_state_handler_and_timer(self):
        user_id = 123
        timer = Mock()
        bot.user_data[user_id] = {"files": [{"file_id": "old"}]}
        bot.media_feedback_timers[user_id] = (object(), timer)

        bot.start_collection(user_id)

        timer.cancel.assert_called_once_with()
        self.assertEqual(bot.user_data[user_id], {"files": []})
        self.assertIn(user_id, bot.bot.cleared_chats)

    def test_done_during_cover_skips_optional_cover_and_opens_account_picker(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video"}],
            "collection_complete": True,
            "post_type": "trial",
        }
        message = self.message(user_id, text="/done")

        with patch.object(bot, "show_account_picker") as show_picker:
            bot.step_cover(message)

        self.assertIsNone(bot.user_data[user_id]["cover_file_id"])
        show_picker.assert_called_once_with(user_id)
        self.assertIn(user_id, bot.bot.cleared_chats)

    def test_schedule_command_during_cover_starts_a_clean_collection(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "old", "type": "video"}],
            "post_type": "trial",
        }

        bot.step_cover(self.message(user_id, text="/schedule_post"))

        self.assertEqual(bot.user_data[user_id], {"files": []})
        self.assertIn(user_id, bot.bot.cleared_chats)

    def test_start_command_during_cover_clears_old_flow(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "old", "type": "video"}],
            "post_type": "trial",
        }
        message = self.message(user_id, text="/start")
        message.from_user = python_types.SimpleNamespace(first_name="Test")

        with patch.object(bot, "main_menu", return_value=None):
            bot.step_cover(message)

        self.assertNotIn(user_id, bot.user_data)
        self.assertIn(user_id, bot.bot.cleared_chats)

    def test_cancel_confirmation_clears_state_timer_and_pending_handler(self):
        user_id = 123
        timer = Mock()
        bot.user_data[user_id] = {"files": [{"file_id": "video"}]}
        bot.media_feedback_timers[user_id] = (object(), timer)
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        bot.cb_cancel(call)

        timer.cancel.assert_called_once_with()
        self.assertNotIn(user_id, bot.user_data)
        self.assertNotIn(user_id, bot.media_feedback_timers)
        self.assertIn(user_id, bot.bot.cleared_chats)

    def test_finalized_collection_does_not_append_more_media(self):
        user_id = 123
        existing = [{"file_id": "video", "type": "video", "message_id": 1}]
        bot.user_data[user_id] = {"files": existing, "collection_complete": True}
        message = self.message(
            user_id,
            photo=[python_types.SimpleNamespace(file_id="late-photo")],
        )

        bot.collect_media(message)

        self.assertEqual(bot.user_data[user_id]["files"], existing)
        self.assertIn("دریافت فایل این محتوا تمام شده", bot.bot.sent_messages[-1][1])

    def test_document_mime_and_filename_are_preserved_for_upload(self):
        user_id = 123
        bot.user_data[user_id] = {"files": []}
        document = python_types.SimpleNamespace(
            file_id="document-id",
            mime_type="application/octet-stream",
            file_name="clip.mp4",
        )

        bot.collect_media(self.message(user_id, document=document))

        self.assertEqual(bot.user_data[user_id]["files"][0], {
            "file_id": "document-id",
            "type": "video",
            "mime_type": "video/mp4",
            "file_name": "clip.mp4",
            "message_id": 1,
            "caption": "",
        })
        bot._cancel_media_feedback_locked(user_id)

    def test_video_message_caption_is_saved_as_generation_topic(self):
        user_id = 123
        bot.user_data[user_id] = {"files": []}
        video = python_types.SimpleNamespace(
            file_id="video-id",
            mime_type="video/mp4",
            file_name="clip.mp4",
        )

        bot.collect_media(
            self.message(
                user_id, video=video, caption="معرفی کوتاه محصول جدید"
            )
        )

        self.assertEqual(
            bot.user_data[user_id]["files"][0]["caption"],
            "معرفی کوتاه محصول جدید",
        )
        bot._cancel_media_feedback_locked(user_id)

    def test_attached_video_caption_is_used_for_auto_caption_generation(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_key_index": 0,
            "files": [{
                "type": "video",
                "caption": "آموزش مراقبت از پوست",
                "message_id": 1,
            }],
        }
        call = python_types.SimpleNamespace(
            id="callback",
            data="caption_auto",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        with patch.object(
            bot, "get_caption_template", return_value="نمونه کپشن"
        ), patch.object(
            bot, "generate_caption", return_value="کپشن پیشنهادی"
        ) as generate:
            bot.cb_caption_mode(call)

        generate.assert_called_once_with("آموزش مراقبت از پوست", "نمونه کپشن")
        self.assertEqual(bot.user_data[user_id]["caption_topic"], "آموزش مراقبت از پوست")
        self.assertIn("کپشن پیشنهادی", bot.bot.sent_messages[-1][1])
        self.assertFalse(bot.bot.next_steps)

    def test_unsupported_document_is_rejected(self):
        user_id = 123
        bot.user_data[user_id] = {"files": []}
        document = python_types.SimpleNamespace(
            file_id="document-id",
            mime_type="application/pdf",
            file_name="notes.pdf",
        )

        bot.collect_media(self.message(user_id, document=document))

        self.assertEqual(bot.user_data[user_id]["files"], [])
        self.assertIn("پشتیبانی نمی‌شود", bot.bot.sent_messages[-1][1])

    def test_upload_error_is_shown_to_user(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{
                "file_id": "video-id",
                "type": "video",
                "mime_type": "video/mp4",
                "file_name": "clip.mp4",
                "message_id": 1,
            }],
            "account_id": "page-1",
            "schedule_fixed_slot": True,
            "schedule_iso": "2026-12-04T12:00:00",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(
            bot, "save_post", return_value={"id": 17, "idempotency_key": "key"}
        ), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(
            bot, "get_content_models", return_value=[]
        ), patch.object(
            bot, "get_selectable_schedule_slots",
            return_value=[{"date": "2026-12-04", "hour": 12}],
        ), patch.object(
            bot.threading, "Thread", ImmediateThread
        ), patch.object(
            bot, "upload_media", return_value=("", "Safe actionable reason")
        ) as upload:
            bot.cb_confirm(call)

        upload.assert_called_once_with(
            bot.bot, "video-id", "video", mime_type="video/mp4",
            file_name="clip.mp4", api_key=None,
        )
        self.assertTrue(any(
            "Safe actionable reason" in text for _, text, _ in bot.bot.sent_messages
        ))

    def test_caption_topic_generates_preview_and_keeps_account_template(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video"}],
            "account_id": "page-1",
            "account_key_index": 1,
            "account_name": "پیج فروشگاه",
        }
        message = self.message(user_id, text="معرفی محصول جدید")

        with patch.object(
            bot, "get_caption_template", return_value="لحن صمیمی و کوتاه"
        ) as get_template, patch.object(
            bot, "generate_caption", return_value="کپشن پیشنهادی"
        ) as generate:
            bot.step_caption_topic(message)

        get_template.assert_called_once_with(user_id, "page-1", 1)
        generate.assert_called_once_with("معرفی محصول جدید", "لحن صمیمی و کوتاه")
        self.assertEqual(bot.user_data[user_id]["caption"], "کپشن پیشنهادی")
        self.assertIn("کپشن پیشنهادی", bot.bot.sent_messages[-1][1])
        callbacks = [
            button.callback_data
            for row in bot.bot.sent_messages[-1][2]["reply_markup"].keyboard
            for button in row
        ]
        self.assertEqual(callbacks, [
            "caption_accept", "caption_refine", "caption_edit_generated",
            "caption_regenerate"
        ])

    def test_caption_refinement_keeps_topic_and_previous_draft(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_key_index": 0,
            "caption_topic": "معرفی محصول",
            "caption": "پیشنهاد قبلی",
            "caption_stage": "refining",
        }

        with patch.object(
            bot, "get_caption_template", return_value="نمونهٔ پیج"
        ), patch.object(
            bot, "generate_caption", return_value="پیشنهاد اصلاح‌شده"
        ) as generate:
            bot.step_caption_revision(
                self.message(user_id, text="نام محصول را ابتدای کپشن بیاور")
            )

        generate.assert_called_once_with(
            "معرفی محصول",
            "نمونهٔ پیج",
            previous_caption="پیشنهاد قبلی",
            revision_instructions="نام محصول را ابتدای کپشن بیاور",
        )
        self.assertEqual(bot.user_data[user_id]["caption"], "پیشنهاد اصلاح‌شده")
        self.assertEqual(
            bot.user_data[user_id]["caption_revision_instructions"],
            "نام محصول را ابتدای کپشن بیاور",
        )
        self.assertIn("پیشنهاد اصلاح‌شده", bot.bot.sent_messages[-1][1])
        callbacks = [
            button.callback_data
            for row in bot.bot.sent_messages[-1][2]["reply_markup"].keyboard
            for button in row
        ]
        self.assertIn("caption_refine", callbacks)

    def test_caption_preview_offers_refinement_prompt(self):
        user_id = 123
        bot.user_data[user_id] = {
            "caption": "پیشنهاد قبلی",
            "caption_stage": "preview",
        }
        call = python_types.SimpleNamespace(
            id="callback",
            data="caption_refine",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        bot.cb_caption_result(call)

        self.assertIn("اصلاحش می‌کنم", bot.bot.sent_messages[-1][1])
        self.assertEqual(bot.bot.next_steps[-1][1], bot.step_caption_revision)

    def test_approved_caption_rejects_stale_change_callbacks(self):
        user_id = 123
        caption = "کپشن تأییدشده"
        bot.user_data[user_id] = {
            "caption": caption,
            "caption_topic": "موضوع",
            "caption_stage": "preview",
        }
        call = python_types.SimpleNamespace(
            id="accept",
            data="caption_accept",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        with patch.object(bot, "show_publish_picker") as show_picker:
            bot.cb_caption_result(call)

        self.assertTrue(bot.user_data[user_id]["caption_approved"])
        self.assertEqual(bot.user_data[user_id]["caption"], caption)
        show_picker.assert_called_once_with(user_id)

        call.id = "stale-regenerate"
        call.data = "caption_regenerate"
        with patch.object(bot, "_generate_caption_from_topic") as generate:
            bot.cb_caption_result(call)

        generate.assert_not_called()
        self.assertEqual(bot.user_data[user_id]["caption"], caption)
        self.assertIn(
            "کپشن تأییدشده تغییر نمی‌کند.",
            bot.bot.answered_callbacks[-1][1],
        )

    def test_late_caption_generation_cannot_replace_approved_text(self):
        user_id = 123
        caption = "کپشن تأییدشده"
        data = {
            "account_id": "page-1",
            "account_key_index": 0,
            "caption": caption,
        }
        bot.user_data[user_id] = data

        def finish_after_approval(*_args, **_kwargs):
            data["caption_approved"] = True
            data["caption_stage"] = "approved"
            return "متن جایگزین"

        with patch.object(
            bot, "get_caption_template", return_value="نمونه"
        ), patch.object(
            bot, "generate_caption", side_effect=finish_after_approval
        ):
            bot._generate_caption_from_topic(user_id, "موضوع")

        self.assertEqual(data["caption"], caption)
        self.assertFalse(bot.bot.sent_messages)

    def test_manual_caption_is_preserved_exactly_when_approved(self):
        user_id = 123
        caption = "  کپشن دقیق\nخط دوم  "
        bot.user_data[user_id] = {"caption_stage": "manual"}

        with patch.object(bot, "show_publish_picker") as show_picker:
            bot.step_caption(self.message(user_id, text=caption))

        self.assertEqual(bot.user_data[user_id]["caption"], caption)
        self.assertTrue(bot.user_data[user_id]["caption_approved"])
        show_picker.assert_called_once_with(user_id)

    def test_template_generation_error_prompts_user_again(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video"}],
            "account_id": "page-1",
            "account_key_index": 0,
        }

        with patch.object(
            bot, "get_caption_template", side_effect=bot.CaptionWriterError("API key missing")
        ):
            bot.step_caption_topic(self.message(user_id, text="موضوع"))

        self.assertIn("API key missing", bot.bot.sent_messages[-1][1])
        callbacks = [
            button.callback_data
            for row in bot.bot.sent_messages[-1][2]["reply_markup"].keyboard
            for button in row
        ]
        self.assertEqual(callbacks, ["caption_regenerate", "caption_manual"])

    def test_done_command_is_not_used_as_caption_topic(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video"}],
            "account_id": "page-1",
            "account_key_index": 0,
        }

        with patch.object(bot, "generate_caption") as generate:
            bot.step_caption_topic(self.message(user_id, text="/done"))

        generate.assert_not_called()
        self.assertIs(bot.bot.next_steps[-1][1], bot.step_caption_topic)

    def test_schedule_slots_skip_reserved_days_for_the_selected_account(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }
        existing_posts = [
            {
                "account_id": "page-1",
                "schedule_iso": "2026-12-05T12:00:00",
                "status": "pending",
            },
            {
                "account_id": "page-2",
                "schedule_iso": "2026-12-07T12:00:00",
                "status": "pending",
            },
        ]

        with patch.object(bot, "get_user_posts", return_value=existing_posts):
            slots = bot.get_available_schedule_slots(
                user_id, "page-1", now=datetime(2026, 12, 4, 10), limit=2
            )

        self.assertEqual(
            [(slot["date"], slot["hour"]) for slot in slots],
            [
                ("2026-12-04", 12),
                ("2026-12-04", 19),
                ("2026-12-07", 12),
                ("2026-12-07", 19),
            ],
        )

    def test_schedule_slots_follow_user_day_and_hour_settings(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }

        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot,
            "get_schedule_settings",
            return_value={"weekdays": [0], "hours": [19]},
        ):
            slots = bot.get_available_schedule_slots(
                user_id, "page-1", now=datetime(2026, 12, 4, 10), limit=1
            )

        self.assertEqual(
            [(slot["date"], slot["hour"]) for slot in slots],
            [("2026-12-04", 19)],
        )

    def test_schedule_slots_include_today_and_tomorrow_outside_weekly_days(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }

        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot,
            "get_schedule_settings",
            return_value={"weekdays": [0], "hours": [12, 19]},
        ):
            slots = bot.get_available_schedule_slots(
                user_id, "page-1", now=datetime(2026, 12, 4, 10), limit=2
            )

        self.assertEqual(
            [(slot["date"], slot["hour"]) for slot in slots],
            [
                ("2026-12-04", 12),
                ("2026-12-04", 19),
                ("2026-12-05", 12),
                ("2026-12-05", 19),
            ],
        )

    def test_next_content_model_follows_last_scheduled_model_for_account(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }
        posts = [
            {
                "account_id": "page-1",
                "schedule_iso": "2026-12-02T12:00:00",
                "content_model": "ریلز آموزشی",
            },
            {
                "account_id": "page-1",
                "schedule_iso": "2026-12-03T12:00:00",
                "content_model": "پست اسلایدی",
            },
            {
                "account_id": "page-2",
                "schedule_iso": "2026-12-04T12:00:00",
                "content_model": "رضایت مراجع",
            },
        ]

        with patch.object(bot, "get_user_posts", return_value=posts):
            expected = bot.get_expected_content_model(
                user_id,
                "page-1",
                ["ریلز آموزشی", "پست اسلایدی", "رضایت مراجع"],
            )

        self.assertEqual(expected, "رضایت مراجع")

    def test_multi_model_accounts_only_offer_the_next_available_date(self):
        user_id = 123
        slots = [
            {"date": "2026-12-05", "hour": 12},
            {"date": "2026-12-05", "hour": 19},
            {"date": "2026-12-07", "hour": 12},
        ]

        with patch.object(
            bot, "get_available_schedule_slots", return_value=slots
        ), patch.object(
            bot,
            "get_content_models",
            return_value=["ریلز آموزشی", "پست اسلایدی", "رضایت مراجع"],
        ):
            selectable = bot.get_selectable_schedule_slots(user_id, "page-1")

        self.assertEqual(selectable, slots[:2])

    def test_content_model_picker_only_accepts_the_next_model(self):
        user_id = 123
        bot.user_data[user_id] = {"account_id": "page-1"}
        call = python_types.SimpleNamespace(
            id="callback",
            data="modelpick_1",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        with patch.object(
            bot, "get_content_models", return_value=["ریلز آموزشی", "پست اسلایدی"]
        ), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(bot, "show_caption_mode_picker") as show_caption:
            bot.cb_content_model_pick(call)

        self.assertNotIn("content_model", bot.user_data[user_id])
        self.assertFalse(show_caption.called)
        self.assertIn("برای حفظ ترتیب", bot.bot.answered_callbacks[-1][1])

    def test_content_model_picker_accepts_the_next_model(self):
        user_id = 123
        bot.user_data[user_id] = {"account_id": "page-1"}
        call = python_types.SimpleNamespace(
            id="callback",
            data="modelpick_0",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        with patch.object(
            bot, "get_content_models", return_value=["ریلز آموزشی", "پست اسلایدی"]
        ), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(bot, "show_caption_mode_picker") as show_caption:
            bot.cb_content_model_pick(call)

        self.assertEqual(bot.user_data[user_id]["content_model"], "ریلز آموزشی")
        show_caption.assert_called_once_with(user_id)

    def test_single_content_model_is_assigned_without_extra_prompt(self):
        user_id = 123
        bot.user_data[user_id] = {"account_id": "page-1"}

        with patch.object(
            bot, "get_content_models", return_value=["فقط ریلز"]
        ), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(bot, "show_caption_mode_picker") as show_caption:
            bot.show_content_model_picker(user_id)

        self.assertEqual(bot.user_data[user_id]["content_model"], "فقط ریلز")
        show_caption.assert_called_once_with(user_id)

    def test_schedule_picker_selects_the_chosen_fixed_slot(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video"}],
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }
        call = python_types.SimpleNamespace(
            id="callback",
            data="slot_2026-12-05_19",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )

        with patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(
            bot, "tehran_now", return_value=datetime(2026, 12, 4, 10)
        ):
            bot.cb_slot(call)

        self.assertEqual(
            bot.user_data[user_id]["schedule_iso"], "2026-12-05T19:00:00"
        )
        self.assertTrue(bot.user_data[user_id]["schedule_fixed_slot"])
        self.assertIn("19:00", bot.user_data[user_id]["schedule_display"])

    def test_schedule_picker_keeps_publish_now_option(self):
        user_id = 123
        bot.user_data[user_id] = {
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
        }
        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot,
            "get_schedule_settings",
            return_value={"weekdays": [0, 2, 5], "hours": [12, 19]},
        ), patch.object(bot, "get_content_models", return_value=[]), patch.object(
            bot,
            "tehran_now",
            return_value=datetime(2026, 12, 4, 10),
        ):
            bot.show_publish_picker(user_id)

        callbacks = [
            button.callback_data
            for row in bot.bot.sent_messages[-1][2]["reply_markup"].keyboard
            for button in row
        ]
        self.assertEqual(callbacks[0], "publish_now")

    def test_confirm_starts_background_upload_without_waiting(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video", "message_id": 1}],
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "caption": "کپشن",
            "schedule_display": "همین الان",
            "schedule_iso": "2026-12-04T10:30:00",
            "schedule_publish_now": True,
            "schedule_fixed_slot": False,
            "post_type": "feed",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot, "get_content_models", return_value=[]
        ), patch.object(
            bot, "save_post", return_value={"id": 18, "idempotency_key": "key"}
        ) as save_post, patch.object(
            bot, "upload_media"
        ) as upload, patch.object(
            bot.threading, "Thread"
        ) as thread:
            bot.cb_confirm(call)

        upload.assert_not_called()
        thread.return_value.start.assert_called_once()
        save_post.assert_called_once_with(
            user_id,
            "پیج فروشگاه",
            "کپشن",
            "همین الان",
            account_id="page-1",
            schedule_iso="2026-12-04T10:30:00",
            content_model=None,
            account_key_index=0,
            status="uploading",
            post_type="feed",
            media_files=[{"file_id": "video", "type": "video", "message_id": 1}],
        )
        self.assertIn("در پس‌زمینه", bot.bot.sent_messages[-1][1])

    def test_story_batch_uploads_and_publishes_strictly_in_message_order(self):
        user_id = 123
        post = {
            "id": 31,
            "idempotency_key": "batch-key",
            "post_type": "story",
            "account": "پیج فروشگاه",
            "account_id": "page-1",
            "zernio_api_key": "test-key",
            "schedule_iso": "2026-12-10T19:00:00",
            "media_files": [
                {"file_id": "second-sent", "type": "image", "message_id": 20},
                {"file_id": "first-sent", "type": "video", "message_id": 10},
            ],
        }
        scheduled_requests = []
        operation_order = []

        def schedule(caption, items, schedule_at, account_id, **kwargs):
            operation_order.append(f"schedule:{len(scheduled_requests) + 1}")
            scheduled_requests.append((items[0]["url"], schedule_at, kwargs))
            return True, {"post_id": f"remote-{len(scheduled_requests)}"}

        def check_status(remote_id, _api_key):
            operation_order.append(f"published:{remote_id}")
            return "published", None

        with patch.object(
            bot, "get_user_post", return_value={"status": "uploading"}
        ), patch.object(
            bot,
            "upload_media",
            side_effect=[
                ("uploaded-first", None),
                ("uploaded-second", None),
            ],
        ) as upload, patch.object(
            bot, "schedule_post_on_zernio", side_effect=schedule
        ), patch.object(
            bot, "get_scheduled_post_status", side_effect=check_status
        ), patch.object(
            bot, "update_post_fields"
        ) as update_fields, patch.object(
            bot.threading, "Event"
        ), patch.object(
            bot, "tehran_now", return_value=datetime(2026, 12, 11, 0)
        ):
            bot._process_post_in_background(user_id, post, post)

        self.assertEqual(
            [call.args[1] for call in upload.call_args_list],
            ["first-sent", "second-sent"],
        )
        self.assertEqual(
            [entry[0] for entry in scheduled_requests],
            ["uploaded-first", "uploaded-second"],
        )
        self.assertEqual(
            [entry[1] for entry in scheduled_requests],
            ["2026-12-10T19:00:00", None],
        )
        self.assertEqual(
            [entry[2]["idempotency_key"] for entry in scheduled_requests],
            ["batch-key-story-0", "batch-key-story-1"],
        )
        self.assertEqual(
            operation_order,
            [
                "schedule:1",
                "published:remote-1",
                "schedule:2",
                "published:remote-2",
            ],
        )
        self.assertTrue(any(
            call.kwargs.get("status") == "pending"
            for call in update_fields.call_args_list
        ))

    def test_story_publication_stops_after_first_unpublished_story(self):
        user_id = 123
        post = {
            "id": 32,
            "idempotency_key": "batch-key",
            "post_type": "story",
            "account": "پیج",
            "account_id": "page-1",
            "zernio_api_key": "test-key",
            "schedule_iso": None,
            "media_files": [
                {"file_id": "first", "type": "image", "message_id": 1},
                {"file_id": "second", "type": "image", "message_id": 2},
            ],
        }
        schedule = Mock(return_value=(True, {"post_id": "remote-first"}))

        with patch.object(
            bot, "get_user_post", return_value={"status": "uploading"}
        ), patch.object(
            bot, "upload_media", side_effect=[
                ("uploaded-first", None), ("uploaded-second", None)
            ]
        ), patch.object(
            bot, "schedule_post_on_zernio", schedule
        ), patch.object(
            bot,
            "get_scheduled_post_status",
            return_value=("failed", "پست در اینستاگرام رد شد"),
        ), patch.object(
            bot, "update_post_fields"
        ) as update_fields, patch.object(
            bot, "_notify_confirm_failure"
        ):
            bot._process_post_in_background(user_id, post, post)

        schedule.assert_called_once()
        self.assertTrue(any(
            call.kwargs.get("status") == "failed"
            and "استوری‌های بعدی ثبت نشدند" in call.kwargs.get("error_message", "")
            for call in update_fields.call_args_list
        ))

    def test_confirm_returns_immediately_for_story_upload(self):
        user_id = 123
        files = [
            {"file_id": "later-image", "type": "image", "message_id": 20},
            {"file_id": "first-video", "type": "video", "message_id": 10},
        ]
        bot.user_data[user_id] = {
            "files": files,
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "caption": "",
            "schedule_display": "همین الان",
            "schedule_iso": None,
            "schedule_publish_now": False,
            "schedule_fixed_slot": False,
            "post_type": "story",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot, "get_content_models", return_value=[]
        ), patch.object(
            bot, "save_post", return_value={"id": 40}
        ) as save_post, patch.object(
            bot, "upload_media"
        ) as upload, patch.object(
            bot.threading, "Thread"
        ) as thread:
            bot.cb_confirm(call)

        upload.assert_not_called()
        thread.return_value.start.assert_called_once()
        self.assertEqual(
            [item["file_id"] for item in save_post.call_args.kwargs["media_files"]],
            ["first-video", "later-image"],
        )

    def _render(self, render, published=None, scheduled=None, local=(), now=None):
        """Run a week view against fake Zernio data; return the sent texts."""
        accounts = [
            {"_id": "a1", "name": "Page One", "_zernio_api_key": "key-1"},
            {"_id": "a2", "name": "Page Two", "_zernio_api_key": "key-2"},
        ]
        self.calls = []

        def fake(data):
            def read(account_id, api_key, **kwargs):
                self.calls.append((account_id, api_key, kwargs))
                return (data or {}).get(account_id, ([], None))
            return read

        zernio = python_types.ModuleType("zernio")
        zernio.list_published_posts = fake(published)
        zernio.list_scheduled_posts = fake(scheduled)
        zernio.get_zernio_accounts = lambda: accounts
        self.photos = []
        with patch.dict(sys.modules, {"zernio": zernio}), \
                patch.object(bot, "get_zernio_accounts", return_value=accounts), \
                patch.object(bot, "get_user_posts", return_value=list(local)), \
                patch.object(bot, "tehran_now", return_value=now), \
                patch.object(bot.bot, "send_photo", create=True,
                             side_effect=lambda c, f, **k: self.photos.append((f, k))), \
                patch.object(bot.bot, "send_video", create=True,
                             side_effect=lambda c, f, **k: self.photos.append((f, k))), \
                patch.object(bot.bot, "send_document", create=True):
            render(123)
        return [text for _, text, _ in bot.bot.sent_messages]

    def test_week_bounds_run_saturday_to_saturday(self):
        for now in (datetime(2026, 12, 26), datetime(2026, 12, 30, 19), datetime(2027, 1, 1, 23, 59)):
            self.assertEqual(
                bot.current_week_bounds(now),
                (datetime(2026, 12, 26), datetime(2027, 1, 2)),
            )
        self.assertEqual(bot.current_week_bounds(datetime(2027, 1, 2))[0], datetime(2027, 1, 2))

    def test_week_status_shows_published_posts_per_page_for_this_week_only(self):
        def post(zid, published, kind="feed"):
            return {"zernio_id": zid, "published_utc": published, "scheduled_utc": None,
                    "post_type": kind, "caption": f"caption {zid}", "account_id": "a1"}

        texts = self._render(
            bot.render_week_status,
            published={"a1": ([
                post("late", "2026-12-28T15:30:00.000Z", "reel"),
                # 20:30 UTC Friday is already Saturday 00:00 in Tehran.
                post("first", "2026-12-25T20:30:00.000Z"),
                post("last-week", "2026-12-25T20:29:00.000Z"),
            ], None)},
            local=[{"zernio_post_id": "late", "media_files": [{"file_id": "tg", "type": "video"}]}],
            now=datetime(2026, 12, 30, 19),
        )
        joined = "\n".join(texts)
        self.assertIn("Days: Saturday, Monday", joined)
        self.assertIn("caption first", joined)
        self.assertNotIn("last-week", joined)
        self.assertIn("📱 Page Two\nNothing published this week.", texts)
        self.assertEqual(self.photos[0][0], "tg")
        self.assertIn("🕒 19:00 — Reel", self.photos[0][1]["caption"])
        self.assertIsNone(self.photos[0][1]["reply_markup"])
        # Each page is read only with its own key.
        self.assertEqual([c[:2] for c in self.calls], [("a1", "key-1"), ("a2", "key-2")])
        self.assertEqual(self.calls[0][2]["since_utc"], datetime(2026, 12, 25, 20, 30))

    def test_week_status_reports_failed_read_instead_of_an_empty_week(self):
        texts = self._render(
            bot.render_week_status, published={"a1": ([], "HTTP 401")},
            now=datetime(2026, 12, 30, 19))
        self.assertNotIn("📱 Page One\nNothing published this week.", texts)
        self.assertIn("• Page One: HTTP 401", texts[-1])

    def test_week_plan_is_fully_english(self):
        texts = self._render(
            bot.render_week_plan,
            scheduled={"a1": ([{
                "zernio_id": "z1", "scheduled_utc": "2026-12-31T15:30:00Z",
                "post_type": "feed", "caption": "hi", "account_id": "a1",
            }], None), "a2": ([], "HTTP 500")},
            local=[{"id": 1, "status": "pending", "zernio_post_id": "z1", "post_type": "feed"}],
            now=datetime(2026, 12, 30, 19),
        )
        buttons = [b.text for row in bot.bot.sent_messages[-1][2]["reply_markup"].keyboard for b in row]
        self.assertIn("📆 Thursday 31/12", texts)
        self.assertIn("🕒 19:00 — Post", texts[-1])
        self.assertNotRegex("\n".join(texts + buttons), "[\u0600-\u06ff]")

    def test_menu_replaces_post_list_with_week_status(self):
        buttons = {b.callback_data: b.text for row in bot.main_menu().keyboard for b in row}
        self.assertIn("وضعیت موجود", buttons["menu_week_status"])
        self.assertNotIn("menu_list", buttons)

    def test_retry_failed_post_restores_saved_media_and_starts_recovery_flow(self):
        user_id = 123
        post = {
            "id": 2,
            "status": "failed",
            "post_type": "feed",
            "caption": "کپشن قبلی",
            "content_model": "ریلز",
            "media_files": [{"file_id": "video", "type": "video", "message_id": 4}],
        }
        call = python_types.SimpleNamespace(
            id="callback-1",
            data="retryfailed_2",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id),
            ),
        )

        with patch.object(bot, "get_user_post", return_value=post), patch.object(
            bot, "continue_after_type"
        ) as continue_flow:
            bot.cb_retry_failed_post(call)

        self.assertEqual(bot.user_data[user_id]["caption"], "کپشن قبلی")
        self.assertEqual(
            bot.user_data[user_id]["files"],
            [{"file_id": "video", "type": "video", "message_id": 4}],
        )
        continue_flow.assert_called_once_with(user_id)

    def test_retry_failed_post_without_saved_media_asks_for_reupload(self):
        user_id = 123
        call = python_types.SimpleNamespace(
            id="callback-1",
            data="retryfailed_2",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id),
            ),
        )

        with patch.object(
            bot,
            "get_user_post",
            return_value={"id": 2, "status": "failed", "post_type": "feed"},
        ), patch.object(bot, "continue_after_type") as continue_flow:
            bot.cb_retry_failed_post(call)

        self.assertIn("/done", bot.bot.sent_messages[-1][1])
        self.assertEqual(bot.user_data[user_id]["files"], [])
        continue_flow.assert_not_called()

    def test_post_edit_steps_queue_caption_time_and_cover_updates(self):
        user_id = 123
        post = {"id": 8, "status": "pending", "zernio_post_id": "remote-8"}
        bot.post_edit_data[user_id] = {"post_id": 8, "type": "caption"}
        caption_message = self.message(user_id, text="کپشن تازه")
        with patch.object(bot, "_find_editable_post", return_value=post), patch.object(
            bot, "_start_post_update"
        ) as start_update:
            bot.step_post_caption(caption_message)
        self.assertEqual(start_update.call_args.args[2], {"content": "کپشن تازه"})

        bot.post_edit_data[user_id] = {"post_id": 8, "type": "time"}
        time_message = self.message(user_id, text="2026-12-10 19:00")
        with patch.object(bot, "_find_editable_post", return_value=post), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(
            bot, "tehran_now", return_value=datetime(2026, 12, 3, 10)
        ), patch.object(
            bot, "_start_post_update"
        ) as start_update:
            bot.step_post_time(time_message)
        self.assertEqual(
            start_update.call_args.args[2]["scheduled_for"],
            "2026-12-10T19:00:00",
        )

        bot.post_edit_data[user_id] = {"post_id": 8, "type": "cover"}
        cover_message = self.message(
            user_id,
            photo=[python_types.SimpleNamespace(file_id="cover-file")],
        )
        with patch.object(bot, "_find_editable_post", return_value=post), patch.object(
            bot, "_start_post_update"
        ) as start_update:
            bot.step_post_cover(cover_message)
        self.assertEqual(start_update.call_args.kwargs["cover_file"], "cover-file")

    def test_legacy_post_resolves_its_remote_id_before_editing(self):
        user_id = 123
        post = {
            "id": 8,
            "status": "pending",
            "account_id": "page-1",
            "caption": "کپشن",
            "schedule_iso": "2026-12-10T19:00:00",
        }

        with patch.object(bot, "get_user_post", return_value=post.copy()), patch.object(
            bot, "find_scheduled_post", return_value=("remote-8", "trial")
        ) as find_remote, patch.object(
            bot, "update_post_fields"
        ) as update_fields, patch(
            "zernio.ZERNIO_API_KEYS", ["api-key"]
        ):
            resolved = bot._find_editable_post(user_id, 8)

        self.assertEqual(resolved["zernio_post_id"], "remote-8")
        self.assertEqual(resolved["post_type"], "trial")
        find_remote.assert_called_once_with(
            "page-1", "کپشن", "2026-12-10T19:00:00", "api-key"
        )
        update_fields.assert_called_once_with(
            user_id,
            8,
            zernio_post_id="remote-8",
            post_type="trial",
            account_key_index=0,
        )

    def test_publish_now_remains_available_when_all_schedule_slots_are_taken(self):
        user_id = 123
        bot.user_data[user_id] = {"account_id": "page-1"}
        with patch.object(
            bot, "get_available_schedule_slots", return_value=[]
        ), patch.object(
            bot, "get_content_models", return_value=[]
        ):
            bot.show_publish_picker(user_id)

        markup = bot.bot.sent_messages[-1][2]["reply_markup"]
        self.assertEqual(markup.keyboard[0][0].callback_data, "publish_now")

    def test_publish_now_sets_tehran_timestamp_and_confirms(self):
        user_id = 123
        bot.user_data[user_id] = {"account_id": "page-1"}
        call = python_types.SimpleNamespace(
            id="callback",
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            ),
        )
        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot, "tehran_now", return_value=datetime(2026, 12, 4, 10, 30)
        ), patch.object(bot, "show_confirm") as show_confirm:
            bot.cb_publish_now(call)

        self.assertEqual(
            bot.user_data[user_id]["schedule_iso"], "2026-12-04T10:30:00"
        )
        self.assertTrue(bot.user_data[user_id]["schedule_publish_now"])
        show_confirm.assert_called_once_with(user_id)

    def test_confirm_publishes_now_instead_of_scheduling_for_current_timestamp(self):
        user_id = 123
        caption = "  کپشن تأییدشده\nخط دوم  "
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video", "message_id": 1}],
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "caption": caption,
            "schedule_display": "همین الان",
            "schedule_iso": "2026-12-04T10:30:00",
            "schedule_publish_now": True,
            "schedule_fixed_slot": False,
            "post_type": "feed",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )
        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot,
            "get_content_models",
            return_value=[],
        ), patch.object(
            bot, "upload_media", return_value=("media-url", "")
        ), patch.object(
            bot, "save_post", return_value={"id": 8}
        ) as save_post, patch.object(
            bot, "schedule_post_on_zernio", return_value=(True, {})
        ) as schedule, patch.object(
            bot.threading, "Thread", ImmediateThread
        ):
            bot.cb_confirm(call)

        self.assertEqual(schedule.call_args.args[2], None)
        self.assertEqual(schedule.call_args.args[0], caption)
        save_post.assert_called_once_with(
            user_id,
            "پیج فروشگاه",
            caption,
            "همین الان",
            account_id="page-1",
            schedule_iso="2026-12-04T10:30:00",
            content_model=None,
            account_key_index=0,
            status="uploading",
            post_type="feed",
            media_files=[{
                "file_id": "video",
                "type": "video",
                "message_id": 1,
            }],
        )

    def test_schedule_connection_reset_keeps_post_pending_and_warns_about_duplicate(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video", "message_id": 1}],
            "account_id": "page-1",
            "account_name": "زیبا مهدی",
            "caption": "کپشن",
            "schedule_display": "همین الان",
            "schedule_iso": "2026-12-04T10:30:00",
            "schedule_publish_now": True,
            "schedule_fixed_slot": False,
            "post_type": "trial",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(bot, "get_user_posts", return_value=[]), patch.object(
            bot, "get_content_models", return_value=[]
        ), patch.object(
            bot, "upload_media", return_value=("media-url", "")
        ), patch.object(
            bot, "save_post", return_value={"id": 9}
        ), patch.object(
            bot,
            "schedule_post_on_zernio",
            side_effect=bot.ZernioScheduleOutcomeUnknown(
                "ارتباط با زرنیو هنگام ثبت درخواست قطع شد و پاسخ نهایی دریافت نشد."
            ),
        ), patch.object(
            bot, "update_post_fields"
        ) as update_fields, patch.object(
            bot.threading, "Thread", ImmediateThread
        ):
            bot.cb_confirm(call)

        update_fields.assert_any_call(
            user_id, 9, status="pending", error_message=ANY
        )
        self.assertTrue(any(
            "ممکن است پست در زرنیو ثبت شده باشد" in text
            for _, text, _ in bot.bot.sent_messages
        ))
        self.assertTrue(any(
            "وضعیت را در زرنیو بررسی کن" in text
            for _, text, _ in bot.bot.sent_messages
        ))

    def test_unknown_schedule_outcome_is_reconciled_without_resending(self):
        user_id = 123
        caption = "  کپشن تأییدشده\nخط دوم  "
        post = {"id": 11, "idempotency_key": "stable-key"}
        data = {
            "files": [{"file_id": "video", "type": "video", "message_id": 1}],
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "account_key_index": 0,
            "zernio_api_key": "api-key",
            "caption": caption,
            "schedule_iso": "2026-12-10T19:00:00",
            "schedule_display": "پنج‌شنبه ساعت ۱۹",
            "post_type": "feed",
        }

        with patch.object(
            bot, "upload_media", return_value=("media-url", "")
        ), patch.object(
            bot,
            "schedule_post_on_zernio",
            side_effect=bot.ZernioScheduleOutcomeUnknown("قطع ارتباط"),
        ) as schedule, patch.object(
            bot, "find_scheduled_post", return_value=("remote-11", "feed")
        ) as find_post, patch.object(
            bot, "update_post_fields", return_value=True
        ) as update_fields:
            bot._process_post_in_background(user_id, post, data)

        self.assertEqual(schedule.call_args.args[0], caption)
        find_post.assert_called_once_with(
            "page-1", caption, "2026-12-10T19:00:00", "api-key"
        )
        update_fields.assert_any_call(
            user_id,
            11,
            status="pending",
            error_message=None,
            zernio_post_id="remote-11",
            media_items=[{"type": "video", "url": "media-url"}],
            post_type="feed",
        )
        self.assertTrue(any(
            "در زرنیو پیدا و زمان‌بندی آن تأیید شد" in text
            for _, text, _ in bot.bot.sent_messages
        ))
        self.assertFalse(any(
            "برای جلوگیری از تکرار" in text
            for _, text, _ in bot.bot.sent_messages
        ))

    def test_upload_connection_reset_reports_the_stage_without_traceback(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{"file_id": "video", "type": "video", "message_id": 1}],
            "account_id": "page-1",
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "post_type": "trial",
            "schedule_publish_now": True,
            "schedule_iso": "2026-12-04T10:30:00",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(
            bot, "upload_media", side_effect=bot.requests.ConnectionError("reset")
        ), patch.object(
            bot, "get_user_posts", return_value=[]
        ), patch.object(
            bot, "get_content_models", return_value=[]
        ), patch.object(
            bot, "save_post", return_value={"id": 10, "idempotency_key": "key"}
        ), patch.object(
            bot, "update_post_fields"
        ), patch.object(
            bot.threading, "Thread", ImmediateThread
        ), patch("builtins.print") as print_log:
            bot.cb_confirm(call)

        self.assertTrue(any(
            "آپلود فایل 1 از 1" in text
            for _, text, _ in bot.bot.sent_messages
        ))
        self.assertTrue(any(
            "پست به زرنیو ارسال نشده است" in text
            for _, text, _ in bot.bot.sent_messages
        ))
        self.assertNotIn("reset", str(print_log.call_args_list))

    def test_confirm_persists_account_slot_and_frees_failed_schedule(self):
        user_id = 123
        bot.user_data[user_id] = {
            "files": [{
                "file_id": "video",
                "type": "video",
                "message_id": 1,
            }],
            "account_id": "page-1",
            "account_name": "پیج فروشگاه",
            "caption": "کپشن",
            "content_model": "پست اسلایدی",
            "schedule_display": "جمعه 4/12 ساعت 19:00",
            "schedule_iso": "2026-12-04T19:00:00",
            "schedule_fixed_slot": True,
            "post_type": "feed",
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(
            bot, "get_user_posts", return_value=[{
                "account_id": "page-1",
                "schedule_iso": "2026-12-02T12:00:00",
                "content_model": "ریلز آموزشی",
            }]
        ), patch.object(
            bot, "tehran_now", return_value=datetime(2026, 12, 4, 10)
        ), patch.object(
            bot,
            "get_content_models",
            return_value=["ریلز آموزشی", "پست اسلایدی", "رضایت مراجع"],
        ), patch.object(
            bot, "upload_media", return_value=("media-url", "")
        ), patch.object(
            bot, "save_post", return_value={"id": 7}
        ) as save_post, patch.object(
            bot, "schedule_post_on_zernio", return_value=(False, "HTTP 400")
        ), patch.object(
            bot, "update_post_fields"
        ) as update_fields, patch.object(
            bot.threading, "Thread", ImmediateThread
        ):
            bot.cb_confirm(call)

        save_post.assert_called_once_with(
            user_id,
            "پیج فروشگاه",
            "کپشن",
            "جمعه 4/12 ساعت 19:00",
            account_id="page-1",
            schedule_iso="2026-12-04T19:00:00",
            content_model="پست اسلایدی",
            account_key_index=0,
            status="uploading",
            post_type="feed",
            media_files=[{
                "file_id": "video",
                "type": "video",
                "message_id": 1,
            }],
        )
        update_fields.assert_any_call(
            user_id, 7, status="failed", error_message=ANY
        )

    def test_start_menu_exposes_caption_and_schedule_settings(self):
        callbacks = [
            button.callback_data
            for row in bot.main_menu().keyboard
            for button in row
        ]

        self.assertIn("menu_caption_templates", callbacks)
        self.assertIn("menu_schedule_settings", callbacks)
        self.assertIn("menu_content_models", callbacks)

    def test_schedule_settings_screen_shows_current_days_and_times(self):
        with patch.object(
            bot,
            "get_schedule_settings",
            return_value={"weekdays": [0, 2, 5], "hours": [12, 19]},
        ):
            bot.show_schedule_settings(123)

        keyboard = bot.bot.sent_messages[-1][2]["reply_markup"].keyboard
        callbacks = [button.callback_data for row in keyboard for button in row]
        self.assertEqual(callbacks[:7], [
            "publish_day_0", "publish_day_1", "publish_day_2",
            "publish_day_3", "publish_day_4", "publish_day_5", "publish_day_6",
        ])
        self.assertEqual(callbacks[-2:], ["publish_hour_19", "menu_home"])


if __name__ == "__main__":
    unittest.main()
