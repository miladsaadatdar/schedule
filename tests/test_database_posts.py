import tempfile
import unittest
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
