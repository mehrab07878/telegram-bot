"""
LUNORA | ماه‌نورا — Telegram anonymous multimedia chat (moderated community edition)

Safety design:
- Invite/approval required: users cannot enter the matching queue until approved by an admin.
- Text, photos, voice messages, and videos are relayed without sender attribution. Other files are blocked.
- Block, report, end-chat, cooldown, rate limit, and admin review tools.
- No message bodies are stored in the database.
- Runs with long polling on Windows or a Linux server.

Install:
    python -m pip install -r requirements.txt

Configure:
    Copy .env.example to .env and fill in values.
    Set ADMIN_IDS to your Telegram numeric user ID(s).

Run:
    python bot.py
"""
import asyncio
import logging
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters
)
import os
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer

class DummyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is alive")

def run_dummy_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(('0.0.0.0', port), DummyHandler)
    server.serve_forever()

# اجرای وب‌سرور در پس‌زمینه
Thread(target=run_dummy_server, daemon=True).start()
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "lunora.sqlite3")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
MAX_MESSAGE_LENGTH = int(os.getenv("MAX_MESSAGE_LENGTH", "1500"))
USER_COOLDOWN = float(os.getenv("USER_COOLDOWN", "2.0"))
REPORT_LIMIT = int(os.getenv("REPORT_LIMIT", "3"))
MAX_MEDIA_MB = int(os.getenv("MAX_MEDIA_MB", "20"))
MAX_MEDIA_BYTES = MAX_MEDIA_MB * 1024 * 1024

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing. Copy .env.example to .env and set it.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("lunora")

TEXT = {
    "fa": {
        "welcome": "🌙 به LUNORA | ماه‌نورا خوش آمدی.\n\nاین ربات برای گفت‌وگوی ناشناس در یک جامعه مدیریت‌شده است. متن، عکس، ویس و ویدئو پشتیبانی می‌شود. برای ورود باید مدیر عضویتت را تأیید کند.\n\nلطفاً قوانین را بخوان و /rules را بزن.",
        "rules": "📜 قوانین ماه‌نورا:\n۱) احترام به دیگران الزامی است.\n۲) ارسال اطلاعات شخصی، شماره، آدرس، رمز یا اطلاعات حساب ممنوع است.\n۳) محتوای جنسی، تهدید، آزار، نفرت‌پراکنی و درخواست عکس ممنوع است.\n۴) لینک، فایل‌های اجرایی و اسناد ناشناس ممنوع‌اند؛ متن، عکس، ویس و ویدئو با مسئولیت فرستنده منتقل می‌شوند.\n۵) با دیدن رفتار نامناسب، فوراً /report و سپس /stop را بزن.\n۶) مدیران می‌توانند گزارش‌ها را بررسی و دسترسی را محدود کنند.",
        "pending": "درخواست عضویتت ثبت شد. تا تأیید مدیر نمی‌توانی وارد صف گفت‌وگو شوی.",
        "approved": "عضویتت تأیید شد. از منوی زیر استفاده کن.",
        "rejected": "درخواست عضویت تأیید نشد. اگر فکر می‌کنی اشتباهی شده با مدیر تماس بگیر.",
        "menu": "یکی از گزینه‌ها را انتخاب کن:",
        "searching": "🔎 در حال پیدا کردن یک هم‌صحبت...",
        "matched": "🌙 هم‌صحبت پیدا شد! متن، عکس، ویس یا ویدئو بفرست. برای پایان /stop و برای گزارش /report را بزن.",
        "partner_left": "هم‌صحبتت گفت‌وگو را پایان داد.",
        "ended": "گفت‌وگو پایان یافت.",
        "not_chatting": "در حال حاضر در گفت‌وگویی نیستی.",
        "blocked": "این کاربر مسدود شد. دیگر به او وصل نمی‌شوی.",
        "reported": "گزارشت ثبت شد. برای امنیتت این گفت‌وگو پایان یافت.",
        "report_prompt": "گزارش ثبت می‌شود. اگر خواستی دلیل کوتاهی بنویس؛ یا /cancel بزن.",
        "report_saved": "گزارش برای بررسی مدیر ثبت شد.",
        "not_approved": "هنوز عضویتت تأیید نشده است.",
        "text_only": "فقط متن، عکس، ویس و ویدئو پشتیبانی می‌شوند. این نوع پیام یا فایل قابل انتقال نیست.",
        "too_fast": "کمی آهسته‌تر پیام بده.",
        "no_partner": "هنوز هم‌صحبتی نداری. «جست‌وجو» را بزن.",
        "cancelled": "لغو شد.",
        "language": "زبان انتخاب شد.",
        "help": "دستورات: /start /rules /find /stop /next /report /block /language",
        "admin_only": "این دستور مخصوص مدیر است.",
        "admin_help": "مدیریت:\n/admin — آمار و درخواست‌ها\n/approve USER_ID\n/reject USER_ID\n/ban USER_ID\n/unban USER_ID\n/reports",
        "admin_stats": "👥 کل کاربران: {users}\n✅ تأییدشده: {approved}\n⏳ در انتظار: {pending}\n🚫 مسدود: {banned}\n🔗 در حال گفت‌وگو: {chats}\n📨 گزارش‌های باز: {reports}",
        "admin_sent": "انجام شد.",
        "unknown": "متوجه نشدم. از دکمه‌ها یا /help استفاده کن.",
    },
    "en": {
        "welcome": "🌙 Welcome to LUNORA.\n\nThis is a moderated anonymous chat community supporting text, photos, voice messages, and videos. An admin must approve your membership before matching.\n\nRead /rules before joining.",
        "rules": "📜 LUNORA rules:\n1) Be respectful.\n2) Never share personal details, phone numbers, addresses, passwords, or account information.\n3) Sexual content, threats, harassment, hate, and requests for photos are prohibited.\n4) Links and untrusted documents/executable files are prohibited. Text, photos, voice messages, and videos are relayed at the sender’s responsibility.\n5) If someone behaves inappropriately, use /report and then /stop.\n6) Admins may review reports and restrict access.",
        "pending": "Your membership request was submitted. You cannot enter the chat queue until an admin approves it.",
        "approved": "Your membership is approved. Use the menu below.",
        "rejected": "Your membership request was not approved. Contact an admin if you think this is a mistake.",
        "menu": "Choose an option:",
        "searching": "🔎 Finding a conversation partner...",
        "matched": "🌙 You are connected! Send text, a photo, voice message, or video. Use /stop to end or /report to report.",
        "partner_left": "Your partner ended the conversation.",
        "ended": "Conversation ended.",
        "not_chatting": "You are not in a conversation.",
        "blocked": "User blocked. You will not be matched with them again.",
        "reported": "Your report was submitted. This conversation has ended for your safety.",
        "report_prompt": "Your report will be saved. Send a short reason, or /cancel.",
        "report_saved": "Your report was sent to the moderators.",
        "not_approved": "Your membership is not approved yet.",
        "text_only": "Only text, photos, voice messages, and videos are supported. This message or file type cannot be relayed.",
        "too_fast": "Please slow down.",
        "no_partner": "You are not connected yet. Press Find.",
        "cancelled": "Cancelled.",
        "language": "Language updated.",
        "help": "Commands: /start /rules /find /stop /next /report /block /language",
        "admin_only": "Admin-only command.",
        "admin_help": "Admin:\n/admin — stats and pending users\n/approve USER_ID\n/reject USER_ID\n/ban USER_ID\n/unban USER_ID\n/reports",
        "admin_stats": "👥 Users: {users}\n✅ Approved: {approved}\n⏳ Pending: {pending}\n🚫 Banned: {banned}\n🔗 Active chats: {chats}\n📨 Open reports: {reports}",
        "admin_sent": "Done.",
        "unknown": "I didn't understand. Use the buttons or /help.",
    },
}

def tr(user_id: int, key: str) -> str:
    lang = get_user(user_id)["lang"]
    return TEXT.get(lang, TEXT["fa"]).get(key, TEXT["fa"][key])

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=20000")
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            lang TEXT NOT NULL DEFAULT 'fa',
            approved INTEGER NOT NULL DEFAULT 0,
            banned INTEGER NOT NULL DEFAULT 0,
            joined_at INTEGER NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            gender TEXT NOT NULL DEFAULT '',
            age INTEGER NOT NULL DEFAULT 0,
            bio TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS queue(
            user_id INTEGER PRIMARY KEY,
            queued_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chats(
            user_id INTEGER PRIMARY KEY,
            partner_id INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS blocks(
            user_id INTEGER NOT NULL,
            blocked_id INTEGER NOT NULL,
            PRIMARY KEY(user_id, blocked_id)
        );
        CREATE TABLE IF NOT EXISTS reports(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_id INTEGER NOT NULL,
            reported_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
        );
        CREATE INDEX IF NOT EXISTS idx_queue_time ON queue(queued_at);
        CREATE INDEX IF NOT EXISTS idx_reports_status_time ON reports(status, created_at);
        CREATE INDEX IF NOT EXISTS idx_blocks_reverse ON blocks(blocked_id, user_id);
        """)
        # Safe schema migration for databases created by earlier LUNORA versions.
        existing = {r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()}
        for column, definition in {
            "display_name": "TEXT NOT NULL DEFAULT ''",
            "gender": "TEXT NOT NULL DEFAULT ''",
            "age": "INTEGER NOT NULL DEFAULT 0",
            "bio": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in existing:
                con.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
        for admin in ADMIN_IDS:
            con.execute(
                "INSERT OR IGNORE INTO users(user_id,lang,approved,banned,joined_at) VALUES(?,?,?,?,?)",
                (admin, "fa", 1, 0, int(time.time()))
            )

def get_user(user_id: int):
    with db() as con:
        row = con.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row:
            return dict(row)
        con.execute(
            "INSERT INTO users(user_id,lang,approved,banned,joined_at) VALUES(?,?,?,?,?)",
            (user_id, "fa", 0, 0, int(time.time()))
        )
    return {"user_id": user_id, "lang": "fa", "approved": 0, "banned": 0}

def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS

def is_approved(uid: int) -> bool:
    u = get_user(uid)
    return bool(u["approved"]) and not bool(u["banned"])

def keyboard(uid: int):
    lang = get_user(uid)["lang"]
    if lang == "fa":
        rows = [[KeyboardButton("🔎 جست‌وجو"), KeyboardButton("⏹ پایان")],
                [KeyboardButton("🚫 مسدودکردن"), KeyboardButton("⚠️ گزارش")],
                [KeyboardButton("🌐 زبان / Language"), KeyboardButton("📜 قوانین")]]
    else:
        rows = [[KeyboardButton("🔎 Find"), KeyboardButton("⏹ Stop")],
                [KeyboardButton("🚫 Block"), KeyboardButton("⚠️ Report")],
                [KeyboardButton("🌐 Language"), KeyboardButton("📜 Rules")]]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def partner_of(uid: int):
    with db() as con:
        row = con.execute("SELECT partner_id FROM chats WHERE user_id=?", (uid,)).fetchone()
        return row["partner_id"] if row else None

def blocked_either(a: int, b: int) -> bool:
    with db() as con:
        row = con.execute(
            "SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)",
            (a, b, b, a)
        ).fetchone()
        return bool(row)

async def end_chat(context, uid: int, notify_partner=True):
    partner = partner_of(uid)
    with db() as con:
        con.execute("DELETE FROM chats WHERE user_id=?", (uid,))
        if partner is not None:
            con.execute("DELETE FROM chats WHERE user_id=?", (partner,))
    if partner is not None and notify_partner:
        try:
            await context.bot.send_message(partner, tr(partner, "partner_left"))
        except Exception:
            pass
    return partner

async def find_partner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_approved(uid):
        await update.effective_message.reply_text(tr(uid, "not_approved"))
        return
    await end_chat(context, uid)
    with db() as con:
        con.execute("DELETE FROM queue WHERE user_id=?", (uid,))
        candidates = con.execute("""
            SELECT q.user_id FROM queue q
            JOIN users u ON u.user_id=q.user_id
            WHERE u.approved=1 AND u.banned=0 AND q.user_id<>?
            ORDER BY q.queued_at ASC
        """, (uid,)).fetchall()
    chosen = None
    for row in candidates:
        candidate = row["user_id"]
        if partner_of(candidate) is None and not blocked_either(uid, candidate):
            chosen = candidate
            break
    if chosen is None:
        with db() as con:
            con.execute("INSERT OR REPLACE INTO queue(user_id,queued_at) VALUES(?,?)", (uid, int(time.time())))
        await update.effective_message.reply_text(tr(uid, "searching"), reply_markup=keyboard(uid))
        return
    with db() as con:
        con.execute("DELETE FROM queue WHERE user_id IN (?,?)", (uid, chosen))
        con.execute("INSERT OR REPLACE INTO chats(user_id,partner_id) VALUES(?,?)", (uid, chosen))
        con.execute("INSERT OR REPLACE INTO chats(user_id,partner_id) VALUES(?,?)", (chosen, uid))
    await update.effective_message.reply_text(tr(uid, "matched"), reply_markup=keyboard(uid))
    try:
        await context.bot.send_message(chosen, tr(chosen, "matched"), reply_markup=keyboard(chosen))
    except Exception:
        await end_chat(context, uid, notify_partner=False)


# -------------------- LUNORA PRO: profiles, 100 feature menu, mini-games --------------------
FEATURES = [
"جست‌وجوی سریع","جست‌وجوی تصادفی","گفت‌وگوی متنی","گفت‌وگوی تصویری (ارسال عکس)","پیام صوتی","ارسال ویدئو","پایان گفت‌وگو","رفتن به نفر بعدی","گزارش کاربر","مسدودسازی کاربر",
"پروفایل من","ویرایش نام نمایشی","ویرایش سن","ویرایش جنسیت","ویرایش بیوگرافی","نمایش قوانین","راهنمای امنیت","تنظیم زبان","وضعیت عضویت","درخواست پشتیبانی",
"بازی سنگ کاغذ قیچی","بازی حدس عدد","چیستان روز","سؤال سریع","حقیقت یا جرئت (ایمن)","حدس ایموجی","بازی کلمات","بازی حافظه","مسابقه اطلاعات عمومی","شمارش معکوس",
"شروع گفت‌وگوی دوستانه","موضوعات پیشنهادی","سؤال یخ‌شکن ۱","سؤال یخ‌شکن ۲","سؤال یخ‌شکن ۳","معرفی علایق","موسیقی مورد علاقه","فیلم مورد علاقه","کتاب مورد علاقه","ورزش مورد علاقه",
"حال‌وهوای امروز","جمله انگیزشی","نقل‌قول روز","لطیفه روز","داستان کوتاه","چالش خلاقیت","تمرین زبان","واژه انگلیسی روز","تمرین فارسی","تمرین معلومات",
"تنظیم اعلان‌ها","حریم خصوصی","حذف بیوگرافی","خروج از صف","مشاهده وضعیت صف","تازه‌سازی منو","پروفایل عمومی (محدود)","تغییر عکس پروفایل در تلگرام","راهنمای شروع","سؤالات متداول",
"پیشنهاد دوست‌یابی","گفت‌وگوی بر اساس علایق","گفت‌وگوی بر اساس زبان","گفت‌وگوی بر اساس سن (اختیاری)","فیلتر مزاحمت","راهنمای گزارش","راهنمای مسدودسازی","قوانین رسانه","محدودیت ارسال","یادآوری امنیت",
"بازی شیر یا خط","بازی تاس","انتخاب تصادفی","عدد شانسی","فال سرگرمی (غیرواقعی)","پانتومیم متنی","کلمه‌سازی","اسم‌فامیل متنی","کوییز جغرافیا","کوییز تاریخ",
"کوییز فناوری","کوییز سینما","کوییز ورزش","کوییز طبیعت","کوییز عمومی","معمای منطقی","معمای تصویری با ایموجی","بازی زنجیره کلمات","بازی سؤال بله/خیر","بازی حدس شخصیت خیالی",
"راهنمای مدیر","آمار جامعه","درخواست بررسی حساب","اعتراض به محدودیت","گزارش مشکل فنی","راهنمای تغییر حساب","پشتیبان‌گیری اطلاعات","درباره ماه‌نورا","نسخه ربات","ارسال پیشنهاد"
]
MENU_PAGE_SIZE = 10
RPS = {"🪨 سنگ":"سنگ", "📄 کاغذ":"کاغذ", "✂️ قیچی":"قیچی"}
RPS_KEYS = ["🪨 سنگ", "📄 کاغذ", "✂️ قیچی"]

def profile_keyboard():
    return ReplyKeyboardMarkup(
        [[KeyboardButton("👩 دختر"), KeyboardButton("👨 پسر")],
         [KeyboardButton("🔙 انصراف")]], resize_keyboard=True
    )

def main_keyboard(uid):
    return ReplyKeyboardMarkup([
        [KeyboardButton("🌟 منوی ۱۰۰تایی"), KeyboardButton("👤 پروفایل من")],
        [KeyboardButton("🔎 جست‌وجو"), KeyboardButton("🎮 بازی‌ها")],
        [KeyboardButton("⏹ پایان"), KeyboardButton("➡️ نفر بعدی")],
        [KeyboardButton("⚠️ گزارش"), KeyboardButton("🚫 مسدودکردن")],
        [KeyboardButton("📜 قوانین"), KeyboardButton("🌐 زبان")]
    ], resize_keyboard=True)

def menu_keyboard(page=0):
    start_i = page * MENU_PAGE_SIZE
    chunk = FEATURES[start_i:start_i+MENU_PAGE_SIZE]
    rows = [[KeyboardButton("✨ "+x)] for x in chunk]
    nav = []
    if page > 0: nav.append(KeyboardButton("⬅️ صفحه قبل"))
    if start_i + MENU_PAGE_SIZE < len(FEATURES): nav.append(KeyboardButton("صفحه بعد ➡️"))
    nav.append(KeyboardButton("🏠 خانه"))
    rows.append(nav)
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def profile_text(uid):
    u = get_user(uid)
    gender = {"female":"دختر","male":"پسر"}.get(u.get("gender"), "ثبت نشده")
    return (f"👤 پروفایل ماه‌نورا\n\nنام نمایشی: {u.get('display_name') or 'ثبت نشده'}"
            f"\nجنسیت: {gender}\nسن: {u.get('age') or 'ثبت نشده'}"
            f"\nبیو: {u.get('bio') or '—'}\n\nشناسه تلگرام شما برای دیگر کاربران نمایش داده نمی‌شود.")

async def begin_registration(update, context):
    uid = update.effective_user.id
    context.user_data["registration_step"] = "name"
    await update.effective_message.reply_text(
        "🌙 به ماه‌نورا خوش آمدی!\nبرای ساخت پروفایل، یک نام نمایشی بفرست (نه نام کامل یا اطلاعات شخصی).",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 انصراف")]], resize_keyboard=True)
    )

async def menu_feature(update, context, feature):
    uid = update.effective_user.id
    # Core actions are real; other tiles are organized shortcuts/info, not fake services.
    if feature in ("جست‌وجوی سریع", "جست‌وجوی تصادفی"):
        await find_partner(update, context); return
    if feature == "پروفایل من":
        await update.effective_message.reply_text(profile_text(uid), reply_markup=main_keyboard(uid)); return
    if feature in ("بازی سنگ کاغذ قیچی",):
        context.user_data["game"] = "rps"
        await update.effective_message.reply_text("یکی را انتخاب کن؛ من هم تصادفی انتخاب می‌کنم.",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton(x) for x in RPS_KEYS],
                                              [KeyboardButton("🏠 خانه")]], resize_keyboard=True)); return
    if feature == "بازی حدس عدد":
        context.user_data["game"] = "guess"
        context.user_data["secret_number"] = __import__("random").randint(1, 10)
        await update.effective_message.reply_text("🎯 یک عدد بین ۱ تا ۱۰ حدس بزن و بفرست.", reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🏠 خانه")]], resize_keyboard=True)); return
    if feature in ("بازی شیر یا خط", "بازی تاس", "عدد شانسی", "انتخاب تصادفی"):
        import random
        result = {"بازی شیر یا خط":random.choice(["🪙 شیر","🪙 خط"]),
                  "بازی تاس":f"🎲 {random.randint(1,6)}",
                  "عدد شانسی":f"🍀 {random.randint(1,100)}",
                  "انتخاب تصادفی":random.choice(["🌙 ماه","⭐ ستاره"])}[feature]
        await update.effective_message.reply_text(result, reply_markup=main_keyboard(uid)); return
    descriptions = {
      "شروع گفت‌وگوی دوستانه":"برای شروع گفت‌وگو از «جست‌وجو» استفاده کن.",
      "حریم خصوصی":"نام کاربری، شماره، آدرس، رمز و اطلاعات شخصی را برای افراد ناشناس نفرست.",
      "راهنمای امنیت":"اگر مزاحمت دیدی، گزارش بده و گفت‌وگو را پایان بده.",
      "درباره ماه‌نورا":"ماه‌نورا یک ربات گفت‌وگوی ناشناس و سرگرمی است.",
      "نمایش قوانین":"قوانین را با /rules بخوان.",
      "ارسال پیشنهاد":"پیشنهادت را برای مدیر ربات ارسال کن."
    }
    msg = descriptions.get(feature, "این گزینه در فهرست امکانات ماه‌نورا قرار دارد. بعضی امکانات در نسخه‌های بعدی فعال می‌شوند؛ این گزینه فعلاً سرویس مستقلی اجرا نمی‌کند.")
    await update.effective_message.reply_text("✨ "+feature+"\n\n"+msg, reply_markup=main_keyboard(uid))

async def handle_onboarding_and_menu(update, context, text):
    uid = update.effective_user.id
    step = context.user_data.get("registration_step")
    if text == "🔙 انصراف":
        context.user_data.pop("registration_step", None)
        await update.effective_message.reply_text("ثبت‌نام لغو شد.", reply_markup=main_keyboard(uid)); return True
    if step == "name":
        name = text.strip()[:32]
        if len(name) < 2:
            await update.effective_message.reply_text("نام نمایشی باید حداقل ۲ حرف باشد."); return True
        context.user_data["reg_name"] = name
        context.user_data["registration_step"] = "age"
        await update.effective_message.reply_text("سن خود را وارد کن. این نسخه فقط برای افراد ۱۸ سال به بالا است.")
        return True
    if step == "age":
        if not text.isdigit() or not 18 <= int(text) <= 99:
            await update.effective_message.reply_text("برای ادامه باید ۱۸ سال یا بیشتر داشته باشی. سن را به عدد وارد کن؛ افراد زیر ۱۸ سال مجاز نیستند.")
            return True
        context.user_data["reg_age"] = int(text)
        context.user_data["registration_step"] = "gender"
        await update.effective_message.reply_text("جنسیت را انتخاب کن:", reply_markup=profile_keyboard()); return True
    if step == "gender":
        gender = "female" if text == "👩 دختر" else ("male" if text == "👨 پسر" else "")
        if not gender:
            await update.effective_message.reply_text("یکی از گزینه‌های دختر یا پسر را انتخاب کن.", reply_markup=profile_keyboard()); return True
        with db() as con:
            con.execute("UPDATE users SET display_name=?,age=?,gender=? WHERE user_id=?",
                        (context.user_data.pop("reg_name"), context.user_data.pop("reg_age"), gender, uid))
        context.user_data.pop("registration_step", None)
        await update.effective_message.reply_text("✅ پروفایلت ثبت شد. درخواست عضویت برای بررسی مدیر ارسال می‌شود.", reply_markup=main_keyboard(uid))
        for admin in ADMIN_IDS:
            try: await context.bot.send_message(admin, f"درخواست عضویت ماه‌نورا\nUser ID: {uid}\nAge: {get_user(uid)['age']}\n/approve {uid}")
            except Exception: pass
        return True
    if text == "🌟 منوی ۱۰۰تایی":
        context.user_data["menu_page"] = 0
        await update.effective_message.reply_text("🌟 مرکز امکانات ماه‌نورا — ۱۰۰ گزینه در ۱۰ صفحه", reply_markup=menu_keyboard(0)); return True
    if text == "صفحه بعد ➡️":
        page = min(9, context.user_data.get("menu_page",0)+1); context.user_data["menu_page"] = page
        await update.effective_message.reply_text(f"🌟 منوی امکانات — صفحه {page+1}/10", reply_markup=menu_keyboard(page)); return True
    if text == "⬅️ صفحه قبل":
        page = max(0, context.user_data.get("menu_page",0)-1); context.user_data["menu_page"] = page
        await update.effective_message.reply_text(f"🌟 منوی امکانات — صفحه {page+1}/10", reply_markup=menu_keyboard(page)); return True
    if text in ("🏠 خانه", "👤 پروفایل من"):
        context.user_data.pop("game", None)
        await update.effective_message.reply_text(profile_text(uid) if text=="👤 پروفایل من" else "🏠 منوی اصلی ماه‌نورا", reply_markup=main_keyboard(uid)); return True
    if text == "🎮 بازی‌ها":
        await update.effective_message.reply_text("🎮 بازی‌ها:\n✨ بازی سنگ کاغذ قیچی\n✨ بازی حدس عدد\n✨ بازی شیر یا خط\n✨ بازی تاس\n✨ عدد شانسی", reply_markup=menu_keyboard(2)); return True
    if text in RPS_KEYS and context.user_data.get("game") == "rps":
        import random
        mine = RPS[text]; theirs = random.choice(list(RPS.values()))
        win = (mine,theirs) in (("سنگ","قیچی"),("قیچی","کاغذ"),("کاغذ","سنگ"))
        result = "مساوی شد!" if mine==theirs else ("🎉 بردی!" if win else "این دور من بردم!")
        context.user_data.pop("game",None)
        await update.effective_message.reply_text(f"تو: {mine}\nربات: {theirs}\n{result}", reply_markup=main_keyboard(uid)); return True
    if context.user_data.get("game") == "guess":
        if not text.isdigit() or not 1 <= int(text) <= 10:
            await update.effective_message.reply_text("یک عدد بین ۱ تا ۱۰ بفرست."); return True
        secret = context.user_data.pop("secret_number")
        context.user_data.pop("game",None)
        await update.effective_message.reply_text("🎉 درست حدس زدی!" if int(text)==secret else f"عدد من {secret} بود. دوباره تلاش کن!", reply_markup=main_keyboard(uid)); return True
    if text.startswith("✨ "):
        await menu_feature(update, context, text[2:]); return True
    return False

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    u = get_user(uid)
    if not u.get("display_name") or not u.get("gender") or int(u.get("age") or 0) < 18:
        await begin_registration(update, context)
        return
    await update.message.reply_text(tr(uid, "welcome"), reply_markup=main_keyboard(uid))
    if not u["approved"] and not is_admin(uid):
        await update.message.reply_text(tr(uid, "pending"))

async def rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(tr(update.effective_user.id, "rules"))

async def find_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await find_partner(update, context)

async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    with db() as con:
        con.execute("DELETE FROM queue WHERE user_id=?", (uid,))
    partner = await end_chat(context, uid)
    await update.message.reply_text(tr(uid, "ended"), reply_markup=main_keyboard(uid))

async def next_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await stop_cmd(update, context)
    await find_partner(update, context)

async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    partner = partner_of(uid)
    if partner is None:
        await update.message.reply_text(tr(uid, "not_chatting"))
        return
    context.user_data["report_target"] = partner
    await update.message.reply_text(tr(uid, "report_prompt"))

async def block_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    partner = partner_of(uid)
    if partner is None:
        await update.message.reply_text(tr(uid, "not_chatting"))
        return
    with db() as con:
        con.execute("INSERT OR IGNORE INTO blocks(user_id,blocked_id) VALUES(?,?)", (uid, partner))
    await end_chat(context, uid)
    await update.message.reply_text(tr(uid, "blocked"))

async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if context.args and context.args[0].lower() in ("fa", "en"):
        lang = context.args[0].lower()
        with db() as con:
            con.execute("UPDATE users SET lang=? WHERE user_id=?", (lang, uid))
        await update.message.reply_text(TEXT[lang]["language"], reply_markup=keyboard(uid))
    else:
        await update.message.reply_text("انتخاب زبان / Choose language:\n/language fa\n/language en")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.message
    if msg.chat.type != ChatType.PRIVATE:
        return
    if context.user_data.get("report_target"):
        target = context.user_data.pop("report_target")
        reason = (msg.text or "").strip()[:500]
        if reason == "/cancel":
            await msg.reply_text(tr(uid, "cancelled"))
            return
        with db() as con:
            con.execute(
                "INSERT INTO reports(reporter_id,reported_id,reason,created_at) VALUES(?,?,?,?)",
                (uid, target, reason or "No reason supplied", int(time.time()))
            )
        await end_chat(context, uid)
        await msg.reply_text(tr(uid, "report_saved"))
        for admin in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin, f"⚠️ LUNORA report\nReporter ID: {uid}\nReported ID: {target}\nReason: {reason[:500]}"
                )
            except Exception:
                pass
        return

    text = (msg.text or "").strip()
    if await handle_onboarding_and_menu(update, context, text):
        return
    if text in ("🔎 جست‌وجو", "🔎 Find", "🔎 جست‌وجو"):
        await find_partner(update, context); return
    if text in ("⏹ پایان", "⏹ Stop"):
        await stop_cmd(update, context); return
    if text == "➡️ نفر بعدی":
        await next_cmd(update, context); return
    if text in ("🚫 مسدودکردن", "🚫 Block"):
        await block_cmd(update, context); return
    if text in ("⚠️ گزارش", "⚠️ Report"):
        await report_cmd(update, context); return
    if text in ("📜 قوانین", "📜 Rules"):
        await rules(update, context); return
    if text in ("🌐 زبان / Language", "🌐 Language"):
        await language_cmd(update, context); return

    if not is_approved(uid):
        await msg.reply_text(tr(uid, "not_approved")); return
    if len(text) > MAX_MESSAGE_LENGTH:
        await msg.reply_text(f"Message too long. Limit: {MAX_MESSAGE_LENGTH} characters."); return
    # Conservative filter: do not relay URLs, phone numbers, or obvious contact handles.
    if re.search(r"(https?://|www\.|t\.me/|@[A-Za-z0-9_]{4,}|\+?\d[\d\s().-]{7,})", text, re.I):
        await msg.reply_text("برای حفظ حریم خصوصی، لینک‌ها و اطلاعات تماس منتقل نمی‌شوند.")
        return
    partner = partner_of(uid)
    if partner is None:
        await msg.reply_text(tr(uid, "no_partner")); return
    now = time.time()
    last = context.user_data.get("last_message_at", 0)
    if now - last < USER_COOLDOWN:
        await msg.reply_text(tr(uid, "too_fast")); return
    context.user_data["last_message_at"] = now
    try:
        # Send plain text only; sender identity is not attached.
        await context.bot.send_message(chat_id=partner, text=text[:MAX_MESSAGE_LENGTH])
    except Exception:
        await end_chat(context, uid, notify_partner=False)
        await msg.reply_text("Could not deliver message. Conversation ended.")

async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Relay only explicitly supported media types, without exposing sender identity."""
    uid = update.effective_user.id
    msg = update.effective_message
    if msg.chat.type != ChatType.PRIVATE:
        return
    if context.user_data.get("report_target"):
        await msg.reply_text("لطفاً ابتدا گزارش را با یک پیام متنی تکمیل کن یا /cancel بزن.")
        return
    if not is_approved(uid):
        await msg.reply_text(tr(uid, "not_approved"))
        return

    # Reject captions containing obvious contact details or external links.
    caption = (msg.caption or "").strip()
    if caption and re.search(r"(https?://|www\\.|t\\.me/|@[A-Za-z0-9_]{4,}|\\+?\\d[\\d\\s().-]{7,})", caption, re.I):
        await msg.reply_text("برای حفظ حریم خصوصی، لینک‌ها و اطلاعات تماس در کپشن پذیرفته نمی‌شوند.")
        return

    media_obj = msg.photo[-1] if msg.photo else (msg.voice or msg.video)
    if media_obj and getattr(media_obj, "file_size", None) and media_obj.file_size > MAX_MEDIA_BYTES:
        await msg.reply_text(f"حجم رسانه باید کمتر از {MAX_MEDIA_MB} مگابایت باشد.")
        return

    partner = partner_of(uid)
    if partner is None:
        await msg.reply_text(tr(uid, "no_partner"))
        return

    now = time.time()
    last = context.user_data.get("last_message_at", 0)
    if now - last < USER_COOLDOWN:
        await msg.reply_text(tr(uid, "too_fast"))
        return
    context.user_data["last_message_at"] = now

    try:
        # copy_message relays the content without forwarding the original sender header.
        await context.bot.copy_message(
            chat_id=partner,
            from_chat_id=msg.chat_id,
            message_id=msg.message_id,
            protect_content=True,
        )
    except Exception:
        log.exception("Media relay failed for user %s", uid)
        await end_chat(context, uid, notify_partner=False)
        await msg.reply_text("ارسال رسانه انجام نشد؛ گفت‌وگو پایان یافت.")

async def unsupported(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user:
        await update.effective_message.reply_text(tr(update.effective_user.id, "text_only"))

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text(tr(uid, "admin_only")); return
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        approved = con.execute("SELECT COUNT(*) n FROM users WHERE approved=1 AND banned=0").fetchone()["n"]
        pending = con.execute("SELECT COUNT(*) n FROM users WHERE approved=0 AND banned=0").fetchone()["n"]
        banned = con.execute("SELECT COUNT(*) n FROM users WHERE banned=1").fetchone()["n"]
        chats = con.execute("SELECT COUNT(*) n FROM chats").fetchone()["n"] // 2
        reports = con.execute("SELECT COUNT(*) n FROM reports WHERE status='open'").fetchone()["n"]
        pending_ids = con.execute("SELECT user_id FROM users WHERE approved=0 AND banned=0 ORDER BY joined_at DESC LIMIT 30").fetchall()
    await update.message.reply_text(
        TEXT[get_user(uid)["lang"]]["admin_stats"].format(
            users=users, approved=approved, pending=pending, banned=banned, chats=chats, reports=reports
        ) + "\n\nPending IDs:\n" + ("\n".join(str(r["user_id"]) for r in pending_ids) or "None")
        + "\n\n" + TEXT[get_user(uid)["lang"]]["admin_help"]
    )

async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text(tr(uid, "admin_only")); return
    command = update.message.text.split()[0].lower().lstrip("/")
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(f"Usage: /{command} USER_ID"); return
    target = int(context.args[0])
    if command in ("approve", "reject", "ban", "unban"):
        with db() as con:
            if command == "approve":
                con.execute("UPDATE users SET approved=1,banned=0 WHERE user_id=?", (target,))
            elif command == "reject":
                con.execute("UPDATE users SET approved=0 WHERE user_id=?", (target,))
                con.execute("DELETE FROM queue WHERE user_id=?", (target,))
            elif command == "ban":
                con.execute("UPDATE users SET banned=1 WHERE user_id=?", (target,))
                con.execute("DELETE FROM queue WHERE user_id=?", (target,))
            elif command == "unban":
                con.execute("UPDATE users SET banned=0 WHERE user_id=?", (target,))
        if command in ("reject", "ban"):
            await end_chat(context, target)
        try:
            note = {"approve": "Your LUNORA membership is approved.",
                    "reject": "Your membership request was rejected.",
                    "ban": "Your LUNORA access has been restricted.",
                    "unban": "Your LUNORA access has been restored."}[command]
            await context.bot.send_message(target, note)
        except Exception:
            pass
        await update.message.reply_text(tr(uid, "admin_sent"))
    else:
        await update.message.reply_text(tr(uid, "admin_help"))

async def reports_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text(tr(uid, "admin_only")); return
    with db() as con:
        rows = con.execute(
            "SELECT id,reporter_id,reported_id,reason,created_at FROM reports WHERE status='open' ORDER BY id DESC LIMIT 20"
        ).fetchall()
    if not rows:
        await update.message.reply_text("No open reports.")
        return
    out = []
    for r in rows:
        out.append(f"#{r['id']} | reporter {r['reporter_id']} | reported {r['reported_id']}\n{r['reason']}")
    await update.message.reply_text("\n\n".join(out)[:4000])

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(tr(update.effective_user.id, "help"))

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled exception", exc_info=context.error)

async def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("rules", rules))
    app.add_handler(CommandHandler("find", find_cmd))
    app.add_handler(CommandHandler("next", next_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CommandHandler("report", report_cmd))
    app.add_handler(CommandHandler("block", block_cmd))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler(["approve", "reject", "ban", "unban"], admin_action))
    app.add_handler(CommandHandler("reports", reports_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    supported_media = filters.PHOTO | filters.VOICE | filters.VIDEO
    app.add_handler(MessageHandler(supported_media & ~filters.COMMAND, handle_media))
    app.add_handler(MessageHandler(~filters.TEXT & ~supported_media & ~filters.COMMAND, unsupported))
    app.add_error_handler(error_handler)
    log.info("LUNORA is starting (polling mode)")
    await app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    asyncio.run(main())
