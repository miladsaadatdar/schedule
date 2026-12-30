import logging
import mimetypes
import os
import re
import threading

import requests
import telebot
from telebot import types
from datetime import date, datetime, time, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()

from database import (
    cancel_post,
    get_user_post,
    get_user_posts,
    get_uploading_story_posts,
    save_post,
    update_post_fields,
    update_post_status,
)
from zernio import (
    ZernioScheduleOutcomeUnknown,
    get_zernio_accounts,
    find_scheduled_post,
    get_scheduled_post_status,
    schedule_post_on_zernio,
    update_scheduled_post,
    upload_media,
)
from caption_writer import (
    CaptionWriterError,
    delete_caption_template,
    generate_caption,
    get_caption_template,
    set_caption_template,
)
from schedule_settings import (
    DEFAULT_HOURS,
    ScheduleSettingsError,
    get_schedule_settings,
    toggle_hour,
    toggle_weekday,
)
from content_models import (
    ContentModelError,
    add_content_model,
    get_content_models,
    move_content_model,
    remove_content_model,
    rename_content_model,
)

from zernio import _shared_config

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

user_data = {}
user_data_lock = threading.RLock()
scheduling_lock = threading.Lock()
# Guards against a double-tapped / double-delivered "تایید" creating two posts.
_confirm_lock = threading.Lock()
_confirm_active = set()
media_feedback_timers = {}
template_setup_data = {}
content_model_setup_data = {}
post_edit_data = {}

def _parse_allowed(raw):
    ids = []
    for x in (raw or "").replace(";", ",").split(","):
        x = x.strip()
        if not x:
            continue
        try:
            ids.append(int(x))
        except ValueError:
            # ignore a stray non-numeric token instead of crashing the bot
            continue
    return ids

# read once at startup as the initial known-good list
ALLOWED_USERS = _parse_allowed(_shared_config("allowed_telegram_users", "ALLOWED_USERS"))
_allowed_cache = {"ids": ALLOWED_USERS, "ts": 0.0}


def get_allowed_users():
    """Live-read the allowlist from shared_config (Sources), cached ~30s.
    On any error, keep the last known-good list so nobody is locked out."""
    import time
    now = time.time()
    if now - _allowed_cache["ts"] < 30:
        return _allowed_cache["ids"]
    try:
        ids = _parse_allowed(_shared_config("allowed_telegram_users", "ALLOWED_USERS"))
        if ids:  # only replace when we actually got a non-empty list
            _allowed_cache["ids"] = ids
    except Exception:
        pass
    _allowed_cache["ts"] = now
    return _allowed_cache["ids"]

TEHRAN_OFFSET = timedelta(hours=3, minutes=30)

def tehran_now():
    return datetime.now(timezone.utc) + TEHRAN_OFFSET

FARSI_DAYS = {0: 'دوشنبه', 1: 'سه‌شنبه', 2: 'چهارشنبه',
              3: 'پنج‌شنبه', 4: 'جمعه', 5: 'شنبه', 6: 'یکشنبه'}


def check_access(message):
    allowed = get_allowed_users()
    if allowed and message.chat.id not in allowed:
        bot.send_message(message.chat.id, "⛔ شما دسترسی به این ربات ندارید.")
        return False
    return True


# ─── دستورات ───

def main_menu():
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📅 زمان‌بندی محتوا", callback_data="menu_schedule"))
    markup.add(types.InlineKeyboardButton("✍️ نمونه کپشن هر پیج", callback_data="menu_caption_templates"))
    markup.add(types.InlineKeyboardButton("🪪 امضا و اطلاعات تماس", callback_data="menu_signature"))
    markup.add(types.InlineKeyboardButton("⚙️ روزها و ساعت‌های انتشار", callback_data="menu_schedule_settings"))
    markup.add(types.InlineKeyboardButton("🎬 مدل‌های محتوای پیج‌ها", callback_data="menu_content_models"))
    markup.add(types.InlineKeyboardButton("🗓 برنامهٔ هفته", callback_data="menu_weekplan"))
    markup.add(
        types.InlineKeyboardButton("📊 وضعیت موجود", callback_data="menu_week_status"),
        types.InlineKeyboardButton("🗑 لغو پست", callback_data="menu_cancel")
    )
    return markup


@bot.message_handler(commands=['start', 'home', 'menu'])
def cmd_start(message):
    if not check_access(message):
        return
    clear_user_flow(message.chat.id)
    bot.send_message(message.chat.id, f"""سلام {message.from_user.first_name}!

من ربات زمان‌بندی محتوای اینستاگرام هستم.

📎 حتی می‌تونی فایل‌ها رو مستقیم برای من Forward کنی.
بعد از ارسال فایل‌ها و زدن /done، نوع محتوا (پست، استوری یا ترایال) رو انتخاب کن.""",
                     reply_markup=main_menu())


@bot.message_handler(commands=['status'])
def cmd_status(message):
    if not check_access(message):
        return
    from zernio import (
        SUPABASE_URL, SUPABASE_KEY, R2_STORAGE_CONFIGURED,
        R2_STORAGE_PARTIAL, ZERNIO_API_KEY, ZERNIO_API_KEYS,
        TELEGRAM_API_ID, TELEGRAM_API_HASH, BOT_VERSION,
    )
    lines = [f"نسخه: {BOT_VERSION}"]
    if R2_STORAGE_CONFIGURED:
        lines.append("ذخیره‌سازی رسانه: Cloudflare R2 ✅")
    elif R2_STORAGE_PARTIAL:
        lines.append("تنظیمات Cloudflare R2: ناقص ❌")
    elif ZERNIO_API_KEYS:
        lines.append("ذخیره‌سازی رسانه: فضای رسانه زرنیو ✅")
    else:
        lines.append("ذخیره‌سازی رسانه: Supabase")
        lines.append(f"SUPABASE_URL: {'✅' if SUPABASE_URL else '❌'}")
        lines.append(f"SUPABASE_KEY: {'✅' if SUPABASE_KEY else '❌'}")
    lines.append(f"ZERNIO_API_KEY: {'✅' if ZERNIO_API_KEY else '❌'}")
    lines.append(f"ZERNIO_API_KEY_2: {'✅' if len(ZERNIO_API_KEYS) > 1 else '❌'}")
    lines.append(f"TELEGRAM_TOKEN: {'✅' if TELEGRAM_TOKEN else '❌'}")
    lines.append(f"TELEGRAM_API_ID: {'✅' if TELEGRAM_API_ID else '❌'}")
    lines.append(f"TELEGRAM_API_HASH: {'✅' if TELEGRAM_API_HASH else '❌'}")
    try:
        from pyrogram import Client
        lines.append("pyrogram: ✅")
    except:
        lines.append("pyrogram: ❌")
    bot.send_message(message.chat.id, "🔧 وضعیت:\n\n" + "\n".join(lines))


@bot.message_handler(commands=['help'])
def cmd_help(message):
    bot.send_message(message.chat.id, """📱 راهنما:

1️⃣ عکس یا ویدیو بفرست (یا چند فایل برای اسلایدی)
2️⃣ /done بزن وقتی ارسال فایل‌ها تموم شد
3️⃣ نوع محتوا و پیج را انتخاب کن؛ کپشن را دستی بنویس یا با الگوی همان پیج تولید کن
4️⃣ تایید!

❓ اکانت جدید؟ از پنل مدیریت وصلش کن، ربات خودش نشون میده.""")


def start_collection(user_id):
    clear_user_flow(user_id)
    with user_data_lock:
        user_data[user_id] = {'files': []}
    bot.send_message(
        user_id,
        "📎 عکس یا ویدیو بفرست:\n\n💡 چند فایل پشت هم بفرست.\n"
        "وقتی ارسال فایل‌ها تموم شد /done بزن تا نوع محتوا رو انتخاب کنی."
    )


@bot.message_handler(commands=['schedule_post'])
def cmd_schedule(message):
    if not check_access(message):
        return
    start_collection(message.chat.id)


@bot.message_handler(commands=['caption_template'])
def cmd_caption_template(message):
    if not check_access(message):
        return
    show_template_account_picker(message.chat.id)


@bot.message_handler(commands=['content_models'])
def cmd_content_models(message):
    if not check_access(message):
        return
    show_content_model_account_picker(message.chat.id)


@bot.message_handler(commands=['cancel'])
def cmd_cancel_flow(message):
    if not check_access(message):
        return
    clear_user_flow(message.chat.id)
    bot.send_message(message.chat.id, "❌ فرایند فعلی لغو شد.", reply_markup=main_menu())


@bot.callback_query_handler(func=lambda c: c.data in (
    'menu_schedule', 'menu_feed', 'menu_story', 'menu_cancel',
    'menu_week_status', 'menu_list',  # menu_list: button on old, already-sent menus
    'menu_caption_templates', 'menu_schedule_settings', 'menu_content_models',
    'menu_home', 'menu_weekplan', 'menu_signature'
))
def cb_menu(call):
    user_id = call.message.chat.id
    try:
        if call.data in ('menu_schedule', 'menu_feed', 'menu_story'):
            bot.delete_message(user_id, call.message.message_id)
            start_collection(user_id)
        elif call.data in ('menu_week_status', 'menu_list'):
            bot.delete_message(user_id, call.message.message_id)
            show_week_status(user_id)
        elif call.data == 'menu_weekplan':
            bot.delete_message(user_id, call.message.message_id)
            show_week_plan(user_id)
        elif call.data == 'menu_caption_templates':
            bot.delete_message(user_id, call.message.message_id)
            show_template_account_picker(user_id)
        elif call.data == 'menu_signature':
            bot.delete_message(user_id, call.message.message_id)
            show_signature_account_picker(user_id)
        elif call.data == 'menu_schedule_settings':
            bot.delete_message(user_id, call.message.message_id)
            show_schedule_settings(user_id)
        elif call.data == 'menu_content_models':
            bot.delete_message(user_id, call.message.message_id)
            show_content_model_account_picker(user_id)
        elif call.data == 'menu_home':
            bot.delete_message(user_id, call.message.message_id)
            # Home = clean reset: drop any in-progress flow and pending text step.
            clear_user_flow(user_id)
            bot.send_message(user_id, "منوی اصلی:", reply_markup=main_menu())
        elif call.data == 'menu_cancel':
            bot.delete_message(user_id, call.message.message_id)
            cmd_cancel(call.message)
        bot.answer_callback_query(call.id)
    except Exception as e:
        print(f"[ERROR] cb_menu: {e}")
        bot.answer_callback_query(call.id, "خطا!", show_alert=True)


# ─── جمع‌آوری فایل‌ها ───

def _cancel_media_feedback_locked(user_id):
    pending = media_feedback_timers.pop(user_id, None)
    if pending:
        pending[1].cancel()


def clear_user_flow(user_id, expected_data=None):
    with user_data_lock:
        if expected_data is not None and user_data.get(user_id) is not expected_data:
            return
        _cancel_media_feedback_locked(user_id)
        user_data.pop(user_id, None)
        content_model_setup_data.pop(user_id, None)
        post_edit_data.pop(user_id, None)
        bot.clear_step_handler_by_chat_id(user_id)


def _flow_command(message):
    if not message.text:
        return None
    parts = message.text.strip().split(maxsplit=1)
    if not parts:
        return None
    command = parts[0].split("@", 1)[0]
    if command in ("/start", "/home", "/menu"):
        cmd_start(message)
    elif command == "/schedule_post":
        cmd_schedule(message)
    elif command == "/cancel":
        cmd_cancel_flow(message)
    else:
        return None
    return command


def _send_media_feedback(user_id, token):
    with user_data_lock:
        pending = media_feedback_timers.get(user_id)
        if not pending or pending[0] is not token:
            return
        media_feedback_timers.pop(user_id, None)
        data = user_data.get(user_id, {})
        if data.get('collection_complete'):
            return
        count = len(data.get('files', []))

    if count:
        bot.send_message(
            user_id,
            f"✅ {count} فایل دریافت شد.\n"
            "اگر فایل دیگری نداری، /done بزن تا نوع محتوا را انتخاب کنی."
        )


@bot.message_handler(content_types=['photo', 'video', 'document'])
def collect_media(message):
    if not check_access(message):
        return
    user_id = message.chat.id

    file_id = None
    media_type = "image"
    mime_type = None
    file_name = None

    if message.photo:
        file_id = message.photo[-1].file_id
        media_type = "image"
        mime_type = "image/jpeg"
    elif message.video:
        file_id = message.video.file_id
        media_type = "video"
        mime_type = getattr(message.video, "mime_type", None) or "video/mp4"
        file_name = getattr(message.video, "file_name", None)
    elif message.document:
        file_id = message.document.file_id
        mime_type = (message.document.mime_type or "").split(";", 1)[0].strip().lower()
        file_name = message.document.file_name or ""
        if not mime_type or mime_type == "application/octet-stream":
            mime_type = mimetypes.guess_type(file_name)[0] or ""
        if mime_type.startswith("video/"):
            media_type = "video"
        elif mime_type.startswith("image/"):
            media_type = "image"
        else:
            bot.send_message(user_id, "❌ نوع فایل پشتیبانی نمی‌شود؛ لطفاً عکس یا ویدیو ارسال کنید.")
            return

    if not file_id:
        return

    with user_data_lock:
        if user_id not in user_data or 'files' not in user_data[user_id]:
            user_data[user_id] = {'files': []}
        data = user_data[user_id]
        if data.get('collection_complete'):
            collection_complete = True
        else:
            collection_complete = False
            files = data['files']
            if any(item['message_id'] == message.message_id for item in files):
                return
            files.append({
                'file_id': file_id,
                'type': media_type,
                'mime_type': mime_type,
                'file_name': file_name,
                'message_id': message.message_id,
                'caption': (getattr(message, "caption", None) or "").strip(),
            })
            _cancel_media_feedback_locked(user_id)
            token = object()
            timer = threading.Timer(
                1.5, _send_media_feedback, args=(user_id, token)
            )
            timer.daemon = True
            media_feedback_timers[user_id] = (token, timer)
            timer.start()
    if collection_complete:
        bot.send_message(
            user_id,
            "دریافت فایل این محتوا تمام شده؛ برای مورد جدید از منوی زمان‌بندی محتوا شروع کن."
        )


def _report_error(user_id, step_label, exc, hint=None):
    """Send a clear, human-readable error instead of a generic one.

    Milad has no direct Zernio access, so the message must say plainly WHAT
    broke and WHETHER it's a network/Zernio problem or an internal bot bug.
    """
    name = type(exc).__name__
    print(f"[ERROR] {step_label}: {name}: {exc}")
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        detail = (
            "ارتباط با سرور (زرنیو/شبکه) برقرار نشد یا زمان‌بر شد. "
            "این مشکل از سمتِ اتصال است، نه از کارِ تو — چند لحظه بعد دوباره امتحان کن."
        )
    elif isinstance(exc, requests.HTTPError):
        detail = f"سرور زرنیو پاسخِ خطا داد: {exc}"
    elif isinstance(exc, KeyError):
        detail = "اطلاعاتِ این مرحله ناقص بود (احتمالاً فرایند از اول باید شروع شود)."
    else:
        detail = f"یک خطای داخلیِ ربات رخ داد ({name})."
    text = f"❌ مشکل در مرحلهٔ «{step_label}».\n{detail}"
    if hint:
        text += f"\n{hint}"
    try:
        bot.send_message(user_id, text, reply_markup=types.InlineKeyboardMarkup().add(
            *_nav_row()
        ))
    except Exception:
        pass


def _nav_row(back_cb=None):
    """A row with an optional ◀️ back button and a 🏠 home button."""
    row = []
    if back_cb:
        row.append(types.InlineKeyboardButton("◀️ عقب", callback_data=back_cb))
    row.append(types.InlineKeyboardButton("🏠 خانه", callback_data="menu_home"))
    return row


def _nav_markup(back_cb=None):
    """Inline keyboard with just the back/home row — for text-entry prompts so
    the user always has ◀️/🏠 within reach, at every step."""
    return types.InlineKeyboardMarkup().add(*_nav_row(back_cb))


def _done_markup(account_id=None):
    """Buttons shown after a post is scheduled: jump to this page's week plan,
    or go Home — so the user isn't left with a dead end."""
    m = types.InlineKeyboardMarkup()
    if account_id:
        m.add(types.InlineKeyboardButton(
            "🗓 برنامهٔ هفتهٔ این پیج", callback_data=f"wp_acc_{account_id}"))
    m.add(types.InlineKeyboardButton("🏠 خانه", callback_data="menu_home"))
    return m


def _fmt_mentions(mentions):
    """Render @usernames cleanly inside RTL Persian text. Each handle is wrapped
    in an LTR isolate so the @ stays on the left and the order isn't scrambled;
    one per line keeps it unambiguous."""
    return "\n".join(f"\u2066@{m}\u2069" for m in (mentions or []))


def _prompt_with_nav(user_id, text, back_cb=None):
    """Send a prompt that carries ◀️ back + 🏠 home, and return the message so
    the caller can register_next_step_handler on it."""
    return bot.send_message(user_id, text, reply_markup=_nav_markup(back_cb))


@bot.callback_query_handler(func=lambda c: c.data in (
    "nav_type", "nav_account", "nav_model", "nav_caption", "nav_day"
))
def cb_nav_back(call):
    user_id = call.message.chat.id
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    # A tap on a back button means the user left any pending text-entry step.
    try:
        bot.clear_step_handler_by_chat_id(user_id)
    except Exception:
        pass
    bot.answer_callback_query(call.id)
    if call.data == "nav_type":
        ask_content_type(user_id)
    elif call.data == "nav_account":
        show_account_picker(user_id)
    elif call.data == "nav_model":
        show_content_model_picker(user_id)
    elif call.data == "nav_caption":
        show_caption_mode_picker(user_id)
    elif call.data == "nav_day":
        show_publish_picker(user_id)


def ask_content_type(user_id):
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("📱 پست", callback_data="vtype_feed"),
        types.InlineKeyboardButton("📷 استوری", callback_data="vtype_story"),
        types.InlineKeyboardButton("⚡ ترایال", callback_data="vtype_trial")
    )
    markup.add(*_nav_row())
    bot.send_message(user_id, "نوع محتوا رو انتخاب کن:", reply_markup=markup)


@bot.message_handler(commands=['done'])
def cmd_done(message):
    user_id = message.chat.id
    with user_data_lock:
        _cancel_media_feedback_locked(user_id)
        data = user_data.get(user_id, {})
        files = data.get('files', [])

        if not files:
            file_count = 0
            should_prompt = False
            should_continue = False
        else:
            data['collection_complete'] = True
            file_count = len(files)
            should_prompt = not data.get('post_type') and not data.get('content_type_prompted')
            should_continue = bool(data.get('post_type'))
            if should_prompt:
                data['content_type_prompted'] = True

    if not file_count:
        bot.send_message(user_id, "هنوز فایلی نفرستادی! اول عکس یا ویدیو بفرست.")
    elif should_prompt:
        bot.send_message(user_id, f"✅ {file_count} فایل دریافت شد.")
        ask_content_type(user_id)
    elif should_continue:
        continue_after_type(user_id)
    else:
        bot.send_message(user_id, "نوع محتوا رو از دکمه‌های پیام قبلی انتخاب کن.")


@bot.callback_query_handler(func=lambda c: c.data.startswith('vtype_'))
def cb_video_type(call):
    try:
        user_id = call.message.chat.id
        vtype = call.data.replace('vtype_', '')
        if vtype not in ('feed', 'story', 'trial'):
            bot.answer_callback_query(call.id, "نوع محتوا نامعتبر است.", show_alert=True)
            return
        with user_data_lock:
            data = user_data.get(user_id, {})
            if not data.get('files') or not data.get('collection_complete'):
                error = "اول فایل بفرست و /done بزن."
            elif not data.get('content_type_prompted'):
                error = "برای انتخاب نوع محتوا /done بزن."
            elif data.get('post_type'):
                error = "نوع محتوا قبلاً انتخاب شده است."
            elif vtype == 'trial' and (
                len(data['files']) != 1 or data['files'][0]['type'] != 'video'
            ):
                error = "ترایال فقط با یک ویدیوی تکی قابل زمان‌بندی است."
            else:
                error = None
                data['post_type'] = vtype
        if error:
            bot.answer_callback_query(call.id, error, show_alert=True)
            return
        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(
            user_id,
            "✅ نوع محتوا انتخاب شد: " +
            {"story": "استوری", "trial": "ترایال", "feed": "پست"}[vtype]
        )
        bot.answer_callback_query(call.id)
        continue_after_type(user_id)
    except Exception as e:
        _report_error(call.message.chat.id, "انتخاب نوع محتوا", e)


def continue_after_type(user_id):
    data = user_data.get(user_id, {})
    files = data.get('files', [])
    if not files:
        return

    if data.get('post_type') == 'story':
        show_account_picker(user_id)
    else:
        show_cover_or_account(user_id)


def show_cover_or_account(user_id):
    files = user_data[user_id].get('files', [])
    has_video = any(f['type'] == 'video' for f in files)
    post_type = user_data[user_id].get('post_type', 'feed')

    # Trials have no cover at all, and stories don't use one either.
    if has_video and post_type not in ('story', 'trial'):
        msg = _prompt_with_nav(
            user_id,
            "📸 عکس کاور (thumbnail) اختیاری است؛ عکس بفرست یا /skip یا /done بزن:",
            "nav_type",
        )
        bot.register_next_step_handler(msg, step_cover)
    else:
        show_account_picker(user_id)


def step_cover(message):
    user_id = message.chat.id

    if _flow_command(message):
        return

    with user_data_lock:
        data = user_data.get(user_id)
        if not data or not data.get('files') or not data.get('post_type'):
            return
        if message.text and message.text.strip() in ("/skip", "/done"):
            data['cover_file_id'] = None
        elif message.photo:
            data['cover_file_id'] = message.photo[-1].file_id
        elif message.document and (message.document.mime_type or "").lower().startswith("image/"):
            # Cover sent as a file/document (uncompressed) — accept it too.
            data['cover_file_id'] = message.document.file_id
        else:
            msg = _prompt_with_nav(user_id, "عکس بفرست (به‌صورت عکس یا فایلِ تصویری) یا /skip یا /done بزن:", "nav_type")
            bot.register_next_step_handler(msg, step_cover)
            return

    bot.clear_step_handler_by_chat_id(user_id)
    show_account_picker(user_id)


# ─── انتخاب اکانت ───

def show_account_picker(user_id):
    accounts = get_zernio_accounts()
    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانتی متصل نیست!\nاز پنل مدیریت وصل کن.")
        return

    markup = types.InlineKeyboardMarkup()
    for acc in accounts:
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        acc_id = acc.get("_id", "")
        key_index = acc.get("_zernio_key_index", 0)
        markup.add(types.InlineKeyboardButton(
            f"📱 {name}", callback_data=f"acc_{key_index}_{acc_id}"
        ))

    markup.add(*_nav_row("nav_type"))
    bot.send_message(user_id, "کدوم پیج؟", reply_markup=markup)


def show_template_account_picker(user_id):
    accounts = get_zernio_accounts()
    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانتی متصل نیست!\nاز پنل مدیریت وصل کن.")
        return

    markup = types.InlineKeyboardMarkup()
    for acc in accounts:
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        acc_id = acc.get("_id", "")
        key_index = acc.get("_zernio_key_index", 0)
        markup.add(types.InlineKeyboardButton(
            f"📱 {name}", callback_data=f"templateacc_{key_index}_{acc_id}"
        ))
    bot.send_message(user_id, "نمونهٔ کپشن کدام پیج را می‌خواهی مدیریت کنی؟", reply_markup=markup)


signature_setup_data = {}


def show_signature_account_picker(user_id):
    accounts = get_zernio_accounts()
    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانتی متصل نیست!")
        return
    markup = types.InlineKeyboardMarkup()
    for acc in accounts:
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        acc_id = acc.get("_id", "")
        key_index = acc.get("_zernio_key_index", 0)
        markup.add(types.InlineKeyboardButton(
            f"📱 {name}", callback_data=f"sigacc_{key_index}_{acc_id}"
        ))
    bot.send_message(user_id, "امضا/اطلاعات تماسِ کدام پیج را تنظیم کنی؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('sigacc_'))
def cb_signature_account(call):
    try:
        user_id = call.message.chat.id
        _, key_index, account_id = call.data.split('_', 2)
        name = account_id
        current = ""
        try:
            from zernio import get_display_name_for_account, get_signature_for_account
            name = get_display_name_for_account(account_id) or account_id
            current = get_signature_for_account(account_id) or ""
        except Exception:
            pass
        signature_setup_data[user_id] = {
            "account_id": account_id, "key_index": int(key_index), "account_name": name,
        }
        bot.delete_message(user_id, call.message.message_id)
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(
            "✏️ " + ("تغییر امضا" if current else "ثبت امضا"), callback_data="sig_edit"
        ))
        if current:
            markup.add(types.InlineKeyboardButton("🗑 حذف امضا", callback_data="sig_delete"))
        markup.add(types.InlineKeyboardButton("↩️ منوی اصلی", callback_data="menu_home"))
        text = f"📱 {name}\n\n"
        text += f"امضای فعلی:\n{current}" if current else "برای این پیج هنوز امضا/اطلاعات تماسی ثبت نشده."
        bot.send_message(user_id, text, reply_markup=markup)
        bot.answer_callback_query(call.id)
    except Exception as error:
        print(f"[ERROR] cb_signature_account: {error}")
        bot.answer_callback_query(call.id, "خطا!", show_alert=True)


@bot.callback_query_handler(func=lambda c: c.data == "sig_edit")
def cb_signature_edit(call):
    user_id = call.message.chat.id
    acc = signature_setup_data.get(user_id)
    if not acc:
        bot.answer_callback_query(call.id, "انتخاب پیج منقضی شده است.", show_alert=True)
        return
    bot.delete_message(user_id, call.message.message_id)
    message = bot.send_message(
        user_id,
        "امضا/اطلاعات تماسِ این پیج را دقیقاً همان‌طور که می‌خواهی ته هر کپشن بیاید بفرست "
        "(چند خط، با ایموجی، شماره، آدرس، لینک...).\n"
        "همین متن عیناً و بدون تغییر اضافه می‌شود.\nبرای لغو /cancel بزن.",
    )
    bot.register_next_step_handler(message, step_signature)


def step_signature(message):
    user_id = message.chat.id
    acc = signature_setup_data.get(user_id)
    if not acc:
        return
    text = (message.text or "").strip()
    if text == "/cancel":
        bot.send_message(user_id, "لغو شد.", reply_markup=main_menu())
        return
    if not text:
        msg = bot.send_message(user_id, "متن خالی بود. دوباره بفرست یا /cancel بزن.")
        bot.register_next_step_handler(msg, step_signature)
        return
    from zernio import set_signature_for_account
    if set_signature_for_account(acc["account_id"], text):
        bot.send_message(
            user_id,
            f"✅ امضای «{acc['account_name']}» ذخیره شد و از این پس ته هر کپشن می‌آید.",
            reply_markup=main_menu(),
        )
    else:
        bot.send_message(
            user_id,
            "❌ ذخیره نشد. مطمئن شو این پیج در جدول profiles ثبت است.",
            reply_markup=main_menu(),
        )


@bot.callback_query_handler(func=lambda c: c.data == "sig_delete")
def cb_signature_delete(call):
    user_id = call.message.chat.id
    acc = signature_setup_data.get(user_id)
    if not acc:
        bot.answer_callback_query(call.id, "انتخاب پیج منقضی شده است.", show_alert=True)
        return
    from zernio import set_signature_for_account
    set_signature_for_account(acc["account_id"], "")
    bot.answer_callback_query(call.id, "حذف شد")
    bot.delete_message(user_id, call.message.message_id)
    bot.send_message(user_id, "🗑 امضا حذف شد.", reply_markup=main_menu())


def _show_template_editor(user_id, account_id, key_index, account_name):
    template_setup_data[user_id] = {
        "account_id": account_id,
        "key_index": key_index,
        "account_name": account_name,
    }
    try:
        template = get_caption_template(user_id, account_id, key_index)
    except CaptionWriterError as error:
        bot.send_message(user_id, f"❌ {error}")
        return

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "✏️ " + ("ثبت یا تغییر الگو" if template else "ثبت الگو"),
        callback_data=f"template_edit_{key_index}_{account_id}",
    ))
    if template:
        markup.add(types.InlineKeyboardButton(
            "🗑 حذف الگو", callback_data=f"template_delete_{key_index}_{account_id}"
        ))
    text = f"📱 {account_name}\n"
    text += f"\nنمونهٔ ذخیره‌شده:\n{template}" if template else "\nبرای این پیج هنوز نمونهٔ کپشنی ذخیره نشده."
    bot.send_message(user_id, text, reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('templateacc_'))
def cb_template_account(call):
    try:
        user_id = call.message.chat.id
        _, key_index, account_id = call.data.split('_', 2)
        account_name = account_id
        if call.message.reply_markup:
            for row in call.message.reply_markup.keyboard:
                for button in row:
                    if button.callback_data == call.data:
                        account_name = button.text
        bot.delete_message(user_id, call.message.message_id)
        _show_template_editor(user_id, account_id, int(key_index), account_name)
        bot.answer_callback_query(call.id)
    except Exception as error:
        print(f"[ERROR] cb_template_account: {error}")
        bot.answer_callback_query(call.id, "خطا!", show_alert=True)


@bot.callback_query_handler(func=lambda c: c.data.startswith("template_edit_"))
def cb_template_edit(call):
    user_id = call.message.chat.id
    account = template_setup_data.get(user_id)
    try:
        _, _, key_index, account_id = call.data.split("_", 3)
        key_index = int(key_index)
    except (ValueError, TypeError):
        account = None
    if not account or account["account_id"] != account_id or account["key_index"] != key_index:
        bot.answer_callback_query(call.id, "انتخاب پیج منقضی شده است.", show_alert=True)
        return
    bot.delete_message(user_id, call.message.message_id)
    message = bot.send_message(
        user_id,
        "یک نمونه از کپشن‌های قبلی این پیج را که دوست داری شبیه آن بنویسم بفرست.\n"
        "من از لحن و سبک همین متن الگو می‌گیرم و برای موضوع‌های جدید، کپشن تازه و خلاقانه می‌نویسم؛ "
        "لازم نیست روش نوشتن را توضیح بدهی.\n"
        "برای لغو /cancel بزن.",
    )
    bot.register_next_step_handler(
        message,
        step_caption_template,
        account["account_id"],
        account["key_index"],
        account["account_name"],
    )
    bot.answer_callback_query(call.id)


def step_caption_template(message, account_id, key_index, account_name):
    user_id = message.chat.id
    if message.text and message.text.strip() == "/cancel":
        template_setup_data.pop(user_id, None)
        bot.send_message(user_id, "تنظیم الگو لغو شد.", reply_markup=main_menu())
        return
    template = (message.text or "").strip()
    if not template:
        prompt = bot.send_message(user_id, "متن الگو را به‌صورت پیام متنی بفرست:")
        bot.register_next_step_handler(
            prompt, step_caption_template, account_id, key_index, account_name
        )
        return
    try:
        set_caption_template(user_id, account_id, key_index, template)
    except CaptionWriterError as error:
        bot.send_message(user_id, f"❌ {error}")
        prompt = bot.send_message(user_id, "متن الگو را دوباره بفرست یا /cancel بزن:")
        bot.register_next_step_handler(
            prompt, step_caption_template, account_id, key_index, account_name
        )
        return
    template_setup_data.pop(user_id, None)
    bot.send_message(user_id, f"✅ نمونهٔ کپشن برای {account_name} ذخیره شد.")
    data = user_data.get(user_id, {})
    if (
        data.get("awaiting_caption_template")
        and data.get("account_id") == account_id
        and data.get("account_key_index") == key_index
    ):
        data.pop("awaiting_caption_template", None)
        _ask_caption_topic(user_id)
    else:
        bot.send_message(user_id, "برای مدیریت نمونهٔ کپشن پیج دیگری از منو استفاده کن.",
                         reply_markup=main_menu())


@bot.callback_query_handler(func=lambda c: c.data.startswith("template_delete_"))
def cb_template_delete(call):
    user_id = call.message.chat.id
    account = template_setup_data.get(user_id)
    try:
        _, _, key_index, account_id = call.data.split("_", 3)
        key_index = int(key_index)
    except (ValueError, TypeError):
        account = None
    if not account or account["account_id"] != account_id or account["key_index"] != key_index:
        bot.answer_callback_query(call.id, "انتخاب پیج منقضی شده است.", show_alert=True)
        return
    try:
        delete_caption_template(
            user_id, account_id, key_index
        )
    except CaptionWriterError as error:
        bot.send_message(user_id, f"❌ {error}")
        bot.answer_callback_query(call.id)
        return
    template_setup_data.pop(user_id, None)
    bot.delete_message(user_id, call.message.message_id)
    bot.send_message(user_id, "✅ نمونهٔ کپشن این پیج حذف شد.", reply_markup=main_menu())
    bot.answer_callback_query(call.id)


def show_content_model_account_picker(user_id):
    accounts = get_zernio_accounts()
    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانتی متصل نیست؛ اول پیج را به زرنیو وصل کن.")
        return
    markup = types.InlineKeyboardMarkup()
    for account in accounts:
        name = account.get("name") or account.get("username") or account.get("_id", "?")
        key_index = account.get("_zernio_key_index", 0)
        account_id = account.get("_id", "")
        markup.add(types.InlineKeyboardButton(
            f"📱 {name}",
            callback_data=f"modelacc_{key_index}_{account_id}",
        ))
    bot.send_message(user_id, "مدل‌های محتوای کدام پیج را می‌خواهی مدیریت کنی؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith("modelacc_"))
def cb_content_model_account(call):
    try:
        user_id = call.message.chat.id
        _, key_index, account_id = call.data.split("_", 2)
        key_index = int(key_index)
        account_name = account_id
        if call.message.reply_markup:
            for row in call.message.reply_markup.keyboard:
                for button in row:
                    if button.callback_data == call.data:
                        account_name = button.text[2:]
        content_model_setup_data[user_id] = {
            "account_id": account_id,
            "key_index": key_index,
            "account_name": account_name,
        }
        bot.delete_message(user_id, call.message.message_id)
        _show_content_model_editor(user_id)
        bot.answer_callback_query(call.id)
    except (ValueError, ContentModelError) as error:
        print(f"[ERROR] cb_content_model_account: {error}")
        bot.answer_callback_query(call.id, "پیج انتخاب‌شده معتبر نیست.", show_alert=True)


def _show_content_model_editor(user_id):
    account = content_model_setup_data.get(user_id)
    if not account:
        bot.send_message(user_id, "این تنظیمات منقضی شده؛ از منوی اصلی دوباره بازش کن.")
        return
    try:
        models = get_content_models(user_id, account["account_id"])
    except ContentModelError as error:
        bot.send_message(user_id, f"❌ {error}")
        return

    markup = types.InlineKeyboardMarkup()
    for index, name in enumerate(models):
        controls = [
            types.InlineKeyboardButton(
                f"{index + 1}. {name}", callback_data=f"model_info_{index}"
            ),
        ]
        if index:
            controls.append(types.InlineKeyboardButton("⬆️", callback_data=f"model_move_{index}_-1"))
        if index < len(models) - 1:
            controls.append(types.InlineKeyboardButton("⬇️", callback_data=f"model_move_{index}_1"))
        markup.add(*controls)
        markup.add(
            types.InlineKeyboardButton("✏️ تغییر نام", callback_data=f"model_rename_{index}"),
            types.InlineKeyboardButton("🗑 حذف", callback_data=f"model_delete_{index}"),
        )
    markup.add(types.InlineKeyboardButton("➕ افزودن مدل محتوا", callback_data="model_add"))
    markup.add(types.InlineKeyboardButton("↩️ منوی اصلی", callback_data="menu_home"))
    names = "\n".join(f"{i + 1}. {name}" for i, name in enumerate(models))
    description = names or "هنوز مدلی برای این پیج ثبت نشده."
    bot.send_message(
        user_id,
        f"🎬 مدل‌های محتوای «{account['account_name']}»\n\n"
        f"{description}\n\nترتیب فهرست، ترتیب چرخش انتشار است. "
        "برای هر پست بعدی مدل مورد انتظار به‌صورت خودکار پیشنهاد می‌شود.",
        reply_markup=markup,
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("model_"))
def cb_content_model_action(call):
    user_id = call.message.chat.id
    account = content_model_setup_data.get(user_id)
    if not account:
        bot.answer_callback_query(call.id, "تنظیمات منقضی شده است.", show_alert=True)
        return

    try:
        parts = call.data.split("_")
        action = parts[1]
        if action == "add":
            _ask_content_model_name(user_id, None)
            bot.delete_message(user_id, call.message.message_id)
        elif action in ("rename", "delete"):
            index = int(parts[2])
            models = get_content_models(user_id, account["account_id"])
            if not 0 <= index < len(models):
                raise ContentModelError("مدل محتوا پیدا نشد؛ منو را دوباره باز کن.")
            if action == "rename":
                _ask_content_model_name(user_id, index)
                bot.delete_message(user_id, call.message.message_id)
            else:
                remove_content_model(user_id, account["account_id"], index)
                bot.delete_message(user_id, call.message.message_id)
                _show_content_model_editor(user_id)
        elif action == "move":
            index, direction = int(parts[2]), int(parts[3])
            move_content_model(user_id, account["account_id"], index, direction)
            bot.delete_message(user_id, call.message.message_id)
            _show_content_model_editor(user_id)
        elif action == "info":
            bot.answer_callback_query(call.id, "ترتیب فهرست، ترتیب چرخش انتشار است.")
            return
        bot.answer_callback_query(call.id)
    except (ValueError, ContentModelError) as error:
        bot.answer_callback_query(call.id, str(error), show_alert=True)


def _ask_content_model_name(user_id, index):
    account = content_model_setup_data[user_id]
    content_model_setup_data[user_id]["editing_index"] = index
    message = bot.send_message(
        user_id,
        "نام کوتاه مدل محتوا را بفرست؛ مثلاً «ریلز آموزشی» یا «رضایت مراجع».\n"
        "ترتیب فهرست، ترتیب انتشار است. برای لغو /cancel بزن.",
    )
    bot.register_next_step_handler(message, step_content_model_name)


def step_content_model_name(message):
    user_id = message.chat.id
    if message.text and message.text.strip() == "/cancel":
        content_model_setup_data.pop(user_id, None)
        bot.send_message(user_id, "مدیریت مدل محتوا لغو شد.", reply_markup=main_menu())
        return
    account = content_model_setup_data.get(user_id)
    if not account:
        bot.send_message(user_id, "تنظیمات منقضی شده؛ دوباره از منوی اصلی شروع کن.")
        return
    name = (message.text or "").strip()
    index = account.get("editing_index")
    try:
        if index is None:
            add_content_model(user_id, account["account_id"], name)
        else:
            rename_content_model(user_id, account["account_id"], index, name)
        content_model_setup_data[user_id].pop("editing_index", None)
        _show_content_model_editor(user_id)
    except ContentModelError as error:
        prompt = bot.send_message(user_id, f"❌ {error}\nنام دیگری بفرست یا /cancel بزن.")
        bot.register_next_step_handler(prompt, step_content_model_name)


def _preupload_sig(api_key, files, cover_file_id):
    # Order-independent: publish re-sorts files by message_id, so match on the
    # sorted set of file_ids, not their current order.
    ids = tuple(sorted(f.get("file_id") for f in (files or [])))
    return (api_key, ids, cover_file_id)


def _preupload_worker(user_id, state):
    """Upload the media (and cover) to storage in the background, so by the time
    the user confirms, the slow part (download from Telegram + upload) is done.
    Writes results into `state`, which stays referenced from user_data as long
    as the user hasn't changed account/files."""
    def _still_current():
        return (user_data.get(user_id) or {}).get("preupload") is state

    try:
        media_items = []
        for index, item in enumerate(state["files"], start=1):
            if not _still_current():
                return
            url, error = upload_media(
                bot,
                item["file_id"],
                item.get("type", "image"),
                mime_type=item.get("mime_type"),
                file_name=item.get("file_name"),
                api_key=state["api_key"],
            )
            if not url:
                state["status"] = "failed"
                state["error"] = f"آپلود فایل {index}: {error}"
                return
            media_items.append({"type": item.get("type", "image"), "url": url})
        cover_url = None
        if state.get("cover_file_id") and _still_current():
            url, error = upload_media(
                bot, state["cover_file_id"], "image", api_key=state["api_key"],
            )
            if not url:
                # A cover failure is not fatal; publishing can still retry it.
                state["cover_error"] = error
            else:
                cover_url = url
        state["media_items"] = media_items
        state["cover_url"] = cover_url
        state["status"] = "done"
    except Exception as e:
        print(f"[preupload] worker failed: {type(e).__name__}")
        state["status"] = "failed"
        state["error"] = f"خطای آپلودِ پس‌زمینه ({type(e).__name__})"
    finally:
        state["event"].set()


def _start_preupload(user_id):
    """Kick off background media upload the moment the destination page is known.
    Runs for trials and normal posts alike. Safe to call repeatedly: a fresh
    account/file set replaces any earlier pre-upload."""
    with user_data_lock:
        data = user_data.get(user_id)
        if not data:
            return
        # Upload in the same order publish uses (sorted by message_id), so the
        # pre-uploaded media_items line up with the final post.
        files = sorted(
            (dict(f) for f in (data.get("files") or [])),
            key=lambda f: f.get("message_id", 0),
        )
        if not files:
            return
        api_key = data.get("zernio_api_key")
        if not api_key:
            return
        cover_file_id = data.get("cover_file_id")
        sig = _preupload_sig(api_key, files, cover_file_id)
        existing = data.get("preupload")
        if existing and existing.get("sig") == sig and existing.get("status") in ("running", "done"):
            return  # already uploading / uploaded this exact set
        state = {
            "sig": sig,
            "status": "running",
            "files": files,
            "cover_file_id": cover_file_id,
            "api_key": api_key,
            "media_items": None,
            "cover_url": None,
            "error": None,
            "event": threading.Event(),
        }
        data["preupload"] = state
    threading.Thread(
        target=_preupload_worker, args=(user_id, state),
        daemon=True, name=f"preupload-{user_id}",
    ).start()


def _take_preupload(data, timeout=0):
    """Return (media_items, cover_url) if a finished pre-upload matches the
    current files/cover/key, else (None, None). Optionally wait up to `timeout`
    seconds for an in-flight pre-upload to finish."""
    state = data.get("preupload")
    if not state:
        return None, None
    sig = _preupload_sig(
        data.get("zernio_api_key"), data.get("files"), data.get("cover_file_id")
    )
    if state.get("sig") != sig:
        return None, None
    if state.get("status") == "running" and timeout:
        state["event"].wait(timeout)
    if state.get("status") != "done":
        return None, None
    return state.get("media_items"), state.get("cover_url")


@bot.callback_query_handler(func=lambda c: c.data.startswith('acc_'))
def cb_account(call):
    user_id = call.message.chat.id
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    if user_id not in user_data:
        bot.send_message(user_id, "این فرایند منقضی شده؛ لطفاً از /start دوباره شروع کن.")
        return
    try:
        _, key_index, acc_id = call.data.split('_', 2)
        key_index = int(key_index)
        from zernio import get_api_key_for_account
        # Model A: the key is read straight from this account's own profile.
        api_key = get_api_key_for_account(acc_id)
        if not api_key:
            bot.send_message(
                user_id,
                "❌ این اکانت توی جدول profiles کلیدِ معتبر نداره.\n"
                "فیلدِ zernio_api_key رو برای همین اکانت پر کن و دوباره امتحان کن.",
            )
            return
        user_data[user_id]['account_id'] = acc_id
        user_data[user_id]['account_key_index'] = key_index
        user_data[user_id]['zernio_api_key'] = api_key
        try:
            from zernio import get_timezone_for_account
            user_data[user_id]['account_timezone'] = get_timezone_for_account(acc_id)
        except Exception:
            user_data[user_id]['account_timezone'] = None
        # Clean page name (no زرنیو/platform clutter, no emoji prefix).
        try:
            from zernio import get_display_name_for_account
            acc_name = get_display_name_for_account(acc_id) or acc_id
        except Exception:
            acc_name = acc_id
        user_data[user_id]['account_name'] = acc_name
        # The destination page is now known → start uploading media in the
        # background immediately, so confirming later is near-instant.
        _start_preupload(user_id)
        try:
            bot.delete_message(user_id, call.message.message_id)
        except Exception:
            pass  # old/already-deleted message — harmless
        if user_data[user_id].get('post_type') == 'story':
            user_data[user_id]['caption'] = ''
            show_publish_picker(user_id)
        else:
            show_content_model_picker(user_id)
    except Exception as e:
        _report_error(call.message.chat.id, "انتخاب پیج", e)


def show_content_model_picker(user_id):
    data = user_data.get(user_id, {})
    try:
        models = get_content_models(user_id, data["account_id"])
    except (ContentModelError, KeyError) as error:
        bot.send_message(user_id, f"❌ {error}")
        return
    if not models:
        show_caption_mode_picker(user_id)
        return

    expected = get_expected_content_model(user_id, data["account_id"], models)
    if len(models) == 1:
        data["content_model"] = expected
        show_caption_mode_picker(user_id)
        return

    markup = types.InlineKeyboardMarkup()
    for model in models:
        label = f"✅ بعدی: {model}" if model == expected else model
        markup.add(types.InlineKeyboardButton(
            label, callback_data=f"modelpick_{models.index(model)}"))
    markup.add(*_nav_row("nav_account"))
    bot.send_message(
        user_id,
        f"🎬 مدل بعدی این پیج باید «{expected}» باشد تا ترتیب حفظ شود. انتخابش کن:",
        reply_markup=markup,
    )


def get_expected_content_model(user_id, account_id, models, posts=None):
    if not models:
        return None
    posts = get_user_posts(user_id) if posts is None else posts
    data = user_data.get(user_id, {})
    account_name = data.get("account_name")
    scheduled_models = []
    for post in posts:
        post_account_id = post.get("account_id")
        if post_account_id:
            if str(post_account_id) != str(account_id):
                continue
        elif post.get("account") != account_name:
            continue
        model = post.get("content_model")
        if model in models:
            scheduled_models.append((
                str(post.get("schedule_iso") or post.get("schedule_time") or ""),
                str(post.get("created_at") or ""),
                models.index(model),
            ))
    if not scheduled_models:
        return models[0]
    scheduled_models.sort()
    next_index = (scheduled_models[-1][2] + 1) % len(models)
    return models[next_index]


@bot.callback_query_handler(func=lambda c: c.data.startswith("modelpick_"))
def cb_content_model_pick(call):
    user_id = call.message.chat.id
    data = user_data.get(user_id, {})
    try:
        index = int(call.data.rsplit("_", 1)[1])
        models = get_content_models(user_id, data["account_id"])
        if not 0 <= index < len(models):
            raise ContentModelError("مدل انتخاب‌شده پیدا نشد.")
        expected = get_expected_content_model(user_id, data["account_id"], models)
        selected = models[index]
        if selected != expected:
            bot.answer_callback_query(
                call.id, f"برای حفظ ترتیب، مدل بعدی «{expected}» است.", show_alert=True
            )
            return
        data["content_model"] = selected
        bot.delete_message(user_id, call.message.message_id)
        bot.answer_callback_query(call.id)
        show_caption_mode_picker(user_id)
    except (KeyError, ValueError, ContentModelError) as error:
        bot.answer_callback_query(call.id, str(error), show_alert=True)


def show_caption_mode_picker(user_id):
    with user_data_lock:
        data = user_data.get(user_id)
        if data and not data.get("caption_approved"):
            data["caption_stage"] = "choosing_mode"
    files = (user_data.get(user_id) or {}).get("files", [])
    has_video = any(f.get("type") == "video" for f in files)
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "✨ تولید کپشن بر اساس موضوع", callback_data="caption_auto"
    ))
    if has_video:
        markup.add(types.InlineKeyboardButton(
            "🎙 بر اساس خودِ ویدیو (از روی صدا)", callback_data="caption_from_video"
        ))
    markup.add(types.InlineKeyboardButton(
        "✍️ نوشتن کپشن دستی", callback_data="caption_manual"
    ))
    markup.add(*_nav_row("nav_account"))
    bot.send_message(user_id, "برای کپشن چه‌کار کنیم؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data == "caption_from_video")
def cb_caption_from_video(call):
    user_id = call.message.chat.id
    video = None
    ok = False
    with user_data_lock:
        data = user_data.get(user_id)
        if (
            data and data.get("account_id") and not data.get("caption_approved")
            and data.get("caption_stage") in (None, "choosing_mode", "generation_failed")
        ):
            video = next((f for f in data.get("files", []) if f.get("type") == "video"), None)
            if video:
                data["caption_stage"] = "choosing_topic"
                ok = True
    if not ok:
        bot.answer_callback_query(call.id, "این گزینه الان فعال نیست.", show_alert=True)
        return
    bot.answer_callback_query(call.id)
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(user_id, "🎙 دارم متنِ ویدیو را استخراج می‌کنم... چند لحظه صبر کن.")
    threading.Thread(target=_caption_from_video_worker, args=(user_id, video), daemon=True).start()


def _caption_from_video_worker(user_id, video):
    try:
        with user_data_lock:
            data = user_data.get(user_id) or {}
            api_key = data.get("zernio_api_key")
        url, err = upload_media(
            bot, video["file_id"], media_type="video",
            mime_type=video.get("mime_type"), file_name=video.get("file_name"),
            api_key=api_key,
        )
        if not url:
            bot.send_message(user_id, f"❌ آپلودِ ویدیو برای استخراجِ متن نشد: {err}")
            _ask_caption_topic(user_id)
            return
        from transcriber import transcribe_url
        text = transcribe_url(url)
        if not text or len(text.strip()) < 5:
            bot.send_message(
                user_id,
                "⚠️ متنی از ویدیو استخراج نشد (شاید صدا ندارد یا گفتار واضح نیست). "
                "موضوع را دستی بده:",
            )
            _ask_caption_topic(user_id)
            return
        bot.send_message(user_id, "✅ متنِ ویدیو استخراج شد؛ دارم کپشن می‌نویسم...")
        _generate_caption_from_topic(user_id, text)
    except Exception as e:
        print(f"[caption-from-video] error: {e}")
        bot.send_message(user_id, "❌ خطا در استخراجِ متنِ ویدیو. موضوع را دستی بده:")
        try:
            _ask_caption_topic(user_id)
        except Exception:
            pass


@bot.callback_query_handler(func=lambda c: c.data in ("caption_auto", "caption_manual"))
def cb_caption_mode(call):
    user_id = call.message.chat.id
    failure = None
    with user_data_lock:
        data = user_data.get(user_id)
        if not data or not data.get("account_id"):
            failure = "فرایند زمان‌بندی پیدا نشد."
        else:
            stage = data.get("caption_stage")
        if not failure and (
            data.get("caption_approved")
            or stage not in (None, "choosing_mode", "generation_failed")
        ):
            failure = "این مرحله کپشن تمام شده یا منقضی شده است."
        elif not failure and call.data == "caption_manual":
            data["caption_stage"] = "manual"
        elif not failure and stage == "generation_failed":
            failure = "این گزینه دیگر فعال نیست؛ از پیام آخر استفاده کن."
        elif not failure:
            data["caption_stage"] = "choosing_topic"
    if failure:
        bot.answer_callback_query(call.id, failure, show_alert=True)
        return
    bot.delete_message(user_id, call.message.message_id)
    if call.data == "caption_manual":
        message = _prompt_with_nav(user_id, "📝 کپشن بنویس:", "nav_caption")
        bot.register_next_step_handler(message, step_caption)
    else:
        try:
            template = get_caption_template(
                user_id, data["account_id"], data["account_key_index"]
            )
        except CaptionWriterError as error:
            with user_data_lock:
                if user_data.get(user_id) is data and not data.get("caption_approved"):
                    data["caption_stage"] = "generation_failed"
            bot.send_message(user_id, f"❌ {error}")
            bot.answer_callback_query(call.id)
            return
        if not template:
            with user_data_lock:
                if user_data.get(user_id) is data and not data.get("caption_approved"):
                    data["awaiting_caption_template"] = True
                    data["caption_stage"] = "awaiting_template"
            _show_template_editor(
                user_id,
                data["account_id"],
                data["account_key_index"],
                data.get("account_name", data["account_id"]),
            )
            bot.send_message(user_id, "اول برای این پیج یک الگو ثبت کن؛ بعد موضوع ویدیو را می‌پرسم.")
        else:
            _ask_caption_topic(user_id)
    bot.answer_callback_query(call.id)


def _ask_caption_topic(user_id):
    with user_data_lock:
        data = user_data.get(user_id, {})
        if data.get("caption_approved"):
            return
        data["caption_stage"] = "awaiting_topic"
    topic = _get_video_caption_topic(data.get("files", []))
    if topic:
        _generate_caption_from_topic(user_id, topic)
        return
    message = _prompt_with_nav(
        user_id,
        "موضوع ویدیو یا پست را در چند خط توضیح بده تا بر اساس الگوی همین پیج کپشن پیشنهاد کنم:",
        "nav_caption",
    )
    bot.register_next_step_handler(message, step_caption_topic)


def step_caption_topic(message):
    user_id = message.chat.id
    if _flow_command(message):
        return
    topic = (message.text or "").strip()
    parts = topic.split(maxsplit=1)
    if parts and parts[0].split("@", 1)[0] == "/done":
        _ask_caption_topic(user_id)
        return
    if not topic:
        _ask_caption_topic(user_id)
        return
    with user_data_lock:
        data = user_data.get(user_id)
        if not data or not data.get("account_id"):
            failure = "فرایند زمان‌بندی منقضی شده است؛ دوباره شروع کن."
        elif data.get("caption_approved"):
            failure = "کپشن تأییدشده تغییر نمی‌کند."
        else:
            failure = None
    if failure:
        bot.send_message(user_id, failure)
        return
    _generate_caption_from_topic(user_id, topic)


def _get_video_caption_topic(files):
    # Use the caption sent alongside ANY file (photo, video, document) as the
    # topic for caption generation, so a one-line description with the file is
    # picked up automatically instead of asking for the topic again.
    topics = []
    seen = set()
    for item in sorted(files, key=lambda media: media.get("message_id", 0)):
        topic = (item.get("caption") or "").strip()
        if topic and topic not in seen:
            topics.append(topic)
            seen.add(topic)
    return "\n".join(topics)


def _account_signature(account_id):
    try:
        from zernio import get_signature_for_account
        return (get_signature_for_account(account_id) or "").strip()
    except Exception:
        return ""


def _with_signature(account_id, body):
    """Append the page's saved signature (name/contact) verbatim after the AI
    body, so contact details are always exact and never fabricated."""
    sig = _account_signature(account_id)
    body = (body or "").rstrip()
    if sig and sig not in body:
        return f"{body}\n\n{sig}"
    return body


def _strip_signature(account_id, text):
    sig = _account_signature(account_id)
    if sig and text:
        return text.replace(sig, "").rstrip()
    return text


def _generate_caption_from_topic(user_id, topic):
    unavailable = False
    with user_data_lock:
        data = user_data.get(user_id)
        if not data or not data.get("account_id"):
            unavailable = True
        elif data.get("caption_approved") or data.get("caption_stage") in (
            "manual", "refining", "preview", "approved"
        ):
            return
        else:
            generation_id = data.get("_caption_generation_id", 0) + 1
            data["_caption_generation_id"] = generation_id
            data["caption_stage"] = "generating"
            account_id = data["account_id"]
            key_index = data["account_key_index"]
    if unavailable:
        bot.send_message(user_id, "فرایند زمان‌بندی منقضی شده است؛ دوباره شروع کن.")
        return
    try:
        template = get_caption_template(user_id, account_id, key_index)
        caption = _with_signature(account_id, generate_caption(topic, template))
    except CaptionWriterError as error:
        with user_data_lock:
            active = (
                user_data.get(user_id) is data
                and data.get("_caption_generation_id") == generation_id
                and data.get("caption_stage") == "generating"
                and not data.get("caption_approved")
            )
            if active:
                data["caption_stage"] = "generation_failed"
        if not active:
            return
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(
            "🔄 تلاش دوباره", callback_data="caption_regenerate"
        ))
        markup.add(types.InlineKeyboardButton(
            "✍️ نوشتن کپشن دستی", callback_data="caption_manual"
        ))
        bot.send_message(user_id, f"❌ {error}", reply_markup=markup)
        return
    with user_data_lock:
        if (
            user_data.get(user_id) is not data
            or data.get("_caption_generation_id") != generation_id
            or data.get("caption_stage") != "generating"
            or data.get("caption_approved")
        ):
            return
        data["caption"] = caption
        data["caption_topic"] = topic
        data["caption_stage"] = "preview"
    _show_caption_preview(user_id, caption)


def _show_caption_preview(user_id, caption):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "✅ استفاده از این کپشن", callback_data="caption_accept"
    ))
    markup.add(types.InlineKeyboardButton(
        "💬 اصلاح با توضیح", callback_data="caption_refine"
    ))
    markup.add(types.InlineKeyboardButton(
        "✏️ ویرایش دستی", callback_data="caption_edit_generated"
    ))
    markup.add(types.InlineKeyboardButton(
        "🔄 پیشنهاد دوباره", callback_data="caption_regenerate"
    ))
    bot.send_message(user_id, f"✨ پیشنهاد کپشن:\n\n{caption}", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data in (
    "caption_accept", "caption_refine", "caption_edit_generated", "caption_regenerate"
))
def cb_caption_result(call):
    user_id = call.message.chat.id
    failure = None
    with user_data_lock:
        data = user_data.get(user_id)
        if not data:
            failure = "فرایند زمان‌بندی پیدا نشد."
        elif data.get("caption_approved"):
            failure = "کپشن تأییدشده تغییر نمی‌کند."
        else:
            stage = data.get("caption_stage")
            if stage == "preview":
                if call.data == "caption_accept":
                    data["caption_approved"] = True
                    data["caption_stage"] = "approved"
                elif call.data == "caption_refine":
                    data["caption_stage"] = "refining"
                elif call.data == "caption_edit_generated":
                    data["caption_stage"] = "manual"
                else:
                    data["caption_stage"] = "generating"
            elif stage == "generation_failed" and call.data == "caption_regenerate":
                data["caption_stage"] = "generating"
            else:
                failure = "این پیشنهاد دیگر فعال نیست؛ پیام آخر را بررسی کن."
    if failure:
        bot.answer_callback_query(call.id, failure, show_alert=True)
        return
    # Manual edit: delete the preview so the caption isn't shown twice
    # (once in the old preview and once in the clean copy below).
    if call.data == "caption_edit_generated":
        try:
            bot.delete_message(user_id, call.message.message_id)
        except Exception:
            pass
        current = (data.get("caption") or "").strip()
        if current:
            bot.send_message(user_id, current)  # clean, easy to copy
        back_kb = types.InlineKeyboardMarkup()
        back_kb.add(types.InlineKeyboardButton(
            "↩️ بازگشت به پیشنهاد", callback_data="caption_back_preview"
        ))
        message = bot.send_message(
            user_id,
            "☝️ متنِ بالا را کپی کن، هرجا خواستی تغییر بده و نسخهٔ نهایی را بفرست.\n"
            "(یا با دکمهٔ زیر به پیشنهاد و گزینه‌ها برگرد.)",
            reply_markup=back_kb,
        )
        bot.register_next_step_handler(message, step_caption)
        bot.answer_callback_query(call.id)
        return

    bot.delete_message(user_id, call.message.message_id)
    if call.data == "caption_accept":
        show_publish_picker(user_id)
    elif call.data == "caption_refine":
        message = bot.send_message(
            user_id,
            "چه تغییری می‌خواهی؟ مثلاً بخشی را اصلاح کن، نکته‌ای اضافه کن "
            "یا لحن را کمی عوض کن. کپشن فعلی حفظ می‌شود و بر اساس توضیحت اصلاحش می‌کنم.",
        )
        bot.register_next_step_handler(message, step_caption_revision)
    else:
        with user_data_lock:
            topic = data.get("caption_topic") or _get_video_caption_topic(
                data.get("files", [])
            )
        if topic:
            _generate_caption_from_topic(user_id, topic)
        else:
            _ask_caption_topic(user_id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "caption_back_preview")
def cb_caption_back_preview(call):
    user_id = call.message.chat.id
    with user_data_lock:
        data = user_data.get(user_id)
        caption = data.get("caption") if data else None
        if data and not data.get("caption_approved"):
            data["caption_stage"] = "preview"
    try:
        bot.clear_step_handler_by_chat_id(user_id)  # cancel the pending text edit
    except Exception:
        pass
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    bot.answer_callback_query(call.id)
    if caption:
        _show_caption_preview(user_id, caption)
    else:
        bot.send_message(user_id, "پیشنهادی برای بازگشت نیست.")


def step_caption_revision(message):
    user_id = message.chat.id
    if _flow_command(message):
        return
    instructions = (message.text or "").strip()
    if not instructions:
        prompt = bot.send_message(user_id, "توضیح اصلاح را به‌صورت پیام متنی بفرست:")
        bot.register_next_step_handler(prompt, step_caption_revision)
        return

    with user_data_lock:
        data = user_data.get(user_id)
        if (
            not data
            or not data.get("account_id")
            or not data.get("caption")
            or not data.get("caption_topic")
            or data.get("caption_approved")
            or data.get("caption_stage") != "refining"
        ):
            data = None
        else:
            account_id = data["account_id"]
            key_index = data["account_key_index"]
            previous_caption = data["caption"]
            topic = data["caption_topic"]
    if not data:
        bot.send_message(user_id, "کپشن قبلی پیدا نشد؛ دوباره تولیدش کن.")
        return
    try:
        template = get_caption_template(user_id, account_id, key_index)
        caption = _with_signature(account_id, generate_caption(
            topic,
            template,
            previous_caption=_strip_signature(account_id, previous_caption),
            revision_instructions=instructions,
        ))
    except CaptionWriterError as error:
        with user_data_lock:
            still_refining = (
                user_data.get(user_id) is data
                and data.get("caption_stage") == "refining"
                and not data.get("caption_approved")
            )
        if not still_refining:
            return
        bot.send_message(user_id, f"❌ {error}")
        prompt = bot.send_message(
            user_id, "توضیح اصلاح را دوباره بفرست یا /cancel بزن:"
        )
        bot.register_next_step_handler(prompt, step_caption_revision)
        return

    with user_data_lock:
        if (
            user_data.get(user_id) is not data
            or data.get("caption_stage") != "refining"
            or data.get("caption_approved")
        ):
            return
        data["caption"] = caption
        data["caption_revision_instructions"] = instructions
        data["caption_stage"] = "preview"
    _show_caption_preview(user_id, caption)


def step_caption(message):
    user_id = message.chat.id
    if _flow_command(message):
        return
    parts = message.text.strip().split(maxsplit=1) if message.text else []
    if parts and parts[0].split("@", 1)[0] == "/done":
        msg = bot.send_message(user_id, "در مرحله نوشتن کپشن هستی؛ متن کپشن را بفرست.")
        bot.register_next_step_handler(msg, step_caption)
        return
    caption = message.text or ""
    if not caption.strip():
        msg = bot.send_message(user_id, "کپشن نمی‌تواند خالی باشد؛ متن را دوباره بفرست.")
        bot.register_next_step_handler(msg, step_caption)
        return
    rejection = False
    with user_data_lock:
        data = user_data.get(user_id)
        if (
            not data
            or data.get("caption_approved")
            or data.get("caption_stage") != "manual"
        ):
            rejection = True
        else:
            data["caption"] = caption
            data["caption_approved"] = True
            data["caption_stage"] = "approved"
    if rejection:
        bot.send_message(user_id, "کپشن تأییدشده تغییر نمی‌کند.")
        return
    show_publish_picker(user_id)


def show_schedule_settings(user_id):
    try:
        settings = get_schedule_settings(user_id)
    except ScheduleSettingsError as error:
        bot.send_message(user_id, f"❌ {error}")
        return

    bot.send_message(
        user_id,
        "⚙️ تنظیم برنامهٔ انتشار\n\n"
        "روزها و ساعت‌های فعال برای زمان‌بندی پست، ریلز و ترایال را انتخاب کن. "
        "برای هر پیج در هر روز فقط یک محتوا زمان‌بندی می‌شود. "
        "استوری‌ها از این برنامه پیروی نمی‌کنند.",
        reply_markup=_schedule_settings_markup(settings),
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith(
    ("publish_day_", "publish_hour_")
))
def cb_schedule_setting(call):
    user_id = call.message.chat.id
    try:
        setting_type, value_text = call.data.rsplit("_", 1)
        value = int(value_text)
        if setting_type == "publish_day":
            settings = toggle_weekday(user_id, value)
        else:
            settings = toggle_hour(user_id, value)
        bot.answer_callback_query(call.id, "تنظیمات ذخیره شد.")
        bot.edit_message_reply_markup(
            user_id,
            call.message.message_id,
            reply_markup=_schedule_settings_markup(settings),
        )
    except (ValueError, ScheduleSettingsError) as error:
        bot.answer_callback_query(call.id, str(error), show_alert=True)


def _schedule_settings_markup(settings):
    markup = types.InlineKeyboardMarkup()
    for weekday in range(7):
        selected = weekday in settings["weekdays"]
        markup.add(types.InlineKeyboardButton(
            f"{'✅' if selected else '⬜️'} {FARSI_DAYS[weekday]}",
            callback_data=f"publish_day_{weekday}",
        ))
    markup.add(*[
        types.InlineKeyboardButton(
            f"{'✅' if hour in settings['hours'] else '⬜️'} ساعت {hour:02d}:00",
            callback_data=f"publish_hour_{hour}",
        )
        for hour in DEFAULT_HOURS
    ])
    markup.add(types.InlineKeyboardButton("↩️ منوی اصلی", callback_data="menu_home"))
    return markup


# ─── زمان‌بندی ───

def show_publish_picker(user_id):
    data = user_data.get(user_id, {})
    if data.get("post_type") == "story":
        show_custom_publish_picker(user_id)
        return

    try:
        slots = get_selectable_schedule_slots(user_id, data.get("account_id"))
    except (ScheduleSettingsError, ContentModelError) as error:
        bot.send_message(user_id, f"❌ {error}")
        return
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "⚡ همین الان منتشر شود", callback_data="publish_now"))
    if slots:
        suggested_slot = slots[0]
        slots_by_date = {}
        for slot in slots:
            slots_by_date.setdefault(slot["date"], []).append(slot["hour"])
        for day, hours in slots_by_date.items():
            slot_date = date.fromisoformat(day)
            day_label = f"{FARSI_DAYS[slot_date.weekday()]} {slot_date.day}/{slot_date.month}"
            buttons = []
            for hour in hours:
                label = f"{day_label} - {hour:02d}:00"
                if day == suggested_slot["date"] and hour == suggested_slot["hour"]:
                    label = f"✅ پیشنهاد: {label}"
                buttons.append(types.InlineKeyboardButton(
                    label, callback_data=f"slot_{day}_{hour:02d}"))
            markup.add(*buttons)

    markup.add(*_nav_row("nav_caption"))
    if slots:
        bot.send_message(
            user_id,
            "📅 نزدیک‌ترین اسلات خالی همان پیج پیشنهاد شده است. "
            "روزها و ساعت‌ها را از ⚙️ تنظیمات انتشار تغییر بده:",
            reply_markup=markup,
        )
    else:
        bot.send_message(
            user_id,
            "برای روزهای آینده اسلات خالی پیدا نشد؛ می‌توانی همین الان منتشر کنی.",
            reply_markup=markup,
        )


def get_available_schedule_slots(user_id, account_id, now=None, limit=6):
    """Return today, tomorrow, and configured weekly slots for this account."""
    now = (now or tehran_now()).replace(tzinfo=None)
    settings = get_schedule_settings(user_id)
    reserved_slots = get_reserved_schedule_slots(user_id, account_id)

    slots = []
    for day_offset in range(84):
        candidate_date = now.date() + timedelta(days=day_offset)
        if day_offset > 1 and candidate_date.weekday() not in settings["weekdays"]:
            continue
        for hour in settings["hours"]:
            candidate_time = datetime.combine(candidate_date, time(hour=hour))
            if candidate_time <= now:
                continue
            if (candidate_date.isoformat(), hour) in reserved_slots:
                continue
            slots.append({
                "date": candidate_date.isoformat(),
                "hour": hour,
                "schedule_iso": f"{candidate_date.isoformat()}T{hour:02d}:00:00",
            })
        if len({slot["date"] for slot in slots}) >= limit:
            break
    return slots


def get_reserved_schedule_slots(user_id, account_id):
    """Return the exact (date_iso, hour) slots already taken for this page.
    Reservation is per time-slot, not per day, so a page can have a trial and
    a post (and a reel) on the same day at different hours. Only the identical
    date+hour is blocked, to avoid double-booking the same slot."""
    posts = get_user_posts(user_id)
    account_name = user_data.get(user_id, {}).get("account_name")
    reserved_slots = set()
    for post in posts:
        post_account_id = post.get("account_id")
        if post_account_id:
            if str(post_account_id) != str(account_id):
                continue
        elif post.get("account") != account_name:
            continue

        schedule_value = str(post.get("schedule_iso") or post.get("schedule_time", ""))
        try:
            slot_date = date.fromisoformat(schedule_value[:10]).isoformat()
            slot_hour = int(schedule_value[11:13])
        except (ValueError, IndexError):
            continue
        reserved_slots.add((slot_date, slot_hour))
    return reserved_slots


def is_schedule_date_available(user_id, account_id, scheduled_date):
    # "Publish now" is instantaneous and no longer limited by same-day posts;
    # a page may publish a trial and a post on the same day.
    return True


def get_selectable_schedule_slots(user_id, account_id):
    slots = get_available_schedule_slots(user_id, account_id)
    if len(get_content_models(user_id, account_id)) > 1 and slots:
        next_date = slots[0]["date"]
        return [slot for slot in slots if slot["date"] == next_date]
    return slots


def show_custom_publish_picker(user_id):
    """Keep the existing flexible date picker for stories."""
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("⚡ همین الان", callback_data="day_now"))

    now = tehran_now()
    markup.add(types.InlineKeyboardButton(
        f"📌 امروز ({FARSI_DAYS[now.weekday()]})",
        callback_data=f"day_{now.strftime('%Y-%m-%d')}"))

    tomorrow = now + timedelta(days=1)
    markup.add(types.InlineKeyboardButton(
        f"فردا ({FARSI_DAYS[tomorrow.weekday()]})",
        callback_data=f"day_{tomorrow.strftime('%Y-%m-%d')}"))

    for i in range(2, 8):
        candidate = now + timedelta(days=i)
        markup.add(types.InlineKeyboardButton(
            f"{FARSI_DAYS[candidate.weekday()]} {candidate.day}/{candidate.month}",
            callback_data=f"day_{candidate.strftime('%Y-%m-%d')}"))

    markup.add(*_nav_row("nav_caption"))
    bot.send_message(user_id, "📅 کی استوری بشه؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data == "publish_now")
def cb_publish_now(call):
    user_id = call.message.chat.id
    data = user_data.get(user_id)
    if not data or not data.get("account_id"):
        bot.answer_callback_query(call.id, "فرایند زمان‌بندی پیدا نشد.", show_alert=True)
        return
    try:
        scheduled_now = tehran_now().replace(tzinfo=None)
        scheduled_date = scheduled_now.date()
        if not is_schedule_date_available(user_id, data["account_id"], scheduled_date):
            bot.answer_callback_query(
                call.id,
                "امروز برای این پیج پست ثبت شده؛ از «برنامهٔ هفته» زمانش را تغییر بده "
                "یا پست ناموفق را اصلاح و دوباره زمان‌بندی کن.",
                show_alert=True,
            )
            return
        data["schedule_display"] = "همین الان"
        data["schedule_iso"] = scheduled_now.isoformat(timespec="seconds")
        data["schedule_fixed_slot"] = False
        data["schedule_publish_now"] = True
        bot.delete_message(user_id, call.message.message_id)
        show_confirm(user_id)
        bot.answer_callback_query(call.id)
    except (KeyError, ContentModelError) as error:
        bot.answer_callback_query(call.id, str(error), show_alert=True)


@bot.callback_query_handler(func=lambda c: c.data.startswith("slot_"))
def cb_slot(call):
    user_id = call.message.chat.id
    try:
        _, selected_date, hour_text = call.data.split("_", 2)
        hour = int(hour_text)
        data = user_data.get(user_id)
        if not data or not data.get("account_id"):
            bot.answer_callback_query(call.id, "فرایند زمان‌بندی پیدا نشد.", show_alert=True)
            return

        available = get_selectable_schedule_slots(
            user_id, data["account_id"])
        if not any(
            slot["date"] == selected_date and slot["hour"] == hour
            for slot in available
        ):
            bot.answer_callback_query(
                call.id, "این اسلات دیگر خالی نیست؛ گزینه‌های به‌روز را ببین.", show_alert=True)
            bot.delete_message(user_id, call.message.message_id)
            show_publish_picker(user_id)
            return

        slot_date = date.fromisoformat(selected_date)
        data["schedule_display"] = (
            f"{FARSI_DAYS[slot_date.weekday()]} {slot_date.day}/{slot_date.month} "
            f"ساعت {hour:02d}:00"
        )
        data["schedule_iso"] = f"{selected_date}T{hour:02d}:00:00"
        data["schedule_fixed_slot"] = True
        data["schedule_publish_now"] = False
        bot.delete_message(user_id, call.message.message_id)
        show_confirm(user_id)
        bot.answer_callback_query(call.id)
    except (ValueError, KeyError, ContentModelError) as error:
        print(f"[ERROR] cb_slot: {error}")
        bot.answer_callback_query(call.id, "اسلات انتخاب‌شده معتبر نیست.", show_alert=True)


@bot.callback_query_handler(func=lambda c: c.data.startswith('day_'))
def cb_day(call):
    try:
        user_id = call.message.chat.id
        data = user_data.get(user_id, {})
        if call.data == "day_now" and data.get("post_type") != "story":
            bot.delete_message(user_id, call.message.message_id)
            show_publish_picker(user_id)
            bot.answer_callback_query(
                call.id, "برای پست‌ها فقط اسلات‌های هفتگی قابل انتخاب هستند.")
            return
        bot.delete_message(user_id, call.message.message_id)

        if call.data == "day_now":
            user_data[user_id]['schedule_display'] = "همین الان"
            user_data[user_id]['schedule_iso'] = None
            user_data[user_id]['schedule_fixed_slot'] = False
            user_data[user_id]['schedule_publish_now'] = False
            show_confirm(user_id)
        else:
            user_data[user_id]['selected_date'] = call.data.replace('day_', '')
            user_data[user_id]['schedule_fixed_slot'] = False
            user_data[user_id]['schedule_publish_now'] = False
            show_time_picker(user_id, user_data[user_id]['selected_date'])
    except Exception as e:
        _report_error(call.message.chat.id, "انتخاب روز انتشار", e)


def show_time_picker(user_id, selected_date):
    markup = types.InlineKeyboardMarkup(row_width=4)
    btns = []
    for hour in range(6, 24):
        btns.append(types.InlineKeyboardButton(
            f"{hour:02d}:00", callback_data=f"time_{selected_date}_{hour:02d}"))
    markup.add(*btns)
    markup.add(*_nav_row("nav_day"))

    now = tehran_now()
    bot.send_message(user_id, f"⏰ ساعت چند؟\n\nالان: {now.strftime('%H:%M')} تهران", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('time_'))
def cb_time(call):
    try:
        user_id = call.message.chat.id
        parts = call.data.replace('time_', '').rsplit('_', 1)
        selected_date = parts[0]
        hour = parts[1]

        user_data[user_id]['schedule_display'] = f"{selected_date} ساعت {hour}:00"
        user_data[user_id]['schedule_iso'] = f"{selected_date}T{hour}:00:00"
        user_data[user_id]['schedule_fixed_slot'] = False
        user_data[user_id]['schedule_publish_now'] = False

        bot.delete_message(user_id, call.message.message_id)
        show_confirm(user_id)
    except Exception as e:
        _report_error(call.message.chat.id, "انتخاب ساعت انتشار", e)


# UTC offsets (hours) for the client cities in use — all DST-free, so a fixed
# offset is exact. Add more here as needed, or just write a numeric offset
# like "+4" in the page's profile `timezone` field.
_TZ_OFFSETS = {
    "tehran": 3.5, "iran": 3.5, "asia/tehran": 3.5,
    "dubai": 4, "uae": 4, "abudhabi": 4, "asia/dubai": 4,
    "yerevan": 4, "armenia": 4, "asia/yerevan": 4,
    "istanbul": 3, "turkey": 3, "europe/istanbul": 3,
    "doha": 3, "qatar": 3, "riyadh": 3, "saudi": 3,
}
_TEHRAN_OFFSET_HOURS = 3.5


def _resolve_account_tz(raw):
    """Return (offset_hours, label) for a profile timezone string, or (None, None).
    Accepts a city/zone name from the table above, or a numeric UTC offset
    such as '4', '+4', '+04:00', '3.5'."""
    if not raw:
        return None, None
    key = str(raw).strip()
    low = key.lower()
    if low in _TZ_OFFSETS:
        label = key.split("/")[-1].strip().title()
        return _TZ_OFFSETS[low], label
    text = low.replace("utc", "").replace("gmt", "").strip()
    try:
        if ":" in text:
            sign = -1 if text.startswith("-") else 1
            hh, mm = text.lstrip("+-").split(":", 1)
            offset = sign * (int(hh) + int(mm) / 60)
        else:
            offset = float(text)
    except (ValueError, AttributeError):
        return None, None
    label = f"UTC{'+' if offset >= 0 else '-'}{abs(offset):g}"
    return offset, label


def show_confirm(user_id):
    data = user_data[user_id]
    file_count = len(data.get('files', []))
    pt = data.get('post_type', 'feed')
    post_type_label = {"reel": "ریلز", "trial": "ترایال", "feed": "پست", "story": "استوری"}.get(pt, "پست")
    if file_count > 1:
        media_label = f"{file_count} فایل (اسلایدی)"
    elif file_count == 1:
        media_label = 'ویدیو' if data['files'][0].get('type') == 'video' else 'عکس'
    else:
        media_label = 'بدون فایل'
    schedule_display = data.get('schedule_display', '')

    lines = ["✅ خلاصه:\n"]
    if data.get('caption'):
        lines.append(f"📝 {data['caption'][:100]}")
    lines.append(f"📅 {schedule_display} 🕒 به وقت تهران")
    # Display-only reminder of the equivalent time in the client's city.
    offset, label = _resolve_account_tz(data.get('account_timezone'))
    schedule_iso = data.get('schedule_iso') or ''
    if offset is not None and schedule_iso and not data.get('schedule_publish_now'):
        try:
            tehran_dt = datetime.fromisoformat(schedule_iso)
            local_dt = tehran_dt + timedelta(hours=offset - _TEHRAN_OFFSET_HOURS)
            if local_dt != tehran_dt:
                when = local_dt.strftime('%H:%M')
                if local_dt.date() != tehran_dt.date():
                    when = local_dt.strftime('%H:%M (%m/%d)')
                lines.append(f"      ↳ معادلِ {label}: {when}")
        except ValueError:
            pass
    lines.append(f"📱 {data.get('account_name', '?')}")
    lines.append(f"🎬 {post_type_label} — {media_label}")
    if data.get("content_model"):
        lines.append(f"🏷 مدل محتوا: {data['content_model']}")
    mentions = data.get("mentions") or []
    if mentions:
        lines.append("🏷 منشن:\n" + _fmt_mentions(mentions))
    # Background pre-upload status (started when the page was chosen).
    pre = data.get("preupload")
    if pre and pre.get("sig") == _preupload_sig(
        data.get("zernio_api_key"), data.get("files"), data.get("cover_file_id")
    ):
        if pre.get("status") == "done":
            lines.append("📤 رسانه از قبل آپلود شد ✅ (ثبت سریع خواهد بود)")
        elif pre.get("status") == "running":
            lines.append("📤 رسانه در حال آپلود در پس‌زمینه…")
        elif pre.get("status") == "failed":
            lines.append("📤 آپلودِ پس‌زمینه ناموفق بود؛ هنگام تایید دوباره تلاش می‌شود")
    lines.append("\nتایید می‌کنی؟")

    markup = types.InlineKeyboardMarkup()
    mention_label = "🏷 ویرایش منشن" if mentions else "🏷 منشن اکانت"
    markup.add(types.InlineKeyboardButton(mention_label, callback_data="mention_edit"))
    markup.add(
        types.InlineKeyboardButton("✅ تایید", callback_data="confirm_yes"),
        types.InlineKeyboardButton("❌ لغو", callback_data="confirm_no"))
    markup.add(*_nav_row("nav_day"))
    bot.send_message(user_id, "\n".join(lines), reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data == "mention_edit")
def cb_mention_edit(call):
    user_id = call.message.chat.id
    if user_id not in user_data:
        bot.answer_callback_query(call.id, "فرایند پیدا نشد.", show_alert=True)
        return
    bot.answer_callback_query(call.id)
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    current = user_data[user_id].get("mentions") or []
    cur_line = ("منشن‌های فعلی:\n" + _fmt_mentions(current) + "\n\n") if current else ""
    msg = _prompt_with_nav(
        user_id,
        f"{cur_line}آیدیِ اینستاگرامِ اکانت(ها) رو بفرست تا تو این پست تگ/منشن بشن.\n"
        "می‌تونی چندتا رو با فاصله یا کاما بفرستی (مثلا: milad.saadatt drjtsierra).\n"
        "برای پاک‌کردنِ همه، «حذف» بفرست. برای رد شدن /skip بزن.",
        "nav_day",
    )
    bot.register_next_step_handler(msg, step_mentions)


def step_mentions(message):
    user_id = message.chat.id
    if _flow_command(message):
        return
    if user_id not in user_data:
        return
    text = (message.text or "").strip()
    if text == "/skip":
        show_confirm(user_id)
        return
    if text in ("حذف", "پاک", "delete", "clear"):
        user_data[user_id]["mentions"] = []
        bot.send_message(user_id, "🏷 همهٔ منشن‌ها پاک شد.")
        show_confirm(user_id)
        return
    # Split on spaces, commas, newlines; strip @ and urls.
    raw = re.split(r"[\s,،]+", text)
    cleaned = []
    seen = set()
    for r in raw:
        u = r.strip().lstrip("@").strip()
        u = u.split("/")[-1].split("?")[0].strip()
        if u and u.lower() not in seen and re.match(r"^[A-Za-z0-9._]{1,30}$", u):
            seen.add(u.lower())
            cleaned.append(u)
    if not cleaned:
        msg = _prompt_with_nav(
            user_id,
            "آیدیِ معتبری پیدا نشد. فقط حروف، عدد، نقطه و آندرلاین مجازه. دوباره بفرست یا /skip بزن.",
            "nav_day",
        )
        bot.register_next_step_handler(msg, step_mentions)
        return
    if len(cleaned) > 20:
        cleaned = cleaned[:20]
    user_data[user_id]["mentions"] = cleaned
    bot.send_message(user_id, "🏷 منشن ثبت شد:\n" + _fmt_mentions(cleaned))
    try:
        show_confirm(user_id)
    except Exception as exc:
        logging.exception("show_confirm failed after step_mentions")
        bot.send_message(user_id, f"❌ خطا در نمایش تأیید: {exc}")


# ─── تایید و آپلود ───

@bot.callback_query_handler(func=lambda c: c.data == "confirm_yes")
def cb_confirm(call):
    user_id = call.message.chat.id
    # Re-entry guard: a fast double-tap (or Telegram re-delivering the callback)
    # must NOT create a second post. Only the first tap proceeds.
    with _confirm_lock:
        if user_id in _confirm_active:
            try:
                bot.answer_callback_query(call.id, "در حال ثبت است، یه لحظه صبر کن…")
            except Exception:
                pass
            return
        _confirm_active.add(user_id)
    try:
        data = user_data.get(user_id)
        if not data:
            bot.answer_callback_query(call.id, "فرایند زمان‌بندی پیدا نشد.", show_alert=True)
            return
        try:
            bot.answer_callback_query(call.id)
        except Exception:
            pass
        try:
            bot.delete_message(user_id, call.message.message_id)
        except Exception:
            pass
        files = sorted(
            (dict(item) for item in data.get("files", [])),
            key=lambda item: item.get("message_id", 0),
        )
        if not files:
            bot.send_message(user_id, "❌ فایلی نیست! از اول شروع کن.")
            return
        if data.get("post_type", "feed") != "story" and not data.get(
            "schedule_fixed_slot"
        ) and not data.get("schedule_publish_now"):
            bot.send_message(
                user_id, "برای پست‌ها باید یکی از اسلات‌های هفتگی را انتخاب کنی."
            )
            show_publish_picker(user_id)
            return

        snapshot = dict(data)
        snapshot["files"] = files
        account_id = snapshot.get("account_id", "")
        post_type = snapshot.get("post_type", "feed")
        schedule_iso = snapshot.get("schedule_iso") or ""

        # Reserve the account/day before starting background work.
        with scheduling_lock:
            configured_models = get_content_models(user_id, account_id)
            if configured_models and data.get("content_model") != get_expected_content_model(
                user_id, account_id, configured_models
            ):
                bot.send_message(
                    user_id,
                    "⚠️ ترتیب مدل‌های این پیج در حین آماده‌سازی تغییر کرد. "
                    "مدل بعدی را دوباره انتخاب کن.",
                )
                show_content_model_picker(user_id)
                return
            if data.get("schedule_fixed_slot") and not any(
                slot["date"] == schedule_iso[:10]
                and slot["hour"] == int(schedule_iso[11:13])
                for slot in get_selectable_schedule_slots(user_id, account_id)
            ):
                bot.send_message(
                    user_id,
                    "⚠️ این روز برای این پیج در همین فاصله زمان‌بندی شد. "
                    "یک اسلات خالی دیگر انتخاب کن.",
                )
                show_publish_picker(user_id)
                return
            if data.get("schedule_publish_now") and not is_schedule_date_available(
                user_id, account_id, date.fromisoformat(schedule_iso[:10])
            ):
                bot.send_message(
                    user_id,
                    "⚠️ امروز برای این پیج پست ثبت شده است. از «برنامهٔ هفته» زمان پست "
                    "قبلی را تغییر بده یا پست ناموفق را اصلاح و دوباره زمان‌بندی کن.",
                )
                show_publish_picker(user_id)
                return
            post = save_post(
                user_id,
                snapshot.get("account_name", "?"),
                snapshot.get("caption", ""),
                snapshot.get("schedule_display", ""),
                account_id=account_id, schedule_iso=schedule_iso or None,
                content_model=snapshot.get("content_model"),
                account_key_index=snapshot.get("account_key_index", 0),
                status="uploading",
                post_type=post_type,
                media_files=files,
            )
        if not post:
            bot.send_message(
                user_id, "❌ ثبت زمان‌بندی انجام نشد؛ پست به زرنیو فرستاده نشد."
            )
            return

        try:
            worker = threading.Thread(
                target=_process_post_in_background,
                args=(user_id, post, snapshot),
                daemon=True,
                name=f"post-upload-{user_id}-{post['id']}",
            )
            worker.start()
        except RuntimeError as error:
            update_post_fields(
                user_id, post["id"], status="failed",
                error_message=f"شروع آپلود ناموفق شد: {type(error).__name__}",
            )
            raise

        clear_user_flow(user_id, expected_data=data)
        bot.send_message(
            user_id,
            f"✅ کار پست {post['id']} شروع شد. آپلود در پس‌زمینه انجام می‌شود؛ "
            "می‌توانی هم‌زمان پست دیگری آماده کنی. نتیجه یا خطا را همین‌جا می‌فرستم.",
        )
    except Exception as e:
        print(f"[ERROR] cb_confirm failed: {type(e).__name__}")
        _notify_confirm_failure(
            call.message.chat.id,
            "ثبت درخواست شروع نشد؛ دوباره تلاش کن.",
        )
    finally:
        with _confirm_lock:
            _confirm_active.discard(user_id)


def _process_post_in_background(user_id, post, data):
    post_id = post["id"]
    phase = "آپلود فایل"
    schedule_request_started = False
    try:
        post_type = data.get("post_type", post.get("post_type", "feed"))
        if post_type == "story":
            _process_story_batch(user_id, post, data)
            return

        files = data["files"]
        # Reuse the background pre-upload when it already finished for this exact
        # media/cover/page — this is the slow part, and it's usually done by now.
        phase = "آماده‌سازی رسانه"
        pre_media, pre_cover = _take_preupload(data, timeout=1800)
        if pre_media is not None:
            media_items = [dict(m) for m in pre_media]
            cover_url = pre_cover
        else:
            media_items = []
            for index, item in enumerate(files, start=1):
                if not _post_is_uploading(user_id, post_id):
                    return
                phase = f"آپلود فایل {index} از {len(files)}"
                url, error = upload_media(
                    bot,
                    item["file_id"],
                    item["type"],
                    mime_type=item.get("mime_type"),
                    file_name=item.get("file_name"),
                    api_key=data.get("zernio_api_key"),
                )
                if not url:
                    raise RuntimeError(f"{phase}: {error}")
                media_items.append({"type": item["type"], "url": url})

            cover_url = None
            if data.get("cover_file_id"):
                if not _post_is_uploading(user_id, post_id):
                    return
                phase = "آپلود کاور"
                cover_url, error = upload_media(
                    bot, data["cover_file_id"], "image",
                    api_key=data.get("zernio_api_key"),
                )
                if not cover_url:
                    raise RuntimeError(f"{phase}: {error}")

        account_id = data.get("account_id", "")
        schedule_iso = data.get("schedule_iso") or ""
        if not _post_is_uploading(user_id, post_id):
            return
        phase = f"ثبت {('ترایال' if post_type == 'trial' else 'پست')} در زرنیو"
        schedule_request_started = True
        success, response = schedule_post_on_zernio(
            data.get("caption", ""),
            media_items,
            None if data.get("schedule_publish_now") else schedule_iso,
            account_id,
            post_type=post_type,
            cover_url=cover_url,
            api_key=data.get("zernio_api_key"),
            return_details=True,
            idempotency_key=post.get("idempotency_key"),
            mentions=data.get("mentions"),
        )
        # If it failed and we had mentions, a bad/private username may be the
        # cause — don't lose the post. Retry once WITHOUT mentions.
        mention_dropped = False
        if not success and data.get("mentions"):
            print("[schedule] retrying without mentions after failure")
            success, response = schedule_post_on_zernio(
                data.get("caption", ""),
                media_items,
                None if data.get("schedule_publish_now") else schedule_iso,
                account_id,
                post_type=post_type,
                cover_url=cover_url,
                api_key=data.get("zernio_api_key"),
                return_details=True,
                idempotency_key=post.get("idempotency_key"),
                mentions=None,
            )
            mention_dropped = success
        if not success:
            message = _schedule_failure_message(post_type, response)
            update_post_fields(
                user_id, post_id, status="failed", error_message=message,
            )
            _notify_confirm_failure(
                user_id, f"❌ پست {post_id} زمان‌بندی نشد.\n{message}",
                reply_markup=_retry_markup(post_id),
            )
            return

        remote_id = response.get("post_id") if isinstance(response, dict) else None
        update_post_fields(
            user_id,
            post_id,
            status="pending",
            error_message=None,
            zernio_post_id=remote_id,
            media_items=media_items,
            post_type=post_type,
            cover_url=cover_url,
        )
        note = (
            "\n⚠️ منشن‌ها اعمال نشد (احتمالاً یکی از آیدی‌ها نامعتبر یا خصوصی بود)؛ "
            "پست بدون منشن ثبت شد."
        ) if mention_dropped else ""
        bot.send_message(
            user_id,
            f"✅ پست {post_id} زمان‌بندی شد!\n"
            f"📱 {data.get('account_name', '?')}\n"
            f"📅 {data.get('schedule_display', '')}"
            f"{note}",
            reply_markup=_done_markup(data.get("account_id")),
        )
    except ZernioScheduleOutcomeUnknown as error:
        if (
            post_type != "story"
            and not data.get("schedule_publish_now")
            and schedule_iso
            and account_id
            and data.get("zernio_api_key")
        ):
            match = find_scheduled_post(
                account_id,
                data.get("caption", ""),
                schedule_iso,
                data["zernio_api_key"],
            )
            if match:
                remote_id, remote_type = match
                persisted = update_post_fields(
                    user_id,
                    post_id,
                    status="pending",
                    error_message=None,
                    zernio_post_id=remote_id,
                    media_items=media_items,
                    post_type=remote_type,
                )
                if persisted:
                    _notify_confirm_failure(
                        user_id,
                        f"✅ پست {post_id} در زرنیو پیدا و زمان‌بندی آن تأیید شد!\n"
                        f"📱 {data.get('account_name', '?')}\n"
                        f"📅 {data.get('schedule_display', '')}",
                    )
                else:
                    _notify_confirm_failure(
                        user_id,
                        f"⚠️ پست {post_id} در زرنیو پیدا شد، اما ذخیرهٔ نتیجه در ربات "
                        "ناموفق بود. وضعیت را در «برنامهٔ هفته» بررسی کن.",
                    )
                return
        message = (
            f"{error.user_message} ممکن است پست در زرنیو ثبت شده باشد؛ "
            "برای جلوگیری از تکرار، وضعیت را در زرنیو بررسی کن."
        )
        update_post_fields(
            user_id,
            post_id,
            status="uploading" if post_type == "story" else "pending",
            error_message=message,
        )
        _notify_confirm_failure(user_id, f"⚠️ پست {post_id}: {message}")
    except Exception as error:
        print(f"[ERROR] background post {post_id} failed during {phase}: {type(error).__name__}")
        if isinstance(error, RuntimeError):
            message = str(error)
        elif isinstance(error, (requests.ConnectionError, requests.Timeout)):
            message = (
                f"ارتباط شبکه هنگام {phase} قطع شد؛ "
                "پست به زرنیو ارسال نشده است."
            )
        else:
            message = f"خطا هنگام {phase}: {type(error).__name__}"
        status = (
            "uploading" if post_type == "story"
            else "pending" if schedule_request_started
            else "failed"
        )
        update_post_fields(
            user_id, post_id, status=status, error_message=message,
        )
        _notify_confirm_failure(
            user_id,
            f"❌ پست {post_id} کامل نشد.\n{message}",
            reply_markup=_retry_markup(post_id) if status == "failed" else None,
        )


def _process_story_batch(user_id, post, data):
    post_id = post["id"]
    api_key = _get_story_api_key(post, data)
    if not api_key:
        raise RuntimeError("کلید زرنیو برای این پیج پیدا نشد.")

    media_items = post.get("story_media_items") or []
    if not media_items:
        files = sorted(
            data.get("files") or post.get("media_files") or [],
            key=lambda item: item.get("message_id", 0),
        )
        media_items = []
        for index, item in enumerate(files, start=1):
            if not _post_is_uploading(user_id, post_id):
                return
            phase = f"آپلود استوری {index} از {len(files)}"
            url, error = upload_media(
                bot,
                item["file_id"],
                item["type"],
                mime_type=item.get("mime_type"),
                file_name=item.get("file_name"),
                api_key=api_key,
            )
            if not url:
                raise RuntimeError(f"{phase}: {error}")
            media_items.append({"type": item["type"], "url": url})

        progress = [
            {
                "index": index,
                "status": "queued",
                "idempotency_key": f"{post['idempotency_key']}-story-{index}",
            }
            for index in range(len(media_items))
        ]
        if not progress:
            raise RuntimeError("هیچ استوری برای ثبت وجود ندارد.")
        _save_story_fields(
            user_id,
            post_id,
            story_media_items=media_items,
            story_progress=progress,
            error_message=None,
        )
    else:
        progress = post.get("story_progress") or []
        if len(progress) != len(media_items):
            raise RuntimeError("اطلاعات ترتیب استوری‌ها ناقص است؛ برای جلوگیری از جابه‌جایی ادامه ندادم.")

    remote_ids = [
        item.get("remote_id")
        for item in progress
        if item.get("status") == "published" and item.get("remote_id")
    ]
    for index, (media_item, state) in enumerate(zip(media_items, progress)):
        if state.get("status") == "published":
            continue
        if not _post_is_uploading(user_id, post_id):
            return

        remote_id = state.get("remote_id")
        if not remote_id:
            progress[index] = dict(state, status="submitting", error=None)
            _save_story_fields(
                user_id,
                post_id,
                story_progress=progress,
                error_message=f"در حال ثبت استوری {index + 1} از {len(media_items)}.",
            )
            first_story_time = post.get("schedule_iso")
            scheduled_for = first_story_time if index == 0 else None
            story_mentions = data.get("mentions") if index == 0 else None
            success, response = schedule_post_on_zernio(
                "",
                [media_item],
                scheduled_for,
                post.get("account_id"),
                post_type="story",
                api_key=api_key,
                return_details=True,
                idempotency_key=state["idempotency_key"],
                mentions=story_mentions,
            )
            # Bad/private mention shouldn't sink the story — retry without it.
            if not success and story_mentions:
                print("[story] retrying without mentions after failure")
                success, response = schedule_post_on_zernio(
                    "",
                    [media_item],
                    scheduled_for,
                    post.get("account_id"),
                    post_type="story",
                    api_key=api_key,
                    return_details=True,
                    idempotency_key=state["idempotency_key"],
                    mentions=None,
                )
            if not success:
                progress[index] = dict(
                    progress[index], status="failed", error=str(response)
                )
                _save_story_fields(
                    user_id,
                    post_id,
                    status="failed",
                    story_progress=progress,
                    error_message=f"استوری {index + 1} ثبت نشد: {response}",
                )
                _notify_confirm_failure(
                    user_id,
                    f"❌ استوری {index + 1} از {len(media_items)} ثبت نشد: {response}",
                    reply_markup=_retry_markup(post_id),
                )
                return
            remote_id = (
                response.get("post_id") if isinstance(response, dict) else None
            )
            if not remote_id:
                raise RuntimeError(
                    f"شناسهٔ زرنیو برای استوری {index + 1} دریافت نشد؛ "
                    "برای جلوگیری از جابه‌جایی، استوری بعدی ثبت نشد."
                )
            progress[index] = dict(
                progress[index], status="waiting", remote_id=remote_id
            )
            _save_story_fields(
                user_id,
                post_id,
                story_progress=progress,
            )

        wait_until = post.get("schedule_iso") if index == 0 else None
        error = _wait_for_story_publish(
            remote_id,
            api_key,
            index,
            len(media_items),
            user_id=user_id,
            post_id=post_id,
            wait_until=wait_until,
        )
        if not _post_is_uploading(user_id, post_id):
            return
        if error:
            progress[index] = dict(progress[index], status="failed", error=error)
            _save_story_fields(
                user_id,
                post_id,
                status="failed",
                story_progress=progress,
                error_message=f"استوری {index + 1}: {error} استوری‌های بعدی ثبت نشدند.",
            )
            _notify_confirm_failure(
                user_id,
                f"❌ استوری {index + 1} منتشر نشد؛ برای حفظ ترتیب استوری‌های بعدی را متوقف کردم.\n{error}",
                reply_markup=_retry_markup(post_id),
            )
            return

        progress[index] = dict(progress[index], status="published", error=None)
        remote_ids.append(remote_id)
        _save_story_fields(user_id, post_id, story_progress=progress)

    if not _post_is_uploading(user_id, post_id):
        return
    _save_story_fields(
        user_id,
        post_id,
        status="pending",
        error_message=None,
        zernio_post_id=remote_ids[0],
        zernio_post_ids=remote_ids,
        media_items=media_items,
        post_type="story",
    )
    bot.send_message(
        user_id,
        f"✅ همهٔ {len(media_items)} استوری به‌ترتیب منتشر شدند.\n"
        f"📱 {post.get('account', '?')}",
        reply_markup=_done_markup(post.get("account_id") or data.get("account_id")),
    )


def _save_story_fields(user_id, post_id, **fields):
    if not update_post_fields(user_id, post_id, **fields):
        raise RuntimeError("ذخیرهٔ وضعیت استوری‌ها ناموفق شد.")


def _get_story_api_key(post, data):
    from zernio import resolve_api_key
    return resolve_api_key(
        account_id=post.get("account_id") or data.get("account_id"),
        api_key=data.get("zernio_api_key"),
        key_index=post.get("account_key_index"),
    )


def _wait_for_story_publish(
    remote_id,
    api_key,
    story_index,
    story_count,
    user_id,
    post_id,
    wait_until=None,
):
    while wait_until and _post_is_uploading(user_id, post_id):
        scheduled_time = datetime.fromisoformat(wait_until).replace(tzinfo=None)
        seconds_until_publish = (
            scheduled_time - tehran_now().replace(tzinfo=None)
        ).total_seconds()
        if seconds_until_publish <= 0:
            break
        threading.Event().wait(min(30, seconds_until_publish))

    consecutive_errors = 0
    while True:
        if not _post_is_uploading(user_id, post_id):
            return None
        status, error = get_scheduled_post_status(remote_id, api_key)
        if status == "published":
            return None
        if status in ("failed", "partial", "cancelled"):
            return error or f"وضعیت انتشار در زرنیو «{status}» است."
        if status in ("scheduled", "publishing", "pending"):
            consecutive_errors = 0
        else:
            consecutive_errors += 1
            if consecutive_errors >= 5:
                return error or "وضعیت انتشار از زرنیو دریافت نشد."
        print(
            f"[story-order] waiting for story {story_index + 1}/{story_count}; "
            f"status={status or 'unknown'}"
        )
        threading.Event().wait(15)


def resume_story_uploads():
    """Resume durable story sequences after a bot process restart."""
    for user_id, post in get_uploading_story_posts():
        data = dict(post)
        data["files"] = post.get("media_files") or []
        try:
            threading.Thread(
                target=_process_post_in_background,
                args=(user_id, post, data),
                daemon=True,
                name=f"story-resume-{user_id}-{post['id']}",
            ).start()
        except RuntimeError as error:
            print(
                f"[ERROR] could not resume story post {post.get('id')}: "
                f"{type(error).__name__}"
            )


def _post_is_uploading(user_id, post_id):
    current = get_user_post(user_id, post_id)
    return bool(current and current.get("status") == "uploading")


def _retry_markup(post_id):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "🔁 اصلاح و زمان‌بندی دوباره", callback_data=f"retryfailed_{post_id}"
    ))
    return markup


def _notify_confirm_failure(user_id, message, reply_markup=None):
    try:
        bot.send_message(user_id, message, reply_markup=reply_markup)
    except Exception as error:
        print(
            f"[ERROR] could not notify user after confirm failure: "
            f"{type(error).__name__}"
        )


def _schedule_failure_message(post_type, response):
    if response == "HTTP 400":
        if post_type == "trial":
            return (
                "زرنیو درخواست ترایال را نپذیرفت (HTTP 400). ویدیو باید شرایط ترایال "
                "اینستاگرام را داشته باشد؛ نوع ویدیو و اتصال پیج را بررسی کن. "
                "پست به‌عنوان ناموفق ثبت شد و می‌توانی بعد از بررسی دوباره تلاش کنی."
            )
        return (
            "زرنیو محتوای ارسالی را نپذیرفت (HTTP 400). نوع فایل و مشخصات پست را "
            "بررسی کن و دوباره تلاش کن."
        )
    if response in ("HTTP 401", "HTTP 403"):
        return (
            f"زرنیو دسترسی زمان‌بندی را رد کرد ({response}). کلید API و اتصال پیج را بررسی کن."
        )
    if response == "HTTP 429":
        return "زرنیو موقتاً درخواست‌ها را محدود کرده است؛ کمی بعد دوباره تلاش کن."
    if isinstance(response, str) and response.startswith("HTTP 5"):
        return f"سرویس زرنیو موقتاً خطا داد ({response})؛ کمی بعد دوباره تلاش کن."
    return f"زرنیو زمان‌بندی را تأیید نکرد ({response}); وضعیت حساب و اتصال شبکه را بررسی کن."


@bot.callback_query_handler(func=lambda c: c.data == "confirm_no")
def cb_cancel(call):
    clear_user_flow(call.message.chat.id)
    bot.delete_message(call.message.chat.id, call.message.message_id)
    bot.send_message(call.message.chat.id, "❌ لغو شد!")


# ─── برنامهٔ هفته، وضعیت موجود و لغو ───

# The week plan and the week status are shown fully in English.
_EN_WEEKDAYS = {0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday",
                4: "Friday", 5: "Saturday", 6: "Sunday"}
_TYPE_LABELS_PLAN = {"reel": "Reel", "trial": "Trial", "feed": "Post", "story": "Story"}


def _account_tz_map():
    try:
        from zernio import get_zernio_accounts
        return {str(a.get("_id")): a.get("timezone") for a in get_zernio_accounts()}
    except Exception:
        return {}


def _client_equiv_suffix(schedule_iso, tz_raw):
    offset, label = _resolve_account_tz(tz_raw)
    if offset is None or not schedule_iso:
        return ""
    try:
        tehran_dt = datetime.fromisoformat(schedule_iso)
    except ValueError:
        return ""
    local_dt = tehran_dt + timedelta(hours=offset - _TEHRAN_OFFSET_HOURS)
    if local_dt == tehran_dt:
        return ""
    when = local_dt.strftime('%H:%M') if local_dt.date() == tehran_dt.date() else local_dt.strftime('%H:%M (%d/%m)')
    return f" ({label} {when})"


@bot.message_handler(commands=['plan'])
def cmd_week_plan(message):
    if not check_access(message):
        return
    show_week_plan(message.chat.id)


def _post_controls(post):
    """Inline edit controls shown under each scheduled post."""
    markup = types.InlineKeyboardMarkup()
    pid = post.get("id")
    if post.get("status") == "pending":
        markup.add(
            types.InlineKeyboardButton("🕒 Change time", callback_data=f"posttime_{pid}"),
            types.InlineKeyboardButton("✏️ Edit caption", callback_data=f"postcaption_{pid}"),
        )
        if post.get("post_type") not in ("trial", "story"):
            markup.add(types.InlineKeyboardButton("🖼 Change cover", callback_data=f"postcover_{pid}"))
        markup.add(types.InlineKeyboardButton("🏷 Mention account", callback_data=f"postmention_{pid}"))
        markup.add(types.InlineKeyboardButton("🗑 Cancel this post", callback_data=f"cancelpost_{pid}"))
    elif post.get("status") == "failed":
        markup.add(types.InlineKeyboardButton(
            "🔁 Fix and reschedule", callback_data=f"retryfailed_{pid}"
        ))
    return markup


def _send_account_picker(user_id, prompt, prefix):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📋 All accounts", callback_data=f"{prefix}_all"))
    for acc in get_zernio_accounts():
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        markup.add(types.InlineKeyboardButton(
            f"📱 {name}", callback_data=f"{prefix}_acc_{acc.get('_id', '')}"))
    bot.send_message(user_id, prompt, reply_markup=markup)


def show_week_plan(user_id):
    """Entry point: let the user pick one account or all, then render the plan."""
    _send_account_picker(user_id, "🗓 Which account's plan do you want?", "wp")


@bot.callback_query_handler(func=lambda c: c.data == "wp_all" or c.data.startswith("wp_acc_"))
def cb_week_plan_filter(call):
    user_id = call.message.chat.id
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    account_filter = None if call.data == "wp_all" else call.data[len("wp_acc_"):]
    bot.answer_callback_query(call.id)
    try:
        render_week_plan(user_id, account_filter)
    except Exception as e:
        _report_error(user_id, "نمایش برنامهٔ هفته", e)


def render_week_plan(user_id, account_filter=None):
    """Read the queue LIVE from Zernio (source of truth), so every scheduled
    post shows — even ones the local DB doesn't have. Edit buttons attach when
    a local record matches the Zernio post id."""
    from zernio import list_scheduled_posts
    now = tehran_now().replace(tzinfo=None)

    accounts = get_zernio_accounts()
    if account_filter:
        accounts = [a for a in accounts if str(a.get("_id")) == str(account_filter)]
    if not accounts:
        bot.send_message(user_id, "❌ No account found.")
        return

    # local records (to attach edit controls + fast media preview)
    local_by_zid = {}
    try:
        for lp in (get_user_posts(user_id) or []):
            zid = lp.get("zernio_post_id")
            if zid:
                local_by_zid[str(zid)] = lp
    except Exception:
        pass

    tzmap = _account_tz_map()
    items = []  # (tehran_dt, zpost, account_name)
    errors = []  # (account_name, error_str)
    for acc in accounts:
        aid = acc.get("_id")
        key = acc.get("_zernio_api_key")
        aname = acc.get("name") or aid
        zposts, err = list_scheduled_posts(aid, key)
        if err:
            errors.append((aname, err))
        for zp in zposts:
            teh = _utc_to_tehran(zp.get("scheduled_utc"))
            if teh is None:
                continue
            if teh >= now - timedelta(minutes=2):
                items.append((teh, zp, aname))
    items.sort(key=lambda x: x[0])

    _send_read_errors(user_id, errors)

    if not items:
        if not errors:
            bot.send_message(user_id, "🗓 No scheduled posts in the Zernio queue.")
        return

    n_story = sum(1 for _, zp, _ in items if zp.get("post_type") == "story")
    n_post = len(items) - n_story
    scope = "All accounts" if not account_filter else (items[0][2] or "this page")
    bot.send_message(
        user_id,
        f"🗓 Upcoming posts (live from Zernio) — {scope}\n"
        f"Total: {n_post} posts/reels/trials, {n_story} stories",
    )

    cur_date = None
    for teh, zp, aname in items:
        day = teh.date()
        if day != cur_date:
            cur_date = day
            bot.send_message(user_id, f"📆 {_EN_WEEKDAYS[day.weekday()]} {day.strftime('%d/%m')}")

        local = local_by_zid.get(zp.get("zernio_id"))
        detail = _post_detail(teh, zp, aname, tzmap)
        if not local:
            detail += "\nℹ️ This post is in Zernio but has no local record, so it can't be edited here."
        files = (local or {}).get("media_files") or []
        _send_post_card(
            user_id, detail, zp,
            local_cover=(local or {}).get("cover_url"),
            local_file=files[0] if files else None,
            kb=_post_controls(local) if local else None,
        )


def _utc_to_tehran(iso):
    """Parse a Zernio UTC timestamp into a naive Tehran datetime, or None."""
    if not iso:
        return None
    try:
        parsed = datetime.fromisoformat(str(iso).replace("Z", "").split("+")[0].split(".")[0])
    except ValueError:
        return None
    return parsed + TEHRAN_OFFSET


def _send_read_errors(user_id, errors):
    """Tell the user plainly when a live read failed — they have no Zernio access."""
    if errors:
        lines = ["⚠️ Could not read some pages live from Zernio:"]
        lines += [f"• {aname}: {err}" for aname, err in errors]
        bot.send_message(user_id, "\n".join(lines))


def _post_detail(teh, zp, aname, tzmap):
    label = _TYPE_LABELS_PLAN.get(zp.get("post_type"), "Post")
    equiv = _client_equiv_suffix(teh.isoformat(), tzmap.get(str(zp.get("account_id"))))
    caption = (zp.get("caption") or "").strip().replace("\n", " ")
    caption = caption[:120] + "…" if len(caption) > 120 else caption
    detail = f"🕒 {teh.strftime('%H:%M')}{equiv} — {label}\n📱 {aname}"
    if caption:
        detail += f"\n📝 {caption}"
    return detail


def _send_post_card(user_id, detail, zp, local_cover=None, local_file=None, kb=None):
    """Send one post with the best preview we have."""
    # 0) A dedicated cover first — that's what actually appears on the grid.
    if local_cover:
        try:
            bot.send_photo(user_id, local_cover, caption="🖼 Cover:\n" + detail, reply_markup=kb)
            return
        except Exception as e:
            print(f"[week-view] local cover send failed: {e}")
    # 1) Local file we already have in Telegram → fastest, most reliable.
    if local_file and local_file.get("file_id"):
        send = {"video": bot.send_video, "document": bot.send_document}.get(
            local_file.get("type"), bot.send_photo)
        try:
            send(user_id, local_file["file_id"], caption=detail, reply_markup=kb)
            return
        except Exception as e:
            print(f"[week-view] local media send failed: {e}")
    # 2) No local file (e.g. created directly in Zernio) → show the cover from
    #    Zernio so we still SEE what the post looks like.
    cover = zp.get("cover_url") or zp.get("media_url")
    if cover:
        try:
            bot.send_photo(user_id, cover, caption=detail, reply_markup=kb)
            return
        except Exception as e:
            print(f"[week-view] zernio cover send failed: {e}")
            # Couldn't render as a photo (e.g. a raw video URL) → give the link.
            detail += f"\n🖼 Cover/media: {cover}"
    bot.send_message(user_id, detail, reply_markup=kb)


# ─── وضعیت موجود: what was published this week, per page ───

@bot.message_handler(commands=['week_status'])
def cmd_week_status(message):
    if not check_access(message):
        return
    show_week_status(message.chat.id)


def show_week_status(user_id):
    _send_account_picker(user_id, "📊 Which account's status do you want?", "ws")


@bot.callback_query_handler(func=lambda c: c.data == "ws_all" or c.data.startswith("ws_acc_"))
def cb_week_status_filter(call):
    user_id = call.message.chat.id
    try:
        bot.delete_message(user_id, call.message.message_id)
    except Exception:
        pass
    account_filter = None if call.data == "ws_all" else call.data[len("ws_acc_"):]
    bot.answer_callback_query(call.id)
    try:
        render_week_status(user_id, account_filter)
    except Exception as e:
        _report_error(user_id, "نمایش وضعیت موجود", e)


def current_week_bounds(now):
    """Saturday 00:00 of the current week and of the next one (Tehran time)."""
    start = datetime.combine(
        now.date() - timedelta(days=(now.weekday() - 5) % 7), time())
    return start, start + timedelta(days=7)


def _local_media_by_zernio_id(user_id):
    """zernio post id -> (cover_url, telegram file) for posts this bot sent."""
    media = {}
    for post in get_user_posts(user_id) or []:
        files = sorted(post.get("media_files") or [], key=lambda f: f.get("message_id", 0))
        # A story batch is one local record but one Zernio post per file.
        ids = post.get("zernio_post_ids") or [post.get("zernio_post_id")]
        for index, zid in enumerate(ids):
            if zid:
                media[str(zid)] = (
                    post.get("cover_url"), files[index] if index < len(files) else None)
    return media


def render_week_status(user_id, account_filter=None):
    """Show, page by page, what was published this week (live from Zernio)."""
    from zernio import list_published_posts
    accounts = get_zernio_accounts()
    if account_filter:
        accounts = [a for a in accounts if str(a.get("_id")) == str(account_filter)]
    if not accounts:
        bot.send_message(user_id, "❌ No account found.")
        return

    start, end = current_week_bounds(tehran_now().replace(tzinfo=None))
    bot.send_message(
        user_id,
        f"📊 Published this week (live from Zernio)\n"
        f"Saturday {start.strftime('%d/%m')} → Saturday {end.strftime('%d/%m')}",
    )
    local_media = _local_media_by_zernio_id(user_id)
    tzmap = {str(a.get("_id")): a.get("timezone") for a in accounts}
    errors = []
    for acc in accounts:
        aname = acc.get("name") or acc.get("_id")
        zposts, err = list_published_posts(
            acc.get("_id"), acc.get("_zernio_api_key"), since_utc=start - TEHRAN_OFFSET)
        if err:
            # Never show a partial read as if it were the whole week.
            errors.append((aname, err))
            continue
        items = []
        for zp in zposts:
            teh = _utc_to_tehran(zp.get("published_utc") or zp.get("scheduled_utc"))
            if teh is not None and start <= teh < end:
                items.append((teh, zp))
        items.sort(key=lambda item: item[0])
        if not items:
            bot.send_message(user_id, f"📱 {aname}\nNothing published this week.")
            continue

        n_story = sum(1 for _, zp in items if zp.get("post_type") == "story")
        days = list(dict.fromkeys(teh.date() for teh, _ in items))
        bot.send_message(
            user_id,
            f"📱 {aname}\n"
            f"Total: {len(items) - n_story} posts/reels/trials, {n_story} stories\n"
            f"Days: {', '.join(_EN_WEEKDAYS[d.weekday()] for d in days)}",
        )
        cur_date = None
        for teh, zp in items:
            if teh.date() != cur_date:
                cur_date = teh.date()
                bot.send_message(
                    user_id, f"📆 {_EN_WEEKDAYS[cur_date.weekday()]} {cur_date.strftime('%d/%m')}")
            cover, file = local_media.get(zp.get("zernio_id"), (None, None))
            _send_post_card(
                user_id, _post_detail(teh, zp, aname, tzmap), zp,
                local_cover=cover, local_file=file)
    _send_read_errors(user_id, errors)


@bot.callback_query_handler(func=lambda c: c.data.startswith("retryfailed_"))
def cb_retry_failed_post(call):
    user_id = call.message.chat.id
    try:
        post_id = int(call.data.rsplit("_", 1)[1])
    except (ValueError, IndexError):
        bot.answer_callback_query(call.id, "پست معتبر نیست.", show_alert=True)
        return

    post = get_user_post(user_id, post_id)
    if not post or post.get("status") != "failed":
        bot.answer_callback_query(
            call.id, "این پست دیگر در وضعیت خطا نیست.", show_alert=True
        )
        return

    files = sorted(
        (dict(item) for item in post.get("media_files", [])),
        key=lambda item: item.get("message_id", 0),
    )
    clear_user_flow(user_id)
    user_data[user_id] = {
        "files": files,
        "post_type": post.get("post_type") or "feed",
        "caption": post.get("caption", ""),
        "content_model": post.get("content_model"),
        "collection_complete": bool(files),
        "content_type_prompted": bool(files),
    }
    bot.answer_callback_query(call.id)

    if files:
        bot.send_message(
            user_id,
            "محتوای ناموفق بازیابی شد. می‌توانی رسانه، کپشن و زمان را بررسی یا اصلاح کنی:",
        )
        continue_after_type(user_id)
    else:
        bot.send_message(
            user_id,
            "رسانهٔ پست قدیمی ذخیره نشده است. فایل‌ها را دوباره بفرست و /done بزن؛ "
            "سپس پیج، کپشن و زمان‌بندی را انتخاب کن.",
        )


def _resolve_zernio_post(user_id, post):
    if post.get("zernio_post_id"):
        return post
    if not post.get("account_id") or not post.get("schedule_iso"):
        return None

    from zernio import resolve_api_key, ZERNIO_API_KEYS

    # First try account_id map, then saved key_index, then brute-force
    resolved = resolve_api_key(
        account_id=post.get("account_id"),
        key_index=post.get("account_key_index"),
    )
    if resolved:
        match = find_scheduled_post(
            post["account_id"],
            post.get("caption", ""),
            post["schedule_iso"],
            resolved,
        )
        if match:
            remote_id, post_type = match
            update_post_fields(
                user_id, post["id"],
                zernio_post_id=remote_id, post_type=post_type,
            )
            post.update({"zernio_post_id": remote_id, "post_type": post_type})
            return post

    # Brute-force: try every key (only when map didn't help)
    for api_key in ZERNIO_API_KEYS:
        if api_key == resolved:
            continue
        match = find_scheduled_post(
            post["account_id"],
            post.get("caption", ""),
            post["schedule_iso"],
            api_key,
        )
        if match:
            remote_id, post_type = match
            update_post_fields(
                user_id, post["id"],
                zernio_post_id=remote_id, post_type=post_type,
            )
            post.update({"zernio_post_id": remote_id, "post_type": post_type})
            return post
    return None


def _find_editable_post(user_id, post_id):
    post = get_user_post(user_id, post_id)
    if not post or post.get("status") != "pending":
        return None
    return _resolve_zernio_post(user_id, post)


def _ask_post_edit(call, edit_type, prompt):
    user_id = call.message.chat.id
    try:
        post_id = int(call.data.split("_", 1)[1])
    except (ValueError, IndexError):
        bot.answer_callback_query(call.id, "پست معتبر نیست.", show_alert=True)
        return
    if not _find_editable_post(user_id, post_id):
        bot.answer_callback_query(
            call.id, "این پست دیگر قابل ویرایش نیست یا از نسخهٔ قدیمی است.",
            show_alert=True,
        )
        return
    post_edit_data[user_id] = {"post_id": post_id, "type": edit_type}
    message = bot.send_message(user_id, prompt)
    handlers = {
        "caption": step_post_caption,
        "time": step_post_time,
        "cover": step_post_cover,
        "mention": step_post_mention,
    }
    bot.register_next_step_handler(message, handlers[edit_type])
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("postcaption_"))
def cb_post_caption(call):
    _ask_post_edit(call, "caption", "کپشن جدید را بفرست؛ برای لغو /cancel بزن.")


@bot.callback_query_handler(func=lambda c: c.data.startswith("posttime_"))
def cb_post_time(call):
    _ask_post_edit(
        call,
        "time",
        "زمان جدید را به شکل YYYY-MM-DD HH:MM بفرست (مثال: 2026-12-10 19:00).",
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("postcover_"))
def cb_post_cover(call):
    _ask_post_edit(call, "cover", "عکس کاور جدید را بفرست؛ برای لغو /cancel بزن.")


@bot.callback_query_handler(func=lambda c: c.data.startswith("postmention_"))
def cb_post_mention(call):
    _ask_post_edit(
        call,
        "mention",
        "آیدیِ اینستاگرامِ اکانت(ها) را بفرست تا در این پست تگ/منشن شوند "
        "(چندتا با فاصله یا کاما). برای پاک‌کردنِ همه «حذف» و برای لغو /cancel بزن.",
    )


def step_post_mention(message):
    user_id = message.chat.id
    edit, post = _get_post_edit_data(message, "mention")
    if not edit:
        return
    text = (message.text or "").strip()
    post_edit_data.pop(user_id, None)
    if text in ("حذف", "پاک", "delete", "clear"):
        _start_post_update(user_id, post, {"mentions": []})
        return
    raw = re.split(r"[\s,،]+", text)
    cleaned = []
    seen = set()
    for r in raw:
        u = r.strip().lstrip("@").strip().split("/")[-1].split("?")[0].strip()
        if u and u.lower() not in seen and re.match(r"^[A-Za-z0-9._]{1,30}$", u):
            seen.add(u.lower())
            cleaned.append(u)
    if not cleaned:
        bot.send_message(user_id, "آیدیِ معتبری پیدا نشد؛ تغییری اعمال نشد.")
        return
    _start_post_update(user_id, post, {"mentions": cleaned[:20]})


def _get_post_edit_data(message, expected_type):
    user_id = message.chat.id
    if _flow_command(message):
        post_edit_data.pop(user_id, None)
        return None, None
    edit = post_edit_data.get(user_id)
    if not edit or edit.get("type") != expected_type:
        return None, None
    if (message.text or "").strip().split("@", 1)[0] == "/cancel":
        post_edit_data.pop(user_id, None)
        bot.send_message(user_id, "ویرایش لغو شد.")
        return None, None
    post = _find_editable_post(user_id, edit["post_id"])
    if not post:
        post_edit_data.pop(user_id, None)
        bot.send_message(user_id, "این پست دیگر قابل ویرایش نیست.")
        return None, None
    return edit, post


def _start_post_update(user_id, post, update_values, cover_file=None):
    try:
        threading.Thread(
            target=_update_post_in_background,
            args=(user_id, post, update_values, cover_file),
            daemon=True,
            name=f"post-edit-{user_id}-{post['id']}",
        ).start()
        bot.send_message(
            user_id,
            f"✅ تغییر پست {post['id']} شروع شد؛ نتیجه را همین‌جا می‌فرستم.",
        )
    except RuntimeError as error:
        print(f"[ERROR] could not start post edit: {type(error).__name__}")
        bot.send_message(user_id, "شروع ویرایش انجام نشد؛ دوباره تلاش کن.")


def step_post_caption(message):
    user_id = message.chat.id
    edit, post = _get_post_edit_data(message, "caption")
    if not edit:
        return
    caption = (message.text or "").strip()
    if not caption:
        prompt = bot.send_message(user_id, "کپشن خالی است؛ متن جدید را بفرست:")
        bot.register_next_step_handler(prompt, step_post_caption)
        return
    post_edit_data.pop(user_id, None)
    _start_post_update(user_id, post, {"content": caption})


def step_post_time(message):
    user_id = message.chat.id
    edit, post = _get_post_edit_data(message, "time")
    if not edit:
        return
    try:
        new_time = datetime.strptime((message.text or "").strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        prompt = bot.send_message(
            user_id, "فرمت درست نیست. مثل 2026-12-10 19:00 بفرست:"
        )
        bot.register_next_step_handler(prompt, step_post_time)
        return
    if new_time <= tehran_now().replace(tzinfo=None):
        prompt = bot.send_message(user_id, "زمان باید در آینده باشد؛ زمان دیگری بفرست:")
        bot.register_next_step_handler(prompt, step_post_time)
        return

    for other in get_user_posts(user_id):
        if str(other.get("id")) == str(post["id"]):
            continue
        if str(other.get("account_id")) != str(post.get("account_id")):
            continue
        if str(other.get("schedule_iso") or "")[:10] == new_time.date().isoformat():
            prompt = bot.send_message(
                user_id, "برای این پیج در آن روز پست دیگری هست؛ زمان دیگری بفرست:"
            )
            bot.register_next_step_handler(prompt, step_post_time)
            return

    post_edit_data.pop(user_id, None)
    _start_post_update(
        user_id,
        post,
        {
            "scheduled_for": new_time.isoformat(timespec="seconds"),
            "schedule_iso": new_time.isoformat(timespec="seconds"),
            "schedule_time": (
                f"{FARSI_DAYS[new_time.weekday()]} {new_time.day}/{new_time.month} "
                f"ساعت {new_time.hour:02d}:{new_time.minute:02d}"
            ),
        },
    )


def step_post_cover(message):
    user_id = message.chat.id
    edit, post = _get_post_edit_data(message, "cover")
    if not edit:
        return
    photo = getattr(message, "photo", None)
    document = getattr(message, "document", None)
    if photo:
        file_id = photo[-1].file_id
    elif document and (document.mime_type or "").startswith("image/"):
        file_id = document.file_id
    else:
        prompt = bot.send_message(user_id, "کاور باید عکس باشد؛ عکس را بفرست:")
        bot.register_next_step_handler(prompt, step_post_cover)
        return
    post_edit_data.pop(user_id, None)
    _start_post_update(user_id, post, {}, cover_file=file_id)


def _update_post_in_background(user_id, post, update_values, cover_file):
    try:
        _apply_post_update(user_id, post, update_values, cover_file)
    except Exception as error:
        print(f"[ERROR] post edit {post['id']} failed: {type(error).__name__}")
        message = f"ویرایش پست کامل نشد: {type(error).__name__}"
        update_post_fields(user_id, post["id"], error_message=message)
        _notify_confirm_failure(
            user_id,
            f"❌ ویرایش پست {post['id']} انجام نشد.\nدلیل: {type(error).__name__}",
        )


def _apply_post_update(user_id, post, update_values, cover_file):
    from zernio import resolve_api_key

    post_id = post["id"]
    api_key = resolve_api_key(
        account_id=post.get("account_id"),
        api_key=post.get("zernio_api_key"),
        key_index=post.get("account_key_index"),
    )
    if not api_key:
        error = "کلید زرنیو برای این پیج پیدا نشد."
        update_post_fields(user_id, post_id, error_message=error)
        _notify_confirm_failure(user_id, f"❌ پست {post_id}: {error}")
        return

    cover_url = None
    if cover_file:
        cover_url, error = upload_media(
            bot, cover_file, "image", api_key=api_key
        )
        if not cover_url:
            update_post_fields(user_id, post_id, error_message=f"آپلود کاور: {error}")
            _notify_confirm_failure(
                user_id, f"❌ کاور پست {post_id} تغییر نکرد.\nدلیل: {error}"
            )
            return

    success, response = update_scheduled_post(
        post["zernio_post_id"],
        post.get("account_id"),
        api_key,
        content=update_values.get("content"),
        scheduled_for=update_values.get("scheduled_for"),
        cover_url=cover_url,
        post_type=post.get("post_type", "feed"),
        mentions=update_values.get("mentions"),
    )
    # Bad/private mention shouldn't block the edit — retry without touching tags.
    mention_dropped = False
    if not success and update_values.get("mentions") is not None:
        print("[post-edit] retrying without mentions after failure")
        success, response = update_scheduled_post(
            post["zernio_post_id"],
            post.get("account_id"),
            api_key,
            content=update_values.get("content"),
            scheduled_for=update_values.get("scheduled_for"),
            cover_url=cover_url,
            post_type=post.get("post_type", "feed"),
            mentions=None,
        )
        mention_dropped = success
    if not success:
        update_post_fields(
            user_id, post_id, error_message=f"ویرایش در زرنیو ناموفق شد ({response})."
        )
        _notify_confirm_failure(
            user_id,
            f"❌ تغییر پست {post_id} انجام نشد ({response}).",
        )
        return

    fields = dict(update_values)
    if cover_url:
        fields["cover_url"] = cover_url
    fields["error_message"] = None
    update_post_fields(user_id, post_id, **fields)
    note = (
        "\n⚠️ منشن‌ها اعمال نشد (آیدی نامعتبر/خصوصی)؛ بقیهٔ تغییرات ذخیره شد."
    ) if mention_dropped else ""
    bot.send_message(user_id, f"✅ تغییرات پست {post_id} ذخیره شد.{note}")


@bot.message_handler(commands=['cancel_post'])
def cmd_cancel(message):
    posts = get_user_posts(message.chat.id)
    if not posts:
        bot.send_message(message.chat.id, "هیچ پستی نیست.")
        return
    markup = types.InlineKeyboardMarkup()
    for p in posts:
        markup.add(types.InlineKeyboardButton(
            f"🗑️ {p['schedule_time']} - {p['caption'][:20]}...",
            callback_data=f"cancelpost_{p['id']}"))
    bot.send_message(message.chat.id, "کدوم رو لغو کنم؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('cancelpost_'))
def cb_cancel_post(call):
    post_id = int(call.data.replace('cancelpost_', ''))
    if cancel_post(post_id, user_id=call.message.chat.id):
        bot.delete_message(call.message.chat.id, call.message.message_id)
        bot.send_message(call.message.chat.id, "✅ لغو شد!")
    else:
        bot.answer_callback_query(call.id, "❌ خطا!", show_alert=True)


if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    resume_story_uploads()
    bot.infinity_polling()
