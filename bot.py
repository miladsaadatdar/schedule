import os
import telebot
from dotenv import load_dotenv
from database import save_post, get_user_posts, cancel_post, update_post_status
from zernio import schedule_post_on_zernio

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
2. نام اکانت اینستاگرام رو بنویس
3. پست (عکس/ویدیو) رو بفرست
4. متن و کپشن رو بنویس
5. تاریخ و ساعت رو وارد کن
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
        file_info = bot.get_file(message.photo[-1].file_id)
        user_data[user_id]['media_id'] = message.photo[-1].file_id
    elif message.video:
        file_info = bot.get_file(message.video.file_id)
        user_data[user_id]['media_id'] = message.video.file_id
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

    msg = bot.send_message(user_id, "تاریخ و ساعت رو بفرست:\n\nمثال: 2026-09-25 20:00")
    bot.register_next_step_handler(msg, receive_time_step)

def receive_time_step(message):
    """دریافت زمان"""
    user_id = message.chat.id
    time_str = message.text

    user_data[user_id]['schedule_time'] = time_str

    # تایید
    confirm_text = f"""
✅ خلاصه پست:

📝 کپشن:
{user_data[user_id]['caption']}

📅 زمان:
{user_data[user_id]['schedule_time']}

📱 اکانت:
{user_data[user_id]['account']}

تایید می‌کنی؟ (بله/خیر)
    """
    msg = bot.send_message(user_id, confirm_text)
    bot.register_next_step_handler(msg, confirm_schedule_step)

def confirm_schedule_step(message):
    """تایید و زمان بندی"""
    user_id = message.chat.id

    if message.text.lower() in ['بله', 'yes']:
        caption = user_data[user_id]['caption']
        schedule_time = user_data[user_id]['schedule_time']
        account = user_data[user_id]['account']
        media_id = user_data[user_id]['media_id']

        # ذخیره در Supabase
        post = save_post(user_id, account, caption, schedule_time)

        if post:
            post_id = post.get('id')

            # ارسال به Zernio
            success, zernio_id = schedule_post_on_zernio(caption, media_id, schedule_time, ZERNIO_PAGE_ID)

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
            bot.send_message(user_id, "❌ خطا در ذخیره پست!")
    else:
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

    post_list = "\n".join([f"{p['id']}. {p['schedule_time']}" for p in posts])
    msg = bot.send_message(user_id, f"کدام پست رو لغو کنم؟\n\n{post_list}\n\nشناسه رو بنویس:")

    bot.register_next_step_handler(msg, confirm_cancel_step)

def confirm_cancel_step(message):
    """تایید لغو"""
    user_id = message.chat.id
    try:
        post_id = int(message.text)

        if cancel_post(post_id):
            bot.send_message(user_id, "✅ پست با موفقیت لغو شد!")
        else:
            bot.send_message(user_id, "❌ خطا در لغو پست!")
    except:
        bot.send_message(user_id, "خطا! شناسه صحیح رو بنویس.")

# شروع ربات
if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
