import os
import requests
from datetime import datetime

SUPABASE_URL = os.getenv("SUPABASE_URL", "https://vuxuphkjrotimldpvgay.supabase.co")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

def save_post(user_id, account, caption, schedule_time):
    """پست رو در دیتابیس ذخیره می‌کنه"""
    try:
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=representation"
        }

        data = {
            "user_id": user_id,
            "account": account,
            "caption": caption,
            "schedule_time": schedule_time,
            "status": "pending",
            "created_at": datetime.now().isoformat()
        }

        response = requests.post(
            f"{SUPABASE_URL}/rest/v1/scheduled_posts",
            json=data,
            headers=headers,
            timeout=10
        )

        print(f"[DEBUG] Save Post Status: {response.status_code}")
        print(f"[DEBUG] Save Post Response: {response.text[:200]}")

        if response.status_code in [200, 201]:
            result = response.json()
            return result[0] if isinstance(result, list) and result else result
        else:
            print(f"[ERROR] Failed: {response.status_code} - {response.text}")
            return None
    except Exception as e:
        print(f"[ERROR] Exception in save_post: {e}")
        import traceback
        traceback.print_exc()
        return None

def get_user_posts(user_id):
    """پست های کاربر رو می‌گیره"""
    try:
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}"
        }

        response = requests.get(
            f"{SUPABASE_URL}/rest/v1/scheduled_posts?user_id=eq.{user_id}&status=eq.pending",
            headers=headers
        )

        if response.status_code == 200:
            return response.json()
        return []
    except Exception as e:
        print(f"خطا: {e}")
        return []

def cancel_post(post_id):
    """پست رو لغو می‌کنه"""
    try:
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json"
        }

        response = requests.patch(
            f"{SUPABASE_URL}/rest/v1/scheduled_posts?id=eq.{post_id}",
            json={"status": "cancelled"},
            headers=headers
        )

        return response.status_code in [200, 204]
    except Exception as e:
        print(f"خطا: {e}")
        return False

def update_post_status(post_id, status):
    """وضعیت پست رو تغییر می‌ده"""
    try:
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json"
        }

        response = requests.patch(
            f"{SUPABASE_URL}/rest/v1/scheduled_posts?id=eq.{post_id}",
            json={"status": status},
            headers=headers
        )

        return response.status_code in [200, 204]
    except Exception as e:
        print(f"خطا: {e}")
        return False
