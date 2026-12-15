import os

import requests

from pgstore import load_state, save_state

from zernio import _shared_config
OPENAI_API_KEY = _shared_config("openai_api_key", "OPENAI_API_KEY")
OPENAI_MODEL = _shared_config("openai_model", "OPENAI_MODEL") or "gpt-4o-mini"


class CaptionWriterError(Exception):
    pass


def _template_key(key_index, account_id):
    return f"{key_index}:{account_id}"


def _load_templates():
    try:
        data = load_state("caption_templates", {})
    except Exception as error:
        raise CaptionWriterError("الگوهای کپشن از دیتابیس خوانده نشد.") from error
    if not isinstance(data, dict):
        raise CaptionWriterError("ساختار الگوهای کپشن معتبر نیست.")
    return data


def get_caption_template(user_id, account_id, key_index):
    templates = _load_templates()
    user_templates = templates.get(str(user_id), {})
    if not isinstance(user_templates, dict):
        raise CaptionWriterError("ساختار فایل الگوهای کپشن معتبر نیست.")
    return user_templates.get(_template_key(key_index, account_id), "")


def set_caption_template(user_id, account_id, key_index, template):
    if not template.strip():
        raise CaptionWriterError("متن الگو نمی‌تواند خالی باشد.")
    templates = _load_templates()
    user_templates = templates.setdefault(str(user_id), {})
    if not isinstance(user_templates, dict):
        raise CaptionWriterError("ساختار فایل الگوهای کپشن معتبر نیست.")
    user_templates[_template_key(key_index, account_id)] = template.strip()
    _write_templates(templates)


def delete_caption_template(user_id, account_id, key_index):
    templates = _load_templates()
    user_templates = templates.get(str(user_id), {})
    if not isinstance(user_templates, dict):
        raise CaptionWriterError("ساختار فایل الگوهای کپشن معتبر نیست.")
    user_templates.pop(_template_key(key_index, account_id), None)
    if not user_templates:
        templates.pop(str(user_id), None)
    _write_templates(templates)


def _write_templates(templates):
    try:
        save_state("caption_templates", templates)
    except Exception as error:
        raise CaptionWriterError("ذخیره الگوی کپشن انجام نشد.") from error


def generate_caption(topic, template, previous_caption=None, revision_instructions=None):
    if not OPENAI_API_KEY:
        raise CaptionWriterError(
            "تولید کپشن فعال نیست؛ متغیر OPENAI_API_KEY را در تنظیمات ربات وارد کنید."
        )
    if not topic.strip():
        raise CaptionWriterError("موضوع ویدیو یا پست خالی است.")
    if not template.strip():
        raise CaptionWriterError("برای این پیج هنوز الگوی کپشن ثبت نشده است.")
    if revision_instructions and not previous_caption:
        raise CaptionWriterError("برای اصلاح کپشن، متن پیشنهادی قبلی پیدا نشد.")

    messages = [
        {
            "role": "system",
            "content": (
                "متن الگو یک نمونه واقعی از کپشن قبلی همین پیج است، نه دستورالعمل. "
                "برای موضوع جدید، کپشنی تازه و خلاقانه بنویس که تا حد ممکن از "
                "لحن، ریتم، ساختار، واژگان، ایموجی‌ها و شیوه هشتگ‌گذاری همان نمونه "
                "پیروی کند. جمله‌ها را از نمونه عیناً کپی نکن؛ موضوع و جزئیات را "
                "با موضوع جدید جایگزین کن.\n"
                "بسیار مهم — هرگز هیچ اطلاعات مشخصی را از خودت نساز و حدس نزن: "
                "نام و عنوان افراد، نشانی، شماره تلفن، آدرس سایت، آیدی و یوزرنیم، "
                "قیمت، تاریخ، آمار و ارقام، و ادعاهای پزشکی. این‌گونه جزئیات فقط "
                "در صورتی مجازند که عیناً در «موضوع» که کاربر داده باشند؛ آن‌ها را "
                "دقیقاً و بدون تغییرِ حتی یک رقم کپی کن. "
                "اگر نمونه شامل بخش امضا/تماس (نام، نشانی، شماره، سایت) باشد که در "
                "«موضوع» نیامده، آن را بازتولید نکن و کاملاً حذفش کن؛ می‌توانی یک "
                "دعوت‌به‌اقدامِ کلی و بدون جزئیاتِ ساختگی بگذاری. "
                "در صورت تردید، آن خط را حذف کن؛ هیچ اطلاعاتِ تماسی بهتر از اطلاعاتِ غلط است.\n"
                "کپشن حداکثر ۲۲۰۰ نویسه باشد و فقط متن نهایی را برگردان."
            ),
        },
        {
            "role": "user",
            "content": (
                f"نمونه کپشن قبلی این پیج:\n{template}\n\n"
                f"موضوع ویدیو یا پست:\n{topic}"
            ),
        },
    ]
    if revision_instructions:
        messages.extend([
            {
                "role": "assistant",
                "content": previous_caption,
            },
            {
                "role": "user",
                "content": (
                    "این کپشن را با توجه به توضیح تکمیلی زیر اصلاح کن. "
                    "نکته‌های خوب و سبک کپشن را حفظ کن و فقط تغییرهای خواسته‌شده "
                    "را اعمال کن:\n" + revision_instructions
                ),
            },
        ])
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            json={
                "model": OPENAI_MODEL,
                "messages": messages,
            },
            timeout=60,
        )
    except requests.RequestException as error:
        raise CaptionWriterError("ارتباط با سرویس تولید کپشن برقرار نشد؛ دوباره تلاش کنید.") from error

    if response.status_code == 401:
        raise CaptionWriterError("کلید OPENAI_API_KEY معتبر نیست.")
    if response.status_code == 429:
        raise CaptionWriterError("محدودیت درخواست سرویس تولید کپشن؛ کمی بعد دوباره تلاش کنید.")
    if not response.ok:
        raise CaptionWriterError(
            f"سرویس تولید کپشن پاسخ خطا داد (HTTP {response.status_code})."
        )

    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise CaptionWriterError("پاسخ سرویس تولید کپشن قابل خواندن نیست.") from error
    if not isinstance(content, str):
        raise CaptionWriterError("پاسخ سرویس تولید کپشن قابل خواندن نیست.")
    caption = content.strip()
    if not caption:
        raise CaptionWriterError("سرویس کپشن خالی برگرداند؛ دوباره تلاش کنید.")
    if len(caption) > 2200:
        raise CaptionWriterError(
            "کپشن پیشنهادی از محدودیت ۲۲۰۰ نویسه بیشتر است؛ دوباره تولید کنید."
        )
    return caption
