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
    ext = "mp4" if media_type == "video" else "jpg"
    content_type = "video/mp4" if media_type == "video" else "image/jpeg"

    # ۱) چک متغیرها
    if not SUPABASE_URL or not SUPABASE_KEY:
        print(f"[upload] FATAL: SUPABASE_URL={bool(SUPABASE_URL)} SUPABASE_KEY={bool(SUPABASE_KEY)}")
        return ""

    if SUPABASE_KEY.startswith("sbp_"):
        print("[upload] FATAL: SUPABASE_KEY is sbp_ token, need JWT (eyJ...)")
        return ""

    # ۲) دانلود از تلگرام
    file_bytes = None
    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        print(f"[upload] telegram download OK: {len(file_bytes)} bytes, path={file_info.file_path}")
    except Exception as e:
        print(f"[upload] telegram download FAILED: {e}")
        return ""

    if not file_bytes or len(file_bytes) == 0:
        print("[upload] FATAL: file_bytes is empty")
        return ""

    # ۳) آپلود به Supabase Storage
    filename = f"{int(time.time())}_{file_id[:10]}.{ext}"
    upload_url = f"{SUPABASE_URL}/storage/v1/object/media/{filename}"

    try:
        resp = requests.post(
            upload_url,
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            data=file_bytes,
            timeout=120,
        )
        print(f"[upload] supabase status={resp.status_code} body={resp.text[:300]}")

        if resp.status_code in (200, 201):
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/media/{filename}"
            print(f"[upload] SUCCESS: {public_url}")
            return public_url
        else:
            print(f"[upload] FAILED: {resp.status_code}")
            return ""
    except requests.exceptions.Timeout:
        print("[upload] TIMEOUT uploading to supabase")
        return ""
    except Exception as e:
        print(f"[upload] ERROR: {e}")
        return ""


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
