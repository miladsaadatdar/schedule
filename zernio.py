import mimetypes
import os
import subprocess
import sys
import tempfile
import time
import uuid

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

BOT_VERSION = "v10"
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

def _is_telegram_file_too_big(error):
    details = [str(error)]
    result_json = getattr(error, "result_json", None)
    if isinstance(result_json, dict):
        description = result_json.get("description")
        if description:
            details.append(str(description))
    message = " ".join(details).lower().replace("_", " ")
    return any(
        marker in message
        for marker in (
            "file is too big",
            "file too big",
            "file size limit",
            "file size exceeded",
            "file is larger than",
        )
    )


def _safe_log_text(text):
    for secret in (
        SUPABASE_KEY, TELEGRAM_TOKEN, TELEGRAM_API_ID, TELEGRAM_API_HASH,
        *ZERNIO_API_KEYS,
    ):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text[:200]


def _download_from_telegram(bot, file_id, suffix):
    try:
        file_info = bot.get_file(file_id)
        file_bytes = bot.download_file(file_info.file_path)
        if file_bytes and len(file_bytes) > 0:
            print(f"[dl] standard OK: {len(file_bytes)//1024}KB")
            return file_bytes, ""
        return None, "تلگرام فایل خالی برگرداند؛ فایل را دوباره ارسال کنید."
    except Exception as e:
        if not _is_telegram_file_too_big(e):
            print(f"[dl] standard failed: {type(e).__name__}")
            return None, "دانلود مستقیم از تلگرام ناموفق بود؛ فایل را دوباره بفرستید یا کمی بعد تلاش کنید."
        print("[dl] standard download reached Telegram's file-size limit")

    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        return None, (
            "حجم فایل از محدودیت دانلود مستقیم تلگرام بیشتر است. "
            "برای دانلود فایل‌های بزرگ، TELEGRAM_API_ID و TELEGRAM_API_HASH را در Railway تنظیم کنید."
        )
    if not TELEGRAM_TOKEN:
        return None, (
            "حجم فایل از محدودیت دانلود مستقیم تلگرام بیشتر است، اما TELEGRAM_TOKEN تنظیم نشده؛ "
            "این متغیر را در Railway بررسی کنید."
        )

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
        print("[dl] trying subprocess Pyrogram/MTProto")

        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), "downloader.py"),
             file_id, tmp_path],
            capture_output=True,
            text=True,
            timeout=300,
            env={
                **os.environ,
                "TELEGRAM_API_ID": TELEGRAM_API_ID,
                "TELEGRAM_API_HASH": TELEGRAM_API_HASH,
                "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
            },
        )
        if result.stdout:
            print(f"[dl] Pyrogram output: {_safe_log_text(result.stdout.strip())}")
        if result.stderr:
            print(f"[dl] Pyrogram error: {_safe_log_text(result.stderr.strip())}")

        if result.returncode == 0 and os.path.getsize(tmp_path) > 0:
            with open(tmp_path, "rb") as f:
                data = f.read()
            print(f"[dl] pyrogram OK: {len(data)//1024}KB")
            return data, ""
        return None, (
            "فایل بزرگ‌تر از محدودیت تلگرام است، اما دانلود جایگزین Pyrogram/MTProto ناموفق شد. "
            "TELEGRAM_TOKEN، TELEGRAM_API_ID و TELEGRAM_API_HASH را در Railway بررسی کنید."
        )
    except subprocess.TimeoutExpired:
        return None, (
            "دانلود جایگزین Pyrogram/MTProto برای فایل بزرگ بیش از حد طول کشید؛ "
            "شبکه و تنظیمات Telegram را بررسی کنید و دوباره تلاش کنید."
        )
    except Exception as e:
        print(f"[dl] Pyrogram fallback failed: {type(e).__name__}")
        return None, (
            "دانلود جایگزین Pyrogram/MTProto ناموفق شد؛ "
            "TELEGRAM_TOKEN، TELEGRAM_API_ID و TELEGRAM_API_HASH را بررسی کنید."
        )
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except FileNotFoundError:
                pass
            except OSError as e:
                print(f"[dl] could not remove temporary file: {type(e).__name__}")


def _media_content_type(media_type, mime_type, file_name):
    content_type = (mime_type or "").split(";", 1)[0].strip().lower()
    inferred_type = mimetypes.guess_type(file_name or "")[0]
    if not content_type or content_type == "application/octet-stream":
        content_type = inferred_type or ""
    expected_prefix = "video/" if media_type == "video" else "image/"
    if not content_type:
        content_type = "video/mp4" if media_type == "video" else "image/jpeg"
    if not content_type.startswith(expected_prefix):
        return None, None

    original_extension = os.path.splitext(os.path.basename(file_name or ""))[1].lstrip(".")
    if original_extension and mimetypes.guess_type(file_name)[0] == content_type:
        extension = original_extension.lower()
    else:
        extension = mimetypes.guess_extension(content_type, strict=False)
        extension = extension.lstrip(".") if extension else None
    if not extension or not extension.isalnum():
        extension = "mp4" if media_type == "video" else "jpg"
    return content_type, extension


def upload_media(bot, file_id, media_type="image", mime_type=None, file_name=None):
    ct, ext = _media_content_type(media_type, mime_type, file_name)
    if not ct:
        return "", "نوع فایل پشتیبانی نمی‌شود؛ فقط عکس یا ویدیوی معتبر ارسال کنید."

    if not SUPABASE_URL or not SUPABASE_KEY:
        return "", "تنظیمات SUPABASE_URL یا SUPABASE_KEY در Railway کامل نیست."

    data, err = _download_from_telegram(bot, file_id, f".{ext}")
    if not data:
        return "", err or "دانلود نشد"

    name = f"{int(time.time())}_{uuid.uuid4().hex}.{ext}"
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
        print(f"[upload] HTTP {resp.status_code}: {_safe_log_text(resp.text)}")
        if resp.status_code in (200, 201):
            return f"{SUPABASE_URL}/storage/v1/object/public/media/{name}", ""
        if resp.status_code in (401, 403):
            return "", (
                f"Supabase دسترسی آپلود را رد کرد (HTTP {resp.status_code}). "
                "SUPABASE_KEY و مجوز نوشتن در Storage bucket با نام media را بررسی کنید."
            )
        if resp.status_code == 413:
            return "", (
                "حجم فایل از محدودیت Storage این پروژه در Supabase بیشتر است (HTTP 413). "
                "محدودیت آپلود پروژه را بررسی کنید یا فایل کوچک‌تری بفرستید."
            )
        if resp.status_code == 404:
            return "", "Storage bucket با نام media در Supabase پیدا نشد (HTTP 404)."
        if resp.status_code == 429:
            return "", "Supabase موقتاً درخواست‌های آپلود را محدود کرده است (HTTP 429)؛ کمی بعد دوباره تلاش کنید."
        return "", f"Supabase آپلود را نپذیرفت (HTTP {resp.status_code})؛ تنظیمات و وضعیت Storage را بررسی کنید."
    except requests.Timeout:
        print("[upload] Supabase request timed out")
        return "", "ارتباط با Supabase برای آپلود زمان‌بر شد؛ وضعیت شبکه یا Supabase را بررسی کنید."
    except requests.ConnectionError:
        print("[upload] could not connect to Supabase")
        return "", "اتصال به Supabase برقرار نشد؛ SUPABASE_URL و وضعیت شبکه را بررسی کنید."
    except requests.RequestException as e:
        print(f"[upload] Supabase request failed: {type(e).__name__}")
        return "", "درخواست آپلود به Supabase ناموفق شد؛ کمی بعد دوباره تلاش کنید."
    except Exception as e:
        print(f"[upload] unexpected failure: {type(e).__name__}")
        return "", "خطای غیرمنتظره هنگام آپلود به Supabase رخ داد؛ لاگ سرویس را بررسی کنید."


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
