import os
import time
import subprocess
import tempfile
import requests

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
ZERNIO_API_KEYS = [
    key for key in (ZERNIO_API_KEY, os.getenv("ZERNIO_API_KEY_2")) if key
]
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
TELEGRAM_API_ID = os.getenv("TELEGRAM_API_ID")
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH")

BOT_VERSION = "v9"
print(f"[STARTUP {BOT_VERSION}] SUPABASE={'OK' if SUPABASE_URL else 'NO'} API_ID={'OK' if TELEGRAM_API_ID else 'NO'}")


def get_zernio_accounts():
    accounts = []
    for key_index, api_key in enumerate(ZERNIO_API_KEYS):
        try:
            resp = requests.get(
                "https://api.zernio.com/v1/accounts",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15,
            )
            if not resp.ok:
                print(f"[accounts] key {key_index + 1} failed: HTTP {resp.status_code}")
                continue
            for account in resp.json().get("accounts", []):
                account["_zernio_key_index"] = key_index
                accounts.append(account)
        except Exception as e:
            print(f"[accounts] key {key_index + 1} error: {e}")
    return accounts

def _download_from_telegram(bot, file_id):
    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        if file_bytes and len(file_bytes) > 0:
            print(f"[dl] standard OK: {len(file_bytes)//1024}KB")
            return file_bytes, ""
    except Exception as e:
        err = str(e)
        print(f"[dl] standard failed: {err}")
        if "file is too big" not in err.lower():
            return None, err[:100]

    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        return None, "TELEGRAM_API_ID یا TELEGRAM_API_HASH تنظیم نشده"

    try:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
        tmp.close()
        print(f"[dl] trying subprocess pyrogram...")

        result = subprocess.run(
            ["python3", os.path.join(os.path.dirname(__file__), "downloader.py"),
             TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_TOKEN, file_id, tmp.name],
            capture_output=True, text=True, timeout=300,
        )
        print(f"[dl] exit={result.returncode} out={result.stdout.strip()} err={result.stderr.strip()[:200]}")

        if result.returncode == 0 and os.path.getsize(tmp.name) > 0:
            with open(tmp.name, "rb") as f:
                data = f.read()
            os.unlink(tmp.name)
            print(f"[dl] pyrogram OK: {len(data)//1024}KB")
            return data, ""

        try:
            os.unlink(tmp.name)
        except:
            pass
        return None, result.stderr.strip()[:150] or "دانلود ناموفق"

    except subprocess.TimeoutExpired:
        return None, "تایم‌اوت دانلود"
    except Exception as e:
        return None, str(e)[:100]


def upload_media(bot, file_id, media_type="image"):
    ext = "mp4" if media_type == "video" else "jpg"
    ct = "video/mp4" if media_type == "video" else "image/jpeg"

    if not SUPABASE_URL or not SUPABASE_KEY:
        return "", "SUPABASE تنظیم نشده"

    data, err = _download_from_telegram(bot, file_id)
    if not data:
        return "", err or "دانلود نشد"

    name = f"{int(time.time())}_{file_id[:10]}.{ext}"
    try:
        resp = requests.post(
            f"{SUPABASE_URL}/storage/v1/object/media/{name}",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": ct,
                "x-upsert": "true",
            },
            data=data,
            timeout=180,
        )
        print(f"[upload] {resp.status_code} {resp.text[:100]}")
        if resp.status_code in (200, 201):
            return f"{SUPABASE_URL}/storage/v1/object/public/media/{name}", ""
        return "", f"آپلود: HTTP {resp.status_code}"
    except Exception as e:
        return "", str(e)[:100]


def schedule_post_on_zernio(caption, media_items, schedule_time_iso, account_id,
                            post_type="feed", cover_url=None, api_key=None):
    try:
        api_key = api_key or (ZERNIO_API_KEYS[0] if ZERNIO_API_KEYS else None)
        if not api_key:
            return False, "ZERNIO_API_KEY تنظیم نشده"
        platform_entry = {"platform": "instagram", "accountId": account_id}

        psd = {}
        if post_type in ("reel", "trial"):
            psd["contentType"] = "reel"
            if post_type == "trial":
                psd["trialParams"] = {"graduationStrategy": "MANUAL"}
        elif post_type == "story":
            psd["contentType"] = "story"
        if cover_url:
            psd["instagramThumbnail"] = cover_url

        if psd:
            platform_entry["platformSpecificData"] = psd

        payload = {
            "platforms": [platform_entry],
            "content": caption,
        }

        if media_items:
            payload["mediaItems"] = media_items

        if schedule_time_iso:
            payload["scheduledFor"] = schedule_time_iso
            payload["timezone"] = "Asia/Tehran"
        else:
            payload["publishNow"] = True

        print(f"[schedule] payload: {payload}")
        resp = requests.post(
            "https://api.zernio.com/v1/posts",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )
        print(f"[schedule] {resp.status_code} {resp.text[:300]}")
        return resp.ok, resp.text[:200]
    except Exception as e:
        return False, str(e)
