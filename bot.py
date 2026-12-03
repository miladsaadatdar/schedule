import mimetypes
import os
import threading

import telebot
from telebot import types
from datetime import date, datetime, time, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()

from database import save_post, get_user_posts, cancel_post, update_post_status
from zernio import schedule_post_on_zernio, upload_media, get_zernio_accounts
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

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

user_data = {}
user_data_lock = threading.RLock()
scheduling_lock = threading.Lock()
media_feedback_timers = {}
template_setup_data = {}
content_model_setup_data = {}

ALLOWED_USERS = [int(x) for x in os.getenv("ALLOWED_USERS", "").split(",") if x.strip()]

TEHRAN_OFFSET = timedelta(hours=3, minutes=30)

def tehran_now():
    return datetime.now(timezone.utc) + TEHRAN_OFFSET

FARSI_DAYS = {0: 'دوشنبه', 1: 'سه‌شنبه', 2: 'چهارشنبه',
              3: 'پنج‌شنبه', 4: 'جمعه', 5: 'شنبه', 6: 'یکشنبه'}


def check_access(message):
    if ALLOWED_USERS and message.chat.id not in ALLOWED_USERS:
        bot.send_message(message.chat.id, "⛔ شما دسترسی به این ربات ندارید.")
        return False
    return True


# ─── دستورات ───

def main_menu():
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📅 زمان‌بندی محتوا", callback_data="menu_schedule"))
    markup.add(types.InlineKeyboardButton("✍️ نمونه کپشن هر پیج", callback_data="menu_caption_templates"))
    markup.add(types.InlineKeyboardButton("⚙️ روزها و ساعت‌های انتشار", callback_data="menu_schedule_settings"))
    markup.add(types.InlineKeyboardButton("🎬 مدل‌های محتوای پیج‌ها", callback_data="menu_content_models"))
    markup.add(
        types.InlineKeyboardButton("📅 لیست پست‌ها", callback_data="menu_list"),
        types.InlineKeyboardButton("🗑 لغو پست", callback_data="menu_cancel")
    )
    return markup


@bot.message_handler(commands=['start'])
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
    'menu_schedule', 'menu_feed', 'menu_story', 'menu_list', 'menu_cancel',
    'menu_caption_templates', 'menu_schedule_settings', 'menu_content_models',
    'menu_home'
))
def cb_menu(call):
    user_id = call.message.chat.id
    try:
        if call.data in ('menu_schedule', 'menu_feed', 'menu_story'):
            bot.delete_message(user_id, call.message.message_id)
            start_collection(user_id)
        elif call.data == 'menu_list':
            bot.delete_message(user_id, call.message.message_id)
            cmd_list(call.message)
        elif call.data == 'menu_caption_templates':
            bot.delete_message(user_id, call.message.message_id)
            show_template_account_picker(user_id)
        elif call.data == 'menu_schedule_settings':
            bot.delete_message(user_id, call.message.message_id)
            show_schedule_settings(user_id)
        elif call.data == 'menu_content_models':
            bot.delete_message(user_id, call.message.message_id)
            show_content_model_account_picker(user_id)
        elif call.data == 'menu_home':
            bot.delete_message(user_id, call.message.message_id)
            content_model_setup_data.pop(user_id, None)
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
        bot.clear_step_handler_by_chat_id(user_id)


def _flow_command(message):
    if not message.text:
        return None
    parts = message.text.strip().split(maxsplit=1)
    if not parts:
        return None
    command = parts[0].split("@", 1)[0]
    if command == "/start":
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


def ask_content_type(user_id):
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("📱 پست", callback_data="vtype_feed"),
        types.InlineKeyboardButton("📷 استوری", callback_data="vtype_story"),
        types.InlineKeyboardButton("⚡ ترایال", callback_data="vtype_trial")
    )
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
        print(f"[ERROR] cb_video_type: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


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

    if has_video and post_type != 'story':
        msg = bot.send_message(
            user_id,
            "📸 عکس کاور (thumbnail) اختیاری است؛ عکس بفرست یا /skip یا /done بزن:"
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
        else:
            msg = bot.send_message(user_id, "عکس بفرست یا /skip یا /done بزن:")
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
        platform = acc.get("platform", "")
        acc_id = acc.get("_id", "")
        key_index = acc.get("_zernio_key_index", 0)
        label = f"📱 {name} (زرنیو {key_index + 1})"
        if platform:
            label += f" ({platform})"
        markup.add(types.InlineKeyboardButton(
            label, callback_data=f"acc_{key_index}_{acc_id}"
        ))

    bot.send_message(user_id, "کدوم پیج؟", reply_markup=markup)


def show_template_account_picker(user_id):
    accounts = get_zernio_accounts()
    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانتی متصل نیست!\nاز پنل مدیریت وصل کن.")
        return

    markup = types.InlineKeyboardMarkup()
    for acc in accounts:
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        platform = acc.get("platform", "")
        acc_id = acc.get("_id", "")
        key_index = acc.get("_zernio_key_index", 0)
        label = f"📱 {name} (زرنیو {key_index + 1})"
        if platform:
            label += f" ({platform})"
        markup.add(types.InlineKeyboardButton(
            label, callback_data=f"templateacc_{key_index}_{acc_id}"
        ))
    bot.send_message(user_id, "نمونهٔ کپشن کدام پیج را می‌خواهی مدیریت کنی؟", reply_markup=markup)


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


@bot.callback_query_handler(func=lambda c: c.data.startswith('acc_'))
def cb_account(call):
    try:
        user_id = call.message.chat.id
        _, key_index, acc_id = call.data.split('_', 2)
        key_index = int(key_index)
        from zernio import ZERNIO_API_KEYS
        user_data[user_id]['account_id'] = acc_id
        user_data[user_id]['account_key_index'] = key_index
        user_data[user_id]['zernio_api_key'] = ZERNIO_API_KEYS[key_index]
        acc_name = acc_id
        if call.message.reply_markup:
            for row in call.message.reply_markup.keyboard:
                for btn in row:
                    if btn.callback_data == call.data:
                        acc_name = btn.text
        user_data[user_id]['account_name'] = acc_name
        bot.delete_message(user_id, call.message.message_id)
        if user_data[user_id].get('post_type') == 'story':
            user_data[user_id]['caption'] = ''
            show_publish_picker(user_id)
        else:
            show_content_model_picker(user_id)
    except Exception as e:
        print(f"[ERROR] cb_account: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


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
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "✨ تولید کپشن بر اساس موضوع", callback_data="caption_auto"
    ))
    markup.add(types.InlineKeyboardButton(
        "✍️ نوشتن کپشن دستی", callback_data="caption_manual"
    ))
    bot.send_message(user_id, "برای کپشن چه‌کار کنیم؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data in ("caption_auto", "caption_manual"))
def cb_caption_mode(call):
    user_id = call.message.chat.id
    data = user_data.get(user_id)
    if not data or not data.get("account_id"):
        bot.answer_callback_query(call.id, "فرایند زمان‌بندی پیدا نشد.", show_alert=True)
        return
    bot.delete_message(user_id, call.message.message_id)
    if call.data == "caption_manual":
        message = bot.send_message(user_id, "📝 کپشن بنویس:")
        bot.register_next_step_handler(message, step_caption)
    else:
        try:
            template = get_caption_template(
                user_id, data["account_id"], data["account_key_index"]
            )
        except CaptionWriterError as error:
            bot.send_message(user_id, f"❌ {error}")
            bot.answer_callback_query(call.id)
            return
        if not template:
            data["awaiting_caption_template"] = True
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
    message = bot.send_message(
        user_id,
        "موضوع ویدیو یا پست را در چند خط توضیح بده تا بر اساس الگوی همین پیج کپشن پیشنهاد کنم:",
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
    data = user_data.get(user_id)
    if not data or not data.get("account_id"):
        bot.send_message(user_id, "فرایند زمان‌بندی منقضی شده است؛ دوباره شروع کن.")
        return
    try:
        template = get_caption_template(
            user_id, data["account_id"], data["account_key_index"]
        )
        caption = generate_caption(topic, template)
    except CaptionWriterError as error:
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(
            "🔄 تلاش دوباره", callback_data="caption_regenerate"
        ))
        markup.add(types.InlineKeyboardButton(
            "✍️ نوشتن کپشن دستی", callback_data="caption_manual"
        ))
        bot.send_message(user_id, f"❌ {error}", reply_markup=markup)
        return
    data["caption"] = caption
    data["caption_topic"] = topic
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "✅ استفاده از این کپشن", callback_data="caption_accept"
    ))
    markup.add(types.InlineKeyboardButton(
        "✏️ ویرایش دستی", callback_data="caption_edit_generated"
    ))
    markup.add(types.InlineKeyboardButton(
        "🔄 پیشنهاد دوباره", callback_data="caption_regenerate"
    ))
    bot.send_message(user_id, f"✨ پیشنهاد کپشن:\n\n{caption}", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data in (
    "caption_accept", "caption_edit_generated", "caption_regenerate"
))
def cb_caption_result(call):
    user_id = call.message.chat.id
    data = user_data.get(user_id)
    if not data:
        bot.answer_callback_query(call.id, "فرایند زمان‌بندی پیدا نشد.", show_alert=True)
        return
    bot.delete_message(user_id, call.message.message_id)
    if call.data == "caption_accept":
        show_publish_picker(user_id)
    elif call.data == "caption_edit_generated":
        message = bot.send_message(user_id, "کپشن دلخواهت را بفرست:")
        bot.register_next_step_handler(message, step_caption)
    else:
        _ask_caption_topic(user_id)
    bot.answer_callback_query(call.id)


def step_caption(message):
    user_id = message.chat.id
    if _flow_command(message):
        return
    parts = message.text.strip().split(maxsplit=1) if message.text else []
    if parts and parts[0].split("@", 1)[0] == "/done":
        msg = bot.send_message(user_id, "در مرحله نوشتن کپشن هستی؛ متن کپشن را بفرست.")
        bot.register_next_step_handler(msg, step_caption)
        return
    user_data[user_id]['caption'] = message.text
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
            "❌ در ۱۲ هفتهٔ آینده اسلات خالی پیدا نشد.",
            reply_markup=markup,
        )


def get_available_schedule_slots(user_id, account_id, now=None, limit=6):
    """Return upcoming weekly slots on dates with no pending post for this account."""
    now = (now or tehran_now()).replace(tzinfo=None)
    posts = get_user_posts(user_id)
    settings = get_schedule_settings(user_id)
    data = user_data.get(user_id, {})
    account_name = data.get("account_name")
    reserved_dates = set()

    for post in posts:
        post_account_id = post.get("account_id")
        if post_account_id:
            if str(post_account_id) != str(account_id):
                continue
        elif post.get("account") != account_name:
            continue

        schedule_value = post.get("schedule_iso") or post.get("schedule_time", "")
        try:
            reserved_dates.add(date.fromisoformat(str(schedule_value)[:10]))
        except ValueError:
            continue

    slots = []
    for day_offset in range(84):
        candidate_date = now.date() + timedelta(days=day_offset)
        if candidate_date.weekday() not in settings["weekdays"]:
            continue
        if candidate_date in reserved_dates:
            continue
        for hour in settings["hours"]:
            candidate_time = datetime.combine(candidate_date, time(hour=hour))
            if candidate_time <= now:
                continue
            slots.append({
                "date": candidate_date.isoformat(),
                "hour": hour,
                "schedule_iso": f"{candidate_date.isoformat()}T{hour:02d}:00:00",
            })
        if len({slot["date"] for slot in slots}) >= limit:
            break
    return slots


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

    bot.send_message(user_id, "📅 کی استوری بشه؟", reply_markup=markup)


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
            show_confirm(user_id)
        else:
            user_data[user_id]['selected_date'] = call.data.replace('day_', '')
            user_data[user_id]['schedule_fixed_slot'] = False
            show_time_picker(user_id, user_data[user_id]['selected_date'])
    except Exception as e:
        print(f"[ERROR] cb_day: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


def show_time_picker(user_id, selected_date):
    markup = types.InlineKeyboardMarkup(row_width=4)
    btns = []
    for hour in range(6, 24):
        btns.append(types.InlineKeyboardButton(
            f"{hour:02d}:00", callback_data=f"time_{selected_date}_{hour:02d}"))
    markup.add(*btns)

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

        bot.delete_message(user_id, call.message.message_id)
        show_confirm(user_id)
    except Exception as e:
        print(f"[ERROR] cb_time: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


def show_confirm(user_id):
    data = user_data[user_id]
    file_count = len(data.get('files', []))
    pt = data.get('post_type', 'feed')
    post_type_label = {"reel": "ریلز", "trial": "ترایال", "feed": "پست", "story": "استوری"}.get(pt, "پست")
    media_label = f"{file_count} فایل (اسلایدی)" if file_count > 1 else ('ویدیو' if data.get('files', [{}])[0].get('type') == 'video' else 'عکس')
    schedule_display = data.get('schedule_display', '')

    lines = ["✅ خلاصه:\n"]
    if data.get('caption'):
        lines.append(f"📝 {data['caption'][:100]}")
    lines.append(f"📅 {schedule_display}")
    lines.append(f"📱 {data.get('account_name', '?')}")
    lines.append(f"🎬 {post_type_label} — {media_label}")
    if data.get("content_model"):
        lines.append(f"🏷 مدل محتوا: {data['content_model']}")
    lines.append("\nتایید می‌کنی؟")

    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("✅ تایید", callback_data="confirm_yes"),
        types.InlineKeyboardButton("❌ لغو", callback_data="confirm_no"))
    bot.send_message(user_id, "\n".join(lines), reply_markup=markup)


# ─── تایید و آپلود ───

@bot.callback_query_handler(func=lambda c: c.data == "confirm_yes")
def cb_confirm(call):
    try:
        user_id = call.message.chat.id
        flow_data = user_data.get(user_id)
        data = flow_data or {}

        bot.delete_message(user_id, call.message.message_id)

        files = data.get('files', [])
        if not files:
            bot.send_message(user_id, "❌ فایلی نیست! از اول شروع کن.")
            return
        if data.get("post_type", "feed") != "story" and not data.get(
            "schedule_fixed_slot"
        ):
            bot.send_message(
                user_id, "برای پست‌ها باید یکی از اسلات‌های هفتگی را انتخاب کنی."
            )
            show_publish_picker(user_id)
            return

        caption = data.get('caption', '')
        schedule_display = data.get('schedule_display', '')
        schedule_iso = data.get('schedule_iso', '')
        account_id = data.get('account_id', '')
        account_name = data.get('account_name', '?')
        post_type = data.get('post_type', 'feed')
        cover_file_id = data.get('cover_file_id')
        zernio_api_key = data.get('zernio_api_key')

        # ── آپلود فایل‌ها ──
        # Telegram updates can be handled concurrently, so append order is not
        # necessarily the order in which the user sent the media.
        files = sorted(files, key=lambda f: f['message_id'])
        bot.send_message(user_id, f"⏳ در حال آپلود {len(files)} فایل...")

        media_items = []
        for i, f in enumerate(files):
            url, err = upload_media(
                bot, f['file_id'], f['type'],
                mime_type=f.get('mime_type'), file_name=f.get('file_name'),
                api_key=zernio_api_key)
            if not url:
                print(f"[confirm] upload {i+1} failed: {err}")
                bot.send_message(
                    user_id, f"❌ آپلود فایل {i+1} انجام نشد.\n\n{err}")
                return
            media_items.append({"type": f['type'], "url": url})
            print(f"[confirm] file {i+1}/{len(files)} uploaded")

        # آپلود کاور
        cover_url = None
        if cover_file_id:
            cover_url, err = upload_media(
                bot, cover_file_id, "image", api_key=zernio_api_key)
            if not cover_url:
                print(f"[confirm] cover upload failed: {err}")
                bot.send_message(user_id, f"❌ آپلود کاور انجام نشد.\n\n{err}")
                return

        bot.send_message(user_id, "⏳ در حال زمان‌بندی...")

        # Reserve the selected account/day before submitting it to Zernio.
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
            post = save_post(
                user_id, account_name, caption, schedule_display,
                account_id=account_id, schedule_iso=schedule_iso or None,
                content_model=data.get("content_model"),
            )
        if not post:
            bot.send_message(
                user_id, "❌ ثبت زمان‌بندی انجام نشد؛ پست به زرنیو فرستاده نشد."
            )
            return

        # استوری‌ها باید به‌صورت جداگانه ارسال شوند.
        # هر فایل = یک استوری، با همان ترتیب دریافت‌شده.
        if post_type == 'story':
            successes = 0
            for i, item in enumerate(media_items):
                success, response = schedule_post_on_zernio(
                    '', [item], schedule_iso, account_id,
                    post_type='story', cover_url=None, api_key=zernio_api_key)
                if success:
                    successes += 1
                else:
                    print(f"[ERROR] story {i + 1} schedule failed: {response}")
                    bot.send_message(
                        user_id,
                        f"⚠️ استوری شماره {i + 1} زمان‌بندی نشد."
                    )

            if successes == len(media_items):
                bot.send_message(
                    user_id,
                    f"""✅ {successes} استوری زمان‌بندی شد!

📱 {account_name}
📅 {schedule_display}
📎 ترتیب فایل‌ها حفظ شد."""
                )
            elif successes == 0:
                update_post_status(post["id"], "failed", user_id=user_id)
            else:
                bot.send_message(
                    user_id,
                    f"⚠️ {successes} از {len(media_items)} استوری زمان‌بندی شد."
                )
        else:
            # پست / ریلز / ترایال
            success, response = schedule_post_on_zernio(
                caption, media_items, schedule_iso, account_id,
                post_type=post_type, cover_url=cover_url,
                api_key=zernio_api_key)

            if success:
                post_id = post.get('id', '?') if post else '?'
                bot.send_message(user_id, f"""✅ پست زمان‌بندی شد!

🆔 {post_id}
📱 {account_name}
📅 {schedule_display}""")
            else:
                update_post_status(post["id"], "failed", user_id=user_id)
                print(f"[ERROR] schedule failed: {response}")
                bot.send_message(user_id, "⚠️ مشکل در زمان‌بندی! دوباره تلاش کن.")

        if flow_data is not None:
            clear_user_flow(user_id, expected_data=flow_data)

    except Exception as e:
        print(f"[ERROR] cb_confirm: {e}")
        import traceback
        traceback.print_exc()
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


@bot.callback_query_handler(func=lambda c: c.data == "confirm_no")
def cb_cancel(call):
    clear_user_flow(call.message.chat.id)
    bot.delete_message(call.message.chat.id, call.message.message_id)
    bot.send_message(call.message.chat.id, "❌ لغو شد!")


# ─── لیست و لغو ───

@bot.message_handler(commands=['list_posts'])
def cmd_list(message):
    posts = get_user_posts(message.chat.id)
    if not posts:
        bot.send_message(message.chat.id, "هیچ پستی نیست.")
        return
    text = "📅 پست‌ها:\n\n"
    for p in posts:
        model = f"🏷 {p['content_model']}\n" if p.get("content_model") else ""
        text += (
            f"🆔 {p['id']} | ⏰ {p['schedule_time']}\n"
            f"{model}📝 {p['caption'][:40]}...\n" + "─" * 25 + "\n"
        )
    bot.send_message(message.chat.id, text)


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
    if cancel_post(post_id):
        bot.delete_message(call.message.chat.id, call.message.message_id)
        bot.send_message(call.message.chat.id, "✅ لغو شد!")
    else:
        bot.answer_callback_query(call.id, "❌ خطا!", show_alert=True)


if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
