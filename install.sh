
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# DEIZZEN VELTRIX - STAGE 1 INSTALLER
# Ubuntu / Debian
# ============================================================

APP_NAME="DEIZZEN VELTRIX"
APP_VERSION="1.0-stage1"
APP_FILE="DEIZZEN_VELTRIX_STAGE1.py"

INSTALL_DIR="/opt/deizzen-veltrix"
APP_PATH="${INSTALL_DIR}/${APP_FILE}"
BIN_FILE="/usr/local/bin/veltrix"

REPO_URL="https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-veltrix/main"

TEMP_FILE=""

info() {
    echo "[VELTRIX] $*"
}

success() {
    echo "[SUCCESS] $*"
}

warn() {
    echo "[WARNING] $*" >&2
}

error() {
    echo "[ERROR] $*" >&2
    exit 1
}

cleanup() {
    if [[ -n "${TEMP_FILE:-}" && -f "$TEMP_FILE" ]]; then
        rm -f "$TEMP_FILE"
    fi
}

trap cleanup EXIT

# 1. ROOT PERMISSION

if [[ "$EUID" -ne 0 ]]; then
    error "Run this installer with sudo."
fi

# 2. OPERATING SYSTEM

if [[ ! -r /etc/os-release ]]; then
    error "Cannot identify operating system."
fi

. /etc/os-release

case "${ID:-}" in
    ubuntu|debian)
        info "Detected ${PRETTY_NAME:-Linux}"
        ;;
    *)
        error "Only Ubuntu and Debian are supported."
        ;;
esac

command -v apt-get >/dev/null 2>&1 \
    || error "APT package manager not found."

# 3. DEPENDENCIES

export DEBIAN_FRONTEND=noninteractive

info "Updating package lists..."
apt-get update

info "Installing dependencies..."

apt-get install -y --no-install-recommends \
    python3 \
    curl \
    ca-certificates \
    passwd \
    procps \
    iproute2 \
    systemd \
    cron \
    iptables \
    ufw \
    vnstat \
    openssl \
    qrencode

command -v python3 >/dev/null 2>&1 \
    || error "Python 3 installation failed."

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' \
    || error "Python 3.8 or newer is required."

success "Dependencies installed."

# 4. DIRECTORIES

info "Preparing directories..."

install -d -o root -g root -m 0755 "$INSTALL_DIR"
install -d -o root -g root -m 0700 /etc/veltrix
install -d -o root -g root -m 0700 /etc/veltrix/certs
install -d -o root -g root -m 0700 /var/backups/veltrix

# 5. DOWNLOAD NEW APPLICATION

info "Downloading ${APP_FILE}..."

TEMP_FILE="$(mktemp "${INSTALL_DIR}/.veltrix.XXXXXX")"

curl --fail --location --silent --show-error \
    --retry 3 \
    --retry-delay 2 \
    --connect-timeout 20 \
    "${REPO_URL}/${APP_FILE}" \
    -o "$TEMP_FILE"

[[ -s "$TEMP_FILE" ]] \
    || error "Downloaded application is empty."

success "Download completed."

# 6. PYTHON SYNTAX VALIDATION

info "Checking Python syntax..."

python3 -m py_compile "$TEMP_FILE" \
    || error "Python syntax check failed. Installation stopped."

success "Python syntax is valid."

# 7. VERSION VALIDATION

info "Checking application version..."

VERSION_OUTPUT="$(python3 "$TEMP_FILE" --version 2>&1)" \
    || error "Application version check failed."

if [[ "$VERSION_OUTPUT" != *"$APP_VERSION"* ]]; then
    error "Wrong application version: $VERSION_OUTPUT"
fi

success "$VERSION_OUTPUT"

# 8. BACKUP PREVIOUS INSTALLATION

if [[ -f "$APP_PATH" ]]; then
    BACKUP="${APP_PATH}.previous"

    cp -a "$APP_PATH" "${BACKUP}.tmp"
    mv -f "${BACKUP}.tmp" "$BACKUP"

    success "Previous application backed up."
fi

# 9. INSTALL APPLICATION

info "Installing application..."

install -o root -g root -m 0750 \
    "$TEMP_FILE" "$APP_PATH"

rm -f "$TEMP_FILE"
TEMP_FILE=""

rm -rf "${INSTALL_DIR}/__pycache__"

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
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Sudo is required."
        exit 1
    fi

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

[[ -s "$APP_PATH" ]] \
    || error "Application file is missing."

python3 -m py_compile "$APP_PATH" \
    || error "Installed application syntax check failed."

FINAL_VERSION="$(python3 "$APP_PATH" --version 2>&1)" \
    || error "Installed application cannot report its version."

[[ "$FINAL_VERSION" == *"$APP_VERSION"* ]] \
    || error "Installed version mismatch."

[[ -x "$BIN_FILE" ]] \
    || error "Dashboard launcher is missing."

rm -rf "${INSTALL_DIR}/__pycache__"

# 13. INSTALLATION SUMMARY

echo
echo "======================================================"
echo "       DEIZZEN VELTRIX INSTALLATION COMPLETE"
echo "======================================================"
echo
echo "Application : $APP_PATH"
echo "Version     : $FINAL_VERSION"
echo "Launcher    : $BIN_FILE"
echo "Backup      : Preserved"
echo
echo "OPEN YOUR DASHBOARD:"
echo
echo "    veltrix"
echo
echo "======================================================"

success "Installation verification passed."
