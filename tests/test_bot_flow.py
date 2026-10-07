import importlib
import sys
import types as python_types
import unittest
from unittest.mock import Mock, patch


class FakeBot:
    def __init__(self, token):
        self.cleared_chats = []
        self.sent_messages = []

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


def load_bot_module():
    telebot_module = python_types.ModuleType("telebot")
    telebot_module.TeleBot = FakeBot
    telebot_module.types = python_types.SimpleNamespace()
    pyrogram_module = python_types.ModuleType("pyrogram")
    pyrogram_module.__version__ = "test"
    dotenv_module = python_types.ModuleType("dotenv")
    dotenv_module.load_dotenv = lambda: None
    database_module = python_types.ModuleType("database")
    database_module.save_post = lambda *args, **kwargs: None
    database_module.get_user_posts = lambda *args, **kwargs: []
    database_module.cancel_post = lambda *args, **kwargs: True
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
            }]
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


if __name__ == "__main__":
    unittest.main()
