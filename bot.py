import os
import telebot
from telebot import types
from datetime import datetime, timedelta
from dotenv import load_dotenv
from database import save_post, get_user_posts, cancel_post
from zernio import schedule_post_on_zernio, get_telegram_file_url

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

user_data = {}


@bot.message_handler(commands=['start'])
def start(message):
    user_id = message.chat.id
    bot.send_message(user_id, f"""
سلام {message.from_user.first_name}! 👋

من ربات زمان‌بندی پست اینستاگرام هستم.

/schedule_post - زمان‌بندی پست جدید
/list_posts - لیست پست‌های زمان‌بندی شده
/cancel_post - لغو یک پست
/help - کمک و راهنما
    """)


@bot.message_handler(commands=['help'])
def help_cmd(message):
    bot.send_message(message.chat.id, """
نحوه استفاده:
1. /schedule_post رو بزن
2. اکانت اینستاگرام رو بنویس
3. عکس یا ویدیو بفرست
4. کپشن بنویس
5. روز رو انتخاب کن
6. ساعت رو انتخاب کن
7. تایید کن!
    """)


@bot.message_handler(commands=['schedule_post'])
def schedule_post_cmd(message):
    user_id = message.chat.id
    user_data[user_id] = {}
    msg = bot.send_message(user_id, "نام اکانت اینستاگرام رو بفرست:")
    bot.register_next_step_handler(msg, step_account)


def step_account(message):
    user_id = message.chat.id
    user_data[user_id]['account'] = message.text
    msg = bot.send_message(user_id, "الان عکس یا ویدیو رو بفرست:")
    bot.register_next_step_handler(msg, step_media)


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

    user_data[user_id]['file_id'] = file_id
    user_data[user_id]['media_type'] = media_type

    msg = bot.send_message(user_id, "الان متن پست (کپشن) رو بفرست:")
    bot.register_next_step_handler(msg, step_caption)


def step_caption(message):
    user_id = message.chat.id
    user_data[user_id]['caption'] = message.text
    show_day_picker(user_id)


def show_day_picker(user_id):
    markup = types.InlineKeyboardMarkup()
    for i in range(1, 8):
        date = datetime.now() + timedelta(days=i)
        day_name = get_farsi_day(date)
        markup.add(types.InlineKeyboardButton(
            f"{day_name} ({date.strftime('%m/%d')})",
            callback_data=f"day_{date.strftime('%Y-%m-%d')}"
        ))
    bot.send_message(user_id, "📅 روز رو انتخاب کن:", reply_markup=markup)


def get_farsi_day(date):
    days = {0: 'دوشنبه', 1: 'سه‌شنبه', 2: 'چهارشنبه',
            3: 'پنج‌شنبه', 4: 'جمعه', 5: 'شنبه', 6: 'یکشنبه'}
    return days.get(date.weekday(), '')


@bot.callback_query_handler(func=lambda call: call.data.startswith('day_'))
def cb_day(call):
    user_id = call.message.chat.id
    selected_date = call.data.replace('day_', '')
    user_data[user_id]['selected_date'] = selected_date

    bot.delete_message(user_id, call.message.message_id)

    markup = types.InlineKeyboardMarkup(row_width=3)
    buttons = []
    for hour in range(6, 24):
        buttons.append(types.InlineKeyboardButton(
            f"{hour:02d}:00",
            callback_data=f"time_{selected_date}_{hour:02d}"
        ))
    markup.add(*buttons)
    bot.send_message(user_id, "⏰ ساعت رو انتخاب کن:", reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith('time_'))
def cb_time(call):
    try:
        user_id = call.message.chat.id
        parts = call.data.replace('time_', '').rsplit('_', 1)
        selected_date = parts[0]
        hour = parts[1]

        schedule_display = f"{selected_date} {hour}:00"
        schedule_iso = f"{selected_date}T{hour}:00:00"

        user_data[user_id]['schedule_display'] = schedule_display
        user_data[user_id]['schedule_iso'] = schedule_iso

        bot.delete_message(user_id, call.message.message_id)

        confirm_text = f"""✅ خلاصه پست:

📝 کپشن:
{user_data[user_id]['caption']}

📅 زمان: {schedule_display}
📱 اکانت: {user_data[user_id]['account']}

تایید می‌کنی؟"""

        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton("✅ تایید", callback_data="confirm_yes"),
            types.InlineKeyboardButton("❌ لغو", callback_data="confirm_no")
        )
        bot.send_message(user_id, confirm_text, reply_markup=markup)
    except Exception as e:
        print(f"[ERROR] cb_time: {e}")
        bot.send_message(call.message.chat.id, f"❌ خطا: {e}")


@bot.callback_query_handler(func=lambda call: call.data == "confirm_yes")
def cb_confirm(call):
    try:
        user_id = call.message.chat.id
        data = user_data.get(user_id, {})

        caption = data.get('caption', '')
        schedule_display = data.get('schedule_display', '')
        schedule_iso = data.get('schedule_iso', '')
        account = data.get('account', '')
        file_id = data.get('file_id', '')
        media_type = data.get('media_type', 'image')

        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "⏳ در حال ارسال...")

        # ذخیره در دیتابیس
        post = save_post(user_id, account, caption, schedule_display)

        # گرفتن URL فایل از تلگرام
        media_url = get_telegram_file_url(bot, file_id) if file_id else ""

        # ارسال به Zernio
        success, response = schedule_post_on_zernio(caption, media_url, schedule_iso, media_type)

        if success:
            post_id = post.get('id', '?') if post else '?'
            bot.send_message(user_id, f"""✅ پست با موفقیت زمان‌بندی شد!

🆔 شناسه: {post_id}
📱 اکانت: {account}
⏰ زمان: {schedule_display}""")
        else:
            bot.send_message(user_id, f"""⚠️ پست در دیتابیس ذخیره شد ولی ارسال به اینستاگرام مشکل داشت.

جزئیات: {response}""")

    except Exception as e:
        print(f"[ERROR] cb_confirm: {e}")
        import traceback
        traceback.print_exc()
        bot.send_message(call.message.chat.id, f"❌ خطا: {e}")


@bot.callback_query_handler(func=lambda call: call.data == "confirm_no")
def cb_cancel(call):
    user_id = call.message.chat.id
    bot.delete_message(user_id, call.message.message_id)
    bot.send_message(user_id, "❌ لغو شد!")


@bot.message_handler(commands=['list_posts'])
def list_posts_cmd(message):
    user_id = message.chat.id
    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست زمان‌بندی شده‌ای نیست.")
        return

    text = "📅 پست‌های زمان‌بندی شده:\n\n"
    for post in posts:
        text += f"🆔 {post['id']}\n"
        text += f"📝 {post['caption'][:50]}...\n"
        text += f"⏰ {post['schedule_time']}\n"
        text += f"📱 {post['account']}\n"
        text += "─" * 25 + "\n"

    bot.send_message(user_id, text)


@bot.callback_query_handler(func=lambda call: call.data.startswith('cancelpost_'))
def cb_cancel_post(call):
    user_id = call.message.chat.id
    post_id = int(call.data.replace('cancelpost_', ''))

    if cancel_post(post_id):
        bot.delete_message(user_id, call.message.message_id)
        bot.send_message(user_id, "✅ پست با موفقیت لغو شد!")
    else:
        bot.answer_callback_query(call.id, "❌ خطا!", show_alert=True)


@bot.message_handler(commands=['cancel_post'])
def cancel_post_cmd(message):
    user_id = message.chat.id
    posts = get_user_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست برای لغو نیست.")
        return

    markup = types.InlineKeyboardMarkup()
    for post in posts:
        markup.add(types.InlineKeyboardButton(
            f"🗑️ {post['schedule_time']} - {post['caption'][:20]}...",
            callback_data=f"cancelpost_{post['id']}"
        ))

    bot.send_message(user_id, "کدام پست رو لغو کنم؟", reply_markup=markup)


if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
