
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# DEIZZEN VELTRIX - STAGE 1 INSTALLER
# ============================================================

APP_VERSION="1.0-stage1"
APP_FILE="DEIZZEN_VELTRIX_STAGE1.py"

INSTALL_DIR="/opt/deizzen-veltrix"
APP_PATH="${INSTALL_DIR}/${APP_FILE}"
BIN_FILE="/usr/local/bin/veltrix"

REPO_URL="https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-veltrix/main"

TEMP_FILE=""

info() { echo "[VELTRIX] $*"; }
success() { echo "[SUCCESS] $*"; }
warn() { echo "[WARNING] $*" >&2; }
error() { echo "[ERROR] $*" >&2; exit 1; }

cleanup() {
    if [[ -n "${TEMP_FILE:-}" && -f "$TEMP_FILE" ]]; then
        rm -f "$TEMP_FILE"
    fi
}
trap cleanup EXIT

# 1. ROOT CHECK

[[ "$EUID" -eq 0 ]] || error "Run using sudo."

# 2. OPERATING SYSTEM

[[ -r /etc/os-release ]] || error "Cannot identify operating system."

. /etc/os-release

case "${ID:-}" in
    ubuntu|debian) info "Detected ${PRETTY_NAME:-Linux}" ;;
    *) error "Ubuntu or Debian is required." ;;
esac

command -v apt-get >/dev/null 2>&1 || error "APT not found."

# 3. DEPENDENCIES

export DEBIAN_FRONTEND=noninteractive

info "Updating package lists..."
apt-get update

info "Installing dependencies..."

apt-get install -y --no-install-recommends \
    python3 curl ca-certificates passwd procps \
    iproute2 systemd cron iptables ufw vnstat \
    openssl qrencode

command -v python3 >/dev/null 2>&1 || error "Python 3 missing."

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' \
    || error "Python 3.8 or newer required."

success "Dependencies installed."

# 4. DIRECTORIES

install -d -o root -g root -m 0755 "$INSTALL_DIR"
install -d -o root -g root -m 0700 /etc/veltrix
install -d -o root -g root -m 0700 /etc/veltrix/certs
install -d -o root -g root -m 0700 /var/backups/veltrix

# 5. DOWNLOAD

info "Downloading ${APP_FILE}..."

# IMPORTANT: Keep the .py extension for py_compile.
TEMP_FILE="$(mktemp "${INSTALL_DIR}/.veltrix.XXXXXX.py")"

curl --fail --location --silent --show-error \
    --retry 3 --retry-delay 2 --connect-timeout 20 \
    "${REPO_URL}/${APP_FILE}" \
    -o "$TEMP_FILE"

[[ -s "$TEMP_FILE" ]] || error "Download failed or file is empty."

success "Download completed."

# 6. PYTHON SYNTAX CHECK

info "Checking Python syntax..."

python3 -m py_compile "$TEMP_FILE" \
    || error "Python syntax validation failed."

success "Python syntax is valid."

# 7. VERSION CHECK

info "Checking application version..."

VERSION_OUTPUT="$(python3 "$TEMP_FILE" --version 2>&1)" \
    || error "Application version check failed."

[[ "$VERSION_OUTPUT" == *"$APP_VERSION"* ]] \
    || error "Wrong application version: $VERSION_OUTPUT"

success "$VERSION_OUTPUT"

# 8. BACKUP EXISTING APPLICATION

if [[ -f "$APP_PATH" ]]; then
    cp -a "$APP_PATH" "${APP_PATH}.previous"
    success "Previous application backed up."
fi

# 9. INSTALL APPLICATION

info "Installing application..."

install -o root -g root -m 0750 "$TEMP_FILE" "$APP_PATH"

rm -f "$TEMP_FILE"
TEMP_FILE=""

success "Application installed."

# 10. CREATE DASHBOARD LAUNCHER

info "Creating dashboard launcher..."

LAUNCHER_TEMP="$(mktemp /usr/local/bin/.veltrix.XXXXXX)"

cat > "$LAUNCHER_TEMP" <<'LAUNCHER'
#!/usr/bin/env bash
set -Eeuo pipefail

APP="/opt/deizzen-veltrix/DEIZZEN_VELTRIX_STAGE1.py"

if [[ ! -f "$APP" ]]; then
    echo "DEIZZEN VELTRIX application not found."
    exit 1
fi

if [[ "$EUID" -ne 0 ]]; then
    command -v sudo >/dev/null 2>&1 || {
        echo "Sudo is required."
        exit 1
    }
    exec sudo python3 "$APP" "$@"
fi

exec python3 "$APP" "$@"
LAUNCHER

chmod 0755 "$LAUNCHER_TEMP"
chown root:root "$LAUNCHER_TEMP"
mv -f "$LAUNCHER_TEMP" "$BIN_FILE"

success "Dashboard launcher created."

# 11. SUPPORTING SERVICES

if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now vnstat.service >/dev/null 2>&1 \
        || warn "vnStat could not start automatically."

    systemctl enable --now cron.service >/dev/null 2>&1 \
        || systemctl enable --now cron >/dev/null 2>&1 \
        || warn "Cron could not start automatically."
fi

# 12. FINAL VERIFICATION

info "Verifying installed application..."

python3 -m py_compile "$APP_PATH" \
    || error "Installed Python syntax check failed."

FINAL_VERSION="$(python3 "$APP_PATH" --version 2>&1)" \
    || error "Installed application version check failed."

[[ "$FINAL_VERSION" == *"$APP_VERSION"* ]] \
    || error "Installed application version mismatch."

[[ -x "$BIN_FILE" ]] || error "Dashboard launcher missing."

rm -rf "${INSTALL_DIR}/__pycache__"

# 13. SUCCESS

echo
echo "=================================================="
echo "       DEIZZEN VELTRIX INSTALLED"
echo "=================================================="
echo
echo "Version: $FINAL_VERSION"
echo
echo "OPEN YOUR DASHBOARD:"
echo
echo "    veltrix"
echo
echo "=================================================="

success "Installation verification passed."
