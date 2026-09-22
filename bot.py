import os
import logging
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ConversationHandler, ContextTypes, filters
from database import (
    get_or_create_user, get_user_instagram_accounts, add_instagram_account,
    save_scheduled_post, get_user_scheduled_posts, cancel_scheduled_post,
    get_pending_posts, update_post_status
)
from zernio import schedule_post, cancel_post
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# حالات گفتگو
SELECTING_ACTION, WAITING_FOR_MEDIA, WAITING_FOR_CAPTION, WAITING_FOR_COVER, WAITING_FOR_TIME, SELECTING_ACCOUNT, CONFIRMING = range(7)
SELECTING_POST_TO_CANCEL = range(1)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دستور /start - خوشامد می‌گوید"""
    user = update.effective_user
    get_or_create_user(user.id, user.username or "Unknown")

    welcome_text = f"""
سلام {user.first_name}! 👋

من ربات زمان بندی پست اینستاگرام هستم.

می‌تونم کمک کنم تا:
📱 پست هاتو برای اینستاگرام زمان بندی کنی
📅 پست های زمان بندی شده رو ببینی
❌ پست ها رو لغو کنی

برای شروع دستورات رو انتخاب کن:
    """

    keyboard = [
        [InlineKeyboardButton("📱 زمان بندی پست جدید", callback_data="schedule_new")],
        [InlineKeyboardButton("📅 لیست پست ها", callback_data="list_posts")],
        [InlineKeyboardButton("❌ لغو پست", callback_data="cancel_post")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(welcome_text, reply_markup=reply_markup)

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه های inline رو هندل می‌کنه"""
    query = update.callback_query
    await query.answer()

    if query.data == "schedule_new":
        await schedule_post_start(update, context)
    elif query.data == "list_posts":
        await list_posts(update, context)
    elif query.data == "cancel_post":
        await cancel_post_start(update, context)

async def schedule_post_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فرآیند زمان بندی پست رو شروع می‌کنه"""
    user_id = update.effective_user.id
    accounts = get_user_instagram_accounts(user_id)

    if not accounts:
        await update.callback_query.edit_message_text(
            text="ابتدا باید اکانت اینستاگرام‌تو کانکت کنی.\n\nاکانت رو بفرست:"
        )
        context.user_data['action'] = 'add_account'
        return WAITING_FOR_MEDIA

    # اکانت موجود است
    keyboard = []
    for account in accounts:
        keyboard.append([InlineKeyboardButton(account['account_name'], callback_data=f"select_account_{account['id']}")])

    keyboard.append([InlineKeyboardButton("➕ اکانت جدید", callback_data="add_new_account")])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.callback_query.edit_message_text(
        text="کدام اکانت اینستاگرام؟",
        reply_markup=reply_markup
    )
    return SELECTING_ACCOUNT

async def select_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """اکانت رو انتخاب می‌کنه"""
    query = update.callback_query
    await query.answer()

    if query.data == "add_new_account":
        await query.edit_message_text(text="نام اکانت اینستاگرام‌تو بفرست:")
        context.user_data['action'] = 'add_account'
        return WAITING_FOR_MEDIA

    account_id = query.data.split("_")[2]
    context.user_data['account_id'] = account_id

    await query.edit_message_text(text="الان پست (ویدیو یا عکس) رو بفرست:")
    return WAITING_FOR_MEDIA

async def receive_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """رسانه (عکس/ویدیو) رو دریافت می‌کنه"""
    if update.message.photo:
        file_id = update.message.photo[-1].file_id
        context.user_data['media_file_id'] = file_id
        context.user_data['media_type'] = 'photo'
    elif update.message.video:
        file_id = update.message.video.file_id
        context.user_data['media_file_id'] = file_id
        context.user_data['media_type'] = 'video'
    else:
        await update.message.reply_text("لطفا عکس یا ویدیو بفرست!")
        return WAITING_FOR_MEDIA

    await update.message.reply_text("الان متن پست (کپشن) رو بفرست:")
    return WAITING_FOR_CAPTION

async def receive_caption(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """کپشن پست رو دریافت می‌کنه"""
    context.user_data['caption'] = update.message.text
    await update.message.reply_text("الان عکس کاور رو بفرست:")
    return WAITING_FOR_COVER

async def receive_cover(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """عکس کاور رو دریافت می‌کنه"""
    if update.message.photo:
        file_id = update.message.photo[-1].file_id
        context.user_data['cover_file_id'] = file_id
    else:
        await update.message.reply_text("لطفا عکس بفرست!")
        return WAITING_FOR_COVER

    await update.message.reply_text("تاریخ و ساعت انتشار رو وارد کن:\n\nمثال: 1403-07-01 15:30")
    return WAITING_FOR_TIME

async def receive_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """زمان انتشار رو دریافت می‌کنه"""
    try:
        time_str = update.message.text
        # تبدیل تاریخ فارسی به میلادی (ساده‌ای برای الان)
        datetime.fromisoformat(time_str.replace("1403", "2024").replace("1402", "2023"))
        context.user_data['schedule_time'] = time_str
    except:
        await update.message.reply_text("فرمت درست نیست!\n\nمثال: 1403-07-01 15:30")
        return WAITING_FOR_TIME

    # خلاصه‌ای از اطلاعات
    summary = f"""
✅ خلاصه پست:

📝 کپشن:
{context.user_data['caption']}

📅 زمان انتشار:
{context.user_data['schedule_time']}

آیا تایید می‌کنی؟
    """

    keyboard = [
        [InlineKeyboardButton("✅ تایید و زمان بندی", callback_data="confirm_schedule")],
        [InlineKeyboardButton("❌ لغو", callback_data="cancel_schedule")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(summary, reply_markup=reply_markup)
    return CONFIRMING

async def confirm_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """پست رو تایید و زمان بندی می‌کنه"""
    query = update.callback_query
    await query.answer()

    if query.data == "cancel_schedule":
        await query.edit_message_text(text="❌ لغو شد!")
        return ConversationHandler.END

    user_id = update.effective_user.id
    caption = context.user_data.get('caption')
    schedule_time = context.user_data.get('schedule_time')
    account_id = context.user_data.get('account_id')
    media_file_id = context.user_data.get('media_file_id')

    # پست رو در دیتابیس ذخیره می‌کنه
    post = save_scheduled_post(user_id, account_id, caption, media_file_id, schedule_time)

    if post:
        # پست رو توی زرنیو زمان بندی می‌کنه
        success, response = schedule_post(caption, media_file_id, schedule_time)

        if success:
            await query.edit_message_text(
                text=f"✅ پست با موفقیت زمان بندی شد!\n\nID: {post['id']}"
            )
        else:
            await query.edit_message_text(
                text=f"⚠️ خطا در ارسال به زرنیو!\n\n{response}"
            )
    else:
        await query.edit_message_text(text="❌ خطا در ذخیره پست!")

    return ConversationHandler.END

async def list_posts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لیست پست های زمان بندی شده رو نشون می‌ده"""
    user_id = update.effective_user.id
    posts = get_user_scheduled_posts(user_id)

    if not posts:
        await update.callback_query.edit_message_text(text="هیچ پست زمان بندی شده‌ای نیست.")
        return

    text = "📅 پست های زمان بندی شده:\n\n"
    for post in posts:
        text += f"🆔 {post['id']}\n"
        text += f"📝 {post['caption'][:50]}...\n"
        text += f"⏰ {post['schedule_time']}\n"
        text += "─" * 30 + "\n"

    await update.callback_query.edit_message_text(text=text)

async def cancel_post_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فرآیند لغو پست رو شروع می‌کنه"""
    user_id = update.effective_user.id
    posts = get_user_scheduled_posts(user_id)

    if not posts:
        await update.callback_query.edit_message_text(text="هیچ پست برای لغو نیست.")
        return ConversationHandler.END

    keyboard = []
    for post in posts:
        keyboard.append([InlineKeyboardButton(
            f"🗑️ {post['schedule_time']}",
            callback_data=f"cancel_post_{post['id']}"
        )])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.callback_query.edit_message_text(
        text="کدام پست رو لغو کنم؟",
        reply_markup=reply_markup
    )

async def confirm_cancel_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """پست رو لغو می‌کنه"""
    query = update.callback_query
    await query.answer()

    post_id = query.data.split("_")[2]

    if cancel_scheduled_post(post_id):
        await query.edit_message_text(text="✅ پست با موفقیت لغو شد!")
    else:
        await query.edit_message_text(text="❌ خطا در لغو پست!")

def main():
    """ربات رو شروع می‌کنه"""
    application = Application.builder().token(TELEGRAM_TOKEN).build()

    # دستورات
    application.add_handler(CommandHandler("start", start))

    # زمان بندی پست
    schedule_conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(button_callback, pattern="^schedule_new$")],
        states={
            SELECTING_ACCOUNT: [CallbackQueryHandler(select_account, pattern="^(select_account|add_new_account)")],
            WAITING_FOR_MEDIA: [
                MessageHandler(filters.PHOTO | filters.VIDEO, receive_media),
                MessageHandler(filters.TEXT & ~filters.COMMAND, lambda u, c: receive_media(u, c))
            ],
            WAITING_FOR_CAPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_caption)],
            WAITING_FOR_COVER: [MessageHandler(filters.PHOTO, receive_cover)],
            WAITING_FOR_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_time)],
            CONFIRMING: [CallbackQueryHandler(confirm_schedule, pattern="^(confirm_schedule|cancel_schedule)$")]
        },
        fallbacks=[CommandHandler("start", start)]
    )

    # لغو پست
    cancel_conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(button_callback, pattern="^cancel_post$")],
        states={},
        fallbacks=[CommandHandler("start", start)]
    )

    application.add_handler(schedule_conv_handler)
    application.add_handler(cancel_conv_handler)
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(CallbackQueryHandler(confirm_cancel_post, pattern="^cancel_post_"))

    logger.info("ربات شروع شد...")
    application.run_polling()

if __name__ == "__main__":
    main()
