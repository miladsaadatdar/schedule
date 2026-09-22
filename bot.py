import os
import telebot
from datetime import datetime
from database import (
    get_or_create_user, get_user_instagram_accounts, add_instagram_account,
    save_scheduled_post, get_user_scheduled_posts, cancel_scheduled_post
)
from zernio import schedule_post
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

# ذخیره اطلاعات کاربر
user_data = {}

@bot.message_handler(commands=['start'])
def start(message):
    """دستور /start"""
    user_id = message.chat.id
    user = get_or_create_user(user_id, message.from_user.username)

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
2. پست (عکس/ویدیو) رو بفرست
3. متن و کپشن رو بنویس
4. تاریخ و ساعت رو وارد کن
5. تایید کن!
    """
    bot.send_message(message.chat.id, help_text)

@bot.message_handler(commands=['schedule_post'])
def schedule_post_cmd(message):
    """شروع فرآیند زمان بندی"""
    user_id = message.chat.id
    accounts = get_user_instagram_accounts(user_id)

    if not accounts:
        msg = bot.send_message(user_id, "ابتدا نام اکانت اینستاگرام‌تو بفرست:")
        bot.register_next_step_handler(msg, add_account_step)
    else:
        # اکانت موجود
        account_list = "\n".join([f"{i+1}. {acc['account_name']}" for i, acc in enumerate(accounts)])
        msg = bot.send_message(user_id, f"کدام اکانت؟\n\n{account_list}\n\nشماره رو بنویس:")
        bot.register_next_step_handler(msg, select_account_step)

    user_data[user_id] = {}

def add_account_step(message):
    """اضافه کردن اکانت جدید"""
    user_id = message.chat.id
    account_name = message.text

    account = add_instagram_account(user_id, account_name)
    user_data[user_id]['account_id'] = account['id']

    msg = bot.send_message(user_id, "الان عکس یا ویدیو رو بفرست:")
    bot.register_next_step_handler(msg, receive_media_step)

def select_account_step(message):
    """انتخاب اکانت"""
    user_id = message.chat.id
    try:
        account_num = int(message.text) - 1
        accounts = get_user_instagram_accounts(user_id)
        account = accounts[account_num]
        user_data[user_id]['account_id'] = account['id']

        msg = bot.send_message(user_id, "الان عکس یا ویدیو رو بفرست:")
        bot.register_next_step_handler(msg, receive_media_step)
    except:
        bot.send_message(user_id, "خطا! دوباره سعی کن.")

def receive_media_step(message):
    """دریافت رسانه"""
    user_id = message.chat.id

    if message.photo:
        file_id = message.photo[-1].file_id
        user_data[user_id]['media_file_id'] = file_id
    elif message.video:
        file_id = message.video.file_id
        user_data[user_id]['media_file_id'] = file_id
    else:
        msg = bot.send_message(user_id, "لطفا عکس یا ویدیو بفرست!")
        bot.register_next_step_handler(msg, receive_media_step)
        return

    msg = bot.send_message(user_id, "الان متن پست (کپشن) رو بفرست:")
    bot.register_next_step_handler(msg, receive_caption_step)

def receive_caption_step(message):
    """دریافت کپشن"""
    user_id = message.chat.id
    user_data[user_id]['caption'] = message.text

    msg = bot.send_message(user_id, "تاریخ و ساعت رو بفرست:\n\nمثال: 1403-07-01 15:30")
    bot.register_next_step_handler(msg, receive_time_step)

def receive_time_step(message):
    """دریافت زمان"""
    user_id = message.chat.id
    try:
        time_str = message.text
        datetime.fromisoformat(time_str.replace("1403", "2024").replace("1402", "2023"))
        user_data[user_id]['schedule_time'] = time_str

        # تایید
        confirm_text = f"""
✅ خلاصه پست:

📝 کپشن:
{user_data[user_id]['caption']}

📅 زمان:
{user_data[user_id]['schedule_time']}

تایید می‌کنی؟ (بله/خیر)
        """
        msg = bot.send_message(user_id, confirm_text)
        bot.register_next_step_handler(msg, confirm_schedule_step)
    except:
        msg = bot.send_message(user_id, "فرمت درست نیست!\n\nمثال: 1403-07-01 15:30")
        bot.register_next_step_handler(msg, receive_time_step)

def confirm_schedule_step(message):
    """تایید و زمان بندی"""
    user_id = message.chat.id

    if message.text.lower() in ['بله', 'yes']:
        caption = user_data[user_id].get('caption')
        schedule_time = user_data[user_id].get('schedule_time')
        account_id = user_data[user_id].get('account_id')
        media_file_id = user_data[user_id].get('media_file_id')

        # ذخیره در دیتابیس
        post = save_scheduled_post(user_id, account_id, caption, media_file_id, schedule_time)

        if post:
            # ارسال به زرنیو
            success, response = schedule_post(caption, media_file_id, schedule_time)

            if success:
                bot.send_message(user_id, f"✅ پست با موفقیت زمان بندی شد!\n\nID: {post['id']}")
            else:
                bot.send_message(user_id, f"⚠️ خطا در ارسال به زرنیو!\n\n{response}")
        else:
            bot.send_message(user_id, "❌ خطا در ذخیره پست!")
    else:
        bot.send_message(user_id, "❌ لغو شد!")

@bot.message_handler(commands=['list_posts'])
def list_posts_cmd(message):
    """لیست پست های زمان بندی شده"""
    user_id = message.chat.id
    posts = get_user_scheduled_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست زمان بندی شده‌ای نیست.")
        return

    text = "📅 پست های زمان بندی شده:\n\n"
    for post in posts:
        text += f"🆔 {post['id']}\n"
        text += f"📝 {post['caption'][:50]}...\n"
        text += f"⏰ {post['schedule_time']}\n"
        text += "─" * 30 + "\n"

    bot.send_message(user_id, text)

@bot.message_handler(commands=['cancel_post'])
def cancel_post_cmd(message):
    """لغو پست"""
    user_id = message.chat.id
    posts = get_user_scheduled_posts(user_id)

    if not posts:
        bot.send_message(user_id, "هیچ پست برای لغو نیست.")
        return

    post_list = "\n".join([f"{i+1}. {p['schedule_time']}" for i, p in enumerate(posts)])
    msg = bot.send_message(user_id, f"کدام پست رو لغو کنم؟\n\n{post_list}\n\nشماره رو بنویس:")

    user_data[user_id] = {'posts': posts}
    bot.register_next_step_handler(msg, confirm_cancel_step)

def confirm_cancel_step(message):
    """تایید لغو"""
    user_id = message.chat.id
    try:
        post_num = int(message.text) - 1
        posts = user_data[user_id]['posts']
        post = posts[post_num]

        if cancel_scheduled_post(post['id']):
            bot.send_message(user_id, "✅ پست با موفقیت لغو شد!")
        else:
            bot.send_message(user_id, "❌ خطا در لغو پست!")
    except:
        bot.send_message(user_id, "خطا! دوباره سعی کن.")

# شروع ربات
if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
