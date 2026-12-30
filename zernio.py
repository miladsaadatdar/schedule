import html
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
import uuid

import requests
import boto3

DATABASE_URL = os.getenv("DATABASE_URL", "")


def _load_zernio_keys():
    """Load Zernio API keys from shared Postgres, falling back to env vars.
    If env vars are present and the DB table is empty, seed the DB."""
    # Collect keys from env vars
    env_key = os.getenv("ZERNIO_API_KEY")
    prefix = "ZERNIO_API_KEY_"
    numbered = []
    for name, value in os.environ.items():
        suffix = name[len(prefix):] if name.startswith(prefix) else ""
        if suffix.isdigit() and value:
            numbered.append((int(suffix), value))
    env_keys = ([env_key] if env_key else []) + [v for _, v in sorted(numbered)]
    print(f"[db] env vars: {len(env_keys)} keys, {len(set(env_keys))} unique")

    if not DATABASE_URL:
        return env_keys

    try:
        import psycopg2
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = True
        with conn.cursor() as cur:
            # Ensure the table exists
            cur.execute("""
                CREATE TABLE IF NOT EXISTS zernio_keys (
                    id SERIAL PRIMARY KEY,
                    api_key TEXT UNIQUE NOT NULL,
                    label TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """)
            # Seed DB from env vars if table is empty
            if env_keys:
                cur.execute("SELECT COUNT(*) FROM zernio_keys")
                count = cur.fetchone()[0]
                if count == 0:
                    for i, key in enumerate(env_keys):
                        label = "primary" if i == 0 else f"key_{i + 1}"
                        cur.execute(
                            "INSERT INTO zernio_keys (api_key, label) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                            (key, label),
                        )
                    print(f"[db] Seeded {len(env_keys)} Zernio API keys to Postgres")

            # Read keys from DB
            cur.execute("SELECT api_key FROM zernio_keys ORDER BY id")
            db_keys = [row[0] for row in cur.fetchall()]
        conn.close()

        if env_keys:
            # This bot has env vars — always use them so key_index stays
            # consistent with how accounts were discovered.  The DB is for
            # other bots that do NOT carry the keys in env vars.
            if len(db_keys) != len(env_keys):
                print(
                    f"[db] env has {len(env_keys)} keys, DB has "
                    f"{len(db_keys)}; using env order"
                )
            else:
                print(f"[db] {len(db_keys)} keys in DB, using env order")
            return env_keys
        if db_keys:
            print(f"[db] Loaded {len(db_keys)} Zernio API keys from Postgres")
            return db_keys
        return env_keys
    except Exception as e:
        print(f"[db] Could not load keys from Postgres ({e}), using env vars")
        return env_keys


ZERNIO_API_KEYS = _load_zernio_keys()


def _shared_config(db_key, env_key):
    """Read from shared_config table in Postgres, fall back to env var."""
    env_val = os.getenv(env_key, "")
    if not DATABASE_URL:
        return env_val
    try:
        import psycopg2
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM shared_config WHERE key = %s", (db_key,))
            row = cur.fetchone()
        conn.close()
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    return env_val


# TELEGRAM_TOKEN stays env-only (the bot's own identity, per service).
# Everything else is read from shared_config (Sources) first so it is managed
# centrally and env duplicates can be removed.
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SUPABASE_URL = _shared_config("supabase_url", "SUPABASE_URL")
SUPABASE_KEY = _shared_config("supabase_key", "SUPABASE_KEY")
R2_ACCOUNT_ID = _shared_config("r2_account_id", "R2_ACCOUNT_ID")
R2_BUCKET = _shared_config("r2_bucket", "R2_BUCKET")
R2_ACCESS_KEY_ID = _shared_config("r2_access_key_id", "R2_ACCESS_KEY_ID")
R2_SECRET_ACCESS_KEY = _shared_config("r2_secret_access_key", "R2_SECRET_ACCESS_KEY")
R2_PUBLIC_URL = _shared_config("r2_public_url", "R2_PUBLIC_URL")

TELEGRAM_API_ID = _shared_config("telegram_api_id", "TELEGRAM_API_ID")
TELEGRAM_API_HASH = _shared_config("telegram_api_hash", "TELEGRAM_API_HASH")

BOT_VERSION = "v12"
R2_CONFIG_VALUES = (
    R2_ACCOUNT_ID,
    R2_BUCKET,
    R2_ACCESS_KEY_ID,
    R2_SECRET_ACCESS_KEY,
    R2_PUBLIC_URL,
)
R2_STORAGE_CONFIGURED = all(R2_CONFIG_VALUES)
R2_STORAGE_PARTIAL = any(R2_CONFIG_VALUES) and not R2_STORAGE_CONFIGURED

TEHRAN_TIMEZONE = timezone(timedelta(hours=3, minutes=30))


def _schedule_time_with_offset(schedule_time):
    """Make local Tehran schedule times unambiguous for Zernio."""
    parsed_time = datetime.fromisoformat(schedule_time)
    if parsed_time.tzinfo is None:
        parsed_time = parsed_time.replace(tzinfo=TEHRAN_TIMEZONE)
    return parsed_time.isoformat(timespec="seconds")


print(
    f"[STARTUP {BOT_VERSION}] STORAGE="
    f"{'R2' if R2_STORAGE_CONFIGURED else 'ZERNIO' if ZERNIO_API_KEYS else 'SUPABASE'} "
    f"R2_CONFIG={'OK' if R2_STORAGE_CONFIGURED else 'PARTIAL' if R2_STORAGE_PARTIAL else 'NO'} "
    f"API_ID={'OK' if TELEGRAM_API_ID else 'NO'}"
)


class ZernioScheduleOutcomeUnknown(Exception):
    """The scheduling request may have reached Zernio, but no response arrived."""

    def __init__(self, user_message):
        super().__init__(user_message)
        self.user_message = user_message


# Maps account_id → api_key string.  Populated by get_zernio_accounts().
ACCOUNT_KEY_MAP: dict[str, str] = {}


def _fetch_live_accounts(api_key):
    """Accounts a given Zernio key can see (used to derive account_id when a
    profile carries only the key)."""
    try:
        resp = requests.get(
            "https://api.zernio.com/v1/accounts",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        if not resp.ok:
            print(f"[accounts] live fetch failed: HTTP {resp.status_code}")
            return []
        out = []
        for acc in resp.json().get("accounts", []):
            acc_id = str(acc.get("id") or acc.get("_id") or "").strip()
            if acc_id:
                out.append({
                    "id": acc_id,
                    "username": acc.get("username") or acc.get("name") or acc_id,
                })
        return out
    except Exception as e:
        print(f"[accounts] live fetch error: {e}")
        return []


def _profile_accounts_from_db():
    """Read the profiles table and return (accounts, account_id->api_key).
    Model A: a profile is usable when it has a zernio_api_key. account_id is
    optional — if the profile carries one it's used directly; if not, it's
    derived live from Zernio using that key (Zernio needs a concrete
    account_id to post/report)."""
    import json as _json
    accounts = []
    key_map: dict[str, str] = {}
    if not DATABASE_URL:
        print("[accounts] no DATABASE_URL; Model A needs Postgres")
        return accounts, key_map
    try:
        import psycopg2
        import psycopg2.extras
        conn = psycopg2.connect(DATABASE_URL)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT account, data FROM profiles ORDER BY account")
                rows = cur.fetchall()
        finally:
            conn.close()
    except Exception as e:
        print(f"[accounts] profiles read failed: {e}")
        return accounts, key_map

    def _add(acc_id, api_key, name, idx, tz=None, sig=None):
        accounts.append({
            "_id": acc_id,
            "id": acc_id,
            "name": name,
            "username": name,
            "platform": "instagram",
            "_zernio_key_index": idx,
            "_zernio_api_key": api_key,
            "timezone": tz,
            "signature": sig,
        })
        key_map[acc_id] = api_key

    for idx, row in enumerate(rows):
        data = row["data"]
        if isinstance(data, str):
            try:
                data = _json.loads(data)
            except Exception:
                data = {}
        if not isinstance(data, dict):
            data = {}
        # Tolerate the old misspelling (zerno_) alongside the correct zernio_.
        api_key = str(data.get("zernio_api_key") or data.get("zerno_api_key") or "").strip()
        if not api_key:
            continue  # the key is what's required
        name = str(data.get("display_name") or row["account"] or "").strip()
        tz = str(data.get("timezone") or "").strip() or None
        sig = str(data.get("caption_signature") or "").strip() or None
        acc_id = str(data.get("zernio_account_id") or data.get("zerno_account_id") or "").strip()
        if acc_id:
            _add(acc_id, api_key, name or acc_id, idx, tz, sig)
        else:
            # Derive the account id(s) live from the key.
            live = _fetch_live_accounts(api_key)
            for live_acc in live:
                label = name if (name and len(live) == 1) else (live_acc["username"] or name or live_acc["id"])
                _add(live_acc["id"], api_key, label, idx, tz, sig)
    return accounts, key_map


def get_timezone_for_account(account_id):
    """Return the raw `timezone` string stored in this page's profile (e.g.
    'Dubai' or '+4'), or None. Used only to show the client's local-time
    equivalent in the confirmation — it does not change scheduling."""
    if not account_id:
        return None
    try:
        accounts, _ = _profile_accounts_from_db()
    except Exception:
        return None
    target = str(account_id).strip()
    for acc in accounts:
        if str(acc.get("_id")).strip() == target:
            return acc.get("timezone")
    return None


def set_signature_for_account(account_id, signature):
    """Write the page's caption_signature into its profile row (live), so it
    can be edited from the Telegram bot instead of hand-editing JSON.
    Matches the profile row by its (unique) Zernio API key, so it works even
    when the profile has no zernio_account_id (account id derived live).
    Returns True on success."""
    target = str(account_id).strip()
    if not target or not DATABASE_URL:
        return False
    # The API key uniquely identifies the page's profile row.
    try:
        _, key_map = _profile_accounts_from_db()
    except Exception:
        key_map = {}
    api_key = (key_map.get(target) or "").strip()
    import json as _json
    try:
        import psycopg2
        import psycopg2.extras
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = True
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT account, data FROM profiles")
                rows = cur.fetchall()
                account = None
                for r in rows:
                    d = r["data"]
                    if isinstance(d, str):
                        try:
                            d = _json.loads(d)
                        except Exception:
                            continue
                    if not isinstance(d, dict):
                        continue
                    row_key = str(d.get("zernio_api_key") or d.get("zerno_api_key") or "").strip()
                    row_acc = str(d.get("zernio_account_id") or d.get("zerno_account_id") or "").strip()
                    if (api_key and row_key == api_key) or (row_acc and row_acc == target):
                        account = r["account"]
                        break
                if account is None:
                    return False
                cur.execute(
                    "UPDATE profiles SET data = jsonb_set(data::jsonb, '{caption_signature}', to_jsonb(%s::text)) "
                    "WHERE account = %s",
                    (signature, account),
                )
                return cur.rowcount > 0
        finally:
            conn.close()
    except Exception as e:
        print(f"[signature] write failed: {e}")
        return False


def get_signature_for_account(account_id):
    """Return the page's caption_signature (name/contact block) exactly as the
    user wrote it, to append verbatim after an AI-generated caption. '' if none."""
    if not account_id:
        return ""
    try:
        accounts, _ = _profile_accounts_from_db()
    except Exception:
        return ""
    target = str(account_id).strip()
    for acc in accounts:
        if str(acc.get("_id")).strip() == target:
            return acc.get("signature") or ""
    return ""


def get_display_name_for_account(account_id):
    """Clean display name for a page (no زرنیو/platform clutter)."""
    if not account_id:
        return ""
    try:
        accounts, _ = _profile_accounts_from_db()
    except Exception:
        return ""
    target = str(account_id).strip()
    for acc in accounts:
        if str(acc.get("_id")).strip() == target:
            return acc.get("name") or ""
    return ""


def get_zernio_accounts():
    """Model A: accounts come ONLY from the profiles table. Each account is
    paired with its own key from its own profile, so posting always uses that
    account's own credentials and can never be mixed with another account."""
    global ACCOUNT_KEY_MAP
    accounts, key_map = _profile_accounts_from_db()
    ACCOUNT_KEY_MAP = key_map
    print(f"[accounts] Model A: {len(accounts)} account(s) from profiles")
    return accounts


def get_api_key_for_account(account_id):
    """Authoritative key for an account id, read straight from its profile.
    Returns None if no profile declares that zernio_account_id with a key."""
    if not account_id:
        return None
    _, key_map = _profile_accounts_from_db()
    return key_map.get(str(account_id).strip())


def resolve_api_key(account_id=None, api_key=None, key_index=None):
    """Return the correct API key for an account.

    Priority: explicit api_key > ACCOUNT_KEY_MAP[account_id].
    SAFETY (Model A): if an account_id is given but has no mapped key, return
    None — never guess by positional index, because posting with the wrong key
    would hit the wrong account. The index fallback is only for legacy calls
    that pass no account_id at all.
    """
    if api_key:
        return api_key
    if account_id:
        return ACCOUNT_KEY_MAP.get(str(account_id).strip())
    if key_index is not None:
        try:
            idx = int(key_index)
            if 0 <= idx < len(ZERNIO_API_KEYS):
                return ZERNIO_API_KEYS[idx]
        except (TypeError, ValueError):
            pass
    return ZERNIO_API_KEYS[0] if ZERNIO_API_KEYS else None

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
        R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, *ZERNIO_API_KEYS,
    ):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text[:200]


def _sanitize_supabase_detail(text):
    text = html.unescape(str(text))
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"https?://\S+", "[نشانی حذف شد]", text, flags=re.IGNORECASE)
    text = re.sub(r"\bBearer\s+\S+", "Bearer [حذف شد]", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\beyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b",
        "[توکن حذف شد]",
        text,
    )
    text = re.sub(r"""(['"]).*?\1""", "[مقدار حذف شد]", text)
    text = re.sub(r"\b(?:[A-Za-z0-9_.-]+/)+[^\s,;]+", "[مسیر حذف شد]", text)
    text = re.sub(
        r"\b[\w.-]+\.(?:jpe?g|png|gif|webp|heic|mp4|mov|m4v|webm|avi)\b",
        "[نام فایل حذف شد]",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[ایمیل حذف شد]", text)
    text = re.sub(r"\b[A-Za-z0-9_-]{40,}\b", "[مقدار حذف شد]", text)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return " ".join(_safe_log_text(text).split())[:160]


def _supabase_error_detail(response):
    body = getattr(response, "text", "") or ""
    payload = None
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        pass

    code = ""
    message = ""
    if isinstance(payload, dict):
        code_value = payload.get("code") or payload.get("error") or payload.get("statusCode")
        message_value = payload.get("message") or payload.get("msg")
        if isinstance(code_value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,49}", code_value):
            code = code_value
        if isinstance(message_value, str):
            message = _sanitize_supabase_detail(message_value)
        if not code and isinstance(payload.get("error"), dict):
            error_payload = payload["error"]
            nested_code = error_payload.get("code")
            nested_message = error_payload.get("message")
            if isinstance(nested_code, str) and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_.-]{0,49}", nested_code
            ):
                code = nested_code
            if not message and isinstance(nested_message, str):
                message = _sanitize_supabase_detail(nested_message)
    elif body and not body.lstrip().startswith("<"):
        message = _sanitize_supabase_detail(body)

    known_reasons = {
        "accessdenied": "مجوز نوشتن در Storage برای این کلید وجود ندارد.",
        "bucketnotfound": "bucket با نام media در Supabase پیدا نشد.",
        "duplicate": "فایل هم‌نام از قبل در Storage وجود دارد.",
        "entitytoolarge": "حجم فایل از محدودیت Storage این پروژه بیشتر است.",
        "forbidden": "مجوز نوشتن در Storage برای این کلید وجود ندارد.",
        "invalidbucketname": "نام bucket در Supabase معتبر نیست.",
        "invalidjwt": "کلید احراز هویت Supabase معتبر نیست.",
        "invalidkey": "مسیر یا نام فایل برای Storage معتبر نیست.",
        "invalidmimetype": "نوع فایل ارسالی برای Storage مجاز نیست.",
        "nosuchbucket": "bucket با نام media در Supabase پیدا نشد.",
        "payloadtoolarge": "حجم فایل از محدودیت Storage این پروژه بیشتر است.",
        "unauthorized": "کلید Supabase مجوز آپلود ندارد.",
    }
    reason = known_reasons.get(code.lower().replace("_", "").replace("-", ""))
    if reason:
        return f"{code}: {reason}"
    if code and message:
        return f"{code}: {message}"
    if code:
        return code
    return message


def _download_from_telegram(bot, file_id, suffix):
    # Standard download for normal-sized files. Transient network/proxy hiccups
    # (timeouts, 429s, reset connections) must NOT fail the whole post — retry a
    # few times before giving up. Only a genuine "file too big" skips to MTProto.
    last_exc = None
    for attempt in range(1, 4):
        try:
            file_info = bot.get_file(file_id)
            file_bytes = bot.download_file(file_info.file_path)
            if file_bytes and len(file_bytes) > 0:
                print(f"[dl] standard OK: {len(file_bytes)//1024}KB (attempt {attempt})")
                return file_bytes, ""
            # Empty result is often transient too — retry.
            last_exc = None
            print(f"[dl] standard empty (attempt {attempt})")
        except Exception as e:
            if _is_telegram_file_too_big(e):
                print("[dl] standard download reached Telegram's file-size limit")
                last_exc = "toobig"
                break
            last_exc = e
            print(f"[dl] standard failed (attempt {attempt}): {type(e).__name__}")
        if attempt < 3:
            time.sleep(2 * attempt)  # brief backoff: 2s, 4s
    if last_exc != "toobig":
        return None, (
            "دانلود مستقیم از تلگرام بعد از چند تلاش ناموفق بود (مشکلِ گذرای شبکه). "
            "چند لحظه بعد دوباره امتحان کن."
        )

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

    # Large file: download via the Pyrogram/MTProto subprocess. Slow networks
    # can need a while, so we allow a generous timeout and retry once.
    dl_env = {
        **os.environ,
        "TELEGRAM_API_ID": TELEGRAM_API_ID,
        "TELEGRAM_API_HASH": TELEGRAM_API_HASH,
        "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
    }
    timed_out = False
    for attempt in range(1, 3):
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp_path = tmp.name
            print(f"[dl] Pyrogram/MTProto attempt {attempt}")
            result = subprocess.run(
                [sys.executable, os.path.join(os.path.dirname(__file__), "downloader.py"),
                 file_id, tmp_path],
                capture_output=True,
                text=True,
                timeout=600,
                env=dl_env,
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
            # non-zero / empty: retry once before giving up
            print(f"[dl] attempt {attempt} failed (rc={result.returncode})")
        except subprocess.TimeoutExpired:
            timed_out = True
            print(f"[dl] attempt {attempt} timed out")
        except Exception as e:
            print(f"[dl] attempt {attempt} error: {type(e).__name__}")
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    if timed_out:
        return None, (
            "دانلود فایلِ بزرگ بیش از حد طول کشید (دو بار تلاش شد). "
            "اگر فایل خیلی حجیم است کمی فشرده‌ترش کن یا دوباره تلاش کن."
        )
    return None, (
        "فایل بزرگ‌تر از محدودیت تلگرام است، اما دانلود جایگزین Pyrogram/MTProto ناموفق شد. "
        "TELEGRAM_TOKEN، TELEGRAM_API_ID و TELEGRAM_API_HASH را در Railway بررسی کنید."
    )


_CONVERT_IMAGE_EXTS = {"heic", "heif", "webp", "tif", "tiff", "bmp", "avif"}


def _normalize_image_for_instagram(data, ct, ext):
    """Convert an image Instagram won't accept (HEIC/HEIF/WEBP/TIFF/…) to JPEG.
    JPEG/PNG pass through untouched. Returns (data, ct, ext, error)."""
    low_ct = (ct or "").lower()
    needs = (ext or "").lower() in _CONVERT_IMAGE_EXTS or any(
        t in low_ct for t in ("heic", "heif", "webp", "tiff", "bmp", "avif")
    )
    if not needs:
        return data, ct, ext, None
    try:
        import io
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass  # HEIF opener optional; PIL handles webp/tiff/bmp natively
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        # Flatten transparency onto white so JPEG doesn't go black.
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90)
        print(f"[convert] {ext or low_ct} → jpeg ({len(data)}→{out.tell()} bytes)")
        return out.getvalue(), "image/jpeg", "jpg", None
    except Exception as e:
        print(f"[convert] failed: {type(e).__name__}: {e}")
        return data, ct, ext, (
            "این عکس فرمتی دارد که اینستاگرام قبول نمی‌کند (مثل HEIC) و تبدیلش ناموفق بود. "
            "لطفاً نسخهٔ JPG همان عکس را بفرست."
        )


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


def _r2_public_object_url(key):
    from urllib.parse import quote, urlsplit

    base_url = (R2_PUBLIC_URL or "").strip().rstrip("/")
    try:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            return None
    except ValueError:
        return None
    return f"{base_url}/{quote(key, safe='/')}"


def _upload_to_r2(data, key, content_type):
    public_url = _r2_public_object_url(key)
    if not public_url:
        return "", (
            "R2_PUBLIC_URL باید نشانی HTTPS دامنه عمومی bucket باشد؛ "
            "دسترسی عمومی R2 را فعال کنید."
        )

    try:
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
            aws_access_key_id=R2_ACCESS_KEY_ID,
            aws_secret_access_key=R2_SECRET_ACCESS_KEY,
            region_name="auto",
        )
        client.put_object(
            Bucket=R2_BUCKET,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return public_url, ""
    except Exception as e:
        print(f"[upload] Cloudflare R2 request failed: {type(e).__name__}")
        return "", (
            "آپلود به Cloudflare R2 ناموفق شد؛ Account ID، نام bucket، "
            "کلید دسترسی و مجوز نوشتن R2 را بررسی کنید."
        )


def _is_public_https_url(value):
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
        )
    except (TypeError, ValueError):
        return False


def _upload_to_zernio(data, file_name, content_type, api_key):
    headers = {"Authorization": f"Bearer {api_key}"}
    # Zernio's presign intermittently returns a transient error (incl. HTTP 400)
    # even when the key is valid and other files in the same batch succeed. One
    # bad response must NOT fail the whole post — retry the presign+upload a few
    # times before giving up.
    last_err = ""
    for attempt in range(1, 4):
        try:
            presign = requests.post(
                "https://api.zernio.com/v1/media/presign",
                headers={**headers, "Content-Type": "application/json"},
                json={
                    "filename": os.path.basename(file_name),
                    "contentType": content_type,
                    "size": len(data),
                },
                timeout=30,
            )
            if not presign.ok:
                try:
                    err_body = presign.json()
                except Exception:
                    err_body = presign.text[:500]
                print(f"[upload] Zernio presign failed (attempt {attempt}): "
                      f"HTTP {presign.status_code} — {err_body}")
                # 401/403 are real auth problems — no point retrying.
                if presign.status_code in (401, 403):
                    return "", (
                        f"زرنیو دسترسی را رد کرد (HTTP {presign.status_code})؛ "
                        "کلید API این پیج را بررسی کن."
                    )
                last_err = (
                    f"زرنیو نشانی آپلود رسانه را بعد از چند تلاش نساخت "
                    f"(HTTP {presign.status_code})؛ کمی بعد دوباره امتحان کن."
                )
                if attempt < 3:
                    time.sleep(2 * attempt)
                    continue
                return "", last_err

            upload_data = presign.json()
            upload_url = upload_data.get("uploadUrl")
            public_url = upload_data.get("publicUrl")
            if (
                not isinstance(upload_url, str)
                or not _is_public_https_url(upload_url)
                or not isinstance(public_url, str)
                or not _is_public_https_url(public_url)
            ):
                print("[upload] Zernio returned invalid media URLs")
                last_err = "زرنیو نشانی معتبر HTTPS برای آپلود رسانه برنگرداند."
                if attempt < 3:
                    time.sleep(2 * attempt)
                    continue
                return "", last_err

            uploaded = requests.put(
                upload_url,
                data=data,
                headers={"Content-Type": content_type},
                timeout=300,
            )
            if not uploaded.ok:
                print(f"[upload] Zernio media upload failed (attempt {attempt}): "
                      f"HTTP {uploaded.status_code}")
                last_err = (
                    f"آپلود رسانه به فضای زرنیو ناموفق شد (HTTP {uploaded.status_code})؛ "
                    "کمی بعد دوباره تلاش کنید."
                )
                if attempt < 3:
                    time.sleep(2 * attempt)
                    continue
                return "", last_err
            return public_url, ""
        except requests.Timeout:
            print(f"[upload] Zernio media request timed out (attempt {attempt})")
            last_err = "ارتباط برای آپلود رسانه به زرنیو زمان‌بر شد؛ کمی بعد دوباره تلاش کنید."
        except requests.ConnectionError:
            print(f"[upload] could not connect to Zernio media service (attempt {attempt})")
            last_err = "اتصال به سرویس رسانه زرنیو برقرار نشد؛ وضعیت شبکه را بررسی کنید."
        except requests.RequestException as e:
            print(f"[upload] Zernio media request failed (attempt {attempt}): {type(e).__name__}")
            last_err = "درخواست آپلود رسانه به زرنیو ناموفق شد؛ کمی بعد دوباره تلاش کنید."
        except (TypeError, ValueError, AttributeError) as e:
            print(f"[upload] invalid Zernio media response (attempt {attempt}): {type(e).__name__}")
            last_err = "پاسخ سرویس رسانه زرنیو معتبر نبود؛ لاگ سرویس را بررسی کنید."
        if attempt < 3:
            time.sleep(2 * attempt)
    return "", last_err or "آپلود رسانه به زرنیو ناموفق شد؛ کمی بعد دوباره تلاش کنید."


def upload_media(bot, file_id, media_type="image", mime_type=None, file_name=None,
                 api_key=None):
    ct, ext = _media_content_type(media_type, mime_type, file_name)
    if not ct:
        return "", "نوع فایل پشتیبانی نمی‌شود؛ فقط عکس یا ویدیوی معتبر ارسال کنید."

    if R2_STORAGE_PARTIAL:
        return "", (
            "تنظیمات Cloudflare R2 کامل نیست؛ R2_ACCOUNT_ID، R2_BUCKET، "
            "R2_ACCESS_KEY_ID، R2_SECRET_ACCESS_KEY و R2_PUBLIC_URL را بررسی کنید."
        )
    api_key = api_key or (ZERNIO_API_KEYS[0] if ZERNIO_API_KEYS else None)
    use_zernio_storage = not R2_STORAGE_CONFIGURED and bool(api_key)
    use_supabase_storage = (
        not R2_STORAGE_CONFIGURED
        and not use_zernio_storage
        and bool(SUPABASE_URL and SUPABASE_KEY)
    )
    if (
        not R2_STORAGE_CONFIGURED
        and not use_zernio_storage
        and not use_supabase_storage
    ):
        if not api_key:
            return "", "تنظیمات ZERNIO_API_KEY در Railway کامل نیست."
        return "", "تنظیمات SUPABASE_URL یا SUPABASE_KEY در Railway کامل نیست."
    if R2_STORAGE_CONFIGURED and not _r2_public_object_url("media/config-check"):
        return "", (
            "R2_PUBLIC_URL باید نشانی HTTPS دامنه عمومی bucket باشد؛ "
            "دسترسی عمومی R2 را فعال کنید."
        )

    data, err = _download_from_telegram(bot, file_id, f".{ext}")
    if not data:
        return "", err or "دانلود نشد"

    # Instagram/Zernio only accept JPEG/PNG images. iPhone HEIC/HEIF (and a few
    # other formats) are rejected with HTTP 400 — convert them to JPEG first.
    if media_type != "video":
        data, ct, ext, err = _normalize_image_for_instagram(data, ct, ext)
        if err:
            return "", err

    name = f"{int(time.time())}_{uuid.uuid4().hex}.{ext}"
    if R2_STORAGE_CONFIGURED:
        return _upload_to_r2(data, f"media/{name}", ct)
    if use_zernio_storage:
        return _upload_to_zernio(data, name, ct, api_key)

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
        response_detail = _supabase_error_detail(resp)
        print(
            f"[upload] HTTP {resp.status_code}"
            + (f": {response_detail}" if response_detail else "")
        )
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
        if response_detail:
            return "", (
                f"Supabase آپلود را نپذیرفت (HTTP {resp.status_code}؛ "
                f"{response_detail})؛ تنظیمات و وضعیت Storage را بررسی کنید."
            )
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


def _normalize_mentions(mentions):
    """Clean a list of Instagram usernames: drop @, spaces, blanks; dedupe,
    keep order. Returns a list of bare usernames."""
    out = []
    seen = set()
    for raw in (mentions or []):
        if not raw:
            continue
        u = str(raw).strip().lstrip("@").strip()
        # keep only the handle (no url, no spaces)
        u = u.split("/")[-1].split("?")[0].strip()
        if not u or u.lower() in seen:
            continue
        seen.add(u.lower())
        out.append(u)
    return out


def _build_user_tags(mentions):
    """Build Zernio's userTags array from usernames. Images require x/y (0-1);
    reels/feed videos ignore them. Tags sit in the bottom-left corner (out of
    the way, not center-stage), stacking upward when there's more than one."""
    users = _normalize_mentions(mentions)
    tags = []
    for i, u in enumerate(users):
        y = 0.9 - i * 0.1   # start bottom, stack upward
        if y < 0.35:
            y = 0.35
        tags.append({"username": u, "x": 0.12, "y": round(y, 2), "mediaIndex": 0})
    return tags


def schedule_post_on_zernio(caption, media_items, schedule_time_iso, account_id,
                            post_type="feed", cover_url=None, api_key=None,
                            return_details=False, idempotency_key=None,
                            mentions=None):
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

        user_tags = _build_user_tags(mentions)
        if user_tags:
            psd["userTags"] = user_tags

        if psd:
            platform_entry["platformSpecificData"] = psd

        payload = {
            "platforms": [platform_entry],
            "content": caption,
        }

        if media_items:
            payload["mediaItems"] = media_items

        if schedule_time_iso:
            payload["scheduledFor"] = _schedule_time_with_offset(schedule_time_iso)
            payload["timezone"] = "Asia/Tehran"
        else:
            payload["publishNow"] = True

        print(
            f"[schedule] sending {len(media_items or [])} media item(s); "
            f"scheduled={'yes' if schedule_time_iso else 'no'}"
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        # With an idempotency key it's safe to retry a dropped/5xx request:
        # Zernio dedupes on the key, so we never create a duplicate. Without a
        # key we must not retry (could double-post) — stay conservative.
        can_retry = bool(idempotency_key)
        max_attempts = 3 if can_retry else 1
        last_unknown = None
        for attempt in range(1, max_attempts + 1):
            try:
                resp = requests.post(
                    "https://api.zernio.com/v1/posts",
                    headers=headers,
                    json=payload,
                    timeout=30,
                )
            except (requests.ConnectionError, requests.Timeout, requests.RequestException) as e:
                print(f"[schedule] connection/outcome unknown (attempt {attempt}): {type(e).__name__}")
                last_unknown = (
                    "ارتباط با زرنیو هنگام ثبت درخواست قطع شد و پاسخ نهایی دریافت نشد."
                )
                if can_retry and attempt < max_attempts:
                    time.sleep(2 * attempt)
                    continue
                raise ZernioScheduleOutcomeUnknown(last_unknown) from e

            if not resp.ok:
                try:
                    err_body = resp.json()
                except Exception:
                    err_body = resp.text[:500]
                print(f"[schedule] HTTP {resp.status_code} — {err_body} (attempt {attempt})")
            else:
                print(f"[schedule] HTTP {resp.status_code} (attempt {attempt})")

            if resp.status_code >= 500:
                last_unknown = (
                    f"زرنیو خطای سرور داد (HTTP {resp.status_code}) و مشخص نیست درخواست ثبت شده یا نه."
                )
                if can_retry and attempt < max_attempts:
                    time.sleep(2 * attempt)
                    continue
                raise ZernioScheduleOutcomeUnknown(last_unknown)

            # 409 on a retry with the same Idempotency-Key = the post was already
            # created by a previous attempt. That's success, not a failure.
            if resp.status_code == 409 and idempotency_key:
                print("[schedule] 409 on idempotent retry → post already created, treating as success")
                post_id_val = None
                try:
                    body = resp.json()
                    if isinstance(body, dict):
                        p = body.get("post") or body
                        if isinstance(p, dict):
                            post_id_val = p.get("_id") or p.get("id") or body.get("postId")
                except Exception:
                    pass
                if return_details:
                    return True, {"http_status": "HTTP 409 (idempotent)", "post_id": post_id_val}
                return True, "HTTP 409 (idempotent)"

            if return_details and resp.ok:
                try:
                    body = resp.json()
                except (ValueError, AttributeError):
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                post = body.get("post") or body
                if not isinstance(post, dict):
                    post = {}
                return True, {
                    "http_status": f"HTTP {resp.status_code}",
                    "post_id": post.get("_id") or post.get("id") or body.get("postId"),
                }
            return resp.ok, f"HTTP {resp.status_code}"
    except ZernioScheduleOutcomeUnknown:
        raise
    except Exception as e:
        print(f"[schedule] request failed: {type(e).__name__}")
        return False, "درخواست زمان‌بندی ساخته یا ارسال نشد؛ جزئیات را بررسی کنید."


def update_scheduled_post(post_id, account_id, api_key, content=None,
                          scheduled_for=None, cover_url=None, post_type="feed",
                          mentions=None):
    """Update an unposted Instagram post in Zernio. mentions=None leaves tags
    untouched; mentions=[] clears them; a list replaces them."""
    payload = {}
    if content is not None:
        payload["content"] = content
    if scheduled_for is not None:
        payload["scheduledFor"] = _schedule_time_with_offset(scheduled_for)
        payload["timezone"] = "Asia/Tehran"
    if cover_url is not None or mentions is not None:
        platform_data = {}
        if cover_url is not None:
            platform_data["instagramThumbnail"] = cover_url
        if post_type in ("reel", "trial"):
            platform_data["contentType"] = "reel"
        if post_type == "trial":
            platform_data["trialParams"] = {"graduationStrategy": "MANUAL"}
        elif post_type == "story":
            platform_data["contentType"] = "story"
        if mentions is not None:
            # [] clears tags, a list sets them.
            platform_data["userTags"] = _build_user_tags(mentions)
        payload["platforms"] = [{
            "platform": "instagram",
            "accountId": account_id,
            "platformSpecificData": platform_data,
        }]

    try:
        response = requests.put(
            f"https://api.zernio.com/v1/posts/{post_id}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )
        print(f"[schedule-edit] HTTP {response.status_code}")
        return response.ok, f"HTTP {response.status_code}"
    except requests.RequestException as error:
        print(f"[schedule-edit] request failed: {type(error).__name__}")
        return False, "ارتباط با زرنیو برقرار نشد."


def find_scheduled_post(account_id, caption, schedule_time_iso, api_key):
    """Find a scheduled Zernio post by its exact local account/content/time."""
    try:
        local_time = datetime.fromisoformat(schedule_time_iso)
        if local_time.tzinfo is None:
            local_time = local_time.replace(
                tzinfo=timezone(timedelta(hours=3, minutes=30))
            )
        expected_utc = local_time.astimezone(timezone.utc)
        matches = []
        cursor = None
        seen_cursors = set()
        while True:
            params = {
                "accountId": account_id,
                "status": "scheduled",
                "limit": 100,
                "view": "full",
            }
            if cursor:
                params["cursor"] = cursor
            response = requests.get(
                "https://api.zernio.com/v1/posts",
                headers={"Authorization": f"Bearer {api_key}"},
                params=params,
                timeout=20,
            )
            print(f"[schedule-lookup] HTTP {response.status_code}")
            if not response.ok:
                return None
            body = response.json()
            if not isinstance(body, dict) or not isinstance(body.get("posts"), list):
                return None

            for remote_post in body["posts"]:
                if not isinstance(remote_post, dict) or remote_post.get("content") != caption:
                    continue
                remote_time = remote_post.get("scheduledFor")
                if not isinstance(remote_time, str) or not remote_time:
                    continue
                parsed_remote_time = datetime.fromisoformat(
                    remote_time.replace("Z", "+00:00")
                )
                if parsed_remote_time.tzinfo is None:
                    parsed_remote_time = parsed_remote_time.replace(tzinfo=timezone.utc)
                if parsed_remote_time.astimezone(timezone.utc) != expected_utc:
                    continue

                for platform in remote_post.get("platforms", []):
                    if not isinstance(platform, dict):
                        continue
                    if str(platform.get("accountId")) != str(account_id):
                        continue
                    platform_data = platform.get("platformSpecificData") or {}
                    if not isinstance(platform_data, dict):
                        platform_data = {}
                    if platform_data.get("trialParams"):
                        post_type = "trial"
                    elif platform_data.get("contentType") == "reel":
                        post_type = "reel"
                    elif platform_data.get("contentType") == "story":
                        post_type = "story"
                    else:
                        post_type = "feed"
                    remote_id = remote_post.get("_id") or remote_post.get("id")
                    if remote_id:
                        matches.append((remote_id, post_type))

            pagination = body.get("pagination") or {}
            cursor = pagination.get("nextCursor") if isinstance(pagination, dict) else None
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
        return matches[0] if len(matches) == 1 else None
    except (requests.RequestException, ValueError, TypeError) as error:
        print(f"[schedule-lookup] failed: {type(error).__name__}")
        return None


def list_scheduled_posts(account_id, api_key):
    """Return all currently-scheduled posts for this account, live from Zernio."""
    return _list_posts(account_id, api_key, "scheduled")


def list_published_posts(account_id, api_key, since_utc):
    """Return posts published through Zernio for this account since `since_utc`
    (naive UTC). Publishing updates a post, so updatedSince cannot miss one; it
    can include older posts edited since, so callers still filter by time."""
    posts, error = _list_posts(
        account_id, api_key, "published,partial",
        updatedSince=since_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    # "partial" = published on some platforms only; keep it if ours succeeded.
    return [p for p in posts if p["platform_status"] in (None, "published")], error


def _list_posts(account_id, api_key, status, **filters):
    """Page through Zernio posts of one account.
    Each item: {zernio_id, caption, scheduled_utc, published_utc, platform_status,
    post_type, media_url, cover_url, account_id}.
    Returns (posts, error): error is a human-readable English string (shown in
    the English week views) when the live read failed, else None."""
    out = []
    if not account_id:
        return out, "This page has no Zernio account id."
    if not api_key:
        return out, "This page has no zernio_api_key in the profiles table."
    cursor = None
    seen = set()
    try:
        while True:
            params = {"accountId": account_id, "status": status, "limit": 100, "view": "full", **filters}
            if cursor:
                params["cursor"] = cursor
            r = requests.get(
                "https://api.zernio.com/v1/posts",
                headers={"Authorization": f"Bearer {api_key}"},
                params=params,
                timeout=20,
            )
            if not r.ok:
                print(f"[list-posts] HTTP {r.status_code}")
                if r.status_code in (401, 403):
                    return out, f"Zernio denied access (HTTP {r.status_code}) — this page's key is invalid or expired."
                if r.status_code == 404:
                    return out, "This page was not found in Zernio (HTTP 404)."
                if r.status_code == 429:
                    return out, "Zernio is rate-limiting requests (HTTP 429); try again shortly."
                return out, f"Zernio returned an error (HTTP {r.status_code})."
            body = r.json()
            posts = body.get("posts") if isinstance(body, dict) else None
            if not isinstance(posts, list):
                return out, "Zernio sent an unexpected response."
            for p in posts:
                if not isinstance(p, dict):
                    continue
                post_type = "feed"
                published_utc = None
                platform_status = None
                for plat in p.get("platforms", []):
                    if not isinstance(plat, dict) or str(plat.get("accountId")) != str(account_id):
                        continue
                    published_utc = plat.get("publishedAt")
                    platform_status = plat.get("status")
                    psd = plat.get("platformSpecificData") or {}
                    if isinstance(psd, dict):
                        if psd.get("trialParams"):
                            post_type = "trial"
                        elif psd.get("contentType") == "reel":
                            post_type = "reel"
                        elif psd.get("contentType") == "story":
                            post_type = "story"
                media_url = None
                cover_url = None
                media = p.get("media") or p.get("mediaItems") or []
                if isinstance(media, list) and media and isinstance(media[0], dict):
                    m0 = media[0]
                    media_url = m0.get("url") or m0.get("thumbnailUrl") or m0.get("thumbnail")
                    # Prefer an explicit cover/thumbnail (so a video shows its cover, not a broken video link).
                    cover_url = (
                        m0.get("thumbnailUrl") or m0.get("thumbnail")
                        or m0.get("coverUrl") or m0.get("cover")
                    )
                # A post-level cover (e.g. Reel cover) overrides the media thumbnail.
                for plat in p.get("platforms", []):
                    if not isinstance(plat, dict):
                        continue
                    psd = plat.get("platformSpecificData") or {}
                    if isinstance(psd, dict):
                        cover_url = psd.get("coverUrl") or psd.get("thumbnailUrl") or cover_url
                if not cover_url and media_url:
                    # Fall back to the media itself if it's an image.
                    if any(media_url.lower().split("?")[0].endswith(ext)
                           for ext in (".jpg", ".jpeg", ".png", ".webp")):
                        cover_url = media_url
                out.append({
                    "zernio_id": str(p.get("_id") or p.get("id") or ""),
                    "caption": p.get("content") or "",
                    "scheduled_utc": p.get("scheduledFor"),
                    "published_utc": published_utc,
                    "platform_status": platform_status,
                    "post_type": post_type,
                    "media_url": media_url,
                    "cover_url": cover_url,
                    "account_id": str(account_id),
                })
            pagination = body.get("pagination") or {}
            cursor = pagination.get("nextCursor") if isinstance(pagination, dict) else None
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                break
            seen.add(cursor)
    except requests.Timeout:
        return out, "Zernio timed out; try again shortly."
    except requests.ConnectionError:
        return out, "Could not connect to Zernio; try again shortly."
    except Exception as e:
        print(f"[list-posts] error: {type(e).__name__}")
        return out, f"Unexpected error while reading from Zernio ({type(e).__name__})."
    return out, None


def get_scheduled_post_status(post_id, api_key):
    """Fetch a Zernio post's aggregate status and any platform error."""
    try:
        response = requests.get(
            f"https://api.zernio.com/v1/posts/{post_id}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        print(f"[schedule-status] HTTP {response.status_code}")
        if not response.ok:
            return None, f"HTTP {response.status_code}"
        body = response.json()
        post = body.get("post") if isinstance(body, dict) else None
        if not isinstance(post, dict):
            return None, "پاسخ وضعیت پست نامعتبر است."
        errors = [
            item.get("errorMessage")
            for item in post.get("platforms", [])
            if isinstance(item, dict) and item.get("errorMessage")
        ]
        return post.get("status"), "; ".join(errors) or None
    except (requests.RequestException, ValueError, TypeError) as error:
        print(f"[schedule-status] failed: {type(error).__name__}")
        return None, f"خطای بررسی وضعیت: {type(error).__name__}"
