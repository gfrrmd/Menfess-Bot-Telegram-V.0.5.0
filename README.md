# 💌 Menfess Bot + File Sharing

Bot Telegram untuk mengirim pesan anonim (menfess) ke channel, dengan fitur **file sharing terintegrasi** — foto yang dikirim lewat menfess diubah menjadi link, dan channel menfess menampilkan **thumbnail statis + caption + link**.

---

## ⚙️ Environment Variables

| Variable | Keterangan | Wajib |
|---|---|---|
| `BOT_TOKEN` | Token dari @BotFather | ✅ |
| `CHANNEL_ID` | ID channel menfess (format: `-100xxxxxxx`) | ✅ |
| `ADMIN_ID` | User ID Telegram kamu | ✅ |
| `DATABASE_URL` | URL PostgreSQL | ✅ |
| `BOT_USERNAME` | Username bot tanpa @ | ✅ |
| `DB_CHANNEL` | ID channel database gambar (private) | ✅ |
| `PREVIEW_IMAGE` | Override file_id thumbnail manual | ❌ |
| `DAILY_MAX` | Batas menfess/hari, default `3` | ❌ |
| `AUTO_DELETE_MINUTES` | Durasi auto-delete, default `10` | ❌ |

> ❌ **Tidak butuh API_ID / API_HASH.** Murni `python-telegram-bot`.

---

## 🖼️ Setup Thumbnail

Cukup taruh file bernama **`thumbnail.jpg`** di folder root repo (sejajar `main.py`).

Saat bot pertama jalan, ia otomatis:
1. Upload `thumbnail.jpg` ke Telegram
2. Simpan `file_id` ke tabel `bot_config` di database
3. Pakai terus meski bot restart — **tidak perlu upload ulang**

```
menfess-filesharing/
├── main.py
├── thumbnail.jpg   ← taruh di sini
├── requirements.txt
├── Procfile
└── .env.example
```

---

## 🔧 Setup DB Channel

1. Buat channel Telegram **private baru** (nama bebas)
2. Jadikan bot sebagai **Admin** (izin: post messages)
3. Forward pesan dari channel ke [@RawDataBot](https://t.me/RawDataBot)
4. Salin **Chat ID** (format `-100xxxxxxxxxx`) → masukkan ke env `DB_CHANNEL`

---

## 🚀 Deploy ke Railway

1. Upload semua file + `thumbnail.jpg` ke repo GitHub baru
2. Buka [railway.app](https://railway.app) → **New Project → Deploy from GitHub repo**
3. Tambah service **PostgreSQL** → salin `DATABASE_URL`
4. Set semua **Environment Variables**
5. Deploy — Railway baca `Procfile`, jalankan `python main.py`

---

## 🔄 Alur Foto Menfess

```
User kirim foto + "mfs! teks"
     ↓
Bot simpan foto ke DB Channel
     ↓
Bot generate link unik → t.me/bot?start=img_CODE
     ↓
Bot posting ke Channel Menfess:
  [thumbnail.jpg — gambar statis]
  💌 teks menfess
  🖼️ Lihat Gambar → link
     ↓
User klik link → diarahkan ke bot → dapat foto aslinya
```

---

## 📱 Command Admin

| Command | Fungsi |
|---------|--------|
| `.bl <id> <alasan>` | Blokir user |
| `.unbl <id>` | Unblock user |
| `.listbl` | Daftar user diblokir |
| `.mute <id> <durasi> <h/d>` | Mute sementara |
| `.unmute <id>` | Cabut mute |
| `.reset <id>` | Reset limit harian user |
| `.addf <kata>` | Tambah keyword blacklist |
| `.delf <kata>` | Hapus keyword blacklist |
| `.listf` | Lihat semua blacklist |
| `.bc <pesan>` | Broadcast ke semua user |
| `.stats` | Statistik bot |
| `.setpreview <file_id>` | Override thumbnail manual (disimpan ke DB) |

---

## 🗄️ Tabel Database

| Tabel | Fungsi |
|-------|--------|
| `all_users` | Semua user |
| `blocked_users` | User diblokir |
| `muted_users` | User di-mute |
| `keyword_blacklist` | Kata terlarang |
| `daily_limit` | Kuota harian |
| `menfess_data` | Data menfess aktif |
| `referral_bonus` | Bonus kuota referral |
| `referral_used` | Riwayat referral |
| `file_links` | Kode link ↔ message ID gambar |
| `bot_config` | Konfigurasi bot (thumbnail file_id, dll) |

---

*Menfess v4 + File Sharing v2 Integration*
