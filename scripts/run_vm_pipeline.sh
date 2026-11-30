#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <user@vm-ip> [remote-dir]" >&2
  echo "Example: $0 yuan@192.168.64.2" >&2
  exit 1
fi

VM_HOST="$1"
REMOTE_DIR="${2:-~/f1-intelligence}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> 1. Syncing project to $VM_HOST:$REMOTE_DIR ..."
rsync -avz --exclude '.git' --exclude 'hadoop/out' --exclude 'f1_cache' \
  "$ROOT_DIR/" "$VM_HOST:$REMOTE_DIR/"

echo "==> 2. Running Hadoop pipeline on Ubuntu VM ..."
ssh "$VM_HOST" "cd $REMOTE_DIR && ./hadoop/run_all.sh"

echo "==> 3. Pulling updated dashboard serving files back to Mac ..."
mkdir -p "$ROOT_DIR/dashboard/data"
scp "$VM_HOST:$REMOTE_DIR/dashboard/data/pilot_dashboard."* "$ROOT_DIR/dashboard/data/"

echo "==> Done! Refresh dashboard/preview.html in your browser."
