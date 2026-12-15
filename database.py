import os
import requests
import uuid
from datetime import datetime

from pgstore import load_state, save_state

from zernio import _shared_config
SUPABASE_URL = _shared_config("supabase_url", "SUPABASE_URL") or "https://vuxuphkjrotimldpvgay.supabase.co"
SUPABASE_KEY = _shared_config("supabase_key", "SUPABASE_KEY")

import threading
DB_LOCK = threading.RLock()

# Posts are stored in the shared Sources Postgres (not a local file), so they
# survive redeploys. load raises on a real DB error instead of returning {},
# so a transient hiccup can never make a save overwrite good data with an
# empty set.
def load_posts_from_file():
    """بارگذاری پست‌ها از دیتابیس Sources"""
    with DB_LOCK:
        data = load_state("posts_db", {})
        return data if isinstance(data, dict) else {}

def save_posts_to_file(data):
    """ذخیره پست‌ها در دیتابیس Sources"""
    with DB_LOCK:
        try:
            save_state("posts_db", data)
            return True
        except Exception as e:
            print(f"[ERROR] خطا در ذخیره پست‌ها: {e}")
            return False

def save_post(user_id, account, caption, schedule_time, account_id=None,
              schedule_iso=None, content_model=None, account_key_index=0,
              status="pending", post_type=None, media_files=None):
    """پست رو ذخیره می‌کنه (محلی + Supabase)"""
    try:
        # بارگذاری داده‌های موجود
        with DB_LOCK:
            posts = load_posts_from_file()

            # ایجاد شناسه جدید
            user_id_str = str(user_id)
            if user_id_str not in posts:
                posts[user_id_str] = []

            post_id = len(posts[user_id_str]) + 1

            new_post = {
                "id": post_id,
                "user_id": user_id,
                "account": account,
                "account_id": account_id,
                "account_key_index": account_key_index,
                "post_type": post_type,
                "media_files": media_files or [],
                "content_model": content_model,
                "caption": caption,
                "schedule_time": schedule_time,
                "schedule_iso": schedule_iso,
                "status": status,
                "error_message": None,
                "idempotency_key": str(uuid.uuid4()),
                "created_at": datetime.now().isoformat()
            }
            posts[user_id_str].append(new_post)

            if not save_posts_to_file(posts):
                return None

        print(f"[SUCCESS] پست {post_id} برای کاربر {user_id} ذخیره شد")

        # تلاش برای ذخیره در Supabase (اختیاری)
        try_save_to_supabase(new_post)

        return new_post

    except Exception as e:
        print(f"[ERROR] خطا در ذخیره پست: {e}")
        import traceback
        traceback.print_exc()
        return None

def try_save_to_supabase(post_data):
    """تلاش برای ذخیره در Supabase (بدون تاثیر بر فرآیند)"""
    try:
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=representation"
        }

        response = requests.post(
            f"{SUPABASE_URL}/rest/v1/scheduled_posts",
            json={
                key: value
                for key, value in post_data.items()
                if key != "media_files"
            },
            headers=headers,
            timeout=5
        )

        if response.status_code in [200, 201]:
            print(f"[SUCCESS] پست به Supabase اضافه شد")
        else:
            print(f"[WARNING] Supabase: {response.status_code}")
    except Exception as e:
        print(f"[WARNING] Supabase save failed: {e}")

def get_user_posts(user_id, include_failures=False):
    """Return all active posts for a user, optionally including failed posts."""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()
            user_id_str = str(user_id)

            if user_id_str not in posts:
                return []

            statuses = {"pending", "uploading"}
            if include_failures:
                statuses.add("failed")
            return [p for p in posts[user_id_str] if p.get("status") in statuses]
    except Exception as e:
        print(f"[ERROR] خطا در خواندن پست‌ها: {e}")
        return []

def get_user_post(user_id, post_id):
    """Return one post belonging to the requested user, regardless of status."""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()
            for post in posts.get(str(user_id), []):
                if str(post.get("id")) == str(post_id):
                    return post
            return None
    except Exception as e:
        print(f"[ERROR] خطا در خواندن پست: {e}")
        return None


def get_uploading_story_posts():
    """Return in-progress story batches that can be resumed after a restart."""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()
            return [
                (int(user_id), post)
                for user_id, user_posts in posts.items()
                for post in user_posts
                if post.get("status") == "uploading" and post.get("post_type") == "story"
            ]
    except Exception as e:
        print(f"[ERROR] خطا در خواندن پست‌های در حال آپلود: {e}")
        return []


def update_post_fields(user_id, post_id, **fields):
    """Update stored fields on one post belonging to the requested user."""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()
            user_posts = posts.get(str(user_id), [])
            for post in user_posts:
                if str(post.get("id")) == str(post_id):
                    post.update(fields)
                    return save_posts_to_file(posts)
            return False
    except Exception as e:
        print(f"[ERROR] خطا در به‌روزرسانی پست: {e}")
        return False


def cancel_post(post_id, user_id=None):
    """Cancel a post, optionally scoped to its owner."""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()

            if user_id is not None:
                scoped_posts = [(str(user_id), posts.get(str(user_id), []))]
            else:
                scoped_posts = posts.items()

            for user_id_str, user_posts in scoped_posts:
                for post in user_posts:
                    if str(post.get("id")) == str(post_id):
                        post['status'] = 'cancelled'
                        save_posts_to_file(posts)
                        print(f"[SUCCESS] پست {post_id} لغو شد")
                        return True

        print(f"[ERROR] پست {post_id} پیدا نشد")
        return False
    except Exception as e:
        print(f"[ERROR] خطا در لغو: {e}")
        return False

def update_post_status(post_id, status, user_id=None):
    """وضعیت پست رو تغییر می‌ده"""
    try:
        with DB_LOCK:
            posts = load_posts_from_file()

            if user_id is not None:
                scoped_posts = [(str(user_id), posts.get(str(user_id), []))]
            else:
                scoped_posts = posts.items()

            for user_id_str, user_posts in scoped_posts:
                for post in user_posts:
                    if post['id'] == post_id:
                        post['status'] = status
                        save_posts_to_file(posts)
                        print(f"[SUCCESS] وضعیت پست {post_id}: {status}")
                        return True

        return False
    except Exception as e:
        print(f"[ERROR] خطا: {e}")
        return False
