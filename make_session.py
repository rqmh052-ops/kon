"""شغّله على جهازك/Termux مرة واحدة: python make_session.py
اكتب رقم الموبايل (+20...) وكود تليجرام وكلمة 2FA، وبيطبع StringSession."""
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

API_ID = 35802930
API_HASH = "0f8ab03707aad9bf50c1b5fa24196780"

with TelegramClient(StringSession(), API_ID, API_HASH) as client:
    print("\n=== انسخ السطر التالي كله في SESSION_STRING داخل copy_channel.py ===\n")
    print(client.session.save())
