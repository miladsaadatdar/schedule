import importlib
import sys
import types as python_types
import unittest
from datetime import datetime
from unittest.mock import Mock, patch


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
    database_module.cancel_post = lambda *args, **kwargs: True
    database_module.update_post_status = lambda *args, **kwargs: True
    zernio_module = python_types.ModuleType("zernio")
    zernio_module.schedule_post_on_zernio = lambda *args, **kwargs: (True, {})
    zernio_module.upload_media = lambda *args, **kwargs: ("url", None)
    zernio_module.get_zernio_accounts = lambda: []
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
        bot.media_feedback_timers.clear()
        bot.bot.cleared_chats.clear()
        bot.bot.sent_messages.clear()
        bot.bot.next_steps.clear()
        bot.bot.answered_callbacks.clear()
        bot.bot.edited_markups.clear()

    def message(self, user_id, text=None, photo=None, video=None, document=None):
        return python_types.SimpleNamespace(
            chat=python_types.SimpleNamespace(id=user_id),
            text=text,
            photo=photo,
            video=video,
            document=document,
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
        })
        bot._cancel_media_feedback_locked(user_id)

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
            "schedule_fixed_slot": True,
        }
        call = python_types.SimpleNamespace(
            message=python_types.SimpleNamespace(
                chat=python_types.SimpleNamespace(id=user_id), message_id=55
            )
        )

        with patch.object(bot, "upload_media", return_value=("", "Safe actionable reason")) as upload:
            bot.cb_confirm(call)

        upload.assert_called_once_with(
            bot.bot, "video-id", "video", mime_type="video/mp4",
            file_name="clip.mp4", api_key=None,
        )
        self.assertIn("Safe actionable reason", bot.bot.sent_messages[-1][1])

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
            "caption_accept", "caption_edit_generated", "caption_regenerate"
        ])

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
                ("2026-12-07", 12),
                ("2026-12-07", 19),
                ("2026-12-09", 12),
                ("2026-12-09", 19),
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
            [("2026-12-07", 19)],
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
            "schedule_display": "شنبه 5/12 ساعت 19:00",
            "schedule_iso": "2026-12-05T19:00:00",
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
            bot, "schedule_post_on_zernio", return_value=(False, "HTTP 500")
        ), patch.object(
            bot, "update_post_status"
        ) as update_status:
            bot.cb_confirm(call)

        save_post.assert_called_once_with(
            user_id,
            "پیج فروشگاه",
            "کپشن",
            "شنبه 5/12 ساعت 19:00",
            account_id="page-1",
            schedule_iso="2026-12-05T19:00:00",
            content_model="پست اسلایدی",
        )
        update_status.assert_called_once_with(7, "failed", user_id=user_id)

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
        self.assertEqual(callbacks[-3:], [
            "publish_hour_12", "publish_hour_19", "menu_home"
        ])


if __name__ == "__main__":
    unittest.main()
