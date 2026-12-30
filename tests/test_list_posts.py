import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import zernio


def remote(zid, status):
    return {"_id": zid, "content": zid, "platforms": [
        {"accountId": "a1", "status": status, "publishedAt": "2026-12-28T15:30:00Z",
         "platformSpecificData": {"contentType": "reel"}},
    ]}


class ListPublishedPostsTests(unittest.TestCase):
    def test_reads_every_page_and_skips_posts_that_failed_on_this_account(self):
        pages = [
            {"posts": [remote("p1", "published"), remote("p2", "failed")],
             "pagination": {"nextCursor": "c2"}},
            {"posts": [remote("p3", "published")], "pagination": {}},
        ]
        responses = [Mock(ok=True, json=Mock(return_value=page)) for page in pages]
        with patch.object(zernio.requests, "get", side_effect=responses) as get:
            posts, error = zernio.list_published_posts("a1", "key", datetime(2026, 12, 25, 20, 30))

        self.assertIsNone(error)
        self.assertEqual([p["zernio_id"] for p in posts], ["p1", "p3"])
        self.assertEqual(posts[0]["published_utc"], "2026-12-28T15:30:00Z")
        self.assertEqual(posts[0]["post_type"], "reel")
        params = get.call_args_list[0].kwargs["params"]
        self.assertEqual(params["status"], "published,partial")
        self.assertEqual(params["updatedSince"], "2026-12-25T20:30:00Z")
        self.assertEqual(params["accountId"], "a1")

    def test_unexpected_body_is_an_error_not_an_empty_week(self):
        with patch.object(zernio.requests, "get",
                          return_value=Mock(ok=True, json=Mock(return_value={}))):
            _, error = zernio.list_published_posts("a1", "key", datetime(2026, 12, 25))
        self.assertTrue(error)


if __name__ == "__main__":
    unittest.main()
