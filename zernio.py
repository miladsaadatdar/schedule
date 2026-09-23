import os
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
ZERNIO_PAGE_ID = os.getenv("ZERNIO_PAGE_ID")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")


def get_telegram_file_url(bot, file_id):
    """URL عمومی فایل تلگرام رو می‌گیره"""
    try:
        file_info = bot.get_file(file_id)
        return f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{file_info.file_path}"
    except Exception as e:
        print(f"[telegram] خطا در گرفتن URL فایل: {e}")
        return ""


def schedule_post_on_zernio(caption, media_url, schedule_time_iso, media_type="image"):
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

        if schedule_time_iso:
            payload["scheduledFor"] = schedule_time_iso
            payload["timezone"] = "Asia/Tehran"
        else:
            payload["publishNow"] = True

        print(f"[zernio] POST /v1/posts payload keys={list(payload.keys())} media={'yes' if media_url else 'no'}")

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
