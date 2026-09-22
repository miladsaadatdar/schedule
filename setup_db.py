"""
این فایل جداول دیتابیس رو می‌سازه
اول اجرا: python setup_db.py
"""

import os
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

def create_users_table():
    """جدول کاربران رو می‌سازه"""
    try:
        query = """
        CREATE TABLE IF NOT EXISTS users (
            id BIGSERIAL PRIMARY KEY,
            telegram_id BIGINT UNIQUE NOT NULL,
            username TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
        # توی Supabase از SQL editor استفاده کن یا اینو اجرا کن
        print("✅ جدول users آماده شد")
    except Exception as e:
        print(f"❌ خطا: {e}")

def create_instagram_accounts_table():
    """جدول اکانت های اینستاگرام رو می‌سازه"""
    try:
        query = """
        CREATE TABLE IF NOT EXISTS instagram_accounts (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id),
            account_name TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
        print("✅ جدول instagram_accounts آماده شد")
    except Exception as e:
        print(f"❌ خطا: {e}")

def create_scheduled_posts_table():
    """جدول پست های زمان بندی شده رو می‌سازه"""
    try:
        query = """
        CREATE TABLE IF NOT EXISTS scheduled_posts (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id),
            instagram_account_id BIGINT NOT NULL REFERENCES instagram_accounts(id),
            caption TEXT NOT NULL,
            media_url TEXT NOT NULL,
            schedule_time TIMESTAMP NOT NULL,
            status TEXT DEFAULT 'pending', -- pending, published, cancelled, failed
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
        print("✅ جدول scheduled_posts آماده شد")
    except Exception as e:
        print(f"❌ خطا: {e}")

if __name__ == "__main__":
    print("🔧 دیتابیس رو تنظیم می‌کنم...")
    print("\n⚠️  توجه: اینها SQL queries هستند.")
    print("برو Supabase.com → SQL Editor و این queries رو اجرا کن:\n")

    print("""
-- جدول کاربران
CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    telegram_id BIGINT UNIQUE NOT NULL,
    username TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- جدول اکانت های اینستاگرام
CREATE TABLE IF NOT EXISTS instagram_accounts (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id),
    account_name TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- جدول پست های زمان بندی شده
CREATE TABLE IF NOT EXISTS scheduled_posts (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id),
    instagram_account_id BIGINT NOT NULL REFERENCES instagram_accounts(id),
    caption TEXT NOT NULL,
    media_url TEXT NOT NULL,
    schedule_time TIMESTAMP NOT NULL,
    status TEXT DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
    """)
