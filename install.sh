
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# DEIZZEN VELTRIX
# Stage 1 Installer
# Supported: Ubuntu 20.04+ / Debian 11+
# ============================================================

APP_NAME="DEIZZEN VELTRIX"
APP_VERSION="1.0-stage1"
APP_FILE="DEIZZEN_VELTRIX_STAGE1.py"

INSTALL_DIR="/opt/deizzen-veltrix"
APP_PATH="${INSTALL_DIR}/${APP_FILE}"
BIN_FILE="/usr/local/bin/veltrix"

REPO_URL="https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-veltrix/main"

TEMP_FILE=""

# -------------------- DISPLAY --------------------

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

# -------------------- ROOT CHECK --------------------

if [[ "$EUID" -ne 0 ]]; then
    error "Please run this installer using sudo."
fi

# -------------------- OS CHECK --------------------

if [[ ! -r /etc/os-release ]]; then
    error "Cannot identify your operating system."
fi

. /etc/os-release

case "${ID:-}" in
    ubuntu|debian)
        info "Detected: ${PRETTY_NAME:-Linux}"
        ;;
    *)
        error "Only Ubuntu and Debian are supported."
        ;;
esac

if ! command -v apt-get >/dev/null 2>&1; then
    error "APT package manager not found."
fi

# -------------------- DEPENDENCIES --------------------

info "Updating package lists..."

export DEBIAN_FRONTEND=noninteractive

apt-get update

info "Installing required dependencies..."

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

# -------------------- DIRECTORIES --------------------

info "Preparing installation directories..."

install -d -o root -g root -m 0755 "$INSTALL_DIR"
install -d -o root -g root -m 0700 /etc/veltrix
install -d -o root -g root -m 0700 /etc/veltrix/certs
install -d -o root -g root -m 0700 /var/backups/veltrix

# -------------------- DOWNLOAD --------------------

info "Downloading ${APP_FILE} from GitHub..."

TEMP_FILE="$(mktemp "${INSTALL_DIR}/.veltrix-download.XXXXXX.py")"

curl --fail --location --silent --show-error \
    --retry 3 \
    --retry-delay 2 \
    --connect-timeout 15 \
    "${REPO_URL}/${APP_FILE}" \
    -o "$TEMP_FILE"

if [[ ! -s "$TEMP_FILE" ]]; then
    error "Downloaded application is empty."
fi

success "Application downloaded."

# -------------------- SYNTAX CHECK --------------------

info "Checking Python syntax..."

python3 -m py_compile "$TEMP_FILE" \
    || error "Python syntax validation failed. Existing installation preserved."

success "Python syntax is valid."

# -------------------- VERSION CHECK --------------------

info "Checking application version..."

VERSION_OUTPUT="$(python3 "$TEMP_FILE" --version 2>&1)" \
    || error "Application version check failed."

if [[ "$VERSION_OUTPUT" != *"$APP_VERSION"* ]]; then
    error "Unexpected application version: ${VERSION_OUTPUT}"
fi

success "$VERSION_OUTPUT"

# -------------------- BACKUP --------------------

if [[ -f "$APP_PATH" ]]; then
    BACKUP_PATH="${APP_PATH}.previous"

    cp -a "$APP_PATH" "${BACKUP_PATH}.tmp"
    mv -f "${BACKUP_PATH}.tmp" "$BACKUP_PATH"

    success "Previous Stage 1 application backed up."
fi

# -------------------- INSTALL APPLICATION --------------------

info "Installing application..."

chmod 0640 "$TEMP_FILE"

mv -f "$TEMP_FILE" "$APP_PATH"
TEMP_FILE=""

chown root:root "$APP_PATH"
chmod 0750 "$APP_PATH"

rm -rf "${INSTALL_DIR}/__pycache__"

success "Application installed."

# -------------------- CREATE LAUNCHER --------------------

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
        echo "Sudo is required to launch VELTRIX."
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

# -------------------- SUPPORTING SERVICES --------------------

if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now vnstat.service >/dev/null 2>&1 \
        || warn "vnStat could not be started. You can configure it later."

    systemctl enable --now cron.service >/dev/null 2>&1 \
        || systemctl enable --now cron >/dev/null 2>&1 \
        || warn "Cron could not be started."
fi

# -------------------- FINAL VERIFICATION --------------------

info "Performing final installation checks..."

[[ -s "$APP_PATH" ]] \
    || error "Installed application is missing."

python3 -m py_compile "$APP_PATH" \
    || error "Installed application failed syntax verification."

FINAL_VERSION="$(python3 "$APP_PATH" --version 2>&1)" \
    || error "Installed application could not start."

[[ "$FINAL_VERSION" == *"$APP_VERSION"* ]] \
    || error "Installed version does not match expected version."

[[ -x "$BIN_FILE" ]] \
    || error "Dashboard launcher is missing."

rm -rf "${INSTALL_DIR}/__pycache__"

# -------------------- INSTALLATION SUMMARY --------------------

echo
echo "============================================================"
echo "       DEIZZEN VELTRIX INSTALLATION COMPLETED"
echo "============================================================"
echo
echo "Application : $APP_PATH"
echo "Version     : $FINAL_VERSION"
echo "Launcher    : $BIN_FILE"
echo "Backup      : Existing installation preserved"
echo
echo "To open your dashboard, type:"
echo
echo "    veltrix"
echo
echo "To exit the dashboard, use X."
echo
echo "============================================================"

success "Installation and verification completed."
