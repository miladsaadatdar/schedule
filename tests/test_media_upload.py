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
            patch.object(zernio, "R2_ACCOUNT_ID", None),
            patch.object(zernio, "R2_BUCKET", None),
            patch.object(zernio, "R2_ACCESS_KEY_ID", None),
            patch.object(zernio, "R2_SECRET_ACCESS_KEY", None),
            patch.object(zernio, "R2_PUBLIC_URL", None),
            patch.object(zernio, "R2_STORAGE_CONFIGURED", False),
            patch.object(zernio, "R2_STORAGE_PARTIAL", False),
            patch.object(zernio, "ZERNIO_API_KEYS", []),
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

    @patch("zernio.boto3.client")
    def test_r2_upload_supports_81mb_video_and_sets_content_type(self, client_factory):
        video_data = b"x" * (81 * 1024 * 1024)
        client = client_factory.return_value
        client.put_object.return_value = {}
        r2_config = (
            patch.object(zernio, "R2_ACCOUNT_ID", "account-id"),
            patch.object(zernio, "R2_BUCKET", "temporary-media"),
            patch.object(zernio, "R2_ACCESS_KEY_ID", "r2-access-key"),
            patch.object(zernio, "R2_SECRET_ACCESS_KEY", "r2-secret"),
            patch.object(zernio, "R2_PUBLIC_URL", "https://pub.example/"),
            patch.object(zernio, "R2_STORAGE_CONFIGURED", True),
        )
        for patcher in r2_config:
            patcher.start()
            self.addCleanup(patcher.stop)

        with patch.object(
            zernio, "_download_from_telegram", return_value=(video_data, "")
        ):
            url, error = zernio.upload_media(
                FakeBot(), "video-id", "video", "video/mp4", "clip.mp4"
            )

        self.assertEqual(error, "")
        self.assertTrue(url.startswith("https://pub.example/media/"))
        kwargs = client.put_object.call_args.kwargs
        self.assertEqual(kwargs["Bucket"], "temporary-media")
        self.assertTrue(kwargs["Key"].startswith("media/"))
        self.assertEqual(kwargs["ContentType"], "video/mp4")
        self.assertEqual(len(kwargs["Body"]), 81 * 1024 * 1024)
        client_factory.assert_called_once_with(
            "s3",
            endpoint_url="https://account-id.r2.cloudflarestorage.com",
            aws_access_key_id="r2-access-key",
            aws_secret_access_key="r2-secret",
            region_name="auto",
        )

    @patch("zernio.requests.put")
    @patch("zernio.requests.post")
    def test_zernio_upload_preserves_81mb_video_bytes(self, presign, put):
        video_data = b"x" * (81 * 1024 * 1024)
        presign.return_value = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {
                "uploadUrl": "https://upload.example/signed",
                "publicUrl": "https://media.example/video.mp4",
            },
        )
        put.return_value = SimpleNamespace(ok=True, status_code=200)

        with patch.object(
            zernio, "_download_from_telegram", return_value=(video_data, "")
        ):
            url, error = zernio.upload_media(
                FakeBot(), "video-id", "video", "video/mp4", "clip.mp4",
                api_key="selected-zernio-key",
            )

        self.assertEqual(error, "")
        self.assertEqual(url, "https://media.example/video.mp4")
        presign.assert_called_once()
        presign_args = presign.call_args
        self.assertEqual(
            presign_args.args[0], "https://api.zernio.com/v1/media/presign"
        )
        self.assertTrue(presign_args.kwargs["json"]["filename"].endswith(".mp4"))
        self.assertEqual(
            {key: value for key, value in presign_args.kwargs["json"].items()
             if key != "filename"},
            {"contentType": "video/mp4", "size": 81 * 1024 * 1024},
        )
        self.assertEqual(
            presign_args.kwargs["headers"],
            {
                "Authorization": "Bearer selected-zernio-key",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(presign_args.kwargs["timeout"], 30)
        put.assert_called_once_with(
            "https://upload.example/signed",
            data=video_data,
            headers={"Content-Type": "video/mp4"},
            timeout=300,
        )
        self.assertEqual(len(put.call_args.kwargs["data"]), 81 * 1024 * 1024)

    @patch("zernio.requests.put")
    @patch("zernio.requests.post")
    def test_zernio_upload_rejects_non_https_urls(self, presign, put):
        presign.return_value = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {
                "uploadUrl": "http://upload.example/signed",
                "publicUrl": "https://media.example/video.mp4",
            },
        )
        with patch.object(
            zernio, "_download_from_telegram", return_value=(b"video", "")
        ):
            url, error = zernio.upload_media(
                FakeBot(), "video-id", "video", "video/mp4", "clip.mp4",
                api_key="selected-zernio-key",
            )

        self.assertEqual(url, "")
        self.assertIn("HTTPS", error)
        put.assert_not_called()

    def test_partial_r2_configuration_does_not_fall_back_to_supabase(self):
        with patch.object(zernio, "R2_STORAGE_PARTIAL", True), patch(
            "zernio.requests.post"
        ) as post:
            url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("تنظیمات Cloudflare R2 کامل نیست", error)
        post.assert_not_called()

    def test_r2_rejects_non_https_public_url_before_upload(self):
        with patch.object(zernio, "R2_STORAGE_CONFIGURED", True), patch.object(
            zernio, "R2_PUBLIC_URL", "http://public.example"
        ), patch.object(
            zernio, "_download_from_telegram", return_value=(b"image", "")
        ) as download, patch("zernio.boto3.client") as client_factory:
            url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("R2_PUBLIC_URL", error)
        download.assert_not_called()
        client_factory.assert_not_called()

    def test_r2_upload_error_is_actionable_and_does_not_log_exception_details(self):
        with patch.multiple(
            zernio,
            R2_ACCOUNT_ID="account-id",
            R2_BUCKET="temporary-media",
            R2_ACCESS_KEY_ID="r2-access-key",
            R2_SECRET_ACCESS_KEY="r2-secret",
            R2_PUBLIC_URL="https://pub.example",
            R2_STORAGE_CONFIGURED=True,
        ), patch.object(
            zernio, "_download_from_telegram", return_value=(b"image", "")
        ), patch("zernio.boto3.client") as client_factory:
            client_factory.return_value.put_object.side_effect = RuntimeError(
                "r2-secret https://internal.example/private"
            )
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                url, error = zernio.upload_media(FakeBot(), "file-id")

        self.assertEqual(url, "")
        self.assertIn("آپلود به Cloudflare R2 ناموفق شد", error)
        self.assertNotIn("r2-secret", error)
        self.assertNotIn("internal.example", output.getvalue())
        self.assertNotIn("r2-secret", output.getvalue())

    @patch("zernio.requests.post")
    def test_schedule_logs_do_not_include_media_urls_or_response_body(self, post):
        media_url = "https://public.example/media/secret-file.mp4"
        post.return_value = SimpleNamespace(
            status_code=200, ok=True, text=f'{{"url":"{media_url}"}}'
        )
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            success, response = zernio.schedule_post_on_zernio(
                "caption",
                [{"type": "video", "url": media_url}],
                "2026-10-14T12:00:00",
                "account-id",
                api_key="zernio-secret",
            )

        self.assertTrue(success)
        self.assertEqual(response, "HTTP 200")
        self.assertNotIn(media_url, output.getvalue())
        self.assertNotIn("zernio-secret", output.getvalue())
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["scheduledFor"], "2026-10-14T12:00:00+03:30")
        self.assertEqual(payload["timezone"], "Asia/Tehran")

    @patch("zernio.requests.post")
    def test_schedule_can_return_remote_id_and_uses_retry_key(self, post):
        post.return_value = SimpleNamespace(
            status_code=201,
            ok=True,
            json=lambda: {"post": {"_id": "zernio-post-123"}},
        )
        caption = "  کپشن تأییدشده\nخط دوم  "

        success, details = zernio.schedule_post_on_zernio(
            caption,
            [{"type": "video", "url": "https://public.example/video.mp4"}],
            "2026-10-14T12:00:00",
            "account-id",
            api_key="zernio-secret",
            return_details=True,
            idempotency_key="post-key",
        )

        self.assertTrue(success)
        self.assertEqual(details["post_id"], "zernio-post-123")
        self.assertEqual(post.call_args.kwargs["headers"]["Idempotency-Key"], "post-key")
        self.assertEqual(post.call_args.kwargs["json"]["content"], caption)

    @patch("zernio.requests.put")
    def test_update_scheduled_post_sends_caption_time_and_trial_cover(self, put):
        put.return_value = SimpleNamespace(status_code=200, ok=True, text="")

        success, status = zernio.update_scheduled_post(
            "remote-id",
            "account-id",
            "zernio-secret",
            content="کپشن تازه",
            scheduled_for="2026-10-14T19:00:00",
            cover_url="https://public.example/cover.jpg",
            post_type="trial",
        )

        self.assertTrue(success)
        self.assertEqual(status, "HTTP 200")
        self.assertEqual(
            put.call_args.args[0],
            "https://api.zernio.com/v1/posts/remote-id",
        )
        self.assertEqual(put.call_args.kwargs["json"]["content"], "کپشن تازه")
        self.assertEqual(
            put.call_args.kwargs["json"]["scheduledFor"],
            "2026-10-14T19:00:00+03:30",
        )
        self.assertEqual(put.call_args.kwargs["json"]["timezone"], "Asia/Tehran")
        self.assertEqual(
            put.call_args.kwargs["json"]["platforms"][0]["platformSpecificData"],
            {
                "instagramThumbnail": "https://public.example/cover.jpg",
                "contentType": "reel",
                "trialParams": {"graduationStrategy": "MANUAL"},
            },
        )

    @patch("zernio.requests.get")
    def test_find_scheduled_post_matches_legacy_entry_exactly(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            ok=True,
            json=lambda: {
                "posts": [{
                    "_id": "remote-trial",
                    "content": "کپشن",
                    "scheduledFor": "2026-10-14T15:30:00Z",
                    "platforms": [{
                        "accountId": "account-id",
                        "platformSpecificData": {
                            "contentType": "reel",
                            "trialParams": {"graduationStrategy": "MANUAL"},
                        },
                    }],
                }],
            },
        )

        match = zernio.find_scheduled_post(
            "account-id", "کپشن", "2026-10-14T19:00:00", "zernio-secret"
        )

        self.assertEqual(match, ("remote-trial", "trial"))
        self.assertEqual(
            get.call_args.kwargs["params"]["status"],
            "scheduled",
        )

    @patch("zernio.requests.get")
    def test_story_status_lookup_returns_failure_reason(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            ok=True,
            json=lambda: {
                "post": {
                    "status": "failed",
                    "platforms": [{
                        "status": "failed",
                        "errorMessage": "Instagram rejected the story",
                    }],
                },
            },
        )

        status, error = zernio.get_scheduled_post_status("post-1", "api-key")

        self.assertEqual(status, "failed")
        self.assertEqual(error, "Instagram rejected the story")
        self.assertEqual(
            get.call_args.args[0],
            "https://api.zernio.com/v1/posts/post-1",
        )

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

    @patch(
        "zernio.requests.post",
        side_effect=requests.ConnectionError("connection reset"),
    )
    def test_schedule_connection_reset_is_reported_as_unknown_outcome(self, post):
        with self.assertRaises(zernio.ZernioScheduleOutcomeUnknown):
            zernio.schedule_post_on_zernio(
                "caption",
                [{"type": "video", "url": "https://public.example/video.mp4"}],
                "2026-10-14T12:00:00",
                "account-id",
                post_type="trial",
                api_key="zernio-secret",
            )

    @patch("zernio.requests.post")
    def test_schedule_server_error_is_reported_as_unknown_outcome(self, post):
        post.return_value.status_code = 500
        post.return_value.ok = False

        with self.assertRaises(zernio.ZernioScheduleOutcomeUnknown) as error:
            zernio.schedule_post_on_zernio(
                "caption",
                [{"type": "video", "url": "https://public.example/video.mp4"}],
                "2026-10-14T12:00:00",
                "account-id",
                post_type="trial",
                api_key="zernio-secret",
            )

        self.assertIn("HTTP 500", error.exception.user_message)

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
