import json
import os
import tempfile
from pathlib import Path

import requests


TEMPLATES_FILE = os.getenv("CAPTION_TEMPLATES_FILE", "caption_templates.json")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


class CaptionWriterError(Exception):
    pass


def _template_key(key_index, account_id):
    return f"{key_index}:{account_id}"


def _load_templates():
    path = Path(TEMPLATES_FILE)
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        raise CaptionWriterError("فایل الگوهای کپشن خوانده نشد.") from error
    if not isinstance(data, dict):
        raise CaptionWriterError("ساختار فایل الگوهای کپشن معتبر نیست.")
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
    path = Path(TEMPLATES_FILE)
    temporary_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(templates, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, path)
    except OSError as error:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)
        raise CaptionWriterError("ذخیره الگوی کپشن انجام نشد.") from error


def generate_caption(topic, template, previous_captions=None):
    if not OPENAI_API_KEY:
        raise CaptionWriterError(
            "تولید کپشن فعال نیست؛ متغیر OPENAI_API_KEY را در تنظیمات ربات وارد کنید."
        )
    if not topic.strip():
        raise CaptionWriterError("موضوع ویدیو یا پست خالی است.")
    if not template.strip():
        raise CaptionWriterError("برای این پیج هنوز الگوی کپشن ثبت نشده است.")

    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            json={
                "model": OPENAI_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "یک کپشن کوتاه، مفید و طبیعی برای این محتوا بنویس. "
                            "کپشن باید مشخصاً دربارهٔ موضوع داده‌شده باشد و نکتهٔ اصلی آن را "
                            "برساند؛ از جمله‌های کلیشه‌ای، مقدمه‌های بی‌ربط و لحن رباتیک پرهیز کن. "
                            "اگر متن فارسی است، فارسی روان و امروزی بنویس، نه ترجمهٔ تحت‌اللفظی. "
                            "لحن و ترجیحات الگوی این پیج را رعایت کن، اما فقط وقتی از ایموجی، "
                            "هشتگ یا دعوت به اقدام استفاده کن که الگو یا موضوع بخواهد. "
                            "جزئیات تازه‌ای که در موضوع نیست اضافه نکن. "
                            "کپشن را تا جای ممکن در ۱ تا ۳ جمله و حداکثر ۲۲۰۰ نویسه نگه دار. "
                            "فقط متن کپشن را برگردان."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"الگوی کپشن این پیج:\n{template}\n\n"
                            f"موضوع ویدیو یا پست:\n{topic}"
                            + (
                                "\n\nکپشن‌های قبلی برای همین موضوع:\n"
                                + "\n---\n".join(previous_captions[-3:])
                                + "\nیک کپشن واقعاً متفاوت بنویس؛ شروع و جمله‌بندی قبلی را تکرار نکن."
                                if previous_captions
                                else ""
                            )
                        ),
                    },
                ],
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
