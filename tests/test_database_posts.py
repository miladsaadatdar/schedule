import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import database


class DatabasePostTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "posts.json"
        self.file_patch = patch.object(database, "DB_FILE", str(self.db_path))
        self.file_patch.start()
        self.supabase_patch = patch.object(database, "try_save_to_supabase")
        self.supabase_patch.start()

    def tearDown(self):
        self.supabase_patch.stop()
        self.file_patch.stop()
        self.temp_dir.cleanup()

    def test_active_listing_includes_uploads_for_every_account_and_errors_on_request(self):
        first = database.save_post(
            1, "صفحه اول", "کپشن", "امروز", account_id="page-1",
            status="uploading",
        )
        second = database.save_post(
            1, "صفحه دوم", "کپشن", "فردا", account_id="page-2",
        )
        failed = database.save_post(
            1, "صفحه سوم", "کپشن", "پس‌فردا", account_id="page-3",
            status="failed",
        )
        database.update_post_fields(1, failed["id"], error_message="upload failed")

        self.assertEqual(
            [post["id"] for post in database.get_user_posts(1)],
            [first["id"], second["id"]],
        )
        listed = database.get_user_posts(1, include_failures=True)
        self.assertEqual(len(listed), 3)
        self.assertEqual(listed[-1]["error_message"], "upload failed")

    def test_post_field_updates_are_scoped_to_the_owner(self):
        owner_post = database.save_post(1, "پیج", "کپشن", "امروز")
        other_post = database.save_post(2, "پیج", "کپشن", "امروز")

        self.assertEqual(owner_post["id"], other_post["id"])
        self.assertTrue(database.update_post_fields(2, other_post["id"], caption="جدید"))

        self.assertEqual(database.get_user_post(1, owner_post["id"])["caption"], "کپشن")
        self.assertEqual(database.get_user_post(2, other_post["id"])["caption"], "جدید")

    def test_in_progress_story_batches_are_discoverable_for_restart(self):
        story = database.save_post(
            1,
            "پیج",
            "",
            "فردا",
            status="uploading",
            post_type="story",
            media_files=[{"file_id": "story-file", "message_id": 1}],
        )
        database.save_post(
            1, "پیج", "", "فردا", status="uploading", post_type="feed"
        )

        self.assertEqual(
            database.get_uploading_story_posts(),
            [(1, story)],
        )

    @patch("database.requests.post")
    def test_telegram_file_ids_are_not_sent_to_supabase(self, post_request):
        self.supabase_patch.stop()
        post_request.return_value = SimpleNamespace(status_code=201)
        database.try_save_to_supabase({
            "id": 1,
            "media_files": [{"file_id": "telegram-file-secret"}],
            "caption": "story batch",
        })

        payload = post_request.call_args.kwargs["json"]
        self.assertNotIn("media_files", payload)
        self.assertEqual(payload["caption"], "story batch")


if __name__ == "__main__":
    unittest.main()
