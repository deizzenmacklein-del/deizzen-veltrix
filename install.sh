
#!/usr/bin/env bash
set -Eeuo pipefail

APP_NAME="DEIZZEN VELTRIX"
INSTALL_DIR="/opt/deizzen-veltrix"
APP_FILE="DEIZZEN_VELTRIX_v2.py"

REPO_URL="https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-veltrix/main"

echo "=========================================="
echo "       DEIZZEN VELTRIX INSTALLER"
echo "=========================================="

if [[ "$EUID" -ne 0 ]]; then
    echo "ERROR: Run this installer with sudo."
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "ERROR: Ubuntu/Debian is required."
    exit 1
fi

echo "[1/5] Checking system..."

apt-get update
apt-get install -y python3 curl

echo "[2/5] Preparing installation directory..."

mkdir -p "$INSTALL_DIR"

echo "[3/5] Downloading application..."

TEMP_FILE="$INSTALL_DIR/$APP_FILE.tmp"

curl -fL --retry 3 "$REPO_URL/$APP_FILE" -o "$TEMP_FILE"

echo "[4/5] Checking Python syntax..."

python3 -m py_compile "$TEMP_FILE"

mv "$TEMP_FILE" "$INSTALL_DIR/$APP_FILE"
chmod 750 "$INSTALL_DIR/$APP_FILE"

echo "[5/5] Installation files prepared."

echo "=========================================="
echo "DEIZZEN VELTRIX DOWNLOAD SUCCESSFUL"
echo "Location: $INSTALL_DIR/$APP_FILE"
echo "=========================================="
echo "This stage does not yet launch the application."
