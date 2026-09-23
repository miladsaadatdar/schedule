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
print(f"[STARTUP] SUPABASE_KEY={'SET' if SUPABASE_KEY else 'MISSING!'}")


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


def _download_from_telegram(bot, file_id):
    """دانلود فایل از تلگرام. اول با bot.get_file تلاش می‌کنه (زیر 20MB)،
    اگه فیل داد با API مستقیم تلاش می‌کنه."""

    # روش ۱: استاندارد (زیر 20MB)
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

    # روش ۲: دانلود مستقیم با requests (بدون محدودیت سایز)
    try:
        # اول file_path رو بگیر
        api_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getFile"
        resp = requests.get(api_url, params={"file_id": file_id}, timeout=30)
        data = resp.json()
        print(f"[download] getFile response: ok={data.get('ok')} desc={data.get('description','')[:100]}")

        if not data.get("ok"):
            # Telegram واقعا نمیده — باید stream دانلود کنیم
            # از طریق file_unique_id امکان‌پذیر نیست
            return None, "فایل بزرگتر از 20MB - تلگرام اجازه نمیده"

        file_path = data["result"]["file_path"]
        download_url = f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{file_path}"
        dl_resp = requests.get(download_url, timeout=120, stream=True)

        if dl_resp.status_code == 200:
            file_bytes = dl_resp.content
            print(f"[download] direct OK: {len(file_bytes)//1024}KB")
            return file_bytes, ""
        else:
            return None, f"دانلود مستقیم: HTTP {dl_resp.status_code}"
    except Exception as e:
        print(f"[download] direct failed: {e}")
        return None, f"دانلود مشکل داشت: {str(e)[:100]}"


def upload_media(bot, file_id, media_type="image"):
    """Returns (url, error)."""
    ext = "mp4" if media_type == "video" else "jpg"
    content_type = "video/mp4" if media_type == "video" else "image/jpeg"

    if not SUPABASE_URL or not SUPABASE_KEY:
        return "", "تنظیمات سرور ناقصه"

    # دانلود از تلگرام
    file_bytes, error = _download_from_telegram(bot, file_id)
    if not file_bytes:
        return "", error or "فایل دانلود نشد"

    # آپلود به Supabase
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
            return "", f"آپلود: {resp.status_code}"
    except requests.exceptions.Timeout:
        return "", "تایم‌اوت آپلود"
    except Exception as e:
        print(f"[upload] error: {e}")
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
