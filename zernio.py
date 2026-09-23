import os
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")


def get_zernio_accounts():
    """لیست اکانت‌های متصل"""
    try:
        resp = requests.get(
            "https://api.zernio.com/v1/accounts",
            headers={"Authorization": f"Bearer {ZERNIO_API_KEY}"},
            timeout=15,
        )
        print(f"[accounts] status={resp.status_code} body={resp.text[:500]}")
        if resp.ok:
            return resp.json().get("accounts", [])
        return []
    except Exception as e:
        print(f"[accounts] خطا: {e}")
        return []


def upload_media(bot, file_id, media_type="image"):
    """فایل رو از تلگرام دانلود و به Supabase Storage آپلود می‌کنه.
    اگه Supabase نشد، URL تلگرام رو برمی‌گردونه."""
    ext = "mp4" if media_type == "video" else "jpg"
    content_type = "video/mp4" if media_type == "video" else "image/jpeg"

    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        print(f"[upload] دانلود از تلگرام: {len(file_bytes)} bytes")
    except Exception as e:
        print(f"[upload] خطا در دانلود از تلگرام: {e}")
        return ""

    if not SUPABASE_URL or not SUPABASE_KEY:
        print(f"[upload] SUPABASE_URL or SUPABASE_KEY is missing!")
        return ""

    try:
        import time
        path = f"{int(time.time())}_{file_id[:12]}.{ext}"
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        resp = requests.post(
            f"{SUPABASE_URL}/storage/v1/object/media/{path}",
            headers=headers,
            data=file_bytes,
            timeout=60,
        )
        print(f"[upload] Supabase response: {resp.status_code} {resp.text[:200]}")
        if resp.status_code in (200, 201):
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/media/{path}"
            print(f"[upload] OK: {public_url}")
            return public_url
        else:
            return ""
    except Exception as e:
        print(f"[upload] Supabase error: {e}")
        return ""


def schedule_post_on_zernio(caption, media_url, schedule_time_iso, account_id, media_type="image"):
    """پست رو زمان‌بندی می‌کنه"""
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

        print(f"[schedule] POST /v1/posts account={account_id} media_url={'yes' if media_url else 'NO!'}")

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
        print(f"[schedule] خطا: {e}")
        return False, str(e)
