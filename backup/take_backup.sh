#!/usr/bin/env bash
# Manual backup of the bot's data from the server to this laptop
# (like a WhatsApp backup: you run it when you have time; nothing uploads by itself).
#
#     bash backup/take_backup.sh
#
# 1. Downloads the data files (compressed in transit) into a temporary folder.
# 2. Packs them into ONE xz-compressed file in backups/archive/ and keeps only
#    the newest $KEEP of them (older ones are deleted), so storage stays small.
#    The logs only grow, so the newest file always holds the whole history; the
#    older ones are just a safety net in case a file on the server gets damaged.
#    If nothing changed since the last backup, no new file is made.
# 3. Tells the server the backup was taken, so the reminder email waits
#    another week.
#
# Skipped on purpose (can be rebuilt, or is only "right now" status):
#   heartbeat/, binance_klines/ (re-downloaded by long_backtest.py),
#   seen_news_links.json, learning_status.json, decision.json, anomaly_*.json
#
# backups/ is in .gitignore: trade data never goes to GitHub.
set -euo pipefail

SERVER="${BACKUP_SERVER:-ubuntu@79.76.100.232}"
SSH_KEY="${BACKUP_SSH_KEY:-$HOME/.ssh/oracle_new}"
REMOTE_APP="/opt/crypto-trend-bot"
KEEP="${BACKUP_KEEP:-3}"

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ARCHIVE="$REPO_DIR/backups/archive"
mkdir -p "$ARCHIVE"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/data"

SSH="ssh -i $SSH_KEY -o ConnectTimeout=20"

echo "== Server se data la raha hoon ($SERVER) =="
rsync -az -e "$SSH" \
    --exclude 'heartbeat/' --exclude 'binance_klines/' \
    --exclude 'seen_news_links.json' --exclude 'learning_status.json' \
    --exclude '*.tmp' --exclude '*.part' \
    "$SERVER:$REMOTE_APP/data/" "$TMP/data/"
# trade_state.json: open position + paper P/L (lives next to the code, not in data/)
rsync -az -e "$SSH" "$SERVER:$REMOTE_APP/trade_state.json" "$TMP/"
echo "Files: $(find "$TMP" -type f | wc -l)"

# checksum of the file contents: tells us if anything changed since the last backup
SUM=$(cd "$TMP" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
LAST_ARCHIVE=$(ls -1 "$ARCHIVE"/botdata_*.tar.xz 2>/dev/null | tail -1 || true)
if [ -n "$LAST_ARCHIVE" ] && [ "$(cat "$ARCHIVE/.last_sum" 2>/dev/null)" = "$SUM" ]; then
    echo "Kuch naya nahi tha, pichla backup hi theek hai: $(basename "$LAST_ARCHIVE")"
else
    OUT="$ARCHIVE/botdata_$(date +%Y-%m-%d_%H%M).tar.xz"
    echo "== Compress kar raha hoon: $(basename "$OUT") =="
    tar -C "$TMP" --sort=name -cf - data trade_state.json | xz -9 -T0 > "$OUT.part"
    mv "$OUT.part" "$OUT"
    echo "$SUM" > "$ARCHIVE/.last_sum"
    # keep only the newest $KEEP archives
    ls -1 "$ARCHIVE"/botdata_*.tar.xz | head -n -"$KEEP" | while read -r old; do
        echo "Purana backup hataya: $(basename "$old")"
        rm -f "$old"
    done
fi

# tell the server (for the reminder email); a failure here doesn't matter
$SSH "$SERVER" 'date -u +%s | sudo -n tee /var/lib/crypto-backup/last_backup >/dev/null' 2>/dev/null \
    || echo "(Server ko backup ka time nahi bata saka; reminder phir bhi kaam karega.)"

echo
echo "== Backup ho gaya =="
ls -lh "$ARCHIVE"/botdata_*.tar.xz | awk '{print "  " $5 "  " $9}'
echo "Kul jagah: $(du -sh "$ARCHIVE" | cut -f1)  ($ARCHIVE)"
