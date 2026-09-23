import os
import subprocess

# نصب pyrogram در صورت نبود
try:
    import pyrogram
    print(f"[STARTUP] pyrogram OK: {pyrogram.__version__}")
except ImportError:
    print("[STARTUP] pyrogram not found, installing pyrofork...")
    r = subprocess.run(["pip", "install", "pyrofork"], capture_output=True, text=True, timeout=120)
    print(f"[STARTUP] pip exit={r.returncode}")
    print(f"[STARTUP] pip stdout: {r.stdout[-300:]}")
    print(f"[STARTUP] pip stderr: {r.stderr[-300:]}")
    try:
        import pyrogram
        print(f"[STARTUP] pyrogram OK after install: {pyrogram.__version__}")
    except ImportError as e:
        print(f"[STARTUP] pyrogram STILL FAILED: {e}")

import telebot
from telebot import types
from datetime import datetime, timedelta, timezone, tzinfo
from dotenv import load_dotenv
from database import save_post, get_user_posts, cancel_post
from zernio import schedule_post_on_zernio, upload_media, get_zernio_accounts

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

user_data = {}

ALLOWED_USERS = [int(x) for x in os.getenv("ALLOWED_USERS", "").split(",") if x.strip()]

TEHRAN_OFFSET = timedelta(hours=3, minutes=30)

def tehran_now():
    return datetime.now(timezone.utc) + TEHRAN_OFFSET

FARSI_DAYS = {0: 'دوشنبه', 1: 'سه‌شنبه', 2: 'چهارشنبه',
              3: 'پنج‌شنبه', 4: 'جمعه', 5: 'شنبه', 6: 'یکشنبه'}


def check_access(message):
    """بررسی دسترسی کاربر"""
    if ALLOWED_USERS and message.chat.id not in ALLOWED_USERS:
        bot.send_message(message.chat.id, "⛔ شما دسترسی به این ربات ندارید.")
        return False
    return True


# ─── دستورات ───

@bot.message_handler(commands=['start'])
def cmd_start(message):
    if not check_access(message):
        return
    bot.send_message(message.chat.id, f"""سلام {message.from_user.first_name}! 👋

من ربات زمان‌بندی پست اینستاگرام هستم.

/schedule_post - زمان‌بندی پست جدید
/list_posts - لیست پست‌ها
/cancel_post - لغو پست
/help - راهنما

💡 می‌تونی مستقیم یه عکس یا ویدیو بفرستی تا زمان‌بندیش کنم!""")


@bot.message_handler(commands=['status'])
def cmd_status(message):
    if not check_access(message):
        return
    from zernio import SUPABASE_URL, SUPABASE_KEY, ZERNIO_API_KEY, TELEGRAM_API_ID, TELEGRAM_API_HASH, BOT_VERSION
    lines = [f"نسخه: {BOT_VERSION}"]
    lines.append(f"SUPABASE_URL: {'✅' if SUPABASE_URL else '❌'}")
    lines.append(f"SUPABASE_KEY: {'✅' if (SUPABASE_KEY and SUPABASE_KEY.startswith('eyJ')) else '❌'}")
    lines.append(f"ZERNIO_API_KEY: {'✅' if ZERNIO_API_KEY else '❌'}")
    lines.append(f"TELEGRAM_TOKEN: {'✅' if TELEGRAM_TOKEN else '❌'}")
    lines.append(f"TELEGRAM_API_ID: {'✅' if TELEGRAM_API_ID else '❌'}")
    lines.append(f"TELEGRAM_API_HASH: {'✅' if TELEGRAM_API_HASH else '❌'}")
    try:
        from pyrogram import Client
        lines.append(f"pyrogram: ✅")
    except:
        lines.append(f"pyrogram: ❌")
    bot.send_message(message.chat.id, "🔧 وضعیت:\n\n" + "\n".join(lines))


@bot.message_handler(commands=['help'])
def cmd_help(message):
    bot.send_message(message.chat.id, """📱 راهنمای ربات:

1️⃣ /schedule_post بزن یا مستقیم عکس/ویدیو بفرست
2️⃣ پیج اینستاگرام رو انتخاب کن
3️⃣ کپشن بنویس
4️⃣ روز و ساعت رو انتخاب کن
5️⃣ تایید کن!

❓ اکانت جدید اضافه کردی؟
→ اکانت رو توی پنل مدیریت متصل کن
→ ربات خودش اکانت جدید رو نشون می‌ده!""")


@bot.message_handler(commands=['schedule_post'])
def cmd_schedule(message):
    if not check_access(message):
        return
    user_data[message.chat.id] = {}
    ask_for_media(message.chat.id)


def ask_for_media(user_id):
    msg = bot.send_message(user_id, "عکس یا ویدیوی پست رو بفرست:")
    bot.register_next_step_handler(msg, step_media)


# ─── فوروارد یا ارسال مستقیم عکس/ویدیو → شروع زمان‌بندی ───

@bot.message_handler(content_types=['photo', 'video', 'document'])
def direct_media(message):
    """وقتی کاربر مستقیم عکس/ویدیو می‌فرسته (یا فوروارد می‌کنه)"""
    if not check_access(message):
        return
    user_id = message.chat.id
    user_data[user_id] = {}
    step_media(message)


# ─── مراحل زمان‌بندی ───

def step_media(message):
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
    else:
        msg = bot.send_message(user_id, "لطفا عکس یا ویدیو بفرست!")
        bot.register_next_step_handler(msg, step_media)
        return

    if user_id not in user_data:
        user_data[user_id] = {}

    user_data[user_id]['media_type'] = media_type

    bot.send_message(user_id, "⏳ در حال آپلود فایل...")
    media_url, error = upload_media(bot, file_id, media_type)

    if not media_url:
        bot.send_message(user_id, f"❌ آپلود مشکل داشت!\n\nدلیل: {error}\n\nدوباره عکس/ویدیو بفرست.")
        return

    user_data[user_id]['media_url'] = media_url
    bot.send_message(user_id, "✅ فایل آپلود شد!")

    if media_type == "video":
        msg = bot.send_message(user_id, "📸 عکس کاور ریلز رو بفرست:\n\n(یا /skip بزن اگه کاور نمی‌خوای)")
        bot.register_next_step_handler(msg, step_cover)
    else:
        show_account_picker(user_id)


def step_cover(message):
    user_id = message.chat.id

    if message.text and message.text.strip() == "/skip":
        user_data[user_id]['cover_id'] = None
    elif message.photo:
        user_data[user_id]['cover_id'] = message.photo[-1].file_id
    else:
        msg = bot.send_message(user_id, "لطفا عکس بفرست یا /skip بزن:")
        bot.register_next_step_handler(msg, step_cover)
        return

    show_account_picker(user_id)


def show_account_picker(user_id):
    """لیست اکانت‌های زرنیو رو نشون می‌ده"""
    accounts = get_zernio_accounts()

    if not accounts:
        bot.send_message(user_id, "❌ هیچ اکانت اینستاگرامی متصل نیست!\n\nاول اکانت رو از پنل مدیریت وصل کن.")
        return

    markup = types.InlineKeyboardMarkup()
    for acc in accounts:
        name = acc.get("name") or acc.get("username") or acc.get("_id", "?")
        platform = acc.get("platform", "")
        acc_id = acc.get("_id", "")
        label = f"📱 {name}"
        if platform:
            label += f" ({platform})"
        markup.add(types.InlineKeyboardButton(label, callback_data=f"acc_{acc_id}"))

    bot.send_message(user_id, "کدوم پیج؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('acc_'))
def cb_account(call):
    try:
        user_id = call.message.chat.id
        acc_id = call.data.replace('acc_', '')
        user_data[user_id]['account_id'] = acc_id

        # نام اکانت رو از دکمه بگیر
        user_data[user_id]['account_name'] = call.message.reply_markup.keyboard[0][0].text if call.message.reply_markup else acc_id

        bot.delete_message(user_id, call.message.message_id)

        msg = bot.send_message(user_id, "📝 کپشن پست رو بنویس:")
        bot.register_next_step_handler(msg, step_caption)
    except Exception as e:
        print(f"[ERROR] cb_account: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد! دوباره تلاش کن.")


def step_caption(message):
    user_id = message.chat.id
    user_data[user_id]['caption'] = message.text
    show_day_picker(user_id)


def show_day_picker(user_id):
    now = tehran_now()
    markup = types.InlineKeyboardMarkup()

    # امروز
    markup.add(types.InlineKeyboardButton(
        f"📌 امروز ({FARSI_DAYS[now.weekday()]})",
        callback_data=f"day_{now.strftime('%Y-%m-%d')}"
    ))

    # فردا
    tomorrow = now + timedelta(days=1)
    markup.add(types.InlineKeyboardButton(
        f"فردا ({FARSI_DAYS[tomorrow.weekday()]})",
        callback_data=f"day_{tomorrow.strftime('%Y-%m-%d')}"
    ))

    # بقیه هفته
    for i in range(2, 8):
        date = now + timedelta(days=i)
        day_name = FARSI_DAYS[date.weekday()]
        markup.add(types.InlineKeyboardButton(
            f"{day_name} {date.day}/{date.month}",
            callback_data=f"day_{date.strftime('%Y-%m-%d')}"
        ))

    bot.send_message(user_id, "📅 کی پست بشه؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('day_'))
def cb_day(call):
    try:
        user_id = call.message.chat.id
        selected_date = call.data.replace('day_', '')
        user_data[user_id]['selected_date'] = selected_date

        bot.delete_message(user_id, call.message.message_id)
        show_time_picker(user_id, selected_date)
    except Exception as e:
        print(f"[ERROR] cb_day: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد! دوباره تلاش کن.")


def show_time_picker(user_id, selected_date):
    markup = types.InlineKeyboardMarkup(row_width=4)

    # ساعت‌ها گروه‌بندی شده
    morning = []
    afternoon = []
    evening = []

    for hour in range(6, 12):
        morning.append(types.InlineKeyboardButton(
            f"{hour:02d}:00", callback_data=f"time_{selected_date}_{hour:02d}"))

    for hour in range(12, 18):
        afternoon.append(types.InlineKeyboardButton(
            f"{hour:02d}:00", callback_data=f"time_{selected_date}_{hour:02d}"))

    for hour in range(18, 24):
        evening.append(types.InlineKeyboardButton(
            f"{hour:02d}:00", callback_data=f"time_{selected_date}_{hour:02d}"))

    now = tehran_now()
    text = f"⏰ ساعت چند؟ (وقت تهران)\n\nالان: {now.strftime('%H:%M')}"

    # اضافه کردن با عنوان
    all_btns = []
    all_btns.extend(morning)
    all_btns.extend(afternoon)
    all_btns.extend(evening)
    markup.add(*all_btns)

    bot.send_message(user_id, text, reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('time_'))
def cb_time(call):
    try:
        user_id = call.message.chat.id
        parts = call.data.replace('time_', '').rsplit('_', 1)
        selected_date = parts[0]
        hour = parts[1]

        schedule_display = f"{selected_date} ساعت {hour}:00"
        schedule_iso = f"{selected_date}T{hour}:00:00"

        user_data[user_id]['schedule_display'] = schedule_display
        user_data[user_id]['schedule_iso'] = schedule_iso

        bot.delete_message(user_id, call.message.message_id)

        # تایید نهایی
        data = user_data[user_id]
        confirm_text = f"""✅ خلاصه پست:

📝 {data['caption'][:100]}
📅 {schedule_display}
📱 {data.get('account_name', '?')}
🎬 {'ویدیو' if data.get('media_type') == 'video' else 'عکس'}

تایید می‌کنی؟"""

        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton("✅ تایید", callback_data="confirm_yes"),
            types.InlineKeyboardButton("❌ لغو", callback_data="confirm_no")
        )
        bot.send_message(user_id, confirm_text, reply_markup=markup)
    except Exception as e:
        print(f"[ERROR] cb_time: {e}")
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد! دوباره تلاش کن.")


@bot.callback_query_handler(func=lambda c: c.data == "confirm_yes")
def cb_confirm(call):
    try:
        user_id = call.message.chat.id
        data = user_data.get(user_id, {})

        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "⏳ در حال زمان‌بندی...")

        caption = data.get('caption', '')
        schedule_display = data.get('schedule_display', '')
        schedule_iso = data.get('schedule_iso', '')
        account_id = data.get('account_id', '')
        account_name = data.get('account_name', '?')
        media_url = data.get('media_url', '')
        media_type = data.get('media_type', 'image')

        if not media_url:
            bot.send_message(user_id, "❌ فایلی آپلود نشده! دوباره از اول شروع کن.")
            return

        # ذخیره در دیتابیس
        post = save_post(user_id, account_name, caption, schedule_display)

        # ارسال برای زمان‌بندی
        success, response = schedule_post_on_zernio(caption, media_url, schedule_iso, account_id, media_type)

        if success:
            post_id = post.get('id', '?') if post else '?'
            bot.send_message(user_id, f"""✅ پست زمان‌بندی شد!

🆔 {post_id}
📱 {account_name}
📅 {schedule_display}""")
        else:
            print(f"[ERROR] schedule failed: {response}")
            bot.send_message(user_id, f"⚠️ مشکل در زمان‌بندی!\n\nجزئیات: {response}")

    except Exception as e:
        print(f"[ERROR] cb_confirm: {e}")
        import traceback
        traceback.print_exc()
        bot.send_message(call.message.chat.id, "❌ خطایی رخ داد! دوباره تلاش کن.")


@bot.callback_query_handler(func=lambda c: c.data == "confirm_no")
def cb_cancel(call):
    bot.delete_message(call.message.chat.id, call.message.message_id)
    bot.send_message(call.message.chat.id, "❌ لغو شد!")


# ─── لیست و لغو ───

@bot.message_handler(commands=['list_posts'])
def cmd_list(message):
    user_id = message.chat.id
    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست زمان‌بندی شده‌ای نیست.")
        return

    text = "📅 پست‌های زمان‌بندی شده:\n\n"
    for p in posts:
        text += f"🆔 {p['id']} | ⏰ {p['schedule_time']}\n"
        text += f"📝 {p['caption'][:40]}...\n"
        text += "─" * 25 + "\n"

    bot.send_message(user_id, text)


@bot.message_handler(commands=['cancel_post'])
def cmd_cancel(message):
    user_id = message.chat.id
    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست برای لغو نیست.")
        return

    markup = types.InlineKeyboardMarkup()
    for p in posts:
        markup.add(types.InlineKeyboardButton(
            f"🗑️ {p['schedule_time']} - {p['caption'][:20]}...",
            callback_data=f"cancelpost_{p['id']}"
        ))

    bot.send_message(user_id, "کدوم پست رو لغو کنم؟", reply_markup=markup)


@bot.callback_query_handler(func=lambda c: c.data.startswith('cancelpost_'))
def cb_cancel_post(call):
    user_id = call.message.chat.id
    post_id = int(call.data.replace('cancelpost_', ''))

    if cancel_post(post_id):
        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "✅ لغو شد!")
    else:
        bot.answer_callback_query(call.id, "❌ خطا!", show_alert=True)


if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
