# BIOMETRIK DSE Telegram Bot

## Runtime
- Main worker: `bot.py`
- Procfile process: `worker: python bot.py`
- Python dependencies: `requirements.txt`
- OCR system packages: configured in `nixpacks.toml` (Tesseract English and Indonesian).

## Configuration
Set these variables in the deployment environment:
- `BOT_TOKEN`: Telegram bot token from BotFather.
- `BOT_USERNAME`: bot username without @.
- `ADMIN_IDS`: comma-separated Telegram numeric admin IDs.
- `PROMO_GROUP_ID`: target Telegram group ID (usually starts with -100).

Do not commit real tokens, credentials, or private payment data.

## ICCID Auto Check
`dse_iccid_autocheck.py` validates phone number and the last four ICCID digits and records audit results. It does not connect to IOH by default. Without a verified official IOH adapter, the result remains UNKNOWN. Do not configure an unofficial registration endpoint.

## Deployment notes
The bot is a long-running Telegram worker, not an HTTP web app. Verify Telegram commands and callbacks in a test group after each deployment. Railway being online confirms process availability, not every bot workflow.
