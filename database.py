import os
from supabase import create_client, Client
from datetime import datetime

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

def init_database():
    """اول اجرا - جداول رو می‌سازه"""
    try:
        # جدول کاربران
        supabase.table("users").select("*", count="exact").execute()
    except:
        print("Creating users table...")
        supabase.rpc("create_users_table").execute()

    try:
        # جدول اکانت های اینستاگرام
        supabase.table("instagram_accounts").select("*", count="exact").execute()
    except:
        print("Creating instagram_accounts table...")
        supabase.rpc("create_instagram_accounts_table").execute()

    try:
        # جدول پست های زمان بندی شده
        supabase.table("scheduled_posts").select("*", count="exact").execute()
    except:
        print("Creating scheduled_posts table...")
        supabase.rpc("create_scheduled_posts_table").execute()

def get_or_create_user(user_id, username):
    """کاربر رو گیر می‌ده یا می‌سازه"""
    try:
        result = supabase.table("users").select("*").eq("telegram_id", user_id).execute()
        if result.data:
            return result.data[0]

        # نیا کاربر
        data = supabase.table("users").insert({
            "telegram_id": user_id,
            "username": username,
            "created_at": datetime.now().isoformat()
        }).execute()
        return data.data[0] if data.data else None
    except Exception as e:
        print(f"Error in get_or_create_user: {e}")
        return None

def get_user_instagram_accounts(user_id):
    """اکانت های اینستاگرام کاربر رو می‌گیره"""
    try:
        result = supabase.table("instagram_accounts").select("*").eq("user_id", user_id).execute()
        return result.data
    except Exception as e:
        print(f"Error: {e}")
        return []

def add_instagram_account(user_id, account_name):
    """اکانت اینستاگرام جدید اضافه می‌کنه"""
    try:
        data = supabase.table("instagram_accounts").insert({
            "user_id": user_id,
            "account_name": account_name,
            "created_at": datetime.now().isoformat()
        }).execute()
        return data.data[0] if data.data else None
    except Exception as e:
        print(f"Error: {e}")
        return None

def save_scheduled_post(user_id, account_id, caption, media_url, schedule_time):
    """پست زمان بندی شده رو ذخیره می‌کنه"""
    try:
        data = supabase.table("scheduled_posts").insert({
            "user_id": user_id,
            "instagram_account_id": account_id,
            "caption": caption,
            "media_url": media_url,
            "schedule_time": schedule_time,
            "status": "pending",
            "created_at": datetime.now().isoformat()
        }).execute()
        return data.data[0] if data.data else None
    except Exception as e:
        print(f"Error: {e}")
        return None

def get_user_scheduled_posts(user_id):
    """پست های زمان بندی شده کاربر رو می‌گیره"""
    try:
        result = supabase.table("scheduled_posts").select("*").eq("user_id", user_id).eq("status", "pending").execute()
        return result.data
    except Exception as e:
        print(f"Error: {e}")
        return []

def cancel_scheduled_post(post_id):
    """پست رو لغو می‌کنه"""
    try:
        data = supabase.table("scheduled_posts").update({
            "status": "cancelled"
        }).eq("id", post_id).execute()
        return True
    except Exception as e:
        print(f"Error: {e}")
        return False

def get_pending_posts():
    """تمام پست های در انتظار برای زمان بندی رو می‌گیره"""
    try:
        result = supabase.table("scheduled_posts").select("*").eq("status", "pending").execute()
        return result.data
    except Exception as e:
        print(f"Error: {e}")
        return []

def update_post_status(post_id, status):
    """وضعیت پست رو آپدیت می‌کنه"""
    try:
        data = supabase.table("scheduled_posts").update({
            "status": status
        }).eq("id", post_id).execute()
        return True
    except Exception as e:
        print(f"Error: {e}")
        return False
