# Bot ke data ka backup (WhatsApp backup ki tarah)

Server khud koi data kahin nahi bhejta. Har hafte server aap ko email karta hai ke backup lene ka time hai. Jab aap ke paas time ho, laptop se ye ek command chalayen.

## Backup lena (har baar yahi)

Laptop par terminal kholen aur ye chalayen:

```bash
cd /run/media/muhammad-anus-ahmed/18564E89564E6798/projects/oracle_server_project/crypto_trading_bot/HamzaAnusTradingBot
```

```bash
bash backup/take_backup.sh
```

Bas. Aakhir mein **"Backup ho gaya"** likha aayega aur file ka size dikhega.

## Ye kya karta hai

1. Server se sirf kaam ki files laata hai (raaste mein compressed): trades, decisions, lessons, market reports, news, anomaly aur email log, price history, aur `trade_state.json` (paper position aur P/L).
2. Sab ko **ek** `.tar.xz` file mein bohat chhota kar deta hai (pehla backup: 5 MB ka data sirf **241 KB** bana).
3. Sirf **aakhri 3 backups** rakhta hai, purane khud mita deta hai. Logs sirf barhte hain, is liye sab se naya backup poori history rakhta hai; purane 2 sirf safety ke liye hain.
4. Agar pichle backup ke baad kuch nahi badla, to nayi file nahi banata.
5. Server ko bata deta hai ke backup ho gaya, taake reminder email agle 7 din tak na aaye.

**Ye files jaan boojh kar nahi leta** (dobara ban jaati hain ya sirf "abhi ka haal" hain): `heartbeat/`, `binance_klines/` (backtest khud dobara download kar leta hai), `seen_news_links.json`, `learning_status.json`, `decision.json`, `anomaly_*.json`.

## Backup kahan hai

`backups/archive/botdata_TAREEKH_WAQT.tar.xz` (bot ke folder ke andar).

`backups/` GitHub par **kabhi nahi** jaata (`.gitignore` mein hai). Agar chahen to is folder ki copy USB ya Google Drive par khud rakh lein.

## Backup kholna ya wapas lagana

Dekhne ke liye (kisi khali folder mein):

```bash
mkdir -p ~/bot_backup_dekho && tar -xJf backups/archive/botdata_2026-12-15_2101.tar.xz -C ~/bot_backup_dekho
```

Server par wapas lagana sirf tab jab server ka data kharab ho jaye. Pehle bot rokna zaroori hai; ye Claude se mil kar karein.

## Reminder email

Server roz subah 9 baje (Pakistan time) check karta hai. Agar pichla backup 7 din se purana ho to dono `NOTIFY_TO` emails par "Crypto bot: data backup lene ka time" bhejta hai, phir agle 7 din tak dobara nahi. Din badalne ke liye: `sudo nano /etc/crypto-bot.env` mein `BACKUP_REMIND_DAYS=7` badlein.

## Agar masla aaye

- `Permission denied (publickey)`: key ka raasta galat hai. Doosri key ke saath: `BACKUP_SSH_KEY=~/.ssh/doosri_key bash backup/take_backup.sh`
- Server ka IP badal jaye: `BACKUP_SERVER=ubuntu@NAYA_IP bash backup/take_backup.sh`
- Zyada purane backups rakhne hon: `BACKUP_KEEP=5 bash backup/take_backup.sh`
