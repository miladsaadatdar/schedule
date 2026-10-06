import contextlib
import io
import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import requests

import zernio


class FakeBot:
    def __init__(self, file_bytes=b"telegram-file"):
        self.file_bytes = file_bytes

    def get_file(self, file_id):
        return SimpleNamespace(file_path="telegram/path")

    def download_file(self, file_path):
        return self.file_bytes


def successful_response(status_code=201, text=""):
    return SimpleNamespace(status_code=status_code, text=text)


class MediaUploadTests(unittest.TestCase):
    def setUp(self):
        self.env = (
            patch.object(zernio, "SUPABASE_URL", "https://storage.example"),
            patch.object(zernio, "SUPABASE_KEY", "supabase-secret"),
            patch.object(zernio, "TELEGRAM_TOKEN", "telegram-secret"),
            patch.object(zernio, "TELEGRAM_API_ID", "1234"),
            patch.object(zernio, "TELEGRAM_API_HASH", "api-hash"),
        )
        for patcher in self.env:
            patcher.start()
            self.addCleanup(patcher.stop)

    @patch("zernio.subprocess.run")
    @patch("zernio.requests.post")
    def test_small_file_uses_bot_api_and_preserves_document_mime_and_extension(
        self, post, run
    ):
        post.return_value = successful_response()

        url, error = zernio.upload_media(
            FakeBot(), "document-id", "image", "image/png", "poster.png"
        )

        self.assertEqual(error, "")
        self.assertTrue(url.endswith(".png"))
        self.assertEqual(post.call_args.kwargs["data"], b"telegram-file")
        self.assertEqual(post.call_args.kwargs["headers"]["Content-Type"], "image/png")
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"],
            "Bearer supabase-secret",
        )
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"],
            f"Bearer {zernio.SUPABASE_KEY}",
        )
        run.assert_not_called()

    @patch("zernio.requests.post")
    @patch("zernio.subprocess.run")
    def test_oversized_video_uses_pyrogram_and_cleans_temporary_file(self, run, post):
        bot = FakeBot()
        bot.get_file = lambda file_id: (_ for _ in ()).throw(
            RuntimeError("Bad Request: FILE_IS_TOO_BIG")
        )
        post.return_value = successful_response()
        output_paths = []

        def download_with_pyrogram(command, **kwargs):
            output_path = command[-1]
            output_paths.append(output_path)
            self.assertEqual(command[0], zernio.sys.executable)
            self.assertNotIn("telegram-secret", command)
            self.assertEqual(kwargs["env"]["TELEGRAM_TOKEN"], "telegram-secret")
            self.assertEqual(kwargs["env"]["TELEGRAM_API_HASH"], "api-hash")
            with open(output_path, "wb") as output:
                output.write(b"large-video")
            return subprocess.CompletedProcess(command, 0, "OK", "")

        run.side_effect = download_with_pyrogram
        url, error = zernio.upload_media(
            bot, "video-id", "video", "video/quicktime", "holiday.mov"
        )

        self.assertEqual(error, "")
        self.assertTrue(url.endswith(".mov"))
        self.assertEqual(post.call_args.kwargs["data"], b"large-video")
        self.assertEqual(
            post.call_args.kwargs["headers"]["Content-Type"], "video/quicktime"
        )
        self.assertTrue(output_paths)
        self.assertFalse(os.path.exists(output_paths[0]))

    def test_oversized_file_without_mtproto_credentials_is_actionable(self):
        bot = FakeBot()
        bot.get_file = lambda file_id: (_ for _ in ()).throw(
            RuntimeError("Bad Request: file is too big")
        )
        with patch.object(zernio, "TELEGRAM_API_ID", None), patch.object(
            zernio, "TELEGRAM_API_HASH", None
        ), patch("zernio.requests.post") as post:
            url, error = zernio.upload_media(bot, "large-id")

        self.assertEqual(url, "")
        self.assertIn("محدودیت دانلود مستقیم تلگرام", error)
        self.assertIn("TELEGRAM_API_ID", error)
        self.assertIn("TELEGRAM_API_HASH", error)
        post.assert_not_called()

    @patch("zernio.requests.post")
    @patch("zernio.subprocess.run")
    def test_pyrogram_failure_is_reported_and_temporary_file_is_removed(self, run, post):
        bot = FakeBot()
        bot.get_file = lambda file_id: (_ for _ in ()).throw(
            RuntimeError("file is too big")
        )
        output_paths = []

        def fail_download(command, **kwargs):
            output_paths.append(command[-1])
            return subprocess.CompletedProcess(command, 1, "", "AUTH_KEY_UNREGISTERED")

        run.side_effect = fail_download
        url, error = zernio.upload_media(bot, "large-id", "video")

        self.assertEqual(url, "")
        self.assertIn("Pyrogram/MTProto ناموفق", error)
        self.assertIn("TELEGRAM_TOKEN", error)
        self.assertFalse(os.path.exists(output_paths[0]))
        post.assert_not_called()

    @patch("zernio.requests.post")
    @patch("zernio.subprocess.run", side_effect=subprocess.TimeoutExpired("pyrogram", 300))
    def test_pyrogram_timeout_is_actionable_and_cleans_temporary_file(self, run, post):
        bot = FakeBot()
        bot.get_file = lambda file_id: (_ for _ in ()).throw(
            RuntimeError("file is too big")
        )
        temp_files = []
        original_temp_file = zernio.tempfile.NamedTemporaryFile

        def record_temp_file(*args, **kwargs):
            temp_file = original_temp_file(*args, **kwargs)
            temp_files.append(temp_file.name)
            return temp_file

        with patch("zernio.tempfile.NamedTemporaryFile", side_effect=record_temp_file):
            url, error = zernio.upload_media(bot, "large-id", "video")

        self.assertEqual(url, "")
        self.assertIn("بیش از حد طول کشید", error)
        self.assertFalse(os.path.exists(temp_files[0]))
        post.assert_not_called()

    @patch("zernio.requests.post")
    def test_supabase_http_errors_are_distinguished_and_body_is_safely_logged(
        self, post
    ):
        for status_code, expected in (
            (403, "مجوز نوشتن"),
            (413, "محدودیت Storage"),
        ):
            with self.subTest(status_code=status_code):
                post.return_value = successful_response(
                    status_code, "supabase-secret " + ("x" * 500)
                )
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    url, error = zernio.upload_media(FakeBot(), "file-id")

                self.assertEqual(url, "")
                self.assertIn(expected, error)
                self.assertNotIn("supabase-secret", output.getvalue())
                self.assertLess(len(output.getvalue()), 400)

    @patch("zernio.requests.post")
    def test_supabase_bad_request_shows_known_storage_reason(self, post):
        post.return_value = successful_response(
            400,
            '{"statusCode":"400","error":"InvalidMimeType",'
            '"message":"Invalid MIME type: image/gif"}',
        )

        url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("HTTP 400", error)
        self.assertIn("InvalidMimeType", error)
        self.assertIn("نوع فایل ارسالی برای Storage مجاز نیست", error)

    @patch("zernio.requests.post")
    def test_unknown_supabase_error_is_sanitized_before_user_message_and_logging(
        self, post
    ):
        post.return_value = successful_response(
            400,
            '{"error":"StorageError","message":"Policy denied for \'private-name.jpg\'; '
            'users/alice/private-name.jpg; private-name.jpg; '
            'https://storage.example/object?token=secret; Bearer supabase-secret"}',
        )
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("StorageError", error)
        self.assertIn("Policy denied", error)
        self.assertNotIn("private-name.jpg", error)
        self.assertNotIn("users/alice", error)
        self.assertNotIn("storage.example", error)
        self.assertNotIn("supabase-secret", error)
        self.assertNotIn("private-name.jpg", output.getvalue())
        self.assertNotIn("users/alice", output.getvalue())
        self.assertNotIn("supabase-secret", output.getvalue())
        self.assertLess(len(error), 300)

    @patch("zernio.requests.post")
    def test_malformed_html_error_body_is_not_returned_or_logged(self, post):
        post.return_value = successful_response(400, "<html>" + ("secret " * 500))
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertNotIn("<html>", error)
        self.assertNotIn("secret", error)
        self.assertNotIn("<html>", output.getvalue())
        self.assertLess(len(output.getvalue()), 300)

    @patch("zernio.requests.post", side_effect=requests.ConnectionError("offline"))
    def test_supabase_network_failure_has_safe_actionable_message(self, post):
        url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("اتصال به Supabase برقرار نشد", error)

    def test_non_size_telegram_error_does_not_try_mtproto(self):
        bot = FakeBot()
        bot.get_file = lambda file_id: (_ for _ in ()).throw(
            RuntimeError("Unauthorized")
        )
        with patch("zernio.subprocess.run") as run, patch(
            "zernio.requests.post"
        ) as post:
            url, error = zernio.upload_media(bot, "file-id")

        self.assertEqual(url, "")
        self.assertIn("دانلود مستقیم از تلگرام ناموفق", error)
        run.assert_not_called()
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
