import os
import telebot
from telebot import types
from datetime import datetime, timedelta
from dotenv import load_dotenv
from database import save_post, get_user_posts, cancel_post
from zernio import schedule_post_on_zernio, upload_telegram_file_to_supabase

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ZERNIO_PAGE_ID = os.getenv("ZERNIO_PAGE_ID")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

# ذخیره داده‌های موقت کاربر
user_data = {}

@bot.message_handler(commands=['start'])
def start(message):
    """دستور /start"""
    user_id = message.chat.id

    welcome_text = f"""
سلام {message.from_user.first_name}! 👋

من ربات زمان بندی پست اینستاگرام هستم.

دستورات:
/schedule_post - زمان بندی پست جدید
/list_posts - لیست پست های زمان بندی شده
/cancel_post - لغو یک پست
/help - کمک و راهنما
    """

    bot.send_message(user_id, welcome_text)

@bot.message_handler(commands=['help'])
def help_cmd(message):
    """دستور /help"""
    help_text = """
📱 زمان بندی پست:
/schedule_post

📅 لیست پست ها:
/list_posts

❌ لغو پست:
/cancel_post

---

نحوه استفاده:
1. /schedule_post رو کلیک کن
2. اکانت اینستاگرام رو بنویس
3. پست (عکس/ویدیو) رو بفرست
4. متن کپشن رو بنویس
5. روز و ساعت رو انتخاب کن
6. تایید کن!
    """
    bot.send_message(message.chat.id, help_text)

@bot.message_handler(commands=['schedule_post'])
def schedule_post_cmd(message):
    """شروع فرآیند زمان بندی"""
    user_id = message.chat.id

    msg = bot.send_message(user_id, "نام اکانت اینستاگرام رو بفرست:")
    bot.register_next_step_handler(msg, add_account_step)

    if user_id not in user_data:
        user_data[user_id] = {}

def add_account_step(message):
    """اضافه کردن اکانت جدید"""
    user_id = message.chat.id
    account_name = message.text

    user_data[user_id]['account'] = account_name

    msg = bot.send_message(user_id, "الان عکس یا ویدیو رو بفرست:")
    bot.register_next_step_handler(msg, receive_media_step)

def receive_media_step(message):
    """دریافت رسانه"""
    user_id = message.chat.id

    if message.photo:
        file_id = message.photo[-1].file_id
        user_data[user_id]['media_type'] = 'image'
        ext = 'jpg'
    elif message.video:
        file_id = message.video.file_id
        user_data[user_id]['media_type'] = 'video'
        ext = 'mp4'
    elif message.document:
        file_id = message.document.file_id
        mime = message.document.mime_type or ""
        if "video" in mime:
            user_data[user_id]['media_type'] = 'video'
            ext = 'mp4'
        elif "image" in mime:
            user_data[user_id]['media_type'] = 'image'
            ext = 'jpg'
        else:
            msg = bot.send_message(user_id, "لطفا عکس یا ویدیو بفرست!")
            bot.register_next_step_handler(msg, receive_media_step)
            return
    else:
        msg = bot.send_message(user_id, "لطفا عکس یا ویدیو بفرست!")
        bot.register_next_step_handler(msg, receive_media_step)
        return

    bot.send_message(user_id, "⏳ در حال آپلود فایل...")

    public_url = upload_telegram_file_to_supabase(bot, file_id, ext)
    if public_url:
        user_data[user_id]['media_url'] = public_url
        msg = bot.send_message(user_id, "✅ فایل آپلود شد!\n\nالان متن پست (کپشن) رو بفرست:")
    else:
        user_data[user_id]['media_url'] = ""
        msg = bot.send_message(user_id, "⚠️ آپلود فایل مشکل داشت ولی ادامه بده.\n\nالان متن پست (کپشن) رو بفرست:")

    bot.register_next_step_handler(msg, receive_caption_step)

def receive_caption_step(message):
    """دریافت کپشن"""
    user_id = message.chat.id
    user_data[user_id]['caption'] = message.text

    # نمایش انتخاب روز
    show_day_picker(user_id)

def show_day_picker(user_id):
    """نمایش انتخاب روز"""
    markup = types.InlineKeyboardMarkup()

    # روز های آینده (۷ روز)
    for i in range(1, 8):
        date = datetime.now() + timedelta(days=i)
        day_name = get_farsi_day(date)
        callback_data = f"day_{date.strftime('%Y-%m-%d')}"
        markup.add(types.InlineKeyboardButton(
            f"{day_name} ({date.strftime('%d-%m')})",
            callback_data=callback_data
        ))

    bot.send_message(user_id, "📅 روز رو انتخاب کن:", reply_markup=markup)

def get_farsi_day(date):
    """تبدیل روز انگلیسی به فارسی"""
    days = ['شنبه', 'یکشنبه', 'دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنج‌شنبه', 'جمعه']
    return days[date.weekday()]

@bot.callback_query_handler(func=lambda call: call.data.startswith('day_'))
def day_selected(call):
    """روز انتخاب شد"""
    user_id = call.message.chat.id
    selected_date = call.data.replace('day_', '')
    user_data[user_id]['selected_date'] = selected_date

    # حذف پیام قبلی
    bot.delete_message(user_id, call.message.message_id)

    # نمایش انتخاب ساعت
    show_time_picker(user_id, selected_date)

def show_time_picker(user_id, selected_date):
    """نمایش انتخاب ساعت"""
    markup = types.InlineKeyboardMarkup()

    # ساعت های روز (هر ۲ ساعت)
    times = []
    for hour in range(6, 24, 2):
        time_str = f"{hour:02d}:00"
        callback_data = f"time_{selected_date}_{hour:02d}_00"
        markup.add(types.InlineKeyboardButton(time_str, callback_data=callback_data))

    bot.send_message(user_id, "⏰ ساعت رو انتخاب کن:", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('time_'))
def time_selected(call):
    """ساعت انتخاب شد"""
    user_id = call.message.chat.id
    parts = call.data.replace('time_', '').split('_')
    selected_date = parts[0]
    hour = parts[1]
    minute = parts[2]

    schedule_time_display = f"{selected_date} {hour}:{minute}"
    schedule_time_iso = f"{selected_date}T{hour}:{minute}:00"
    user_data[user_id]['schedule_time'] = schedule_time_display
    user_data[user_id]['schedule_time_iso'] = schedule_time_iso

    # حذف پیام قبلی
    bot.delete_message(user_id, call.message.message_id)

    # تایید نهایی
    confirm_text = f"""
✅ خلاصه پست:

📝 کپشن:
{user_data[user_id]['caption']}

📅 تاریخ و ساعت:
{schedule_time}

📱 اکانت:
{user_data[user_id]['account']}

تایید می‌کنی؟
    """

    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("✅ تایید", callback_data="confirm_yes"),
        types.InlineKeyboardButton("❌ لغو", callback_data="confirm_no")
    )

    bot.send_message(user_id, confirm_text, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "confirm_yes")
def confirm_schedule(call):
    """تایید و زمان بندی"""
    user_id = call.message.chat.id

    caption = user_data[user_id]['caption']
    schedule_time = user_data[user_id]['schedule_time']
    schedule_time_iso = user_data[user_id]['schedule_time_iso']
    account = user_data[user_id]['account']
    media_url = user_data[user_id].get('media_url', '')
    media_type = user_data[user_id].get('media_type', 'image')

    # ذخیره در دیتابیس
    post = save_post(user_id, account, caption, schedule_time)

    if post:
        post_id = post.get('id')

        # ارسال به Zernio
        success, zernio_id = schedule_post_on_zernio(caption, media_url, schedule_time_iso, media_type)

        # حذف پیام قبلی
        bot.delete_message(user_id, call.message.message_id)

        if success:
            bot.send_message(user_id, f"""✅ پست با موفقیت زمان بندی شد!

🆔 شناسه: {post_id}
📱 اکانت: {account}
⏰ زمان: {schedule_time}
            """)
        else:
            bot.send_message(user_id, f"""⚠️ خطا در ارسال به اینستاگرام!

لکن پست در دیتابیس ذخیره شد.

ID: {post_id}
            """)
    else:
        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "❌ خطا در ذخیره پست!")

@bot.callback_query_handler(func=lambda call: call.data == "confirm_no")
def cancel_schedule(call):
    """لغو"""
    user_id = call.message.chat.id
    bot.delete_message(user_id, call.message.message_id)
    bot.send_message(user_id, "❌ لغو شد!")

@bot.message_handler(commands=['list_posts'])
def list_posts_cmd(message):
    """لیست پست های زمان بندی شده"""
    user_id = message.chat.id

    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست زمان بندی شده‌ای نیست.")
        return

    text = "📅 پست های زمان بندی شده:\n\n"
    for post in posts:
        text += f"🆔 {post['id']}\n"
        text += f"📝 {post['caption'][:50]}...\n"
        text += f"⏰ {post['schedule_time']}\n"
        text += f"📱 {post['account']}\n"
        text += f"وضعیت: {post['status']}\n"
        text += "─" * 30 + "\n"

    bot.send_message(user_id, text)

@bot.message_handler(commands=['cancel_post'])
def cancel_post_cmd(message):
    """لغو پست"""
    user_id = message.chat.id

    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست برای لغو نیست.")
        return

    markup = types.InlineKeyboardMarkup()
    for post in posts:
        markup.add(types.InlineKeyboardButton(
            f"🗑️ {post['schedule_time']}",
            callback_data=f"cancel_{post['id']}"
        ))

    bot.send_message(user_id, "کدام پست رو لغو کنم؟", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('cancel_'))
def confirm_cancel_post(call):
    """تایید لغو"""
    user_id = call.message.chat.id
    post_id = int(call.data.replace('cancel_', ''))

    if cancel_post(post_id):
        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "✅ پست با موفقیت لغو شد!")
    else:
        bot.answer_callback_query(call.id, "❌ خطا در لغو پست!", show_alert=True)

# شروع ربات
if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
