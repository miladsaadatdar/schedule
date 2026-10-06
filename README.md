# Instagram Schedule Bot 📱

یک ربات تلگرام برای زمان بندی پست های اینستاگرام

## ویژگی ها ✨

- 📅 زمان بندی پست برای اینستاگرام
- 📷 زمان‌بندی استوری و ترایال ریلز
- 📱 پشتیبانی از عکس و ویدیو
- 📝 کپشن و کاور برای پست
- ❌ لغو پست های زمان بندی شده
- 📊 لیست پست های زمان بندی شده
- 🔐 دیتابیس محفوظ با Supabase

## نصب 🔧

### 1. Dependencies نصب کن:
```bash
pip install -r requirements.txt
```

### 2. فایل `.env` رو بسازه:
```bash
cp .env.example .env
```

و اطلاعات زیر رو وارد کن:
```
TELEGRAM_TOKEN=توکن تلگرام
TELEGRAM_API_ID=شناسه API تلگرام (برای فایل‌های بزرگ)
TELEGRAM_API_HASH=هش API تلگرام (برای فایل‌های بزرگ)
SUPABASE_URL=آدرس سوپابیس
SUPABASE_KEY=کلید سوپابیس
ZERNIO_API_KEY=کلید زرنیو
ZERNIO_API_KEY_2=کلید زرنیو دوم (اختیاری)
ZERNIO_PAGE_ID=ایدی صفحه زرنیو
```

برای استفاده از اکانتی که در حساب زرنیوی دیگری وصل شده، کلید API آن حساب را در `ZERNIO_API_KEY_2` قرار بده. ربات اکانت‌های هر دو کلید را نشان می‌دهد و هنگام زمان‌بندی از کلید مربوط به اکانت انتخاب‌شده استفاده می‌کند.

### 3. ربات رو شروع کن:
```bash
python bot.py
```

## دستورات 🎯

- `/start` - شروع ربات
- `/schedule_post` - شروع زمان‌بندی محتوا
- `/done` - پایان ارسال فایل‌ها و انتخاب نوع محتوا (پست، استوری یا ترایال)
- `/cancel` - لغو فرایند فعلی زمان‌بندی
- `/list_posts` - لیست پست های زمان بندی شده
- `/cancel_post` - لغو یک پست

برای ترایال، فقط یک ویدیوی تکی ارسال کنید. کاور ویدیو اختیاری است؛ در مرحله کاور `/skip` یا `/done` بزنید تا بدون کاور ادامه دهید.

## نیازمندی ها 📦

- Python 3.8+
- Supabase
- Telegram Bot Token
- Zernio API Key

## توسعه Railway 🚀

1. کد رو به GitHub push کن
2. برو Railway.app
3. نیا پروژه بسازه
4. GitHub repo رو متصل کن
5. Variables زیر رو اضافه کن:
   - TELEGRAM_TOKEN
   - TELEGRAM_API_ID
   - TELEGRAM_API_HASH
   - SUPABASE_URL
   - SUPABASE_KEY
   - ZERNIO_API_KEY
   - ZERNIO_API_KEY_2 (اختیاری؛ کلید حساب دوم زرنیو)
   - ZERNIO_PAGE_ID

در Railway از بخش **Variables**، متغیر `ZERNIO_API_KEY_2` را بساز و کلید حساب دوم را به‌عنوان مقدار آن قرار بده. بعد از ذخیره، سرویس را دوباره Deploy کن. کلید را در گفتگو یا کد قرار نده.

برای دانلود فایل‌هایی که از محدودیت Bot API تلگرام بزرگ‌تر هستند، `TELEGRAM_API_ID` و `TELEGRAM_API_HASH` را از [my.telegram.org](https://my.telegram.org) دریافت و در Railway تنظیم کنید. بدون این دو مقدار، ربات علت شکست دانلود فایل بزرگ را اعلام می‌کند.

## License

MIT
