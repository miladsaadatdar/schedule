import os
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
ZERNIO_PAGE_ID = os.getenv("ZERNIO_PAGE_ID")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")


def upload_telegram_file_to_supabase(bot, file_id, ext="jpg"):
    """فایل رو از تلگرام دانلود و توی Supabase Storage آپلود می‌کنه
    و یه URL عمومی برمی‌گردونه."""
    try:
        # دانلود از تلگرام
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)

        # آپلود به Supabase Storage
        path = f"{file_id}.{ext}"
        content_type = "image/jpeg" if ext in ("jpg", "jpeg", "png") else "video/mp4"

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

        if resp.status_code in (200, 201):
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/media/{path}"
            print(f"[storage] آپلود شد: {public_url}")
            return public_url
        else:
            print(f"[storage] خطا: {resp.status_code} {resp.text[:200]}")
            return ""
    except Exception as e:
        print(f"[storage] خطا در آپلود: {e}")
        return ""


def schedule_post_on_zernio(caption, media_url, schedule_time, media_type="image"):
    """پست رو توی زرنیو زمان‌بندی می‌کنه.
    schema از docs.zernio.com/posts/create-post."""
    try:
        platform_entry = {
            "platform": "instagram",
            "accountId": ZERNIO_PAGE_ID,
        }

        payload = {
            "platforms": [platform_entry],
            "content": caption,
        }

        if media_url:
            payload["mediaItems"] = [{"type": media_type, "url": media_url}]

        if schedule_time:
            payload["scheduledFor"] = schedule_time
            payload["timezone"] = "Asia/Tehran"
        else:
            payload["publishNow"] = True

        print(f"[zernio] POST /v1/posts payload keys={list(payload.keys())}")

        resp = requests.post(
            "https://api.zernio.com/v1/posts",
            headers={
                "Authorization": f"Bearer {ZERNIO_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )

        print(f"[zernio] status={resp.status_code} body={resp.text[:300]}")
        return resp.ok, resp.text[:200]

    except Exception as e:
        print(f"[zernio] خطا: {e}")
        return False, str(e)
