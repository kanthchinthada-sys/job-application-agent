#!/usr/bin/env bash
# Download a copy of everything on the Fly.io server (accounts, every workspace, the nightly backups) to your Mac.
# Usage: scripts/fly_backup.sh            -> fly-backups/<date-time>.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p fly-backups
out="fly-backups/$(date +%Y-%m-%d_%H%M).tar.gz"
fly ssh console -C "tar czf /tmp/data.tar.gz -C /app data --exclude=data/logs"
fly ssh sftp get /tmp/data.tar.gz "$out"
fly ssh console -C "rm -f /tmp/data.tar.gz"
echo "Saved $out (keep it private: it holds everyone's profiles and API keys)"
