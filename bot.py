import os
import sys
import subprocess
import threading

# نصب pyrogram در صورت نبود
try:
    import pyrogram
    print(f"[STARTUP] pyrogram OK: {pyrogram.__version__}")
except ImportError:
    print("[STARTUP] installing pyrofork...")
    r = subprocess.run([sys.executable, "-m", "pip", "install", "pyrofork"],
                       capture_output=True, text=True, timeout=120)
    print(f"[STARTUP] pip: exit={r.returncode} {r.stdout[-200:]} {r.stderr[-200:]}")

import telebot
from telebot import types
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()

from database import save_post, get_user_posts, cancel_post
from zernio import schedule_post_on_zernio, upload_media, get_zernio_accounts
from ai_caption import (
    CaptionConfigurationError,
    CaptionGenerationError,
    generate_caption,
)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

user_data = {}
user_data_lock = threading.RLock()
media_feedback_timers = {}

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
    markup.add(
        types.InlineKeyboardButton("📅 لیست پست‌ها", callback_data="menu_list"),
        types.InlineKeyboardButton("🗑 لغو پست", callback_data="menu_cancel")
    )
    return markup


@bot.message_handler(commands=['start'])
def cmd_start(message):
    if not check_access(message):
        return
    bot.send_message(message.chat.id, f"""سلام {message.from_user.first_name}!

من ربات زمان‌بندی محتوای اینستاگرام هستم.

📎 حتی می‌تونی فایل‌ها رو مستقیم برای من Forward کنی.
بعد از ارسال فایل‌ها و زدن /done، نوع محتوا (پست، استوری یا ترایال) رو انتخاب کن.""",
                     reply_markup=main_menu())


@bot.message_handler(commands=['status'])
def cmd_status(message):
    if not check_access(message):
        return
    from zernio import SUPABASE_URL, SUPABASE_KEY, ZERNIO_API_KEY, ZERNIO_API_KEYS, TELEGRAM_API_ID, TELEGRAM_API_HASH, BOT_VERSION
    from ai_caption import load_caption_templates
    lines = [f"نسخه: {BOT_VERSION}"]
    lines.append(f"SUPABASE_URL: {'✅' if SUPABASE_URL else '❌'}")
    lines.append(f"SUPABASE_KEY: {'✅' if (SUPABASE_KEY and SUPABASE_KEY.startswith('eyJ')) else '❌'}")
    lines.append(f"ZERNIO_API_KEY: {'✅' if ZERNIO_API_KEY else '❌'}")
    lines.append(f"ZERNIO_API_KEY_2: {'✅' if len(ZERNIO_API_KEYS) > 1 else '❌'}")
    lines.append(f"TELEGRAM_TOKEN: {'✅' if TELEGRAM_TOKEN else '❌'}")
    lines.append(f"TELEGRAM_API_ID: {'✅' if TELEGRAM_API_ID else '❌'}")
    lines.append(f"TELEGRAM_API_HASH: {'✅' if TELEGRAM_API_HASH else '❌'}")
    lines.append(f"CAPTION_AI_API_KEY: {'✅' if os.getenv('CAPTION_AI_API_KEY') else '❌'}")
    try:
        lines.append(f"قالب کپشن: {len(load_caption_templates())} اکانت")
    except CaptionConfigurationError:
        lines.append("قالب کپشن: ❌ تنظیم نامعتبر")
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
3️⃣ نوع محتوا و پیج رو انتخاب کن، بعد موضوع پست رو بنویس تا کپشن متناسب با قالب پیج ساخته بشه
4️⃣ کپشن رو تایید یا دستی ویرایش کن، بعد زمان رو انتخاب کن

❓ اکانت جدید؟ از پنل مدیریت وصلش کن، ربات خودش نشون میده.""")


def start_collection(user_id):
    with user_data_lock:
        _cancel_media_feedback_locked(user_id)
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


@bot.callback_query_handler(func=lambda c: c.data in (
    'menu_schedule', 'menu_feed', 'menu_story', 'menu_list', 'menu_cancel'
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

    if message.photo:
        file_id = message.photo[-1].file_id
        media_type = "image"
    elif message.video:
        file_id = message.video.file_id
        media_type = "video"
    elif message.document:
        file_id = message.document.file_id
        mime = message.document.mime_type or ""
        media_type = "video" if "video" in mime else "image"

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
        msg = bot.send_message(user_id, "📸 عکس کاور (thumbnail) بفرست:\n\n/skip اگه نمی‌خوای")
        bot.register_next_step_handler(msg, step_cover)
    else:
        show_account_picker(user_id)


def step_cover(message):
    user_id = message.chat.id

    if message.text and message.text.strip() == "/skip":
        user_data[user_id]['cover_file_id'] = None
    elif message.photo:
        user_data[user_id]['cover_file_id'] = message.photo[-1].file_id
    else:
        msg = bot.send_message(user_id, "عکس بفرست یا /skip بزن:")
        bot.register_next_step_handler(msg, step_cover)
        return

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


@bot.callback_query_handler(func=lambda c: c.data.startswith('acc_'))
def cb_account(call):
    try:
        user_id = call.message.chat.id
        _, key_index, acc_id = call.data.split('_', 2)
        key_index = int(key_index)
        from zernio import ZERNIO_API_KEYS
        user_data[user_id]['account_id'] = acc_id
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
            msg = bot.send_message(
                user_id,
                "📝 موضوع پست را در چند جمله توضیح بده تا بر اساس قالب این پیج کپشن بسازم:"
            )
            bot.register_next_step_handler(msg, step_caption_topic)
    except Exception as e:
        print(f"[ERROR] cb_account: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


def step_caption_topic(message):
    user_id = message.chat.id
    topic = (message.text or "").strip()
    if not topic:
        msg = bot.send_message(user_id, "لطفاً موضوع پست را به‌صورت متن بنویس:")
        bot.register_next_step_handler(msg, step_caption_topic)
        return
    if len(topic) > 4000:
        msg = bot.send_message(user_id, "توضیح موضوع خیلی طولانی است؛ کوتاه‌ترش کن:")
        bot.register_next_step_handler(msg, step_caption_topic)
        return
    user_data[user_id]['caption_topic'] = topic
    _generate_caption_for_user(user_id)


def _request_manual_caption(user_id, reason):
    user_data[user_id]['awaiting_caption_choice'] = False
    msg = bot.send_message(
        user_id,
        f"⚠️ {reason}\n\nبرای ادامه کپشن را دستی بنویس:"
    )
    bot.register_next_step_handler(msg, step_caption)


def _generate_caption_for_user(user_id):
    data = user_data.get(user_id, {})
    account_id = data.get('account_id')
    topic = data.get('caption_topic', '')
    if not account_id or not topic:
        _request_manual_caption(
            user_id, "اطلاعات پیج یا موضوع پست پیدا نشد."
        )
        return

    bot.send_message(user_id, "✨ در حال نوشتن کپشن متناسب با قالب این پیج...")
    try:
        caption = generate_caption(topic, account_id)
    except (CaptionConfigurationError, CaptionGenerationError) as exc:
        print(f"[caption] generation unavailable: {exc}")
        _request_manual_caption(user_id, str(exc))
        return

    data['generated_caption'] = caption
    data['awaiting_caption_choice'] = True
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("✅ استفاده از کپشن", callback_data="caption_use"),
        types.InlineKeyboardButton("✏️ ویرایش دستی", callback_data="caption_edit"),
    )
    markup.add(types.InlineKeyboardButton(
        "🔄 ساخت دوباره", callback_data="caption_regenerate"
    ))
    bot.send_message(user_id, f"✨ کپشن پیشنهادی:\n\n{caption}", reply_markup=markup)


def step_caption(message):
    user_id = message.chat.id
    caption = (message.text or "").strip()
    if not caption:
        msg = bot.send_message(user_id, "لطفاً کپشن را به‌صورت متن بنویس:")
        bot.register_next_step_handler(msg, step_caption)
        return
    user_data[user_id]['caption'] = caption
    user_data[user_id]['awaiting_caption_choice'] = False
    show_publish_picker(user_id)


@bot.callback_query_handler(func=lambda c: c.data in (
    'caption_use', 'caption_edit', 'caption_regenerate'
))
def cb_caption_action(call):
    user_id = call.message.chat.id
    data = user_data.get(user_id, {})
    if not data.get('awaiting_caption_choice'):
        bot.answer_callback_query(call.id, "این کپشن دیگر در دسترس نیست.", show_alert=True)
        return

    if call.data == 'caption_use':
        data['caption'] = data.pop('generated_caption')
        data['awaiting_caption_choice'] = False
        bot.delete_message(user_id, call.message.message_id)
        bot.answer_callback_query(call.id)
        show_publish_picker(user_id)
    elif call.data == 'caption_edit':
        data['awaiting_caption_choice'] = False
        bot.delete_message(user_id, call.message.message_id)
        bot.answer_callback_query(call.id)
        msg = bot.send_message(user_id, "✏️ کپشن دلخواهت را بنویس:")
        bot.register_next_step_handler(msg, step_caption)
    else:
        bot.delete_message(user_id, call.message.message_id)
        bot.answer_callback_query(call.id)
        _generate_caption_for_user(user_id)


# ─── زمان‌بندی ───

def show_publish_picker(user_id):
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
        date = now + timedelta(days=i)
        markup.add(types.InlineKeyboardButton(
            f"{FARSI_DAYS[date.weekday()]} {date.day}/{date.month}",
            callback_data=f"day_{date.strftime('%Y-%m-%d')}"))

    bot.send_message(user_id, "📅 کی پست بشه؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('day_'))
def cb_day(call):
    try:
        user_id = call.message.chat.id
        bot.delete_message(user_id, call.message.message_id)

        if call.data == "day_now":
            user_data[user_id]['schedule_display'] = "همین الان"
            user_data[user_id]['schedule_iso'] = None
            show_confirm(user_id)
        else:
            user_data[user_id]['selected_date'] = call.data.replace('day_', '')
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
        data = user_data.get(user_id, {})

        bot.delete_message(user_id, call.message.message_id)

        files = data.get('files', [])
        if not files:
            bot.send_message(user_id, "❌ فایلی نیست! از اول شروع کن.")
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
            url, err = upload_media(bot, f['file_id'], f['type'])
            if not url:
                print(f"[confirm] upload {i+1} failed: {err}")
                bot.send_message(user_id, f"❌ آپلود فایل {i+1} مشکل داشت! دوباره تلاش کن.")
                return
            media_items.append({"type": f['type'], "url": url})
            print(f"[confirm] file {i+1}/{len(files)} uploaded")

        # آپلود کاور
        cover_url = None
        if cover_file_id:
            cover_url, err = upload_media(bot, cover_file_id, "image")
            if not cover_url:
                print(f"[confirm] cover upload failed: {err}")

        bot.send_message(user_id, "⏳ در حال زمان‌بندی...")

        # ذخیره در دیتابیس
        post = save_post(user_id, account_name, caption, schedule_display)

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
                print(f"[ERROR] schedule failed: {response}")
                bot.send_message(user_id, "⚠️ مشکل در زمان‌بندی! دوباره تلاش کن.")

        user_data.pop(user_id, None)

    except Exception as e:
        print(f"[ERROR] cb_confirm: {e}")
        import traceback
        traceback.print_exc()
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد!")


@bot.callback_query_handler(func=lambda c: c.data == "confirm_no")
def cb_cancel(call):
    user_data.pop(call.message.chat.id, None)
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
        text += f"🆔 {p['id']} | ⏰ {p['schedule_time']}\n📝 {p['caption'][:40]}...\n" + "─" * 25 + "\n"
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
