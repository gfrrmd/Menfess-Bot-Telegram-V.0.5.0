import os
import logging
import string
import random
import psycopg
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton, ReactionTypeEmoji
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    filters, ContextTypes, CallbackQueryHandler
)

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)

TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = os.getenv("CHANNEL_ID")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DAILY_MAX = int(os.getenv("DAILY_MAX", "3"))
AUTO_DELETE_MINUTES = int(os.getenv("AUTO_DELETE_MINUTES", "10"))
DATABASE_URL = os.getenv("DATABASE_URL")
BOT_USERNAME = os.getenv("BOT_USERNAME", "")  # tanpa @
DB_CHANNEL = os.getenv("DB_CHANNEL")          # ID channel penyimpanan gambar (e.g. -100xxxxxxxxxx)
PREVIEW_IMAGE = os.getenv("PREVIEW_IMAGE", "")  # opsional: override manual
THUMBNAIL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "thumbnail.jpg")

REFERRAL_BONUS = 3
REFERRAL_WELCOME = 3


# =====================
# LINK CODE GENERATOR
# =====================

def generate_code(length=10):
    chars = string.ascii_letters + string.digits
    return ''.join(random.choices(chars, k=length))


# =====================
# DATABASE
# =====================

def get_conn():
    return psycopg.connect(DATABASE_URL)


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS blocked_users (
                user_id BIGINT PRIMARY KEY,
                reason TEXT NOT NULL,
                blocked_at TIMESTAMP NOT NULL DEFAULT NOW()
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS muted_users (
                user_id BIGINT PRIMARY KEY,
                muted_until TIMESTAMP NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS keyword_blacklist (
                keyword TEXT PRIMARY KEY
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_limit (
                user_id BIGINT NOT NULL,
                date DATE NOT NULL,
                count INT NOT NULL DEFAULT 1,
                PRIMARY KEY (user_id, date)
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS all_users (
                user_id BIGINT PRIMARY KEY,
                joined_at TIMESTAMP NOT NULL DEFAULT NOW()
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS menfess_data (
                msg_id BIGINT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                sent_at TIMESTAMP NOT NULL DEFAULT NOW(),
                auto_delete_at TIMESTAMP
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS referral_bonus (
                user_id BIGINT PRIMARY KEY,
                bonus_quota INT NOT NULL DEFAULT 0
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS referral_used (
                new_user_id BIGINT PRIMARY KEY,
                referrer_id BIGINT NOT NULL,
                used_at TIMESTAMP NOT NULL DEFAULT NOW()
            );
        """)
        # Tabel untuk menyimpan kode link gambar (File Sharing)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS file_links (
                code TEXT PRIMARY KEY,
                db_msg_id BIGINT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT NOW()
            );
        """)
        # Tabel untuk menyimpan konfigurasi bot (thumbnail file_id, dll)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)
        conn.commit()
    logging.info("Database initialized.")


# --- DB Helpers ---

def db_register_user(user_id: int):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO all_users (user_id) VALUES (%s) ON CONFLICT DO NOTHING;",
            (user_id,)
        )
        conn.commit()

def db_is_blocked(user_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, reason, blocked_at FROM blocked_users WHERE user_id = %s;",
            (user_id,)
        ).fetchone()
    if row:
        return {"user_id": row[0], "reason": row[1], "blocked_at": row[2]}
    return None

def db_block(user_id: int, reason: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO blocked_users (user_id, reason, blocked_at) VALUES (%s, %s, NOW()) "
            "ON CONFLICT (user_id) DO UPDATE SET reason = EXCLUDED.reason, blocked_at = NOW();",
            (user_id, reason)
        )
        conn.commit()

def db_unblock(user_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM blocked_users WHERE user_id = %s;", (user_id,))
        conn.commit()
        return cur.rowcount > 0

def db_list_blocked() -> list:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT user_id, reason, blocked_at FROM blocked_users ORDER BY blocked_at DESC;"
        ).fetchall()
    return [{"user_id": r[0], "reason": r[1], "blocked_at": r[2]} for r in rows]

def db_is_muted(user_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT muted_until FROM muted_users WHERE user_id = %s AND muted_until > NOW();",
            (user_id,)
        ).fetchone()
    return row[0] if row else None

def db_mute(user_id: int, until: datetime):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO muted_users (user_id, muted_until) VALUES (%s, %s) "
            "ON CONFLICT (user_id) DO UPDATE SET muted_until = EXCLUDED.muted_until;",
            (user_id, until)
        )
        conn.commit()

def db_unmute(user_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM muted_users WHERE user_id = %s;", (user_id,))
        conn.commit()
        return cur.rowcount > 0

def db_get_daily_count(user_id: int) -> int:
    today = datetime.now().date()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT count FROM daily_limit WHERE user_id = %s AND date = %s;",
            (user_id, today)
        ).fetchone()
    return row[0] if row else 0

def db_increment_daily(user_id: int):
    today = datetime.now().date()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO daily_limit (user_id, date, count) VALUES (%s, %s, 1) "
            "ON CONFLICT (user_id, date) DO UPDATE SET count = daily_limit.count + 1;",
            (user_id, today)
        )
        conn.commit()

def db_reset_daily(user_id: int) -> bool:
    today = datetime.now().date()
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM daily_limit WHERE user_id = %s AND date = %s;",
            (user_id, today)
        )
        conn.commit()
        return cur.rowcount > 0

def db_contains_blacklisted_kw(text: str) -> str | None:
    with get_conn() as conn:
        rows = conn.execute("SELECT keyword FROM keyword_blacklist;").fetchall()
    text_lower = text.lower()
    for (kw,) in rows:
        if kw.lower() in text_lower:
            return kw
    return None

def db_add_kw(kw: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO keyword_blacklist (keyword) VALUES (%s) ON CONFLICT DO NOTHING;",
            (kw,)
        )
        conn.commit()

def db_del_kw(kw: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM keyword_blacklist WHERE keyword = %s;", (kw,))
        conn.commit()
        return cur.rowcount > 0

def db_list_kw() -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT keyword FROM keyword_blacklist ORDER BY keyword;").fetchall()
    return [r[0] for r in rows]

def db_count_kw() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM keyword_blacklist;").fetchone()[0]

def db_all_user_ids() -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT user_id FROM all_users;").fetchall()
    return [r[0] for r in rows]

def db_count_users() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM all_users;").fetchone()[0]

def db_count_blocked() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM blocked_users;").fetchone()[0]

def db_count_muted() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM muted_users WHERE muted_until > NOW();").fetchone()[0]

def db_save_menfess(msg_id: int, user_id: int, auto_delete_at):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO menfess_data (msg_id, user_id, sent_at, auto_delete_at) "
            "VALUES (%s, %s, NOW(), %s) ON CONFLICT DO NOTHING;",
            (msg_id, user_id, auto_delete_at)
        )
        conn.commit()

def db_get_menfess(msg_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT msg_id, user_id, sent_at, auto_delete_at FROM menfess_data WHERE msg_id = %s;",
            (msg_id,)
        ).fetchone()
    if row:
        return {"msg_id": row[0], "user_id": row[1], "sent_at": row[2], "auto_delete_at": row[3]}
    return None

def db_delete_menfess(msg_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM menfess_data WHERE msg_id = %s;", (msg_id,))
        conn.commit()

def db_count_menfess() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM menfess_data;").fetchone()[0]


# =====================
# FILE LINK DB HELPERS
# =====================

def db_save_file_link(code: str, db_msg_id: int):
    """Simpan kode link gambar ke database."""
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO file_links (code, db_msg_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;",
            (code, db_msg_id)
        )
        conn.commit()

def db_get_file_link(code: str) -> int | None:
    """Ambil db_msg_id berdasarkan kode link."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT db_msg_id FROM file_links WHERE code = %s;",
            (code,)
        ).fetchone()
    return row[0] if row else None

def db_count_file_links() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM file_links;").fetchone()[0]


# =====================
# BOT CONFIG DB HELPERS
# =====================

def db_get_config(key: str) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM bot_config WHERE key = %s;", (key,)
        ).fetchone()
    return row[0] if row else None


def db_set_config(key: str, value: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO bot_config (key, value) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;",
            (key, value)
        )
        conn.commit()


def get_preview_image_id() -> str:
    """
    Urutan prioritas:
    1. Env PREVIEW_IMAGE (override manual)
    2. Tersimpan di database (dari upload thumbnail.jpg sebelumnya)
    3. Kosong (fallback ke teks saja)
    """
    if PREVIEW_IMAGE:
        return PREVIEW_IMAGE
    return db_get_config("thumbnail_file_id") or ""


async def upload_thumbnail_if_needed(bot) -> str:
    """
    Dipanggil saat startup. Upload thumbnail.jpg ke Telegram sekali,
    simpan file_id ke DB agar tidak perlu upload ulang tiap restart.
    """
    # Env override? Skip upload
    if PREVIEW_IMAGE:
        logging.info("PREVIEW_IMAGE diambil dari env variable.")
        return PREVIEW_IMAGE

    # Sudah pernah diupload? Pakai dari DB
    saved_id = db_get_config("thumbnail_file_id")
    if saved_id:
        logging.info(f"Thumbnail sudah tersimpan di database: {saved_id[:30]}...")
        return saved_id

    # Cek apakah file thumbnail.jpg ada di repo
    if not os.path.isfile(THUMBNAIL_PATH):
        logging.warning(
            "thumbnail.jpg tidak ditemukan. "
            "Tambahkan thumbnail.jpg ke repo, atau set PREVIEW_IMAGE / gunakan .setpreview."
        )
        return ""

    # Upload ke DB_CHANNEL (atau ke ADMIN sebagai fallback)
    target_chat = int(DB_CHANNEL) if DB_CHANNEL else ADMIN_ID
    try:
        with open(THUMBNAIL_PATH, "rb") as f:
            sent = await bot.send_photo(chat_id=target_chat, photo=f)
        file_id = sent.photo[-1].file_id
        db_set_config("thumbnail_file_id", file_id)
        logging.info(f"thumbnail.jpg berhasil diupload. file_id disimpan ke DB.")
        return file_id
    except Exception as e:
        logging.error(f"Gagal upload thumbnail.jpg: {e}")
        return ""


# ===========================
# MEDIA TO LINK HELPER
# ===========================

async def send_media_as_link(context, msg, clean_content: str, media_type: str) -> tuple:
    """
    Simpan foto/video/gif ke DB Channel, generate link, post thumbnail + tombol ke channel menfess.
    Return: (sent_msg, success: bool)
    media_type: 'photo' | 'video' | 'animation'
    """
    if not DB_CHANNEL:
        return None, False

    try:
        # 1. Simpan media asli ke DB Channel (tanpa "Forwarded from", tanpa caption "mfs!")
        stored = await context.bot.copy_message(
            chat_id=int(DB_CHANNEL),
            from_chat_id=msg.chat_id,
            message_id=msg.message_id,
            caption=""  # hapus caption asli agar "mfs!" tidak ikut tersimpan
        )
        db_msg_id = stored.message_id

        # 2. Generate kode link unik & simpan ke DB
        code = generate_code()
        db_save_file_link(code, db_msg_id)

        # 3. Buat link ke bot
        bot_user = BOT_USERNAME.strip("@") if BOT_USERNAME else "YourBot"
        file_link = f"https://t.me/{bot_user}?start=img_{code}"

        # 4. Label tombol sesuai tipe media
        label_map = {
            "photo":     "🖼️ Lihat Foto",
            "video":     "🎥 Lihat Video",
            "animation": "🎞️ Lihat GIF",
        }
        btn_label = label_map.get(media_type, "🖼️ Lihat Media")

        media_button = InlineKeyboardMarkup([
            [InlineKeyboardButton(btn_label, url=file_link)]
        ])

        # 5. Post ke channel: thumbnail statis + caption + tombol
        preview_id = get_preview_image_id()
        if preview_id:
            sent_msg = await context.bot.send_photo(
                chat_id=CHANNEL_ID,
                photo=preview_id,
                caption=clean_content,
                parse_mode="Markdown",
                reply_markup=media_button
            )
        else:
            sent_msg = await context.bot.send_message(
                chat_id=CHANNEL_ID,
                text=clean_content,
                parse_mode="Markdown",
                reply_markup=media_button,
                disable_web_page_preview=True
            )

        return sent_msg, True

    except Exception as e:
        logging.error(f"Gagal proses {media_type} ke DB Channel: {e}")
        return None, False


# =====================
# REFERRAL DB HELPERS
# =====================

def db_get_referral_bonus(user_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT bonus_quota FROM referral_bonus WHERE user_id = %s;",
            (user_id,)
        ).fetchone()
    return row[0] if row else 0

def db_add_referral_bonus(user_id: int, amount: int):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO referral_bonus (user_id, bonus_quota) VALUES (%s, %s) "
            "ON CONFLICT (user_id) DO UPDATE SET bonus_quota = referral_bonus.bonus_quota + %s;",
            (user_id, amount, amount)
        )
        conn.commit()

def db_use_referral_bonus(user_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT bonus_quota FROM referral_bonus WHERE user_id = %s;",
            (user_id,)
        ).fetchone()
        if row and row[0] > 0:
            conn.execute(
                "UPDATE referral_bonus SET bonus_quota = bonus_quota - 1 WHERE user_id = %s;",
                (user_id,)
            )
            conn.commit()
            return True
    return False

def db_has_used_referral(user_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM referral_used WHERE new_user_id = %s;",
            (user_id,)
        ).fetchone()
    return row is not None

def db_record_referral(new_user_id: int, referrer_id: int):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO referral_used (new_user_id, referrer_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;",
            (new_user_id, referrer_id)
        )
        conn.commit()

def db_count_referrals(referrer_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM referral_used WHERE referrer_id = %s;",
            (referrer_id,)
        ).fetchone()
    return row[0] if row else 0


# =====================
# QUOTA HELPER
# =====================

def get_effective_remaining(user_id: int) -> int:
    daily_used = db_get_daily_count(user_id)
    bonus = db_get_referral_bonus(user_id)
    return (DAILY_MAX - daily_used) + bonus


# =====================
# REPLY KEYBOARD
# =====================

MEMBER_KEYBOARD = ReplyKeyboardMarkup(
    [
        [KeyboardButton("📊 Sisa Limit"), KeyboardButton("ℹ️ Cara Kirim")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Ketik mfs! untuk kirim menfess..."
)

ADMIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        [KeyboardButton("📊 Stats"), KeyboardButton("🧾 Command Admin")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Ketik command admin..."
)


# =====================
# REFERRAL LINK HELPER
# =====================

def get_referral_link(user_id: int) -> str:
    bot_user = BOT_USERNAME.strip("@") if BOT_USERNAME else "YourBot"
    return f"https://t.me/{bot_user}?start=ref_{user_id}"


# =====================
# START
# =====================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    db_register_user(user_id)

    args = context.args

    # === Handle deep link: akses file gambar ===
    if args and args[0].startswith("img_"):
        code = args[0][4:]  # hapus prefix "img_"
        db_msg_id = db_get_file_link(code)
        if db_msg_id and DB_CHANNEL:
            try:
                await context.bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=int(DB_CHANNEL),
                    message_id=db_msg_id,
                    protect_content=True,  # tidak bisa diforward/disimpan
                    caption=""  # pastikan tidak ada sisa caption apapun
                )
            except Exception as e:
                logging.warning(f"Gagal kirim gambar ke user {user_id}: {e}")
                await update.message.reply_text("❌ Gagal mengambil gambar. Link mungkin sudah tidak valid.")
        else:
            await update.message.reply_text("❌ Link gambar tidak valid atau sudah kedaluwarsa.")
        return

    # === Handle deep link: referral ===
    if args and args[0].startswith("ref_"):
        try:
            referrer_id = int(args[0][4:])
            if referrer_id != user_id:
                if not db_has_used_referral(user_id):
                    db_record_referral(user_id, referrer_id)
                    db_add_referral_bonus(user_id, REFERRAL_WELCOME)
                    db_add_referral_bonus(referrer_id, REFERRAL_BONUS)
                    await update.message.reply_text(
                        f"🎉 *Kamu berhasil join lewat referral!*\n\n"
                        f"✨ Kamu mendapat *+{REFERRAL_WELCOME} bonus kuota* menfess!\n"
                        f"🙏 Temanmu juga mendapat *+{REFERRAL_BONUS} bonus kuota* karena mengundangmu.",
                        parse_mode="Markdown"
                    )
                    try:
                        referrer_name = f"@{update.effective_user.username}" if update.effective_user.username else update.effective_user.full_name
                        await context.bot.send_message(
                            chat_id=referrer_id,
                            text=(
                                f"🎉 *Referralmu berhasil!*\n\n"
                                f"👤 *{referrer_name}* baru saja bergabung lewat link referralmu.\n"
                                f"✨ Kamu mendapat *+{REFERRAL_BONUS} bonus kuota* menfess!"
                            ),
                            parse_mode="Markdown"
                        )
                    except Exception as e:
                        logging.warning(f"Gagal kirim notif referral ke referrer {referrer_id}: {e}")
        except (ValueError, IndexError):
            pass

    if user_id == ADMIN_ID:
        await update.message.reply_text(
            "🛠️ *Halo Admin!* Selamat datang di panel Bot Menfess.\n\n"
            "Gunakan tombol di bawah atau ketik command langsung.",
            parse_mode="Markdown",
            reply_markup=ADMIN_KEYBOARD
        )
    else:
        await update.message.reply_text(
            "💌 *Selamat datang di Bot Menfess!*\n\n"
            "Kirim pesan rahasiamu ke channel dengan cara:\n\n"
            "Ketik `mfs!` diikuti isi pesanmu.\n\n"
            "*Contoh:*\n"
            "`mfs! Hai semuanya 😳`\n\n"
            "Bot mendukung teks, foto, video, GIF, dan voice note. Pastikan dengan caption awalan `mfs`\n"
            f"📊 Batas kiriman: *{DAILY_MAX} menfess per hari*",
            parse_mode="Markdown",
            reply_markup=MEMBER_KEYBOARD
        )


# =====================
# REFERRAL COMMAND
# =====================

async def referral_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    db_register_user(user_id)
    ref_link = get_referral_link(user_id)
    bonus = db_get_referral_bonus(user_id)
    total_refs = db_count_referrals(user_id)

    keyboard = [
        [InlineKeyboardButton(
            "🔗 Bagikan Referral",
            url=f"https://t.me/share/url?url={ref_link}&text=Yuk%20kirim%20menfess%20rahasia%20lewat%20bot%20ini!%20Kamu%20dapat%20bonus%20kuota%20gratis%20%F0%9F%8E%89"
        )]
    ]
    await update.message.reply_text(
        f"🔗 *Link Referralmu:*\n\n"
        f"`{ref_link}`\n\n"
        f"👥 Total yang diundang: *{total_refs} orang*\n"
        f"✨ Bonus kuota aktif: *{bonus} slot*\n\n"
        f"Setiap teman yang join lewat linkmu, kamu & dia masing-masing dapat *+{REFERRAL_BONUS} bonus kuota*!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


# =====================
# KEYBOARD BUTTON HANDLER
# =====================

async def keyboard_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    text = msg.text.strip() if msg.text else ""
    user_id = msg.from_user.id

    if text == "📊 Sisa Limit":
        daily_used = db_get_daily_count(user_id)
        bonus = db_get_referral_bonus(user_id)
        remaining_daily = DAILY_MAX - daily_used
        total_remaining = remaining_daily + bonus
        ref_link = get_referral_link(user_id)

        keyboard = [
            [InlineKeyboardButton(
                "🔗 Bagikan Referral & Dapat Bonus Kuota",
                url=f"https://t.me/share/url?url={ref_link}&text=Yuk%20kirim%20menfess%20rahasia%20lewat%20bot%20ini!%20Kamu%20dapat%20bonus%20kuota%20gratis%20%F0%9F%8E%89"
            )]
        ]

        await msg.reply_text(
            f"📊 *Sisa Limit Hari Ini*\n\n"
            f"Kuota harian: *{remaining_daily}/{DAILY_MAX}* slot\n"
            f"Bonus referral: *{bonus}* slot\n"
            f"━━━━━━━━━━━━━━━\n"
            f"Total sisa: *{total_remaining}* slot",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return True

    if text == "ℹ️ Cara Kirim":
        has_db_channel = "✅ Aktif" if DB_CHANNEL else "❌ Tidak dikonfigurasi"
        await msg.reply_text(
            "📝 *Cara Kirim Menfess*\n\n"
            "1️⃣ Ketik `mfs!` diikuti isi pesanmu\n"
            "2️⃣ Bot akan tampilkan *preview* sebelum dikirim\n"
            "3️⃣ Pilih: Kirim biasa, Kirim + Hapus Otomatis, atau Batalkan\n\n"
            "*Media yang didukung:*\n"
            "• Teks\n"
            "• Foto — akan diubah jadi link 🔗\n"
            "• Video (auto spoiler)\n"
            "• Voice note\n\n"
            f"📊 Batas: *{DAILY_MAX} menfess per hari*\n"
            f"🗄️ File Sharing: {has_db_channel}",
            parse_mode="Markdown"
        )
        return True

    if text == "📊 Stats" and user_id == ADMIN_ID:
        await msg.reply_text(
            f"📊 *Statistik Bot*\n"
            f"━━━━━━━━━━━━━━━\n"
            f"👥 Total user: *{db_count_users()}*\n"
            f"🚫 Diblokir: *{db_count_blocked()}*\n"
            f"🔇 Di-mute: *{db_count_muted()}*\n"
            f"🔤 Keyword blacklist: *{db_count_kw()}*\n"
            f"📨 Menfess aktif: *{db_count_menfess()}*\n"
            f"🖼️ File links tersimpan: *{db_count_file_links()}*",
            parse_mode="Markdown"
        )
        return True

    if text == "🧾 Command Admin" and user_id == ADMIN_ID:
        await msg.reply_text(
            "🧾 *Command Admin*\n"
            "━━━━━━━━━━━━━━━\n"
            "`.bl (id) (alasan)` — Blokir user\n"
            "`.unbl (id)` — Unblock user\n"
            "`.listbl` — Daftar user diblokir\n"
            "`.mute (id) (durasi) (h|d)` — Mute sementara\n"
            "`.unmute (id)` — Cabut mute\n"
            "`.reset (id)` — Reset limit harian user\n"
            "`.addf (kata)` — Tambah kata terlarang\n"
            "`.delf (kata)` — Hapus kata terlarang\n"
            "`.listf` — Lihat semua keyword\n"
            "`.bc (pesan)` — Broadcast ke semua user\n"
            "`.stats` — Statistik bot\n"
            "`.setpreview (file_id)` — Set gambar preview default untuk foto menfess",
            parse_mode="Markdown"
        )
        return True

    return False


# =====================
# ADMIN DOT-COMMANDS
# =====================

async def handle_admin_dot_commands(msg, context, user_id: int) -> bool:
    text = msg.text.strip() if msg.text else ""
    if not text.startswith(".") or user_id != ADMIN_ID:
        return False

    parts = text.split()
    cmd = parts[0].lower()
    args = parts[1:]

    if cmd == ".bl":
        if not args:
            await msg.reply_text("Usage: `.bl (id) (alasan opsional)`", parse_mode="Markdown")
            return True
        uid = int(args[0])
        reason = " ".join(args[1:]) if len(args) > 1 else "Tidak ada alasan"
        db_block(uid, reason)
        await msg.reply_text(f"✅ User `{uid}` diblokir.\nAlasan: *{reason}*", parse_mode="Markdown")
        return True

    if cmd == ".unbl":
        if not args:
            await msg.reply_text("Usage: `.unbl (id)`", parse_mode="Markdown")
            return True
        uid = int(args[0])
        if db_unblock(uid):
            await msg.reply_text(f"✅ User `{uid}` di-unblock.", parse_mode="Markdown")
        else:
            await msg.reply_text(f"User `{uid}` tidak ada dalam daftar blokir.", parse_mode="Markdown")
        return True

    if cmd == ".listbl":
        rows = db_list_blocked()
        if not rows:
            await msg.reply_text("📋 Tidak ada user yang diblokir.")
        else:
            lines = [
                f"🆔 `{r['user_id']}`\n  Alasan: {r['reason']}\n  Waktu: {r['blocked_at'].strftime('%d/%m/%Y %H:%M')}"
                for r in rows
            ]
            await msg.reply_text(
                f"🚫 *Daftar User Diblokir ({len(rows)}):*\n\n" + "\n\n".join(lines),
                parse_mode="Markdown"
            )
        return True

    if cmd == ".mute":
        if len(args) < 3:
            await msg.reply_text("Usage: `.mute (id) (durasi) (h|d)`", parse_mode="Markdown")
            return True
        uid = int(args[0])
        duration = int(args[1])
        unit = args[2].lower()
        if unit == "h":
            until = datetime.now() + timedelta(hours=duration)
            label = f"{duration} jam"
        elif unit == "d":
            until = datetime.now() + timedelta(days=duration)
            label = f"{duration} hari"
        else:
            await msg.reply_text("Unit tidak valid. Gunakan `h` atau `d`.", parse_mode="Markdown")
            return True
        db_mute(uid, until)
        await msg.reply_text(
            f"🔇 User `{uid}` di-mute *{label}*.\nBerakhir: {until.strftime('%d/%m/%Y %H:%M')} WIB",
            parse_mode="Markdown"
        )
        return True

    if cmd == ".unmute":
        if not args:
            await msg.reply_text("Usage: `.unmute (id)`", parse_mode="Markdown")
            return True
        uid = int(args[0])
        if db_unmute(uid):
            await msg.reply_text(f"✅ User `{uid}` di-unmute.", parse_mode="Markdown")
        else:
            await msg.reply_text(f"User `{uid}` tidak dalam kondisi mute.", parse_mode="Markdown")
        return True

    if cmd == ".reset":
        if not args:
            await msg.reply_text("Usage: `.reset (id)`", parse_mode="Markdown")
            return True
        uid = int(args[0])
        if db_reset_daily(uid):
            await msg.reply_text(
                f"✅ Limit harian user `{uid}` berhasil direset.\nUser bisa posting lagi hari ini.",
                parse_mode="Markdown"
            )
        else:
            await msg.reply_text(f"ℹ️ User `{uid}` tidak memiliki limit aktif hari ini.", parse_mode="Markdown")
        return True

    if cmd == ".addf":
        if not args:
            await msg.reply_text("Usage: `.addf (kata)`", parse_mode="Markdown")
            return True
        kw = " ".join(args).lower()
        db_add_kw(kw)
        await msg.reply_text(f"✅ Kata *{kw}* ditambahkan.\nTotal: *{db_count_kw()}*", parse_mode="Markdown")
        return True

    if cmd == ".delf":
        if not args:
            await msg.reply_text("Usage: `.delf (kata)`", parse_mode="Markdown")
            return True
        kw = " ".join(args).lower()
        if db_del_kw(kw):
            await msg.reply_text(f"✅ Kata *{kw}* dihapus dari blacklist.", parse_mode="Markdown")
        else:
            await msg.reply_text(f"Kata *{kw}* tidak ada dalam blacklist.", parse_mode="Markdown")
        return True

    if cmd == ".listf":
        kws = db_list_kw()
        if not kws:
            await msg.reply_text("📋 Blacklist keyword kosong.")
        else:
            kw_list = "\n".join([f"• {kw}" for kw in kws])
            await msg.reply_text(f"📋 *Keyword Blacklist ({len(kws)}):*\n\n{kw_list}", parse_mode="Markdown")
        return True

    if cmd == ".bc":
        if not args:
            await msg.reply_text("Usage: `.bc (pesan)`", parse_mode="Markdown")
            return True
        message_text = " ".join(args)
        user_ids = db_all_user_ids()
        await msg.reply_text(f"📢 Broadcast ke {len(user_ids)} user...")
        success = failed = 0
        for uid in user_ids:
            try:
                await context.bot.send_message(
                    chat_id=uid,
                    text=f"📢 *Pengumuman dari Admin:*\n\n{message_text}",
                    parse_mode="Markdown"
                )
                success += 1
            except Exception:
                failed += 1
        await msg.reply_text(f"✅ Selesai! Berhasil: {success} | Gagal: {failed}")
        return True

    if cmd == ".stats":
        await msg.reply_text(
            f"📊 *Statistik Bot*\n"
            f"━━━━━━━━━━━━━━━\n"
            f"👥 Total user: *{db_count_users()}*\n"
            f"🚫 Diblokir: *{db_count_blocked()}*\n"
            f"🔇 Di-mute: *{db_count_muted()}*\n"
            f"🔤 Keyword blacklist: *{db_count_kw()}*\n"
            f"📨 Menfess aktif: *{db_count_menfess()}*\n"
            f"🖼️ File links tersimpan: *{db_count_file_links()}*",
            parse_mode="Markdown"
        )
        return True

    # === Command untuk set gambar preview default ===
    if cmd == ".setpreview":
        if not args:
            current = get_preview_image_id()
            status = f"`{current[:40]}...`" if current else "❌ Belum diset"
            await msg.reply_text(
                f"🖼️ *Status Thumbnail Saat Ini:* {status}\n\n"
                "Usage: `.setpreview (file_id)`\n\n"
                "Cara dapat file_id: kirim foto ke bot → forward ke @RawDataBot → salin file_id.\n\n"
                "💡 Tips: cukup upload `thumbnail.jpg` ke repo, bot akan otomatis pakai saat startup.",
                parse_mode="Markdown"
            )
            return True
        new_id = args[0]
        db_set_config("thumbnail_file_id", new_id)
        await msg.reply_text(
            f"✅ Gambar preview berhasil diset & disimpan ke database!\n\n"
            f"File ID: `{new_id}`",
            parse_mode="Markdown"
        )
        return True

    return False


# =====================
# HANDLE SEMUA PESAN
# =====================

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg:
        return

    user_id = msg.from_user.id
    text = msg.text or msg.caption or ""

    # 1. Cek tombol keyboard
    if msg.text:
        handled = await keyboard_button_handler(update, context)
        if handled:
            return

    # 2. Cek dot-command admin
    if msg.text and msg.text.startswith("."):
        handled = await handle_admin_dot_commands(msg, context, user_id)
        if handled:
            return

    # 3. Handle menfess
    if not text.startswith("mfs!"):
        return

    db_register_user(user_id)
    sender_name = f"@{msg.from_user.username}" if msg.from_user.username else msg.from_user.full_name

    block_info = db_is_blocked(user_id)
    if block_info:
        await msg.reply_text(
            f"🚫 Kamu telah diblokir dari mengirim menfess.\n"
            f"Alasan: *{block_info['reason']}*\n"
            f"Waktu blokir: {block_info['blocked_at'].strftime('%d/%m/%Y %H:%M')} WIB",
            parse_mode="Markdown"
        )
        return

    muted_until = db_is_muted(user_id)
    if muted_until:
        await msg.reply_text(
            f"🔇 Kamu sedang di-mute. Kamu bisa posting lagi setelah *{muted_until.strftime('%d/%m/%Y %H:%M')}* WIB.",
            parse_mode="Markdown"
        )
        return

    effective_remaining = get_effective_remaining(user_id)
    if effective_remaining <= 0:
        ref_link = get_referral_link(user_id)
        keyboard = [
            [InlineKeyboardButton(
                "🔗 Bagikan Referral & Dapat Bonus Kuota",
                url=f"https://t.me/share/url?url={ref_link}&text=Yuk%20kirim%20menfess%20rahasia%20lewat%20bot%20ini!%20Kamu%20dapat%20bonus%20kuota%20gratis%20%F0%9F%8E%89"
            )]
        ]
        await msg.reply_text(
            f"⏳ Kamu sudah mencapai batas *{DAILY_MAX} menfess hari ini*.\n"
            f"Coba lagi besok, atau ajak teman lewat link referral untuk dapat bonus kuota! 😊",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    clean_content = text.replace("mfs!", "💌", 1).strip()
    blocked_kw = db_contains_blacklisted_kw(clean_content)
    if blocked_kw:
        await msg.reply_text(
            f"❌ Menfessmu ditolak karena mengandung kata terlarang: *{blocked_kw}*\n"
            f"Mohon kirim ulang tanpa kata tersebut.",
            parse_mode="Markdown"
        )
        return

    context.user_data["pending_menfess"] = {
        "text": clean_content,
        "original_msg": msg,
        "sender_name": sender_name,
        "trigger_chat_id": msg.chat_id,
        "trigger_message_id": msg.message_id,
    }

    # Tentukan tipe media untuk preview
    if msg.photo:
        media_info = "📷 *Foto* — akan diubah menjadi link 🔗"
    elif msg.video:
        media_info = "🎥 *Video* — akan diubah menjadi link 🔗"
    elif msg.animation:
        media_info = "🎞️ *GIF/Animasi* — akan diubah menjadi link 🔗"
    elif msg.voice:
        media_info = "🎙️ *Voice note*"
    else:
        media_info = "💬 *Teks*"

    preview = clean_content[:200] + ("..." if len(clean_content) > 200 else "")
    keyboard = [
        [InlineKeyboardButton("✅ Kirim!", callback_data="confirm_send")],
        [InlineKeyboardButton(f"🕐 Kirim + Hapus Otomatis {AUTO_DELETE_MINUTES} Menit", callback_data="confirm_autodelete")],
        [InlineKeyboardButton("❌ Batalkan", callback_data="cancel_send")],
    ]
    await msg.reply_text(
        f"📝 *Preview Menfessmu:*\n\n{preview}\n\n"
        f"Tipe: {media_info}\n\n"
        f"Pilih cara pengiriman:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )


# =====================
# SEND MENFESS (CORE)
# =====================

async def _send_menfess(query, context, pending: dict, auto_delete: bool):
    msg = pending["original_msg"]
    clean_content = pending["text"]
    sender_name = pending["sender_name"]
    user_id = query.from_user.id
    trigger_chat_id = pending.get("trigger_chat_id", msg.chat_id)
    trigger_message_id = pending.get("trigger_message_id", msg.message_id)
    sent_msg = None

    if msg.text:
        # === Teks biasa ===
        sent_msg = await context.bot.send_message(chat_id=CHANNEL_ID, text=clean_content)

    elif msg.photo:
        # FOTO → simpan ke DB Channel, post thumbnail + tombol link
        sent_msg, ok = await send_media_as_link(context, msg, clean_content, "photo")
        if not ok:
            # Fallback jika DB_CHANNEL belum dikonfigurasi
            sent_msg = await context.bot.send_photo(
                chat_id=CHANNEL_ID, photo=msg.photo[-1].file_id,
                caption=clean_content, has_spoiler=True
            )

    elif msg.video:
        # VIDEO → simpan ke DB Channel, post thumbnail + tombol link
        sent_msg, ok = await send_media_as_link(context, msg, clean_content, "video")
        if not ok:
            # Fallback jika DB_CHANNEL belum dikonfigurasi
            sent_msg = await context.bot.send_video(
                chat_id=CHANNEL_ID, video=msg.video.file_id,
                caption=clean_content, has_spoiler=True
            )

    elif msg.animation:
        # GIF/ANIMASI → simpan ke DB Channel, post thumbnail + tombol link
        sent_msg, ok = await send_media_as_link(context, msg, clean_content, "animation")
        if not ok:
            # Fallback jika DB_CHANNEL belum dikonfigurasi
            sent_msg = await context.bot.send_animation(
                chat_id=CHANNEL_ID, animation=msg.animation.file_id,
                caption=clean_content
            )

    elif msg.voice:
        sent_msg = await context.bot.send_voice(
            chat_id=CHANNEL_ID, voice=msg.voice.file_id, caption=clean_content
        )
    else:
        await query.edit_message_text("Tipe media ini belum didukung.")
        return

    # === Reaction 🔥 pada postingan channel ===
    try:
        await context.bot.set_message_reaction(
            chat_id=CHANNEL_ID,
            message_id=sent_msg.message_id,
            reaction=[ReactionTypeEmoji(emoji="🔥")]
        )
    except Exception as e:
        logging.warning(f"Gagal beri reaction 🔥 ke channel: {e}")

    # === Reaction ❤️ pada pesan mfs! user ===
    try:
        await context.bot.set_message_reaction(
            chat_id=trigger_chat_id,
            message_id=trigger_message_id,
            reaction=[ReactionTypeEmoji(emoji="❤️")]
        )
    except Exception as e:
        logging.warning(f"Gagal beri reaction ❤️ ke pesan user: {e}")

    # === Konsumsi kuota ===
    bonus = db_get_referral_bonus(user_id)
    if bonus > 0:
        db_use_referral_bonus(user_id)
    else:
        db_increment_daily(user_id)

    clean_ch_id = str(CHANNEL_ID).replace("-100", "")
    channel_link = f"https://t.me/c/{clean_ch_id}/{sent_msg.message_id}"

    auto_delete_at = datetime.now() + timedelta(minutes=AUTO_DELETE_MINUTES) if auto_delete else None
    db_save_menfess(sent_msg.message_id, user_id, auto_delete_at)

    if auto_delete:
        context.application.job_queue.run_once(
            auto_delete_job,
            when=AUTO_DELETE_MINUTES * 60,
            data={"msg_id": sent_msg.message_id},
            name=f"autodel_{sent_msg.message_id}"
        )

    remaining = get_effective_remaining(user_id)
    auto_note = f"\n⏱️ *Menfess ini akan otomatis terhapus dalam {AUTO_DELETE_MINUTES} menit.*" if auto_delete else ""
    ref_link = get_referral_link(user_id)
    confirm_keyboard = [
        [InlineKeyboardButton("🗑️ Hapus Menfess", callback_data=f"del_{sent_msg.message_id}")],
        [InlineKeyboardButton(
            "🔗 Bagikan Referral",
            url=f"https://t.me/share/url?url={ref_link}&text=Yuk%20kirim%20menfess%20rahasia%20lewat%20bot%20ini!%20Kamu%20dapat%20bonus%20kuota%20gratis%20%F0%9F%8E%89"
        )],
    ]

    await query.edit_message_text(
        f"✅ *Menfess terkirim!*\n\n"
        f"🔗 {channel_link}\n"
        f"📊 Sisa kuota hari ini: *{remaining}/{DAILY_MAX}*"
        f"{auto_note}",
        reply_markup=InlineKeyboardMarkup(confirm_keyboard),
        parse_mode="Markdown",
        disable_web_page_preview=True
    )

    await context.bot.send_message(
        chat_id=ADMIN_ID,
        text=(
            f"📩 *LAPORAN MENFESS*\n"
            f"━━━━━━━━━━━━━━━\n"
            f"👤 *Pengirim:* {sender_name}\n"
            f"🆔 *ID:* `{user_id}`\n"
            f"🔗 *Link:* [Lihat Pesan]({channel_link})\n"
            f"💬 *Isi:* {clean_content}"
            f"{auto_note}"
        ),
        parse_mode="Markdown"
    )


async def auto_delete_job(context: ContextTypes.DEFAULT_TYPE):
    data = context.job.data
    msg_id = data["msg_id"]
    if not db_get_menfess(msg_id):
        return
    try:
        await context.bot.delete_message(chat_id=CHANNEL_ID, message_id=msg_id)
        logging.info(f"Auto-delete berhasil: msg_id={msg_id}")
    except Exception as e:
        logging.warning(f"Auto-delete gagal msg_id={msg_id}: {e}")
    finally:
        db_delete_menfess(msg_id)


async def confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "cancel_send":
        context.user_data.pop("pending_menfess", None)
        await query.edit_message_text("❌ Pengiriman menfess dibatalkan.")
        return

    pending = context.user_data.get("pending_menfess")
    if not pending:
        await query.edit_message_text("⚠️ Tidak ada menfess yang menunggu konfirmasi.")
        return

    auto_delete = query.data == "confirm_autodelete"
    try:
        await _send_menfess(query, context, pending, auto_delete=auto_delete)
        context.user_data.pop("pending_menfess", None)
    except Exception as e:
        logging.error(f"Gagal kirim menfess: {e}")
        await query.edit_message_text("Terjadi kesalahan saat mengirim. Pastikan Bot adalah Admin di channel.")


async def delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    msg_id = int(query.data.split("_")[1])
    requester_id = query.from_user.id

    data = db_get_menfess(msg_id)
    if not data:
        await query.answer("⚠️ Data menfess tidak ditemukan.", show_alert=True)
        return

    if data["user_id"] != requester_id:
        await query.answer("❌ Kamu tidak bisa menghapus menfess orang lain!", show_alert=True)
        return

    try:
        await context.bot.delete_message(chat_id=CHANNEL_ID, message_id=msg_id)
        for job in context.application.job_queue.get_jobs_by_name(f"autodel_{msg_id}"):
            job.schedule_removal()
        db_delete_menfess(msg_id)
        await query.answer("✅ Menfess berhasil dihapus!")
        await query.edit_message_text("✅ Menfessmu telah dihapus dari channel.")
    except Exception:
        await query.answer("Gagal menghapus. Pesan mungkin sudah dihapus.", show_alert=True)


# =====================
# STARTUP HOOK
# =====================

async def on_startup(app):
    """Dipanggil otomatis saat bot pertama kali jalan — upload thumbnail.jpg jika belum."""
    await upload_thumbnail_if_needed(app.bot)
    logging.info("Startup selesai.")


# =====================
# MAIN RUNNER
# =====================

def main():
    if not TOKEN:
        print("BOT_TOKEN belum diatur!")
        return
    if not DATABASE_URL:
        print("DATABASE_URL belum diatur!")
        return
    if not DB_CHANNEL:
        print("⚠️  PERINGATAN: DB_CHANNEL belum diatur. Foto akan dikirim langsung tanpa diubah ke link.")
    if not PREVIEW_IMAGE:
        print("⚠️  PERINGATAN: PREVIEW_IMAGE belum diatur. Gunakan .setpreview (file_id) setelah bot berjalan.")

    init_db()

    app = ApplicationBuilder().token(TOKEN).post_init(on_startup).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("referral", referral_command))
    app.add_handler(CallbackQueryHandler(confirm_callback, pattern="^(confirm_send|confirm_autodelete|cancel_send)$"))
    app.add_handler(CallbackQueryHandler(delete_callback, pattern="^del_"))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))

    print("Bot Menfess + File Sharing berjalan...")
    app.run_polling()


if __name__ == '__main__':
    main()
