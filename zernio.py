import os
import time
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

print(f"[STARTUP] ZERNIO_API_KEY={'SET' if ZERNIO_API_KEY else 'MISSING!'}")
print(f"[STARTUP] TELEGRAM_TOKEN={'SET' if TELEGRAM_TOKEN else 'MISSING!'}")
print(f"[STARTUP] SUPABASE_URL={SUPABASE_URL or 'MISSING!'}")
print(f"[STARTUP] SUPABASE_KEY={'SET (len={})'.format(len(SUPABASE_KEY)) if SUPABASE_KEY else 'MISSING!'}")
if SUPABASE_KEY and SUPABASE_KEY.startswith("sbp_"):
    print("[STARTUP] ⚠️ SUPABASE_KEY starts with sbp_ — this is WRONG! Need the JWT key starting with eyJ...")


def get_zernio_accounts():
    try:
        resp = requests.get(
            "https://api.zernio.com/v1/accounts",
            headers={"Authorization": f"Bearer {ZERNIO_API_KEY}"},
            timeout=15,
        )
        print(f"[accounts] status={resp.status_code}")
        if resp.ok:
            return resp.json().get("accounts", [])
        return []
    except Exception as e:
        print(f"[accounts] error: {e}")
        return []


def upload_media(bot, file_id, media_type="image"):
    """Returns (url, error). url is empty on failure."""
    ext = "mp4" if media_type == "video" else "jpg"
    content_type = "video/mp4" if media_type == "video" else "image/jpeg"

    if not SUPABASE_URL or not SUPABASE_KEY:
        return "", "تنظیمات سرور ناقصه"

    if SUPABASE_KEY.startswith("sbp_"):
        return "", "کلید دیتابیس اشتباهه"

    # ۱) دانلود از تلگرام
    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        size_kb = len(file_bytes) // 1024
        print(f"[upload] telegram OK: {size_kb}KB")
    except Exception as e:
        print(f"[upload] telegram FAILED: {e}")
        return "", f"دانلود از تلگرام مشکل داشت ({e})"

    if not file_bytes:
        return "", "فایل خالیه"

    # ۲) آپلود به Supabase
    filename = f"{int(time.time())}_{file_id[:10]}.{ext}"

    try:
        resp = requests.post(
            f"{SUPABASE_URL}/storage/v1/object/media/{filename}",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            data=file_bytes,
            timeout=120,
        )
        print(f"[upload] supabase: {resp.status_code} {resp.text[:200]}")

        if resp.status_code in (200, 201):
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/media/{filename}"
            print(f"[upload] OK: {public_url}")
            return public_url, ""
        else:
            return "", f"آپلود به سرور: {resp.status_code}"
    except requests.exceptions.Timeout:
        return "", "تایم‌اوت آپلود (فایل بزرگه؟)"
    except Exception as e:
        print(f"[upload] error: {e}")
        return "", f"خطای آپلود: {e}"


def schedule_post_on_zernio(caption, media_url, schedule_time_iso, account_id, media_type="image"):
    try:
        payload = {
            "platforms": [{"platform": "instagram", "accountId": account_id}],
            "content": caption,
        }

        if media_url:
            payload["mediaItems"] = [{"type": media_type, "url": media_url}]

        if schedule_time_iso:
            payload["scheduledFor"] = schedule_time_iso
            payload["timezone"] = "Asia/Tehran"
        else:
            payload["publishNow"] = True

        print(f"[schedule] POST /v1/posts media={'yes' if media_url else 'NO!'}")

        resp = requests.post(
            "https://api.zernio.com/v1/posts",
            headers={
                "Authorization": f"Bearer {ZERNIO_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )

        print(f"[schedule] status={resp.status_code} body={resp.text[:300]}")
        return resp.ok, resp.text[:200]

    except Exception as e:
        print(f"[schedule] error: {e}")
        return False, str(e)
