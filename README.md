# نسخ قناة تليجرام (Telethon)

1. محلياً: `pip install -r requirements.txt` ثم `python make_session.py` ← انسخ الناتج في `SESSION_STRING` داخل `copy_channel.py` (أعلى الملف).
2. ارفع المشروع لمستودع **Private** على GitHub (فيه الأسرار!).
3. Railway: New Project ← Deploy from GitHub، ثم أضف **Volume** بـ Mount path = `/data`.
4. Start command موجود في railway.json: `python copy_channel.py`. الدخول للوجز يعرض التقدم.
5. لا تنشر أي شيء في قناة الوجهة أثناء التشغيل. لا تشغّل نسخة ثانية بنفس الحساب.
