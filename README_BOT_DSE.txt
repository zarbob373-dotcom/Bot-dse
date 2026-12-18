BIOMETRIK DSE BOT - DEPLOYMENT

Files:
- bot.py: Telegram bot source
- requirements.txt: Python dependencies

Python: 3.10+

Install:
  python -m pip install -r requirements.txt

Required environment variables:
  BOT_TOKEN=Telegram bot token
  ADMIN_IDS=123456789,987654321
  BOT_USERNAME=BioRegDSEBot
  PROMO_GROUP_ID=-1001234567890

Optional:
  ID_GROUP_PROMO may be used instead of PROMO_GROUP_ID.

Run:
  python bot.py

Important:
- Keep biometrik_dse.sqlite3 on persistent storage. Do not deploy on ephemeral storage.
- The bot requires administrator permissions in the group to delete its messages and post group announcements.
- Telegram may prevent deletion of some messages; the bot logs best-effort deletion failures.
- OCR is only a helper; payment is approved manually by an admin.
- Provider prefix validation is preliminary and is not an official operator lookup.
- This version does not connect to operator APIs. Do not represent an order as operator-verified unless an official API integration is implemented.
