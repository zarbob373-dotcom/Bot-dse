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

## AI menu text designer (optional)
- Configure `OPENAI_API_KEY` in Railway Variables to enable AI text drafting.
- Optional model override: `OPENAI_MODEL` (default: `gpt-6-luna`).
- In the private admin panel, open **AI DESIGN MENU & TEKS**, choose one of the four supported display areas, provide a style instruction, inspect the preview, and explicitly save it.
- The feature changes only approved display copy for the group menu, group order panel, member welcome message, and admin welcome message. It cannot edit buttons, callback actions, order/payment logic, balances, database records, or other bot code.
- Reset buttons restore the original built-in copy. The API key must be stored only in the deployment's secret variables, never in source control.
- OpenAI API usage is billed separately from a ChatGPT subscription; review API billing and usage limits before enabling it.
