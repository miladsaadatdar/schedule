import os
import requests
import json
from datetime import datetime
from pathlib import Path

SUPABASE_URL = os.getenv("SUPABASE_URL", "https://vuxuphkjrotimldpvgay.supabase.co")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# فایل محلی برای ذخیره پست‌ها
DB_FILE = "posts_db.json"

def load_posts_from_file():
    """بارگذاری پست‌ها از فایل محلی"""
    if not Path(DB_FILE).exists():
        return {}
    try:
        with open(DB_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except:
        return {}

def save_posts_to_file(data):
    """ذخیره پست‌ها در فایل محلی"""
    try:
        with open(DB_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"[ERROR] خطا در ذخیره فایل: {e}")
        return False

def save_post(user_id, account, caption, schedule_time, account_id=None,
              schedule_iso=None, content_model=None):
    """پست رو ذخیره می‌کنه (محلی + Supabase)"""
    try:
        # بارگذاری داده‌های موجود
        posts = load_posts_from_file()

        # ایجاد شناسه جدید
        user_id_str = str(user_id)
        if user_id_str not in posts:
            posts[user_id_str] = []

        post_id = len(posts[user_id_str]) + 1

        # ایجاد پست جدید
        new_post = {
            "id": post_id,
            "user_id": user_id,
            "account": account,
            "account_id": account_id,
            "content_model": content_model,
            "caption": caption,
            "schedule_time": schedule_time,
            "schedule_iso": schedule_iso,
            "status": "pending",
            "created_at": datetime.now().isoformat()
        }

        # اضافه کردن به لیست
        posts[user_id_str].append(new_post)

        # ذخیره در فایل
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
            json=post_data,
            headers=headers,
            timeout=5
        )

        if response.status_code in [200, 201]:
            print(f"[SUCCESS] پست به Supabase اضافه شد")
        else:
            print(f"[WARNING] Supabase: {response.status_code}")
    except Exception as e:
        print(f"[WARNING] Supabase save failed: {e}")

def get_user_posts(user_id):
    """پست های کاربر رو می‌گیره"""
    try:
        posts = load_posts_from_file()
        user_id_str = str(user_id)

        if user_id_str not in posts:
            return []

        # فقط پست‌های pending
        return [p for p in posts[user_id_str] if p.get('status') == 'pending']
    except Exception as e:
        print(f"[ERROR] خطا در خواندن پست‌ها: {e}")
        return []

def cancel_post(post_id):
    """پست رو لغو می‌کنه"""
    try:
        posts = load_posts_from_file()

        for user_id_str, user_posts in posts.items():
            for post in user_posts:
                if post['id'] == post_id:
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
