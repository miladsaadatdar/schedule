import os
import time
import asyncio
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

    # روش ۲: pyrogram (MTProto — بدون محدودیت سایز)
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        print("[download] pyrogram not configured (API_ID/HASH missing)")
        return None, "فایل بزرگه و تنظیمات دانلود کامل نیست"

    try:
        from pyrogram import Client
        from io import BytesIO

        async def _pyro_dl():
            app = Client(
                "dl_bot",
                api_id=int(TELEGRAM_API_ID),
                api_hash=TELEGRAM_API_HASH,
                bot_token=TELEGRAM_TOKEN,
                in_memory=True,
                no_updates=True,
            )
            async with app:
                buf = BytesIO()
                await app.download_media(file_id, file_name=buf)
                return buf.getvalue()

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            file_bytes = loop.run_until_complete(_pyro_dl())
        finally:
            loop.close()
            asyncio.set_event_loop(None)

        if file_bytes and len(file_bytes) > 0:
            print(f"[download] pyrogram OK: {len(file_bytes)//1024}KB")
            return file_bytes, ""
        else:
            return None, "فایل خالی بود"

    except Exception as e:
        print(f"[download] pyrogram failed: {e}")
        return None, f"دانلود فایل بزرگ مشکل داشت: {str(e)[:100]}"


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
