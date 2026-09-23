import os
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")


def get_zernio_accounts():
    """لیست اکانت‌های متصل به زرنیو رو می‌گیره"""
    try:
        resp = requests.get(
            "https://api.zernio.com/v1/accounts",
            headers={"Authorization": f"Bearer {ZERNIO_API_KEY}"},
            timeout=15,
        )
        print(f"[zernio] GET /v1/accounts status={resp.status_code} body={resp.text[:500]}")
        if resp.ok:
            return resp.json().get("accounts", [])
        return []
    except Exception as e:
        print(f"[zernio] خطا در دریافت اکانت‌ها: {e}")
        return []


def get_telegram_file_url(bot, file_id):
    """URL فایل تلگرام"""
    try:
        file_info = bot.get_file(file_id)
        return f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{file_info.file_path}"
    except Exception as e:
        print(f"[telegram] خطا: {e}")
        return ""


def schedule_post_on_zernio(caption, media_url, schedule_time_iso, account_id, media_type="image"):
    """پست رو توی زرنیو زمان‌بندی می‌کنه"""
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

        print(f"[zernio] POST /v1/posts account={account_id} media={'yes' if media_url else 'no'}")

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
