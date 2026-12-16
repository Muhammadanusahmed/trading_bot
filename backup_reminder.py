"""Backup reminder (runs once a day on the server from a systemd timer).

The user takes data backups by hand from the laptop (backup/take_backup.sh),
like a WhatsApp backup: nothing is uploaded automatically. This script only
emails a reminder, through the same email_utils alerts as every other layer,
when BACKUP_REMIND_DAYS (default 7) have passed since the last backup, and
then at most once every BACKUP_REMIND_DAYS until a new backup is taken.

take_backup.sh writes the time of each backup to
/var/lib/crypto-backup/last_backup on the server.
"""

import os
import time
from pathlib import Path

from email_utils import send_email

STATE_DIR = Path(os.environ.get("BACKUP_STATE_DIR", "/var/lib/crypto-backup"))
LAST_BACKUP = STATE_DIR / "last_backup"
LAST_REMINDER = STATE_DIR / "last_reminder"
REMIND_DAYS = float(os.environ.get("BACKUP_REMIND_DAYS", 7))
DAY = 86400


def _read_time(path):
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        return None


def main():
    now = time.time()
    last_backup = _read_time(LAST_BACKUP)
    last_reminder = _read_time(LAST_REMINDER)

    if last_backup is not None and now - last_backup < REMIND_DAYS * DAY:
        print(f"Backup {(now - last_backup) / DAY:.1f} days old - no reminder needed.")
        return
    if last_reminder is not None and now - last_reminder < REMIND_DAYS * DAY:
        print("Reminder already sent recently - waiting.")
        return

    if last_backup is None:
        age = "Server ko abhi tak kisi backup ka pata nahi."
    else:
        days = int((now - last_backup) // DAY)
        taken = time.strftime("%d %b %Y", time.gmtime(last_backup))
        age = f"Pichla backup {days} din pehle liya tha ({taken})."

    body = (
        "Assalam o Alaikum,\n\n"
        "Bot ke data ka backup lene ka time ho gaya hai.\n"
        f"{age}\n\n"
        "Laptop par terminal khol kar bot ke folder mein ye chalayen:\n\n"
        "    bash backup/take_backup.sh\n\n"
        "Poora tareeqa: backup/BACKUP_GUIDE.md\n\n"
        "Ye email sirf yaad dilane ke liye hai. Server khud koi data kahin nahi bhejta.\n"
    )
    send_email("Crypto bot: data backup lene ka time", body, agent="backup_reminder")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LAST_REMINDER.write_text(str(now))
    print("Reminder email sent.")


if __name__ == "__main__":
    main()
