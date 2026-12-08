#!/usr/bin/env python3
"""
DEIZZEN VELTRIX — Ultimate VPS Control Center  (build 1.0, stage 1)

Menus and action names are kept exactly as in the demo file. In this build the
following are REAL (they change the server):
  * Dashboard (live data, fixed vnStat / IP / speed readings)
  * SSH & Client Account Management (all 10 actions)
  * Service Control, Backup / Restore, Traffic (vnStat), Expiry management
  * Universal Action Directory, Block IP, login history, disk usage
  * Parts of "More actions": server info, firewall, SSH hardening, logs, ...
Everything else shows an honest "not active in this build yet" notice.

Usage:
  sudo python3 veltrix.py              interactive panel (LIVE)
  python3 veltrix.py --dry-run         shows commands, changes nothing
  sudo python3 veltrix.py --sweep      lock expired accounts (for cron) and exit
Environment: VELTRIX_HOME, VELTRIX_BACKUPS, VELTRIX_NO_PUBLIC_IP=1
"""
import argparse
import getpass
import glob
import grp
import hashlib
import ipaddress
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import string
import subprocess
import sys
import tarfile
import time
import urllib.request
from datetime import date, datetime, timedelta

try:
    import pwd
except ImportError:  # not Linux
    sys.exit("DEIZZEN VELTRIX needs Linux (a VPS or Termux with proot).")

VERSION = "1.0-stage1"
HOME_DIR = os.environ.get("VELTRIX_HOME", "/etc/veltrix")
BACKUP_DIR = os.environ.get("VELTRIX_BACKUPS", "/var/backups/veltrix")
REGISTRY = os.path.join(HOME_DIR, "accounts.json")
AUDIT_LOG = os.path.join(HOME_DIR, "audit.log")
DRY_RUN = False
USER_RE = re.compile(r"[a-z_][a-z0-9_-]{2,31}")

BLUE = "\033[94m"
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
WHITE = "\033[97m"
DIM = "\033[90m"
BOLD = "\033[1m"
RESET = "\033[0m"


# ───────────────────────────── UI helpers ─────────────────────────────
def clear():
    if sys.stdout.isatty():
        print("\033[H\033[2J\033[3J", end="")


def width():
    return max(58, min(shutil.get_terminal_size((90, 28)).columns, 110))


def line(char="─"):
    print(BLUE + char * width() + RESET)


def is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def mode_banner():
    if DRY_RUN:
        return YELLOW + "  DRY-RUN MODE — commands are shown but NOT executed" + RESET
    if not is_root():
        return RED + "  NOT ROOT — read-only views work; changes need: sudo python3 veltrix.py" + RESET
    return GREEN + "  LIVE MODE — actions change this server" + RESET


def header(section="ULTIMATE VPS CONTROL CENTER"):
    clear()
    w = width()
    print(CYAN + BOLD + "╔" + "═" * (w - 2) + "╗" + RESET)
    print(CYAN + BOLD + "║" + RESET + "DEIZZEN VELTRIX".center(w - 2) + CYAN + BOLD + "║" + RESET)
    print(CYAN + BOLD + "║" + RESET + section.center(w - 2) + CYAN + BOLD + "║" + RESET)
    print(CYAN + BOLD + "╚" + "═" * (w - 2) + "╝" + RESET)
    print(mode_banner())
    line()


def pause():
    try:
        input("\nPress Enter to continue...")
    except EOFError:
        pass


def fail(msg):
    print(f"{RED}{msg}{RESET}")
    pause()


def confirm(prompt, typed=None):
    if typed:
        return input(f"{prompt} Type {BOLD}{typed}{RESET} to confirm: ").strip() == typed
    return input(f"{prompt} [y/N]: ").strip().lower() in ("y", "yes")


def ask_int(prompt, default, lo, hi):
    raw = input(prompt).strip()
    if not raw:
        return default
    if raw.isdigit() and lo <= int(raw) <= hi:
        return int(raw)
    print(f"{RED}Enter a number from {lo} to {hi}.{RESET}")
    return None


# ───────────────────────────── system helpers ─────────────────────────────
def run(args, timeout=10, input_text=None):
    """Run a command (no shell). Returns (returncode, stdout, stderr)."""
    try:
        p = subprocess.run(args, input=input_text, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"{args[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as exc:
        return 126, "", str(exc)


def out_of(args, timeout=5):
    rc, out, _ = run(args, timeout)
    return out if rc == 0 else ""


def act(args, input_text=None, timeout=60):
    """Run a state-changing command. In dry-run it is only printed."""
    if DRY_RUN:
        print(f"{DIM}[dry-run] {shlex.join(args)}{RESET}")
        return True, ""
    rc, out, err = run(args, timeout, input_text)
    return rc == 0, (err or out)


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def human_bytes(value):
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


def ensure_dirs():
    try:
        os.makedirs(HOME_DIR, mode=0o700, exist_ok=True)
        os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
        return True
    except OSError:
        return False


def audit(action, detail=""):
    if DRY_RUN:
        return
    try:
        if not ensure_dirs():
            return
        try:
            who = os.environ.get("SUDO_USER") or getpass.getuser()
        except Exception:
            who = "unknown"
        with open(AUDIT_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {who} {action} {detail}\n")
        os.chmod(AUDIT_LOG, 0o600)
    except OSError:
        pass


def need_root():
    if DRY_RUN or is_root():
        return True
    fail("This action needs root. Start the panel with: sudo python3 veltrix.py")
    return False


def user_exists(name):
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


# ───────────────────────────── registry ─────────────────────────────
def load_registry():
    try:
        with open(REGISTRY, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("accounts"), dict):
            return data
    except ValueError:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(REGISTRY, f"{REGISTRY}.corrupt-{stamp}")
            print(f"{YELLOW}accounts.json was unreadable; moved aside as .corrupt-{stamp}{RESET}")
        except OSError:
            pass
    except OSError:
        pass
    return {"accounts": {}}


def save_registry(data):
    if DRY_RUN:
        return True
    if not ensure_dirs():
        print(f"{RED}Cannot write {HOME_DIR}.{RESET}")
        return False
    tmp = REGISTRY + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, REGISTRY)
        return True
    except OSError as exc:
        print(f"{RED}Cannot save registry: {exc}{RESET}")
        return False


def ssh_accounts(reg):
    return {k: v for k, v in reg["accounts"].items() if v.get("proto") == "ssh"}


def status_of(rec):
    if rec.get("status") == "SUSPENDED":
        return "SUSPENDED"
    return "EXPIRED" if rec.get("expiry", "9999-12-31") < date.today().isoformat() else "ACTIVE"


def days_left(rec):
    try:
        return (date.fromisoformat(rec["expiry"]) - date.today()).days
    except (KeyError, ValueError):
        return 0


def status_color(status):
    return GREEN if status == "ACTIVE" else (YELLOW if status == "EXPIRED" else RED)


def ssh_sessions():
    counts = {}
    for row in out_of(["ps", "-eo", "user:32=,comm="]).splitlines():
        parts = row.split(None, 1)
        if len(parts) == 2 and parts[1].startswith("sshd"):
            counts[parts[0]] = counts.get(parts[0], 0) + 1
    return counts


# ───────────────────────────── live data ─────────────────────────────
_pubip = {"v": None, "t": 0.0}


def public_ip():
    """Public IP, cached for 10 minutes so redraws stay fast."""
    if os.environ.get("VELTRIX_NO_PUBLIC_IP"):
        return None
    if time.time() - _pubip["t"] < 600:
        return _pubip["v"]
    found = None
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=2) as resp:
            cand = resp.read().decode().strip()
            ipaddress.ip_address(cand)
            found = cand
    except Exception:
        pass
    _pubip.update(v=found, t=time.time())
    return found


def local_ips():
    v4 = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out_of(["ip", "-4", "-o", "addr", "show", "scope", "global"]))
    v6 = re.findall(r"inet6 ([0-9a-f:]+)", out_of(["ip", "-6", "-o", "addr", "show", "scope", "global"]))
    if not v4:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("192.0.2.1", 80))  # no packet is sent
            v4 = [sock.getsockname()[0]]
            sock.close()
        except OSError:
            pass
    return sorted(set(v4)), sorted(set(v6))


VIRTUAL_IF = ("lo", "docker", "veth", "br-", "virbr", "cni", "flannel")


def read_cpu():
    rows = read_text("/proc/stat").splitlines()
    if not rows or not rows[0].startswith("cpu "):
        return None
    try:
        nums = list(map(int, rows[0].split()[1:]))
    except ValueError:
        return None
    if len(nums) < 4:
        return None
    return sum(nums), nums[3] + (nums[4] if len(nums) > 4 else 0)


def read_net():
    rx = tx = 0
    seen = False
    for row in read_text("/proc/net/dev").splitlines()[2:]:
        if ":" not in row:
            continue
        name, values = row.split(":", 1)
        name = name.strip()
        if name.startswith(VIRTUAL_IF):
            continue
        fields = values.split()
        if len(fields) >= 9:
            rx += int(fields[0])
            tx += int(fields[8])
            seen = True
    return (rx, tx) if seen else None


def sample_load(window=0.5):
    """CPU % and network rate measured over one shared window."""
    c0, n0, t0 = read_cpu(), read_net(), time.time()
    time.sleep(window)
    c1, n1 = read_cpu(), read_net()
    dt = max(time.time() - t0, 0.01)
    cpu = None
    if c0 and c1 and c1[0] - c0[0] > 0:
        total, idle = c1[0] - c0[0], c1[1] - c0[1]
        cpu = max(0.0, min(100.0, 100.0 * (total - idle) / total))
    rate = None
    if n0 and n1:
        rate = (max(0, n1[0] - n0[0]) / dt, max(0, n1[1] - n0[1]) / dt)
    return cpu, rate


def vnstat_totals(period):
    """(rx, tx) bytes for today ('d'), this month ('m') or this hour ('h')."""
    if not shutil.which("vnstat"):
        return None, "vnStat not installed (apt install vnstat)"
    rc, out, _ = run(["vnstat", "--json", period], timeout=5)
    if rc != 0 or not out:
        return None, "vnStat unavailable"
    try:
        data = json.loads(out)
    except ValueError:
        return None, "vnStat data unreadable (vnStat 2.x required)"
    now = datetime.now()
    key = {"d": "day", "m": "month", "h": "hour"}[period]
    rx = tx = 0
    found = False
    for iface in data.get("interfaces", []):
        for entry in iface.get("traffic", {}).get(key, []):
            d = entry.get("date", {})
            if d.get("year") != now.year or d.get("month") != now.month:
                continue
            if period in ("d", "h") and d.get("day") != now.day:
                continue
            if period == "h" and entry.get("time", {}).get("hour") != now.hour:
                continue
            r, t = entry.get("rx", 0), entry.get("tx", 0)
            rx += r.get("bytes", 0) if isinstance(r, dict) else r
            tx += t.get("bytes", 0) if isinstance(t, dict) else t
            found = True
    if not found:
        return None, "No vnStat records yet"
    return (rx, tx), ""


def traffic_usage(period):
    totals, msg = vnstat_totals(period)
    return msg if totals is None else f"Download {human_bytes(totals[0])} | Upload {human_bytes(totals[1])}"


def unit_state(unit):
    if not shutil.which("systemctl"):
        return "n/a"
    load = out_of(["systemctl", "show", "-p", "LoadState", "--value", unit + ".service"])
    if load in ("", "not-found"):
        return "not installed"
    _, out, _ = run(["systemctl", "is-active", unit + ".service"])
    return out or "inactive"


def first_unit(units):
    for unit in units:
        state = unit_state(unit)
        if state not in ("not installed", "n/a"):
            return unit, state
    return units[0], unit_state(units[0])


def state_color(state):
    if state == "active":
        return GREEN
    if state in ("failed", "inactive"):
        return RED
    return YELLOW


# ───────────────────────────── dashboard ─────────────────────────────
def dashboard():
    header("LIVE VPS DASHBOARD")
    reg = load_registry()
    os_name = "Unknown Linux"
    for row in read_text("/etc/os-release").splitlines():
        if row.startswith("PRETTY_NAME="):
            os_name = row.split("=", 1)[1].strip().strip('"')
            break
    host = socket.gethostname()
    fqdn = socket.getfqdn()
    v4, v6 = local_ips()
    pub = public_ip() or (v4[0] if v4 else "Not detected")
    parts = read_text("/proc/uptime").split()
    secs = int(float(parts[0])) if parts else 0
    uptime = f"{secs // 86400}d {(secs % 86400) // 3600}h {(secs % 3600) // 60}m"
    load = read_text("/proc/loadavg").split()
    virt = out_of(["systemd-detect-virt"]) or "Physical / unknown"
    domain = fqdn if "." in fqdn else "Not configured (hostname only)"
    names = set()
    for conf in ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d", "/etc/apache2/sites-enabled", "/etc/caddy"):
        if os.path.isdir(conf):
            for root, _, files in os.walk(conf):
                for fname in files:
                    content = read_text(os.path.join(root, fname))
                    for match in re.findall(r"(?:server_name|ServerName|ServerAlias)\s+([^;\n{}]+)", content):
                        names.update(n for n in match.split() if "." in n)
    sub_text = ", ".join(sorted(names)) if names else "Not detected in web-server configs"
    print(f"{BOLD}1. DISPLAY PANEL{RESET}")
    print(f" OS: {os_name}")
    print(f" Linux kernel: {platform.release()} | Host: {host}")
    print(f" Current domain: {domain}")
    print(f" VPS / virtualization: {virt}")
    print(f" Public IP: {pub} | Local IP: {', '.join(v4) or 'Not detected'}")
    print(f" IPv6: {', '.join(v6) or 'Not detected'}")
    print(f" Uptime: {uptime} | Load: {' '.join(load[:3]) if load else 'Unavailable'}")
    print(f" Subdomains / web names: {sub_text[:width() - 26]}")
    line()

    cpu_pct, rate = sample_load()
    mem = {}
    for row in read_text("/proc/meminfo").splitlines():
        bits = row.replace(":", "").split()
        if len(bits) >= 2:
            try:
                mem[bits[0]] = int(bits[1]) * 1024
            except ValueError:
                pass
    total_ram = mem.get("MemTotal", 0)
    used_ram = max(0, total_ram - mem.get("MemAvailable", 0))
    disk = shutil.disk_usage("/")
    cpu_name = "Not detected"
    for row in read_text("/proc/cpuinfo").splitlines():
        if row.lower().startswith("model name"):
            cpu_name = row.split(":", 1)[1].strip()
            break
    ram_pct = used_ram / total_ram * 100 if total_ram else 0
    disk_pct = disk.used / disk.total * 100 if disk.total else 0
    print(f"{BOLD}2. SYSTEM PERFORMANCE{RESET}")
    print(f" CPU: {cpu_name}")
    for label, pct, detail in [
        ("CPU usage", cpu_pct or 0, f"{cpu_pct:.1f}%" if cpu_pct is not None else "Unavailable on this device"),
        ("RAM", ram_pct, f"{human_bytes(used_ram)} / {human_bytes(total_ram)} ({ram_pct:.1f}%)"),
        ("Storage", disk_pct, f"{human_bytes(disk.used)} / {human_bytes(disk.total)} ({disk_pct:.1f}%)"),
    ]:
        filled = min(25, int(pct / 4))
        print(f" {label:<12} [{CYAN}{'█' * filled}{'░' * (25 - filled)}{RESET}] {detail}")
    line()

    ssh_users = len([u for u in ssh_sessions() if u != "root"]) if shutil.which("ps") else 0
    conns = len(out_of(["ss", "-Htn", "state", "established"]).splitlines())
    print(f"{BOLD}3. NETWORK PERFORMANCE{RESET}")
    print(f" Data used today:          {traffic_usage('d')}")
    print(f" Data used this month:     {traffic_usage('m')}")
    print(f" Data used current hour:   {traffic_usage('h')}")
    print(f" Online SSH users: {ssh_users} | Active network devices/connections: {conns}")
    if rate:
        print(f" Live speed: Download {human_bytes(rate[0])}/s | Upload {human_bytes(rate[1])}/s")
    else:
        print(" Live speed: Unavailable")
    line()

    print(f"{BOLD}4. SERVICE & PROTOCOL STATUS{RESET}")
    col1, col2 = 22, 16
    print(f" {BOLD}{'SERVICE / PROTOCOL':<{col1}} {'STATUS':<{col2}} DETAILS{RESET}")
    line("─")
    n_ssh = len(ssh_accounts(reg))
    v2 = first_unit(("v2ray",))[1]
    web = ("Apache / Nginx", first_unit(("nginx", "apache2", "httpd", "caddy")))
    dns = ("DNS", first_unit(("systemd-resolved", "dnsmasq", "named", "unbound")))
    db = ("Database", first_unit(("mariadb", "mysql", "postgresql")))
    rows = [
        ("SSH", first_unit(("ssh", "sshd"))[1], f"{n_ssh} managed accounts"),
        ("VLESS", v2, "V2Ray core — account management: stage 2"),
        ("TROJAN", v2, "V2Ray core — account management: stage 2"),
        ("VMess", v2, "V2Ray core — account management: stage 2"),
        ("Shadowsocks", v2, "V2Ray core — account management: stage 2"),
        ("SSH-WebSocket", "n/a", "protocol — stage 2"),
        ("VLESS-WebSocket", "n/a", "protocol — stage 2"),
        (web[0], web[1][1], web[1][0]),
        (dns[0], dns[1][1], dns[1][0]),
        ("Cloudflare", "n/a", "API integration not connected"),
        (db[0], db[1][1], db[1][0] if db[1][1] != "not installed" else "optional component"),
    ]
    for service, status, detail in rows:
        print(f" {service:<{col1}} {state_color(status)}{status:<{col2}}{RESET} {detail}")
    line()

    print(f"{BOLD}{CYAN}5. OPEN MENU — MAIN ACTIONS{RESET}")
    for key, name in MENU_ITEMS:
        print(f" [{CYAN}{key:>2}{RESET}] {name}")
    line()
    print(" Select an option below. The full menu is already open.")


MENU_ITEMS = [
    ("1", "SSH Account Management"), ("2", "VLESS Management"), ("3", "Trojan Management"),
    ("4", "DNS Management"), ("5", "Core Server Management"), ("6", "Service Control"),
    ("7", "SSL Certificate Management"), ("8", "Traffic & Quota Management"),
    ("9", "Expiry & Subscription Management"), ("10", "Task Manager"), ("11", "Backup"),
    ("12", "Restore"), ("M", "MORE ACTIONS"), ("X", "Exit"),
]


def planned(name, stage="a later stage"):
    header("MODULE PREVIEW")
    print(f"{name}\n")
    print(f"{YELLOW}Not active in this build yet.{RESET} Planned for {stage}.")
    print("It is part of the DEIZZEN VELTRIX specification; nothing was changed.")
    pause()


# ───────────────────────────── SSH accounts ─────────────────────────────
def gen_password(n=12):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def ask_password():
    pw = getpass.getpass("Password (leave empty to auto-generate): ")
    if not pw:
        return gen_password(), True
    if getpass.getpass("Repeat password: ") != pw:
        print(f"{RED}Passwords do not match.{RESET}")
        return None, False
    if len(pw) < 8 or any(c in pw for c in ":\n\r"):
        print(f"{RED}Use at least 8 characters, without ':' or line breaks.{RESET}")
        return None, False
    return pw, False


def ssh_port():
    sshd = shutil.which("sshd") or "/usr/sbin/sshd"
    m = re.search(r"^port (\d+)", out_of([sshd, "-T"]), re.M)
    if m:
        return int(m.group(1))
    for path in ["/etc/ssh/sshd_config"] + sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf")):
        m = re.search(r"^\s*Port\s+(\d+)", read_text(path), re.M)
        if m:
            return int(m.group(1))
    return 22


def server_host():
    v4, _ = local_ips()
    return public_ip() or (v4[0] if v4 else "YOUR-SERVER-IP")


def print_credentials(name, pw, expiry):
    host, port = server_host(), ssh_port()
    line()
    print(f" Host:      {host}")
    print(f" Port:      {port}")
    print(f" Username:  {name}")
    if pw:
        print(f" Password:  {BOLD}{pw}{RESET}   (shown once — it is not stored)")
    print(f" Expires:   {expiry}")
    print(f" Example:   ssh -N -D 1080 -p {port} {name}@{host}")
    line()


def pick_account(reg):
    accts = ssh_accounts(reg)
    if not accts:
        print(f"{YELLOW}No managed accounts yet. Use 'Create account' first.{RESET}")
        return None
    name = input("Username: ").strip()
    if name not in accts:
        print(f"{RED}'{name}' is not an account managed by VELTRIX.{RESET}")
        return None
    if user_exists(name) and pwd.getpwnam(name).pw_uid < 1000:
        print(f"{RED}Refusing to touch a system account.{RESET}")
        return None
    return name


def kill_sessions(name):
    act(["pkill", "-KILL", "-u", name])


def print_accounts(reg, detailed=False):
    accts = ssh_accounts(reg)
    sessions = ssh_sessions()
    extra = f" {'CREATED':<11} NOTE" if detailed else ""
    print(f" {'USERNAME':<18} {'STATUS':<10} {'EXPIRY':<12} {'DAYS':>5} {'ONLINE':>6}{extra}")
    line("─")
    if not accts:
        print(" (no managed accounts)")
    for name in sorted(accts):
        rec = accts[name]
        st = status_of(rec)
        tail = f" {rec.get('created', ''):<11} {rec.get('note', '')}" if detailed else ""
        print(f" {name:<18} {status_color(st)}{st:<10}{RESET} {rec.get('expiry', '?'):<12} "
              f"{days_left(rec):>5} {sessions.get(name, 0):>6}{tail}")
    line()


def account_table(reg):
    """Same layout as the demo: USERNAME / STATUS / EXPIRY / UPLOAD / DOWNLOAD."""
    accts = ssh_accounts(reg)
    print(f" {'USERNAME':<18} {'STATUS':<12} {'EXPIRY':<14} {'UPLOAD':<10} {'DOWNLOAD':<10}")
    line("─")
    if not accts:
        print(" (no accounts yet - choose 1. Create account)")
    for name in sorted(accts):
        rec = accts[name]
        color = GREEN if status_of(rec) == "ACTIVE" else RED
        print(f" {name:<18} {color}{status_of(rec):<12}{RESET} {rec.get('expiry', '?'):<14} {'n/a':<10} {'n/a':<10}")
    line()


def ssh_create():
    header("CREATE ACCOUNT")
    if not need_root():
        return
    reg = load_registry()
    name = input("Username (3-32 chars: a-z, 0-9, _ or -): ").strip()
    if not USER_RE.fullmatch(name):
        return fail("Invalid username.")
    if name in reg["accounts"] or user_exists(name):
        return fail("That username already exists on this server.")
    pw, generated = ask_password()
    if pw is None:
        return pause()
    days = ask_int("Valid for how many days [30]: ", 30, 1, 3650)
    if days is None:
        return pause()
    note = input("Note (optional): ").strip()[:60]
    expiry = (date.today() + timedelta(days=days)).isoformat()
    ok, msg = act(["useradd", "-m", "-s", "/bin/false", "-e", expiry, "-c", "veltrix-ssh", name])
    if not ok:
        return fail(f"useradd failed: {msg}")
    ok, msg = act(["chpasswd"], input_text=f"{name}:{pw}\n")
    if not ok:
        act(["userdel", "-r", name])
        return fail(f"Could not set password, account rolled back: {msg}")
    reg["accounts"][name] = {"proto": "ssh", "created": date.today().isoformat(), "expiry": expiry,
                             "status": "ACTIVE", "note": note}
    save_registry(reg)
    audit("ssh-create", f"{name} expiry={expiry}")
    print(f"\n{GREEN}Account created.{RESET}")
    print_credentials(name, pw, expiry)
    pause()


def ssh_list():
    header("LIST ACCOUNTS")
    print_accounts(load_registry(), detailed=True)
    pause()


def ssh_view():
    header("ACCOUNT DETAILS")
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    rec = reg["accounts"][name]
    st = status_of(rec)
    print(f"\n Username: {name}\n Status:   {status_color(st)}{st}{RESET}\n Created:  {rec.get('created')}")
    print(f" Expires:  {rec.get('expiry')} ({days_left(rec)} days left)\n Note:     {rec.get('note') or '-'}")
    print(f" Online:   {ssh_sessions().get(name, 0)} session(s)")
    if user_exists(name):
        print(f"\n{DIM}{out_of(['chage', '-l', name]) or 'chage info unavailable (needs root)'}{RESET}")
    else:
        print(f"\n{YELLOW}System user is missing (removed outside VELTRIX?).{RESET}")
    pause()


def set_expiry(name, expiry):
    return act(["chage", "-E", expiry, name])


def ssh_edit():
    header("EDIT ACCOUNT SETTINGS")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    rec = reg["accounts"][name]
    print(f"\n 1. Set expiry (days from today)   [current: {rec['expiry']}]")
    print(f" 2. Edit note                       [current: {rec.get('note') or '-'}]")
    choice = input("\nSelect: ").strip()
    if choice == "1":
        days = ask_int("New validity in days from today [30]: ", 30, 1, 3650)
        if days is None:
            return pause()
        expiry = (date.today() + timedelta(days=days)).isoformat()
        if rec.get("status") != "SUSPENDED":
            ok, msg = set_expiry(name, expiry)
            if not ok:
                return fail(f"chage failed: {msg}")
        rec["expiry"] = expiry
    elif choice == "2":
        rec["note"] = input("New note: ").strip()[:60]
    else:
        return fail("Nothing changed.")
    save_registry(reg)
    audit("ssh-edit", name)
    print(f"{GREEN}Saved.{RESET}")
    pause()


def ssh_reset():
    header("RESET / ROTATE CREDENTIAL")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    pw, generated = ask_password()
    if pw is None:
        return pause()
    ok, msg = act(["chpasswd"], input_text=f"{name}:{pw}\n")
    if not ok:
        return fail(f"Could not change password: {msg}")
    audit("ssh-reset", name)
    print(f"\n{GREEN}Password changed.{RESET}")
    print_credentials(name, pw, reg["accounts"][name]["expiry"])
    pause()


def activate_system(name, expiry):
    ok1, m1 = act(["usermod", "-U", name])
    ok2, m2 = set_expiry(name, expiry)
    return (ok1 and ok2), (m1 or m2)


def ssh_renew():
    header("RENEW ACCOUNT")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    rec = reg["accounts"][name]
    days = ask_int("Extend by how many days [30]: ", 30, 1, 3650)
    if days is None:
        return pause()
    base = max(date.today(), date.fromisoformat(rec["expiry"]))
    expiry = (base + timedelta(days=days)).isoformat()
    auto_unlock = rec.get("status") == "SUSPENDED" and rec.get("reason") == "expired"
    if rec.get("status") != "SUSPENDED" or auto_unlock:
        ok, msg = activate_system(name, expiry) if auto_unlock else set_expiry(name, expiry)
        if not ok:
            return fail(f"Renew failed: {msg}")
    if auto_unlock:
        rec["status"] = "ACTIVE"
        rec.pop("reason", None)
    rec["expiry"] = expiry
    save_registry(reg)
    audit("ssh-renew", f"{name} -> {expiry}")
    print(f"{GREEN}Renewed until {expiry}.{RESET}")
    if rec.get("status") == "SUSPENDED":
        print(f"{YELLOW}The account is still suspended — use 'Activate account'.{RESET}")
    pause()


def suspend_system(name):
    ok1, m1 = act(["usermod", "-L", name])
    ok2, m2 = act(["chage", "-E", "0", name])
    kill_sessions(name)
    return (ok1 and ok2), (m1 or m2)


def ssh_suspend():
    header("SUSPEND ACCOUNT")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    if reg["accounts"][name].get("status") == "SUSPENDED":
        return fail("Already suspended.")
    if not confirm(f"Suspend '{name}' and disconnect their sessions?"):
        return fail("Cancelled.")
    ok, msg = suspend_system(name)
    if not ok:
        return fail(f"Suspend failed: {msg}")
    reg["accounts"][name].update(status="SUSPENDED", reason="manual")
    save_registry(reg)
    audit("ssh-suspend", name)
    print(f"{GREEN}Suspended.{RESET}")
    pause()


def ssh_activate():
    header("ACTIVATE ACCOUNT")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    rec = reg["accounts"][name]
    if rec.get("status") != "SUSPENDED":
        return fail("Account is not suspended.")
    if rec["expiry"] < date.today().isoformat():
        return fail("The account has expired — renew it first.")
    ok, msg = activate_system(name, rec["expiry"])
    if not ok:
        return fail(f"Activate failed: {msg}")
    rec["status"] = "ACTIVE"
    rec.pop("reason", None)
    save_registry(reg)
    audit("ssh-activate", name)
    print(f"{GREEN}Activated.{RESET}")
    pause()


def ssh_delete():
    header("DELETE ACCOUNT")
    if not need_root():
        return
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    if not confirm(f"This permanently deletes '{name}' and their home folder.", typed=name):
        return fail("Cancelled.")
    if user_exists(name):
        kill_sessions(name)
        time.sleep(0.5)
        rc_ok, msg = act(["userdel", "-r", name])
        if not rc_ok and user_exists(name):
            return fail(f"userdel failed: {msg}")
    reg["accounts"].pop(name, None)
    save_registry(reg)
    audit("ssh-delete", name)
    print(f"{GREEN}Deleted.{RESET}")
    pause()


def ssh_client_config():
    header("GENERATE CLIENT CONFIGURATION")
    reg = load_registry()
    name = pick_account(reg)
    if not name:
        return pause()
    print()
    print_credentials(name, None, reg["accounts"][name]["expiry"])
    print(" Use the password you set (or run 'Reset / rotate credential' for a new one).")
    pause()


def account_menu():
    actions = [
        ("Create account", ssh_create), ("List accounts", ssh_list),
        ("View account details", ssh_view), ("Edit account settings", ssh_edit),
        ("Reset / rotate credential", ssh_reset), ("Renew account", ssh_renew),
        ("Suspend account", ssh_suspend), ("Activate account", ssh_activate),
        ("Delete account", ssh_delete), ("Generate client configuration", ssh_client_config),
    ]
    while True:
        header("SSH & CLIENT ACCOUNT MANAGEMENT")
        print(f"{BOLD}ACCOUNTS{RESET}")
        account_table(load_registry())
        for i, (label, _) in enumerate(actions, 1):
            print(f" {i:>2}. {label}")
        print("\n 0. Back to main menu")
        choice = input("\nSelect an action: ").strip()
        if choice == "0":
            return
        if choice.isdigit() and 1 <= int(choice) <= len(actions):
            actions[int(choice) - 1][1]()


def sweep_expired():
    """Lock every active account whose expiry date has passed."""
    reg = load_registry()
    locked = []
    for name, rec in ssh_accounts(reg).items():
        if rec.get("status") != "SUSPENDED" and status_of(rec) == "EXPIRED":
            if user_exists(name):
                suspend_system(name)
            rec.update(status="SUSPENDED", reason="expired")
            locked.append(name)
    if locked:
        save_registry(reg)
        audit("sweep", ",".join(locked))
    return locked


# ───────────────────────────── expiry & traffic ─────────────────────────────
def expiry_menu():
    while True:
        header("EXPIRY & SUBSCRIPTION MANAGEMENT")
        reg = load_registry()
        accts = ssh_accounts(reg)
        print(f" {'USERNAME':<18} {'STATUS':<10} {'EXPIRY':<12} {'DAYS LEFT':>9}")
        line("─")
        for name in sorted(accts, key=lambda n: accts[n].get("expiry", "")):
            rec = accts[name]
            st = status_of(rec)
            print(f" {name:<18} {status_color(st)}{st:<10}{RESET} {rec.get('expiry'):<12} {days_left(rec):>9}")
        if not accts:
            print(" (no managed accounts)")
        line()
        print(" 1. Lock all expired accounts now\n 2. Renew an account\n\n 0. Back")
        choice = input("\nSelect: ").strip()
        if choice == "0":
            return
        if choice == "1":
            if not need_root():
                continue
            locked = sweep_expired()
            print(f"{GREEN}Locked: {', '.join(locked)}{RESET}" if locked else "No expired accounts to lock.")
            pause()
        elif choice == "2":
            ssh_renew()


def traffic_menu():
    while True:
        header("TRAFFIC & QUOTA MANAGEMENT")
        print(f" Today:         {traffic_usage('d')}")
        print(f" This month:    {traffic_usage('m')}")
        print(f" Current hour:  {traffic_usage('h')}")
        line()
        print(" 1. Daily table (vnStat)\n 2. Monthly table (vnStat)\n\n 0. Back")
        print(f"{DIM} Per-account traffic and quota limits are not part of this build yet.{RESET}")
        choice = input("\nSelect: ").strip()
        if choice == "0":
            return
        if choice in ("1", "2"):
            if not shutil.which("vnstat"):
                fail("vnStat is not installed. Install it with: apt install vnstat")
                continue
            _, out, err = run(["vnstat", "-d" if choice == "1" else "-m"], timeout=10)
            print("\n" + (out or err))
            pause()


# ───────────────────────────── services ─────────────────────────────
SERVICES = [
    ("SSH", ("ssh", "sshd")), ("V2Ray", ("v2ray",)), ("Nginx", ("nginx",)),
    ("Apache", ("apache2", "httpd")), ("Caddy", ("caddy",)), ("vnStat", ("vnstat", "vnstatd")),
    ("Fail2ban", ("fail2ban",)), ("UFW", ("ufw",)),
]


def service_health():
    header("SERVICE HEALTH")
    for label, units in SERVICES:
        unit, state = first_unit(units)
        print(f" {label:<12} {state_color(state)}{state:<14}{RESET} {DIM}{unit}{RESET}")
    failed = out_of(["systemctl", "--failed", "--no-legend", "--plain"])
    line()
    print(f" Failed units:\n{failed or ' none'}")
    pause()


def sshd_config_ok():
    sshd = shutil.which("sshd") or "/usr/sbin/sshd"
    rc, _, err = run([sshd, "-t"])
    if rc == 127:  # sshd not installed here: nothing to validate
        return True, "sshd not found - test skipped"
    return rc == 0, err


def service_control():
    while True:
        header("SERVICE CONTROL")
        resolved = []
        for i, (label, units) in enumerate(SERVICES, 1):
            unit, state = first_unit(units)
            resolved.append((label, unit, state))
            print(f" {i:>2}. {label:<12} {state_color(state)}{state}{RESET}")
        print("\n  0. Back")
        choice = input("\nSelect a service: ").strip()
        if choice == "0":
            return
        if not (choice.isdigit() and 1 <= int(choice) <= len(resolved)):
            continue
        label, unit, state = resolved[int(choice) - 1]
        if state in ("not installed", "n/a"):
            fail(f"{label} is not installed on this server.")
            continue
        verbs = {"1": "status", "2": "start", "3": "stop", "4": "restart", "5": "reload",
                 "6": "enable", "7": "disable"}
        print(f"\n {label}: 1 Status  2 Start  3 Stop  4 Restart  5 Reload  6 Enable at boot  7 Disable at boot")
        verb = verbs.get(input("Select: ").strip())
        if not verb:
            continue
        if verb == "status":
            _, out, err = run(["systemctl", "status", unit + ".service", "--no-pager", "-l"], timeout=10)
            print("\n" + (out or err))
            pause()
            continue
        if not need_root():
            continue
        if label == "SSH":
            if verb in ("stop", "disable") and not confirm("This can lock you out of the server.", typed="SSH"):
                fail("Cancelled.")
                continue
            if verb in ("restart", "reload"):
                ok, err = sshd_config_ok()
                if not ok:
                    fail(f"sshd config test failed, not touching the service:\n{err}")
                    continue
        ok, msg = act(["systemctl", verb, unit + ".service"])
        audit("service", f"{verb} {unit}")
        print(f"{GREEN}{verb} {unit}: done{RESET}" if ok else f"{RED}{verb} {unit} failed: {msg}{RESET}")
        pause()


# ───────────────────────────── backup / restore ─────────────────────────────
BACKUP_SOURCES = [REGISTRY, "/etc/ssh/sshd_config", "/etc/ssh/sshd_config.d", "/usr/local/etc/v2ray",
                  "/etc/v2ray", "/etc/nginx", "/etc/caddy", "/etc/apache2/sites-available"]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(tag=""):
    existing = [p for p in BACKUP_SOURCES if os.path.exists(p)]
    if not existing:
        print(f"{YELLOW}Nothing to back up yet.{RESET}")
        return None
    if DRY_RUN:
        print(f"{DIM}[dry-run] would archive: {', '.join(existing)}{RESET}")
        return None
    if not ensure_dirs():
        print(f"{RED}Cannot create {BACKUP_DIR} (need root?).{RESET}")
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUP_DIR, f"veltrix-backup{'-' + tag if tag else ''}-{stamp}.tar.gz")
    try:
        with tarfile.open(path, "w:gz", dereference=True) as tar:
            for src in existing:
                try:
                    tar.add(src, arcname=src.lstrip("/"))
                except OSError as exc:
                    print(f"{YELLOW}Skipped {src}: {exc}{RESET}")
        os.chmod(path, 0o600)
        with open(path + ".sha256", "w", encoding="utf-8") as fh:
            fh.write(f"{sha256_file(path)}  {os.path.basename(path)}\n")
        os.chmod(path + ".sha256", 0o600)
    except OSError as exc:
        print(f"{RED}Backup failed: {exc}{RESET}")
        return None
    audit("backup", path)
    return path


def backup_state(path):
    try:
        expected = read_text(path + ".sha256").split()[0]
    except IndexError:
        return "NO-CHECKSUM"
    try:
        return "OK" if sha256_file(path) == expected else "CORRUPT"
    except OSError:
        return "UNREADABLE"


def list_backups():
    return sorted(glob.glob(os.path.join(BACKUP_DIR, "veltrix-backup*.tar.gz")), reverse=True)


def backup_create_ui():
    header("BACKUP CONFIGURATION")
    if not need_root():
        return
    path = create_backup()
    if path:
        print(f"{GREEN}Backup created:{RESET} {path} ({human_bytes(os.path.getsize(path))})")
        print(f"{DIM}Includes the account registry and SSH / V2Ray / web-server configs. "
              f"SSH passwords and TLS private keys are not included.{RESET}")
    pause()


def backup_list_ui():
    header("LIST BACKUPS")
    backups = list_backups()
    if not backups:
        print(" No backups found.")
    for i, path in enumerate(backups, 1):
        st = backup_state(path)
        col = GREEN if st == "OK" else RED
        print(f" {i:>2}. {os.path.basename(path)}  {human_bytes(os.path.getsize(path)):>9}  {col}{st}{RESET}")
    pause()


def safe_member(member):
    name = member.name
    if not (member.isfile() or member.isdir()):
        return False
    if name.startswith("/") or ".." in name.split("/"):
        return False
    prefixes = [p.lstrip("/") for p in BACKUP_SOURCES]
    return any(name == p or name.startswith(p + "/") for p in prefixes)


def restore_ui():
    header("RESTORE VERIFIED BACKUP")
    if not need_root():
        return
    backups = list_backups()
    if not backups:
        return fail("No backups found.")
    for i, path in enumerate(backups, 1):
        print(f" {i:>2}. {os.path.basename(path)}  {backup_state(path)}")
    choice = input("\nBackup number (0 = cancel): ").strip()
    if not (choice.isdigit() and 1 <= int(choice) <= len(backups)):
        return
    path = backups[int(choice) - 1]
    if backup_state(path) != "OK":
        return fail("Checksum verification failed or missing — refusing to restore this backup.")
    try:
        with tarfile.open(path, "r:gz") as tar:
            members = tar.getmembers()
            bad = [m.name for m in members if not safe_member(m)]
            if bad:
                return fail(f"Backup contains unexpected paths, refusing: {bad[:3]}")
            files = [m.name for m in members if m.isfile()]
            print(f"\n This will overwrite {len(files)} file(s), e.g.:")
            for name in files[:8]:
                print(f"   /{name}")
            if not confirm("A safety backup of the current state is made first.", typed="RESTORE"):
                return fail("Cancelled.")
            if not DRY_RUN and create_backup(tag="pre-restore") is None:
                return fail("Could not create the safety backup — restore aborted.")
            if DRY_RUN:
                print(f"{DIM}[dry-run] would extract {len(files)} files to /{RESET}")
            else:
                for member in members:
                    try:
                        tar.extract(member, "/", filter="fully_trusted")
                    except TypeError:
                        tar.extract(member, "/")
    except (tarfile.TarError, OSError) as exc:
        return fail(f"Restore failed: {exc}")
    audit("restore", path)
    print(f"{GREEN}Restore finished.{RESET} Reload affected services from Service Control.")
    ok, err = sshd_config_ok()
    print(f"sshd config test: {GREEN + 'OK' if ok else RED + 'FAILED ' + err}{RESET}")
    pause()


def recovery_checks():
    header("RECOVERY CHECKS")
    backups = list_backups()
    print(f" Backups found: {len(backups)}")
    for path in backups[:5]:
        print(f"   {os.path.basename(path)}: {backup_state(path)}")
    reg = load_registry()
    missing = [n for n in ssh_accounts(reg) if not user_exists(n)]
    print(f" Registry accounts missing on the system: {', '.join(missing) or 'none'}")
    ok, err = sshd_config_ok()
    print(f" sshd configuration test: {GREEN + 'OK' if ok else RED + 'FAILED ' + err}{RESET}")
    pause()


def backup_menu():
    while True:
        header("BACKUP & RECOVERY")
        print(" 1. Create configuration backup\n 2. List backups\n 3. Restore backup\n 4. Recovery checks\n\n 0. Back")
        choice = input("\nSelect: ").strip()
        if choice == "0":
            return
        {"1": backup_create_ui, "2": backup_list_ui, "3": restore_ui, "4": recovery_checks}.get(choice, lambda: None)()


# ───────────────────────────── security & info actions ─────────────────────────────
def block_ip():
    header("BLOCK / UNBLOCK IP ADDRESS")
    if not need_root():
        return
    mode = input(" 1. Block  2. Unblock  [1]: ").strip() or "1"
    raw = input("IP address or network (e.g. 203.0.113.7): ").strip()
    try:
        net = ipaddress.ip_network(raw, strict=False)
    except ValueError:
        return fail("That is not a valid IP address.")
    client = os.environ.get("SSH_CLIENT", "").split(" ")[0]
    try:
        if mode == "1" and client and ipaddress.ip_address(client) in net:
            return fail("That range contains YOUR current SSH address — refusing to lock you out.")
    except ValueError:
        pass
    if net.is_loopback:
        return fail("Refusing to block loopback.")
    target = str(net.network_address) if net.num_addresses == 1 else str(net)
    ufw_active = "Status: active" in out_of(["ufw", "status"])
    if mode == "1":
        if ufw_active:
            ok, msg = act(["ufw", "insert", "1", "deny", "from", target, "to", "any"])
        elif shutil.which("iptables" if net.version == 4 else "ip6tables"):
            ok, msg = act(["iptables" if net.version == 4 else "ip6tables", "-I", "INPUT", "1", "-s", target, "-j", "DROP"])
        else:
            return fail("No supported firewall found (ufw / iptables).")
    else:
        if ufw_active:
            ok, msg = act(["ufw", "delete", "deny", "from", target, "to", "any"])
        else:
            ok, msg = act(["iptables" if net.version == 4 else "ip6tables", "-D", "INPUT", "-s", target, "-j", "DROP"])
    if not ok:
        return fail(f"Firewall command failed: {msg}")
    reg = load_registry()
    blocked = reg.setdefault("blocked", [])
    if mode == "1" and target not in blocked:
        blocked.append(target)
    elif mode != "1" and target in blocked:
        blocked.remove(target)
    save_registry(reg)
    audit("block-ip" if mode == "1" else "unblock-ip", target)
    print(f"{GREEN}Done.{RESET}")
    if not ufw_active and mode == "1":
        print(f"{YELLOW}iptables rules are lost on reboot unless saved (e.g. netfilter-persistent save).{RESET}")
    pause()


def show_cmds(title, cmds, timeout=15):
    header(title.upper())
    for cmd in cmds:
        print(f"{BOLD}$ {' '.join(cmd)}{RESET}")
        _, out, err = run(cmd, timeout)
        print(out or f"{DIM}{err or '(no output)'}{RESET}")
        print()
    pause()


def login_history():
    show_cmds("Login history", [["last", "-n", "20"], ["lastb", "-n", "10"]])


def disk_usage_ui():
    header("INSPECT DISK USAGE")
    _, out, _ = run(["df", "-hT", "-x", "tmpfs", "-x", "devtmpfs", "-x", "overlay"])
    print(out + "\n")
    path = input("Folder to inspect [/var]: ").strip() or "/var"
    if not os.path.isdir(path):
        return fail("Not a folder.")
    _, out, _ = run(["du", "-xk", "--max-depth=1", path], timeout=60)
    rows = []
    for row in out.splitlines():
        size, _, name = row.partition("\t")
        if size.isdigit():
            rows.append((int(size), name))
    for size, name in sorted(rows, reverse=True)[:12]:
        print(f" {human_bytes(size * 1024):>10}  {name}")
    pause()


def search_accounts():
    header("SEARCH ACCOUNT RECORDS")
    q = input("Search text: ").strip().lower()
    reg = load_registry()
    hits = {n: r for n, r in reg["accounts"].items()
            if q in n.lower() or q in r.get("note", "").lower() or q in status_of(r).lower() or q in r.get("expiry", "")}
    line()
    for name in sorted(hits):
        r = hits[name]
        print(f" {name:<18} {r.get('proto'):<6} {status_of(r):<10} {r.get('expiry')}  {r.get('note', '')}")
    if not hits:
        print(" No matching records.")
    pause()


def ssh_hardening():
    header("SSH HARDENING CHECKLIST")
    sshd = shutil.which("sshd") or "/usr/sbin/sshd"
    cfg = dict(row.split(" ", 1) for row in out_of([sshd, "-T"]).splitlines() if " " in row)
    if not cfg:
        return fail("Could not read the effective sshd configuration (needs root).")
    checks = [
        ("permitrootlogin", lambda v: v in ("no", "prohibit-password", "without-password"), "Root login should not allow passwords"),
        ("passwordauthentication", lambda v: v == "no", "Password login on (needed for VELTRIX SSH accounts — informational)"),
        ("permitemptypasswords", lambda v: v == "no", "Empty passwords must be refused"),
        ("maxauthtries", lambda v: int(v) <= 4, "Limit login attempts to 4 or fewer"),
        ("x11forwarding", lambda v: v == "no", "X11 forwarding should be off"),
    ]
    print(f" Port: {cfg.get('port', '?')}\n")
    for key, good, text in checks:
        val = cfg.get(key, "?")
        try:
            ok = good(val)
        except ValueError:
            ok = False
        print(f" {GREEN + '[ OK ]' if ok else YELLOW + '[WARN]'}{RESET} {key} = {val}   {DIM}{text}{RESET}")
    pause()


def firewall_overview():
    for tool, cmd in (("ufw", ["ufw", "status", "verbose"]), ("nft", ["nft", "list", "ruleset"]),
                      ("iptables", ["iptables", "-S"])):
        if shutil.which(tool):
            return show_cmds("Firewall overview", [cmd])
    fail("No firewall tool (ufw / nft / iptables) found.")


def admin_accounts():
    header("ADMINISTRATOR ACCOUNTS")
    for group in ("sudo", "wheel", "admin"):
        try:
            print(f" group {group}: {', '.join(grp.getgrnam(group).gr_mem) or '(no members)'}")
        except KeyError:
            pass
    print(" UID 0 accounts: " + ", ".join(p.pw_name for p in pwd.getpwall() if p.pw_uid == 0))
    pause()


def privilege_review():
    header("PRIVILEGE REVIEW")
    extra = [p.pw_name for p in pwd.getpwall() if p.pw_uid == 0 and p.pw_name != "root"]
    print(f" Extra UID 0 accounts: {', '.join(extra) or 'none'}")
    nopass = []
    for path in ["/etc/sudoers"] + glob.glob("/etc/sudoers.d/*"):
        nopass += [f"{path}: {r.strip()}" for r in read_text(path).splitlines() if "NOPASSWD" in r and not r.strip().startswith("#")]
    print(f" NOPASSWD sudo rules: {len(nopass)}")
    for entry in nopass:
        print(f"   {entry}")
    empty = [r.split(":")[0] for r in read_text("/etc/shadow").splitlines() if r.split(":")[1:2] == [""]]
    print(f" Accounts with an empty password: {', '.join(empty) or ('none' if read_text('/etc/shadow') else 'unknown (needs root)')}")
    pause()


def server_hw():
    header("HARDWARE AND VIRTUALIZATION")
    print(f" Virtualization: {out_of(['systemd-detect-virt']) or 'none / unknown'}")
    for row in out_of(["lscpu"]).splitlines():
        if row.split(":")[0].strip() in ("Architecture", "CPU(s)", "Model name"):
            print(" " + row)
    print("\n" + out_of(["free", "-h"]) + "\n\n" + out_of(["lsblk", "-o", "NAME,SIZE,TYPE,MOUNTPOINT"]))
    pause()


def server_os():
    header("OPERATING SYSTEM AND KERNEL")
    for row in read_text("/etc/os-release").splitlines():
        if row.startswith("PRETTY_NAME="):
            print(f" OS:     {row.split('=', 1)[1].strip(chr(34))}")
    print(f" Kernel: {platform.release()}\n Arch:   {platform.machine()}\n {out_of(['uname', '-a'])}")
    pause()


def server_ip():
    header("IP, HOSTNAME AND DOMAIN DETAILS")
    print(f" Hostname: {socket.gethostname()}\n FQDN:     {socket.getfqdn()}\n Public:   {public_ip() or 'unknown'}\n")
    print(out_of(["ip", "-br", "addr"]))
    ns = [r.split()[1] for r in read_text("/etc/resolv.conf").splitlines() if r.startswith("nameserver")]
    print(f"\n DNS servers: {', '.join(ns) or 'unknown'}")
    pause()


def version_info():
    header("VERSION AND BUILD INFORMATION")
    print(f" DEIZZEN VELTRIX {VERSION}\n Python {platform.python_version()}")
    for label, cmd in (("OpenSSH", ["ssh", "-V"]), ("V2Ray", ["v2ray", "version"]), ("vnStat", ["vnstat", "--version"]),
                       ("Nginx", ["nginx", "-v"])):
        rc, out, err = run(cmd)
        print(f" {label}: {(out or err).splitlines()[0] if (out or err) else 'not installed'}")
    pause()


def ports_diag():
    show_cmds("Service and port diagnostics", [["ss", "-tulnp"]])


def log_inspection():
    unit = input("Service to inspect [ssh]: ").strip() or "ssh"
    if not re.fullmatch(r"[A-Za-z0-9@._-]+", unit):
        return fail("Invalid service name.")
    if shutil.which("journalctl"):
        show_cmds(f"Logs: {unit}", [["journalctl", "-u", unit, "-n", "40", "--no-pager"]])
    else:
        show_cmds("Auth log", [["tail", "-n", "40", "/var/log/auth.log"]])


def account_report():
    header("ACCOUNT AND EXPIRY REPORT")
    print_accounts(load_registry(), detailed=True)
    pause()


# ───────────────────────────── menus ─────────────────────────────
DIRECTORY = [
    ("Create SSH account", ssh_create), ("Reset SSH password", ssh_reset),
    ("Create VLESS account", lambda: planned("Create VLESS account", "stage 2 (V2Ray)")),
    ("Rotate Trojan credential", lambda: planned("Rotate Trojan credential", "stage 2 (V2Ray)")),
    ("Show traffic usage", traffic_menu), ("Renew account", ssh_renew), ("Suspend account", ssh_suspend),
    ("Check service health", service_health), ("Back up configuration", backup_create_ui),
    ("Restore verified backup", restore_ui), ("Block IP address", block_ip),
    ("View login history", login_history), ("Restart service", service_control),
    ("Inspect disk usage", disk_usage_ui), ("Search account records", search_accounts),
]


def action_directory():
    header("UNIVERSAL ACTION DIRECTORY")
    print("Search across supported actions. Type a keyword (e.g. account, backup, IP).")
    query = input("\nSearch: ").strip().lower()
    matches = [item for item in DIRECTORY if query in item[0].lower()] if query else DIRECTORY
    line()
    if not matches:
        print(YELLOW + "No matching actions." + RESET)
        return pause()
    for i, (name, _) in enumerate(matches, 1):
        print(f" {i:>2}. {name}")
    choice = input("\nNumber to run (Enter = back): ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(matches):
        matches[int(choice) - 1][1]()


def more_actions_menu():
    P = lambda name: (lambda: planned(name, "stage 3"))
    sections = [
        ("1", "Security Center", [("Firewall overview", firewall_overview), ("SSH hardening checklist", ssh_hardening),
                                  ("Login and access review", login_history), ("Security audit preview", privilege_review)]),
        ("2", "Administrator & Permissions", [("Administrator accounts", admin_accounts),
                                              ("Roles and permissions", admin_accounts), ("Privilege review", privilege_review)]),
        ("3", "Server Information", [("Hardware and virtualization", server_hw), ("Operating system and kernel", server_os),
                                     ("IP, hostname and domain details", server_ip), ("Version and build information", version_info)]),
        ("4", "Universal Action Directory", [("Search all available actions", action_directory),
                                             ("Quick access to account, service and backup tasks", action_directory)]),
        ("5", "Diagnostics & Advanced Troubleshooting", [("Network diagnostics", P("Network diagnostics")),
                                                          ("DNS lookup and propagation checks", P("DNS lookup and propagation checks")),
                                                          ("Service and port diagnostics", ports_diag), ("Log inspection", log_inspection)]),
        ("6", "Notifications & Reports", [("System alerts", P("System alerts")), ("Account and expiry reports", account_report),
                                          ("Traffic reports", traffic_menu), ("Activity reports", P("Activity reports"))]),
        ("7", "Installation & Maintenance", [(n, P(n)) for n in ("Install supported services", "Update components",
                                                                   "Maintenance checks", "Dependency checks")]),
        ("8", "Service Information & Settings", [("Service status and ports", service_health), ("Configuration overview", P("Configuration overview")),
                                                 ("Service settings", service_control), ("Restart / reload preview", service_control)]),
        ("9", "Backup & Recovery", [("Create configuration backup", backup_create_ui), ("List backups", backup_list_ui),
                                    ("Restore backup preview", restore_ui), ("Recovery checks", recovery_checks)]),
        ("10", "Protocol Management", [("SSH", account_menu)] + [(n, (lambda n=n: planned(n, "stage 2 (V2Ray)")))
                                                                  for n in ("VLESS", "Trojan", "VMess", "Shadowsocks", "SSH-WebSocket", "VLESS-WebSocket")]),
        ("0", "Back to dashboard", []),
    ]
    while True:
        header("MORE ACTIONS — ADVANCED MANAGEMENT")
        for key, title, _ in sections:
            print(f" [{CYAN}{key:>2}{RESET}] {title}")
        line()
        choice = input("VELTRIX / MORE > ").strip()
        selected = next((s for s in sections if s[0] == choice), None)
        if not selected:
            print(YELLOW + "Choose one of the listed options." + RESET)
            pause()
            continue
        if choice == "0":
            return
        _, title, items = selected
        header(title.upper())
        for i, (name, _) in enumerate(items, 1):
            print(f" {i:>2}. {name}")
        pick = input("\nNumber to open (Enter = back): ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(items):
            items[int(pick) - 1][1]()


LETTER_MODULES = [
    ("A", "Dashboard & Monitoring"), ("B", "Core Server Management"), ("C", "SSH & Client Account Management"),
    ("D", "Protocol Management"), ("E", "Traffic & Quota Management"), ("F", "Expiry & Subscription Management"),
    ("G", "Server Information & Settings"), ("H", "DNS & SlowDNS Management"), ("I", "Backup & Recovery"),
    ("J", "Installation & Maintenance"), ("K", "Notifications & Reports"), ("L", "Diagnostics & Troubleshooting"),
    ("M", "Universal Action Directory"), ("N", "Administrator & Permissions"), ("S", "Security Center"), ("X", "Exit"),
]
LETTER_ACTIONS = {
    "C": account_menu, "E": traffic_menu, "F": expiry_menu, "I": backup_menu, "M": action_directory,
    "G": server_os, "N": admin_accounts, "S": ssh_hardening, "L": ports_diag, "K": account_report,
}
LETTER_STAGE = {"D": "stage 2 (V2Ray)", "H": "stage 3", "B": "stage 3", "J": "stage 3"}


def main_menu():
    """Letter menu A–S (opened with O). Returns 'exit' to quit the program."""
    names = dict(LETTER_MODULES)
    while True:
        header("MAIN CONTROL MENU")
        for key, name in LETTER_MODULES:
            print(f" {CYAN}{key}{RESET}  {name}")
        line()
        print(" Tip: use the letter shown beside a module.")
        choice = input("\nVELTRIX > ").strip().upper()
        if choice in ("A", "DASHBOARD"):
            return None
        if choice == "X":
            return "exit"
        if choice in LETTER_ACTIONS:
            LETTER_ACTIONS[choice]()
        elif choice in names:
            planned(names[choice], LETTER_STAGE.get(choice, "a later stage"))
        else:
            print(YELLOW + "Choose one of the displayed module letters." + RESET)
            pause()


DASH_ACTIONS = {
    "1": account_menu, "2": lambda: planned("VLESS Management", "stage 2 (V2Ray)"),
    "3": lambda: planned("Trojan Management", "stage 2 (V2Ray)"), "4": lambda: planned("DNS Management", "stage 3"),
    "5": lambda: planned("Core Server Management", "stage 3"), "6": service_control,
    "7": lambda: planned("SSL Certificate Management", "stage 3"), "8": traffic_menu, "9": expiry_menu,
    "10": lambda: planned("Task Manager", "stage 3"), "11": backup_create_ui, "12": restore_ui,
}


def main():
    global DRY_RUN
    ap = argparse.ArgumentParser(description="DEIZZEN VELTRIX VPS control center")
    ap.add_argument("--dry-run", action="store_true", help="show commands, change nothing")
    ap.add_argument("--sweep", action="store_true", help="lock expired accounts and exit (for cron)")
    ap.add_argument("--version", action="version", version=f"DEIZZEN VELTRIX {VERSION}")
    args = ap.parse_args()
    DRY_RUN = args.dry_run
    if args.sweep:
        if not (is_root() or DRY_RUN):
            sys.exit("--sweep needs root.")
        locked = sweep_expired()
        print(f"Locked {len(locked)} expired account(s): {', '.join(locked)}" if locked else "No expired accounts.")
        return
    try:
        while True:
            dashboard()
            choice = input("\nVELTRIX > ").strip().upper()
            if choice in ("", "R", "A", "DASHBOARD"):
                continue
            if choice == "X":
                break
            if choice == "M":
                more_actions_menu()
            elif choice == "O":
                if main_menu() == "exit":
                    break
            elif choice in DASH_ACTIONS:
                DASH_ACTIONS[choice]()
            else:
                print(YELLOW + "Choose a number, M, O, R or X." + RESET)
                pause()
    except (KeyboardInterrupt, EOFError):
        pass
    print("\nDEIZZEN VELTRIX closed.")


if __name__ == "__main__":
    main()
