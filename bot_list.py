# BOT LIST ANGGOTA v1 - TANPA TSEL - KHUSUS MENGERJAKAN LIST ANGGOTA - TOKEN BEDA DARI BOT UTAMA - JANGAN PAKE TOKEN BOT MENU
import os, re, csv
from datetime import datetime, timezone, timedelta
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.getenv("TOKEN_LIST") or os.getenv("TOKEN") or ""
NL = chr(10)
DIV = "━━━━━━━━━━━━━━━━"
FILE_LIST = "lists.csv"

# Format list: NOMOR SPASI 4 ICCID TERAKHIR - nomor boleh disensor pake * kayak 0857******* 6479
POLA_LIST = re.compile(r"^08[0-9*]{7,11}\s+\d{4}$")

PROVIDER = {
    "ISAT": {"0814", "0815", "0816", "0855", "0856", "0857", "0858"},
    "XL": {"0817", "0818", "0819", "0859", "0877", "0878"},
    "AXIS": {"0831", "0832", "0833", "0838"},
    "SF": {"0881", "0882", "0887", "0888", "0889"},
}

def cek_provider(nomor):
    awalan = nomor[:4]
    for nama, daftar in PROVIDER.items():
        if awalan in daftar:
            return nama
    return None

def jam_wib():
    return (datetime.now(timezone.utc) + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")

def simpan_list(user_id, username, nomor, iccid4, provider):
    baru = not os.path.exists(FILE_LIST)
    with open(FILE_LIST, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if baru:
            w.writerow(["waktu", "user_id", "username", "nomor", "iccid_4", "provider", "status"])
        w.writerow([jam_wib(), user_id, username, nomor, iccid4, provider, "MENUNGGU PROSES"])

START_TEXT = "💎 BOT LIST ANGGOTA - BIOMETRIK DSE" + NL + "Kirim list kamu di sini, formatnya:" + NL + "" + NL + "NOMOR SPASI 4 ICCID TERAKHIR" + NL + "Contoh: 0857******* 6479" + NL + "" + NL + "Boleh kirim banyak list sekaligus," + NL + "satu list satu baris." + NL + "━━━━━━━━━━━━━━━━" + NL + "Order / tanya: @list_bio_dse_bot"

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(START_TEXT)

async def terima_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    teks = (msg.text or "").strip()
    if not teks:
        return
    user = msg.from_user
    username = ("@" + user.username) if user.username else (user.first_name or "-")
    ok, salah = [], []
    for baris in teks.splitlines():
        baris = baris.strip()
        if not baris:
            continue
        if not POLA_LIST.match(baris):
            salah.append(baris + " - format salah")
            continue
        nomor, iccid4 = baris.split()
        provider = cek_provider(nomor)
        if not provider:
            salah.append(baris + " - nomor tidak dikenal")
            continue
        simpan_list(user.id, username, nomor, iccid4, provider)
        ok.append((nomor, iccid4, provider))
    if not ok and not salah:
        return
    balasan = []
    if ok:
        hitung = {}
        for _, _, p in ok:
            hitung[p] = hitung.get(p, 0) + 1
        ringkas = ", ".join(f"{p} {j} PCS" for p, j in hitung.items())
        balasan.append(f"LIST DITERIMA - {len(ok)} PCS ({ringkas})")
        balasan.append("SEDANG DIPROSES MOHON TUNGGU")
    if salah:
        balasan.append("FORMAT SALAH:")
        balasan.extend(salah[:10])
        balasan.append("Format: NOMOR SPASI 4 ICCID TERAKHIR")
        balasan.append("Contoh: 0857******* 6479")
    await msg.reply_text(NL.join(balasan))

def main():
    if not TOKEN:
        raise SystemExit("TOKEN_LIST kosong di Railway Variables - isi pake token bot baru dari @BotFather")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", start_cmd))
    # Semua chat teks dianggap list - bot ini cuma ngerjain list anggota
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, terima_list))
    app.run_polling()

if __name__ == "__main__":
    main()
