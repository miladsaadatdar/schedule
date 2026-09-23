import os
import time
import subprocess
import tempfile
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
TELEGRAM_API_ID = os.getenv("TELEGRAM_API_ID")
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH")

print(f"[STARTUP] ZERNIO_API_KEY={'SET' if ZERNIO_API_KEY else 'MISSING!'}")
print(f"[STARTUP] SUPABASE_URL={SUPABASE_URL or 'MISSING!'}")
print(f"[STARTUP] SUPABASE_KEY={'SET' if SUPABASE_KEY else 'MISSING!'}")
print(f"[STARTUP] TELEGRAM_API_ID={'SET' if TELEGRAM_API_ID else 'MISSING!'}")
print(f"[STARTUP] TELEGRAM_API_HASH={'SET' if TELEGRAM_API_HASH else 'MISSING!'}")


def get_zernio_accounts():
    try:
        resp = requests.get(
            "https://api.zernio.com/v1/accounts",
            headers={"Authorization": f"Bearer {ZERNIO_API_KEY}"},
            timeout=15,
        )
        if resp.ok:
            return resp.json().get("accounts", [])
        return []
    except Exception as e:
        print(f"[accounts] error: {e}")
        return []


def _download_from_telegram(bot, file_id):
    """دانلود فایل از تلگرام — اول روش استاندارد (زیر 20MB)، بعد pyrogram (بدون محدودیت)"""

    # روش ۱: استاندارد
    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        if file_bytes and len(file_bytes) > 0:
            print(f"[download] standard OK: {len(file_bytes)//1024}KB")
            return file_bytes, ""
    except Exception as e:
        err = str(e)
        print(f"[download] standard failed: {err}")
        if "file is too big" not in err.lower():
            return None, f"دانلود مشکل داشت: {err[:100]}"

    # روش ۲: pyrogram از طریق subprocess (بدون محدودیت سایز)
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        return None, "فایل بزرگه و تنظیمات دانلود کامل نیست"

    try:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".tmp")
        tmp.close()

        result = subprocess.run(
            ["python3", "downloader.py", TELEGRAM_API_ID, TELEGRAM_API_HASH,
             TELEGRAM_TOKEN, file_id, tmp.name],
            capture_output=True, text=True, timeout=180,
        )

        print(f"[download] subprocess: exit={result.returncode} stdout={result.stdout[:100]} stderr={result.stderr[:200]}")

        if result.returncode == 0 and os.path.exists(tmp.name):
            with open(tmp.name, "rb") as f:
                file_bytes = f.read()
            os.unlink(tmp.name)
            if file_bytes and len(file_bytes) > 0:
                print(f"[download] pyrogram OK: {len(file_bytes)//1024}KB")
                return file_bytes, ""
            return None, "فایل خالی بود"
        else:
            os.unlink(tmp.name) if os.path.exists(tmp.name) else None
            err = result.stderr[:150] if result.stderr else "خطای نامشخص"
            return None, f"دانلود فایل بزرگ: {err}"

    except subprocess.TimeoutExpired:
        return None, "تایم‌اوت دانلود (فایل خیلی بزرگه؟)"
    except Exception as e:
        print(f"[download] subprocess error: {e}")
        return None, f"خطای دانلود: {str(e)[:100]}"


def upload_media(bot, file_id, media_type="image"):
    """Returns (url, error)."""
    ext = "mp4" if media_type == "video" else "jpg"
    content_type = "video/mp4" if media_type == "video" else "image/jpeg"

    if not SUPABASE_URL or not SUPABASE_KEY:
        return "", "تنظیمات سرور ناقصه"

    file_bytes, error = _download_from_telegram(bot, file_id)
    if not file_bytes:
        return "", error or "فایل دانلود نشد"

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
            timeout=180,
        )
        print(f"[upload] supabase: {resp.status_code} {resp.text[:200]}")

        if resp.status_code in (200, 201):
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/media/{filename}"
            return public_url, ""
        else:
            return "", f"آپلود: {resp.status_code}"
    except requests.exceptions.Timeout:
        return "", "تایم‌اوت آپلود"
    except Exception as e:
        return "", f"خطا: {e}"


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
