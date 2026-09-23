import os
import telebot
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
bot = telebot.TeleBot(TELEGRAM_TOKEN)

# ذخیره داده‌ها در حافظه (موقتی)
posts_data = {}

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

    msg = bot.send_message(user_id, "نام اکانت اینستاگرام رو بفرست:")
    bot.register_next_step_handler(msg, add_account_step)

    if user_id not in posts_data:
        posts_data[user_id] = {'posts': []}

def add_account_step(message):
    """اضافه کردن اکانت جدید"""
    user_id = message.chat.id
    account_name = message.text

    if user_id not in posts_data:
        posts_data[user_id] = {'posts': [], 'account': account_name}
    else:
        posts_data[user_id]['account'] = account_name

    msg = bot.send_message(user_id, "الان عکس یا ویدیو رو بفرست:")
    bot.register_next_step_handler(msg, receive_media_step)

def receive_media_step(message):
    """دریافت رسانه"""
    user_id = message.chat.id

    if message.photo:
        file_info = bot.get_file(message.photo[-1].file_id)
        posts_data[user_id]['media'] = file_info.file_id
    elif message.video:
        file_info = bot.get_file(message.video.file_id)
        posts_data[user_id]['media'] = file_info.file_id
    else:
        msg = bot.send_message(user_id, "لطفا عکس یا ویدیو بفرست!")
        bot.register_next_step_handler(msg, receive_media_step)
        return

    msg = bot.send_message(user_id, "الان متن پست (کپشن) رو بفرست:")
    bot.register_next_step_handler(msg, receive_caption_step)

def receive_caption_step(message):
    """دریافت کپشن"""
    user_id = message.chat.id
    posts_data[user_id]['caption'] = message.text

    msg = bot.send_message(user_id, "تاریخ و ساعت رو بفرست:\n\nمثال: 1403-07-01 15:30")
    bot.register_next_step_handler(msg, receive_time_step)

def receive_time_step(message):
    """دریافت زمان"""
    user_id = message.chat.id
    time_str = message.text

    posts_data[user_id]['schedule_time'] = time_str

    # تایید
    confirm_text = f"""
✅ خلاصه پست:

📝 کپشن:
{posts_data[user_id]['caption']}

📅 زمان:
{posts_data[user_id]['schedule_time']}

📱 اکانت:
{posts_data[user_id]['account']}

تایید می‌کنی؟ (بله/خیر)
    """
    msg = bot.send_message(user_id, confirm_text)
    bot.register_next_step_handler(msg, confirm_schedule_step)

def confirm_schedule_step(message):
    """تایید و زمان بندی"""
    user_id = message.chat.id

    if message.text.lower() in ['بله', 'yes', 'yes ']:
        post_id = len(posts_data[user_id]['posts']) + 1
        posts_data[user_id]['posts'].append({
            'id': post_id,
            'caption': posts_data[user_id]['caption'],
            'time': posts_data[user_id]['schedule_time'],
            'account': posts_data[user_id]['account'],
            'status': 'pending'
        })

        bot.send_message(user_id, f"""✅ پست با موفقیت زمان بندی شد!

🆔 شناسه: {post_id}
📱 اکانت: {posts_data[user_id]['account']}
⏰ زمان: {posts_data[user_id]['schedule_time']}
        """)
    else:
        bot.send_message(user_id, "❌ لغو شد!")

@bot.message_handler(commands=['list_posts'])
def list_posts_cmd(message):
    """لیست پست های زمان بندی شده"""
    user_id = message.chat.id

    if user_id not in posts_data or not posts_data[user_id]['posts']:
        bot.send_message(user_id, "هیچ پست زمان بندی شده‌ای نیست.")
        return

    text = "📅 پست های زمان بندی شده:\n\n"
    for post in posts_data[user_id]['posts']:
        if post['status'] == 'pending':
            text += f"🆔 {post['id']}\n"
            text += f"📝 {post['caption'][:50]}...\n"
            text += f"⏰ {post['time']}\n"
            text += f"📱 {post['account']}\n"
            text += "─" * 30 + "\n"

    bot.send_message(user_id, text)

@bot.message_handler(commands=['cancel_post'])
def cancel_post_cmd(message):
    """لغو پست"""
    user_id = message.chat.id

    if user_id not in posts_data or not posts_data[user_id]['posts']:
        bot.send_message(user_id, "هیچ پست برای لغو نیست.")
        return

    post_list = "\n".join([f"{p['id']}. {p['schedule_time']}" for p in posts_data[user_id]['posts'] if p['status'] == 'pending'])
    msg = bot.send_message(user_id, f"کدام پست رو لغو کنم؟\n\n{post_list}\n\nشناسه رو بنویس:")

    bot.register_next_step_handler(msg, confirm_cancel_step)

def confirm_cancel_step(message):
    """تایید لغو"""
    user_id = message.chat.id
    try:
        post_id = int(message.text)

        for post in posts_data[user_id]['posts']:
            if post['id'] == post_id:
                post['status'] = 'cancelled'
                bot.send_message(user_id, "✅ پست با موفقیت لغو شد!")
                return

        bot.send_message(user_id, "❌ پستی با این شناسه نیست!")
    except:
        bot.send_message(user_id, "خطا! شناسه رو بنویس.")

# شروع ربات
if __name__ == "__main__":
    print("🤖 ربات شروع شد...")
    bot.infinity_polling()
