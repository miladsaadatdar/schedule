# Instagram Schedule Bot 📱

یک ربات تلگرام برای زمان بندی پست های اینستاگرام

## ویژگی ها ✨

- 📅 زمان بندی پست برای اینستاگرام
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
SUPABASE_URL=آدرس سوپابیس
SUPABASE_KEY=کلید سوپابیس
ZERNIO_API_KEY=کلید زرنیو
ZERNIO_PAGE_ID=ایدی صفحه زرنیو
```

### 3. ربات رو شروع کن:
```bash
python bot.py
```

## دستورات 🎯

- `/start` - شروع ربات
- `/schedule_post` - زمان بندی پست جدید
- `/list_posts` - لیست پست های زمان بندی شده
- `/cancel_post` - لغو یک پست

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
   - SUPABASE_URL
   - SUPABASE_KEY
   - ZERNIO_API_KEY
   - ZERNIO_PAGE_ID

## License

MIT
