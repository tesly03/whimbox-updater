# -*- coding: utf-8 -*-
"""Whimbox all-in-one installer & updater: GUI + CLI, full bootstrap, recovery and script sync.

Run the standalone Windows executable (double-click for native GUI, or pass --cli),
or run the source with Python 3.10+. Zero third-party runtime dependencies.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import ctypes
from datetime import datetime, timedelta
import glob
import hashlib
import hmac
import html
import http.client
import json
import ntpath
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile

VERSION = "2.1.0"
DEFAULT_APP_DIR = r"C:\Program Files\whimbox_app"
RELEASES_API = "https://api.github.com/repos/nikkigallery/Whimbox/releases?per_page=30"
RELEASES_ATOM_URL = "https://github.com/nikkigallery/Whimbox/releases.atom"
RELEASES_EXPANDED_ASSETS_PREFIX = "https://github.com/nikkigallery/Whimbox/releases/expanded_assets/"
SCRIPTS_ARCHIVE_URL = "https://github.com/nikkigallery/WhimboxScripts/archive/refs/heads/main.zip"
SCRIPTS_ARCHIVE_COMMIT_PREFIX = "https://github.com/nikkigallery/WhimboxScripts/archive/"
SCRIPTS_COMMIT_API = "https://api.github.com/repos/nikkigallery/WhimboxScripts/commits/main"
SCRIPTS_GIT_REFS_URL = "https://github.com/nikkigallery/WhimboxScripts.git/info/refs?service=git-upload-pack"
SCRIPTS_RAW_PREFIX = "https://raw.githubusercontent.com/nikkigallery/WhimboxScripts/"
SELF_RELEASES_ATOM_URL = "https://github.com/tesly03/whimbox-updater/releases.atom"
VERIFY_SAMPLE_WHL_URL = "https://github.com/nikkigallery/Whimbox/releases/download/3.3.6/whimbox-3.3.6-py3-none-any.whl"
VERIFY_SAMPLE_WHL_SIZE = 38831796
VERIFY_SAMPLE_WHL_SHA256 = "daa7a29aa1058650b2e64ce813a30ab3d61705798e792c401fc54f53205b9925"
EMBED_PYTHON_VERSION = "3.12.8"
EMBED_PYTHON_SHA256 = "8d3f33be9eb810f23c102f08475af2854e50484b8e4e06275e937be61ce3d2fb"
EMBED_PYTHON_URLS = [
    "https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-embed-amd64.zip",
    "https://mirrors.huaweicloud.com/python/3.12.8/python-3.12.8-embed-amd64.zip",
    "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip",
]
GET_PIP_URLS = [
    "https://bootstrap.pypa.io/get-pip.py",
    "https://raw.githubusercontent.com/pypa/get-pip/main/public/get-pip.py",
]
_WHL_PATTERNS = [r"whimbox-([\d.]+)-py3-none-any\.whl"]
_EXE_PATTERNS = [r"whimbox_app-setup-([\d.]+)\.exe"]
PROXIES = ["https://gh-proxy.org/", "https://ghfast.top/", "https://gh-proxy.com/", ""]
SOURCE_MODE_AUTO = "auto"
SOURCE_MODE_DIRECT = "direct"
SOURCE_MODE_PUBLIC = "public"
SOURCE_MODE_CUSTOM = "custom"
VALID_SOURCE_MODES = (SOURCE_MODE_AUTO, SOURCE_MODE_DIRECT, SOURCE_MODE_PUBLIC, SOURCE_MODE_CUSTOM)
SOURCE_MODE_LABELS = {
    SOURCE_MODE_AUTO: "智能选择（推荐）",
    SOURCE_MODE_DIRECT: "官方直连",
    SOURCE_MODE_PUBLIC: "公共加速源",
    SOURCE_MODE_CUSTOM: "自定义加速源",
}
CUSTOM_TYPE_PREFIX = "prefix"
CUSTOM_TYPE_EDGEONE_V7 = "edgeone_v7"
VALID_CUSTOM_TYPES = (CUSTOM_TYPE_PREFIX, CUSTOM_TYPE_EDGEONE_V7)
CUSTOM_TYPE_LABELS = {
    CUSTOM_TYPE_PREFIX: "HTTPS 代理前缀",
    CUSTOM_TYPE_EDGEONE_V7: "自建 EdgeOne V7（短期签名）",
}
CONCURRENCY_AUTO = 0
VALID_CONCURRENCIES = (0, 1, 2, 4, 8)
CONCURRENCY_LABELS = {
    0: "自动（大文件 4 段）",
    1: "单连接（1 段）",
    2: "2 段并发",
    4: "4 段并发",
    8: "8 段并发",
}
DEFAULT_MULTIPART_CONCURRENCY = 4
MULTIPART_MIN_BYTES = 2 * 1024 * 1024
V7_CREDENTIAL_TARGET = "WhimboxUpdater:EdgeOneV7:WB_KEY"
NET_PROXY_CREDENTIAL_TARGET = "WhimboxUpdater:NetProxy:URL"
V7_DEFAULT_TTL_SECONDS = 900
V7_DEFAULT_REPOS = frozenset({"nikkigallery/whimbox", "nikkigallery/whimboxscripts"})
NET_PROXY_MODE_SYSTEM = "system"
NET_PROXY_MODE_MANUAL = "manual"
NET_PROXY_MODE_NONE = "none"
VALID_NET_PROXY_MODES = (NET_PROXY_MODE_SYSTEM, NET_PROXY_MODE_MANUAL, NET_PROXY_MODE_NONE)
NET_PROXY_MODE_LABELS = {
    NET_PROXY_MODE_SYSTEM: "跟随系统代理",
    NET_PROXY_MODE_MANUAL: "手动指定代理",
    NET_PROXY_MODE_NONE: "不使用代理（直连网卡）",
}
_ORIG_URLOPEN = urllib.request.urlopen
PIP_MIRRORS = [
    "https://mirrors.ustc.edu.cn/pypi/simple/",
    "https://pypi.tuna.tsinghua.edu.cn/simple/",
    "https://mirrors.cloud.tencent.com/pypi/simple/",
    "https://mirrors.aliyun.com/pypi/simple/",
]
UA = "WhimboxUpdater/" + VERSION
CHUNK = 256 * 1024
STALL_TIMEOUT = 60
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_SCRIPT_BYTES = 32 * 1024 * 1024
BACKUP_KEEP = 3
SCRIPT_BACKUP_KEEP = 10
DOWNLOAD_KEEP = 3
PART_KEEP_DAYS = 3
LOG_KEEP_DAYS = 14
QUIET = False
_LOG_PATH = None
_DIRECT_ONLY = False
_CUSTOM_PROXIES = None
_FAILED_PROXIES = set()
_SOURCE_MODE = SOURCE_MODE_AUTO
_DOWNLOAD_CONCURRENCY = CONCURRENCY_AUTO
_FALLBACK_ON_FAILURE = True
_CUSTOM_TYPE = CUSTOM_TYPE_PREFIX
_CUSTOM_ENDPOINT = ""
_NET_PROXY_MODE = NET_PROXY_MODE_SYSTEM
_NET_PROXY_URL = ""
_NET_PROXY_AUTH_MEM = None
_FAILED_CHANNELS = set()
_V7_SECRET_MEM = None  # Optional in-memory override for tests only; never persisted to JSON/CLI.
_PROGRESS_CALLBACK = None
_PROGRESS_LOG_PATH = None
_PROGRESS_LOCK = threading.Lock()
_SUPPRESS_SUBPROCESS_WINDOW = False
_GUI_USED = False
APP_DIR_SOURCE = "默认安装路径"
USER_SETTINGS_FILE = ""


def runtime_dir():
    """A frozen executable's data belongs next to the executable, never _MEIPASS."""
    location = sys.executable if getattr(sys, "frozen", False) else __file__
    return os.path.dirname(os.path.abspath(location))


def _default_user_updater_root():
    user_data = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(user_data, "WhimboxUpdater")


def _default_settings_file():
    return os.path.join(_default_user_updater_root(), "settings.json")


def is_ascii_app_dir(path):
    target = os.path.abspath(path or "")
    return bool(target) and not any(ord(ch) >= 128 for ch in target) and not any(ch in target for ch in '"\r\n\x00')


def _looks_like_whimbox_dir(path):
    """Return True if path contains any recognizable Whimbox frontend/backend artifact."""
    if not path or not os.path.isdir(path):
        return False
    target = os.path.abspath(path)
    if (os.path.isfile(os.path.join(target, "resources", "app.asar"))
            or os.path.isfile(os.path.join(target, "whimbox_app.exe"))
            or os.path.isfile(os.path.join(target, "python-embedded", "python.exe"))):
        return True
    return bool(glob.glob(os.path.join(target, "resources", "assets", "Python*.zip")))


def _clean_registry_path_hint(raw_value):
    if not isinstance(raw_value, str):
        return None
    text = raw_value.strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            text = text[1:end]
    else:
        exe_match = re.match(r"^([A-Za-z]:\\.+?\.exe)\b", text, re.I)
        if exe_match:
            text = exe_match.group(1)
        elif "," in text and text.rsplit(",", 1)[-1].strip().lstrip("-").isdigit():
            text = text.rsplit(",", 1)[0].strip()
    text = text.strip().strip('"')
    if not text:
        return None
    # Registry values are always Windows paths; use ntpath so parsing is identical on any host OS.
    pathmod = ntpath if re.match(r"^[A-Za-z]:[\\/]", text) else os.path
    if text.lower().endswith(".exe") or os.path.isfile(text):
        return pathmod.dirname(pathmod.abspath(text))
    return pathmod.abspath(text)


def _detect_app_dir_from_registry():
    """Query Windows Registry (HKLM/HKCU, 64/32-bit views) for NSIS/Electron Whimbox install path."""
    if os.name != "nt":
        return None
    try:
        import winreg
    except ImportError:
        return None

    roots = [getattr(winreg, "HKEY_LOCAL_MACHINE", None), getattr(winreg, "HKEY_CURRENT_USER", None)]
    roots = [r for r in roots if r is not None]
    views = [
        getattr(winreg, "KEY_READ", 0x20019) | getattr(winreg, "KEY_WOW64_64KEY", 0x0100),
        getattr(winreg, "KEY_READ", 0x20019) | getattr(winreg, "KEY_WOW64_32KEY", 0x0200),
    ]
    direct_subkeys = (
        r"SOFTWARE\com.nikkigallery.whimbox_app",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\com.nikkigallery.whimbox_app",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{com.nikkigallery.whimbox_app}",
    )
    candidates = []

    def _read_str_val(key_handle, val_name):
        try:
            val, _ = winreg.QueryValueEx(key_handle, val_name)
            return val if isinstance(val, str) else None
        except OSError:
            return None

    for root in roots:
        for access in views:
            for subkey in direct_subkeys:
                try:
                    with winreg.OpenKey(root, subkey, 0, access) as key:
                        for field in ("InstallLocation", "DisplayIcon", "UninstallString"):
                            hint = _clean_registry_path_hint(_read_str_val(key, field))
                            if hint:
                                candidates.append(hint)
                except OSError:
                    pass
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0, access) as uninst:
                    idx = 0
                    while idx < 2048:
                        try:
                            child_name = winreg.EnumKey(uninst, idx)
                        except OSError:
                            break
                        idx += 1
                        try:
                            with winreg.OpenKey(uninst, child_name, 0, access) as item:
                                disp = (_read_str_val(item, "DisplayName") or "")
                                if ("whimbox" in child_name.lower()
                                        or "whimbox" in disp.lower()
                                        or "奇想盒" in disp):
                                    for field in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                        hint = _clean_registry_path_hint(_read_str_val(item, field))
                                        if hint:
                                            candidates.append(hint)
                        except OSError:
                            continue
            except OSError:
                pass

    for candidate in dict.fromkeys(candidates):
        if _looks_like_whimbox_dir(candidate):
            return candidate
    return None


def _detect_app_dir_from_common_paths():
    """Scan standard Windows install directories across available drives."""
    candidates = []
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(os.path.join(base, "whimbox_app"))
            candidates.append(os.path.join(base, "Programs", "whimbox_app"))
    if os.name == "nt":
        for code in range(ord("C"), ord("Z") + 1):
            drive = "%s:\\" % chr(code)
            if not os.path.exists(drive):
                continue
            for rel in (
                r"Program Files\whimbox_app",
                "whimbox_app",
                r"Games\whimbox_app",
                r"Apps\whimbox_app",
                r"Software\whimbox_app",
                r"Program Files (x86)\whimbox_app",
            ):
                candidates.append(os.path.join(drive, rel))
    for candidate in dict.fromkeys(candidates):
        if _looks_like_whimbox_dir(candidate):
            return os.path.abspath(candidate)
    return None


def load_user_settings(settings_path=None):
    path = settings_path or USER_SETTINGS_FILE or _default_settings_file()
    try:
        with open(path, "r", encoding="utf-8-sig") as source:
            data = json.load(source)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_user_settings(updates, settings_path=None):
    path = settings_path or USER_SETTINGS_FILE or _default_settings_file()
    try:
        current = load_user_settings(path)
        current.update(updates or {})
        current["updated_at"] = datetime.now().isoformat(timespec="seconds")
        atomic_write_json(path, current)
    except OSError:
        pass


def detect_app_dir_with_source(settings_path=None):
    """Auto-detect Whimbox installation directory across context, saved settings, registry, and drives."""
    cur = runtime_dir()
    for _ in range(12):
        if _looks_like_whimbox_dir(cur):
            return os.path.abspath(cur), "当前运行目录自动识别"
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

    settings = load_user_settings(settings_path)
    saved_dir = (settings.get("last_app_dir") or "").strip() if isinstance(settings.get("last_app_dir"), str) else ""
    if saved_dir and _looks_like_whimbox_dir(saved_dir):
        return os.path.abspath(saved_dir), "上次记录目录"

    reg_dir = _detect_app_dir_from_registry()
    if reg_dir:
        return os.path.abspath(reg_dir), "Windows 注册表"

    scan_dir = _detect_app_dir_from_common_paths()
    if scan_dir:
        return os.path.abspath(scan_dir), "全盘常见目录扫描"

    if saved_dir and is_ascii_app_dir(saved_dir):
        return os.path.abspath(saved_dir), "上次指定路径（待安装）"
    return DEFAULT_APP_DIR, "默认路径（待全新安装）"


def _detect_app_dir():
    detected, _ = detect_app_dir_with_source()
    return detected


def _resolve_settings_file_for_data_dir(data_dir, updater_root):
    if not data_dir:
        return _default_settings_file()
    abs_data = os.path.abspath(data_dir)
    local_settings = os.path.join(abs_data, "settings.json")
    if os.path.isfile(local_settings):
        return local_settings
    parent_dir = os.path.dirname(abs_data)
    parent_settings = os.path.join(parent_dir, "settings.json")
    if os.path.normcase(parent_dir) == os.path.normcase(updater_root):
        return parent_settings
    if re.fullmatch(r"[0-9a-f]{12}", os.path.basename(abs_data), re.I) and os.path.isfile(parent_settings):
        return parent_settings
    return local_settings


def configure_paths(app_dir=None, data_dir=None):
    global APP_DIR, APP_DIR_SOURCE, APP_EXE, PY_EXE, SITE_PACKAGES, ASAR, SCRIPTS_DIR, DOWNLOAD_DIR
    global LOG_DIR_GLOB, SCRIPT_DIR, DATA_DIR, BACKUP_DIR, LEGACY_BACKUP_DIR, USER_SETTINGS_FILE
    global LOG_DIR, WATCHLIST_FILE, STATE_FILE, RELEASE_CACHE, RELEASE_META, SCRIPTS_STATE, _LOG_PATH
    updater_root = _default_user_updater_root()
    settings_hint = _resolve_settings_file_for_data_dir(data_dir, updater_root)
    if app_dir:
        APP_DIR = os.path.abspath(app_dir)
        APP_DIR_SOURCE = "手动指定路径"
    else:
        detected_dir, detected_source = detect_app_dir_with_source(settings_hint)
        APP_DIR = os.path.abspath(detected_dir)
        APP_DIR_SOURCE = detected_source
    APP_EXE = os.path.join(APP_DIR, "whimbox_app.exe")
    SCRIPT_DIR = runtime_dir()
    PY_EXE = os.path.join(APP_DIR, "python-embedded", "python.exe")
    SITE_PACKAGES = os.path.join(APP_DIR, "python-embedded", "Lib", "site-packages")
    ASAR = os.path.join(APP_DIR, "resources", "app.asar")
    SCRIPTS_DIR = os.path.join(APP_DIR, "scripts")
    LOG_DIR_GLOB = os.path.join(APP_DIR, "logs", "app-*.log")
    install_id = hashlib.sha256(os.path.normcase(APP_DIR).encode("utf-8")).hexdigest()[:12]
    DATA_DIR = os.path.abspath(data_dir or os.path.join(updater_root, install_id))
    USER_SETTINGS_FILE = _resolve_settings_file_for_data_dir(data_dir, updater_root)
    BACKUP_DIR = os.path.join(DATA_DIR, "backups")
    LEGACY_BACKUP_DIR = os.path.join(SCRIPT_DIR, "_data", "backups")
    LOG_DIR = os.path.join(DATA_DIR, "logs")
    DOWNLOAD_DIR = os.path.join(DATA_DIR, "downloads")
    WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlist.json")
    STATE_FILE = os.path.join(DATA_DIR, "state.json")
    RELEASE_CACHE = os.path.join(DATA_DIR, "releases_cache.json")
    RELEASE_META = os.path.join(DATA_DIR, "releases_meta.json")
    SCRIPTS_STATE = os.path.join(DATA_DIR, "scripts_state.json")
    _LOG_PATH = None


configure_paths()


def _reconfigure_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


_reconfigure_stdout()


def _emit_event(payload):
    cb = _PROGRESS_CALLBACK
    log_file = _PROGRESS_LOG_PATH
    if cb is None and not log_file:
        return
    event = dict(payload)
    event.setdefault("ts", datetime.now().strftime("%H:%M:%S"))
    if log_file:
        try:
            with _PROGRESS_LOCK:
                parent = os.path.dirname(os.path.abspath(log_file))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(log_file, "a", encoding="utf-8") as out:
                    out.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            pass
    if cb is not None:
        try:
            cb(event)
        except Exception:
            pass


_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:sig|exp|token|key|wb_key|url)=)([^&\s'\"<>]+)", re.I)
_SENSITIVE_HDR_RE = re.compile(r"((?:authorization|x-whimbox-key)\s*[:=]\s*(?:bearer\s+)?)([^\s'\",;]+)", re.I)
_SENSITIVE_USERINFO_RE = re.compile(r"((?:https?|socks5h?)://)([^/\s@]+)@", re.I)


def _sanitize_text_for_log(text):
    """Scrub signed query parameters, auth headers, proxy userinfo, and active secrets before logging/UI."""
    if text is None:
        return ""
    value = str(text)
    if not value:
        return value
    value = _SENSITIVE_QUERY_RE.sub(r"\1<redacted>", value)
    value = _SENSITIVE_HDR_RE.sub(r"\1<redacted>", value)
    value = _SENSITIVE_USERINFO_RE.sub(r"\1<redacted>@", value)
    for candidate in (_V7_SECRET_MEM, os.environ.get("WHIMBOX_V7_KEY")):
        if isinstance(candidate, str):
            stripped = candidate.strip()
            if len(stripped) >= 16 and stripped in value:
                value = value.replace(stripped, "<redacted>")
    return value


def emit_progress(stage=None, percent=None, detail=None, indeterminate=None, status=None):
    payload = {"type": "progress"}
    if stage is not None:
        payload["stage"] = _sanitize_text_for_log(stage)
    if percent is not None:
        payload["percent"] = max(0, min(100, int(percent)))
    if detail is not None:
        payload["detail"] = _sanitize_text_for_log(detail)
    if indeterminate is not None:
        payload["indeterminate"] = bool(indeterminate)
    if status is not None:
        payload["status"] = status
    _emit_event(payload)


def log(msg, level="INFO"):
    global _LOG_PATH
    clean_msg = _sanitize_text_for_log(msg)
    stamp = datetime.now().strftime("%H:%M:%S")
    if not QUIET:
        try:
            print("[%s] [%s] %s" % (stamp, level, clean_msg), flush=True)
        except OSError:
            pass
    try:
        if _LOG_PATH is None:
            os.makedirs(LOG_DIR, exist_ok=True)
            _LOG_PATH = os.path.join(LOG_DIR, "updater-%s.log" % datetime.now().strftime("%Y-%m-%d"))
        with open(_LOG_PATH, "a", encoding="utf-8") as output:
            output.write("[%s] [%s] %s\n" % (datetime.now().isoformat(timespec="seconds"), level, clean_msg))
    except OSError:
        pass  # Logging must not prevent permission checks or error reporting.
    _emit_event({"type": "log", "ts": stamp, "level": level, "msg": clean_msg})


def _is_transient_lock_error(exc):
    if isinstance(exc, PermissionError):
        return True
    winerror = getattr(exc, "winerror", None)
    return winerror in (5, 32, 33)  # Access denied / sharing violation / lock violation


def _retry_fs(func, *args, retries=3, base_delay=0.1, **kwargs):
    for attempt in range(retries + 1):
        try:
            return func(*args, **kwargs)
        except OSError as exc:
            if attempt >= retries or not _is_transient_lock_error(exc):
                raise
            time.sleep(base_delay * (attempt + 1))


def atomic_write_bytes(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".updater-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        _retry_fs(os.replace, temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def atomic_write_json(path, data):
    atomic_write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _read_json(path):
    with open(path, "r", encoding="utf-8-sig") as source:
        return json.load(source)


_TEMPLATE_TOKENS = ("{url}", "{url_encoded}", "{host}", "{path}")


def _is_url_template(value):
    return isinstance(value, str) and any(tok in value for tok in _TEMPLATE_TOKENS)


def _normalize_proxy_url(raw):
    value = (raw or "").strip()
    if not value or value.lower() in ("direct", "none"):
        return ""
    if not value.startswith("https://"):
        raise ValueError("代理地址必须以 https:// 开头：%s" % value)
    if _is_url_template(value):
        probe_val = (
            value.replace("{url}", "x")
            .replace("{url_encoded}", "x")
            .replace("{host}", "x")
            .replace("{path}", "x")
        )
        parsed = urllib.parse.urlsplit(probe_val)
        if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("加速源模板格式无效：%s" % _sanitize_text_for_log(value))
        return value
    parsed = urllib.parse.urlsplit(value)
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("代理地址格式无效（不支持内嵌凭据、查询串或锚点）：%s" % _sanitize_text_for_log(value))
    return value if value.endswith("/") else value + "/"


def normalize_net_proxy_mode(raw):
    val = str(raw or NET_PROXY_MODE_SYSTEM).strip().lower()
    if val not in VALID_NET_PROXY_MODES:
        raise ValueError("不支持的网络代理模式：%s（可选：system, manual, none）" % val)
    return val


def normalize_net_proxy_url(raw):
    """Validate and canonicalize a local/LAN client network proxy (http/https/socks5/socks5h)."""
    value = (raw or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    parsed = urllib.parse.urlsplit(value)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError("网络代理仅支持 http://、https://、socks5://、socks5h:// 协议：%s" % _sanitize_text_for_log(value))
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("网络代理地址只需填写 协议://主机:端口（例如 127.0.0.1:10809）")
    host = parsed.hostname
    if not host:
        raise ValueError("网络代理缺少有效主机地址")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("网络代理端口无效") from exc
    if not port or not (1 <= port <= 65535):
        raise ValueError("网络代理必须指定有效端口（1–65535），例如 127.0.0.1:10809")
    host_fmt = ("[%s]" % host) if ":" in host else host
    userinfo = ""
    if parsed.username is not None:
        userinfo = urllib.parse.quote(urllib.parse.unquote(parsed.username), safe="")
        if parsed.password is not None:
            userinfo += ":" + urllib.parse.quote(urllib.parse.unquote(parsed.password), safe="")
        userinfo += "@"
    return "%s://%s%s:%d" % (scheme, userinfo, host_fmt, port)


def _net_proxy_has_credentials(url):
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    return parsed.username is not None or parsed.password is not None


def format_net_proxy_display(url):
    """Format a network proxy URL for safe UI/log display (never shows username/password)."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        port = parsed.port
        host_fmt = ("[%s]" % host) if ":" in host else host
        if host and port:
            return "%s://%s:%d" % (parsed.scheme.lower(), host_fmt, port)
    except ValueError:
        pass
    return _sanitize_text_for_log(url)


def detect_system_proxy():
    """Inspect Windows/OS system proxy via urllib.request.getproxies() and return canonical URL or ''."""
    try:
        proxies = urllib.request.getproxies() or {}
    except Exception:
        return ""
    for key in ("https", "http", "all", "socks5", "socks"):
        candidate = (proxies.get(key) or "").strip()
        if candidate:
            if candidate.lower().startswith("socks://"):
                candidate = "socks5://" + candidate[8:]
            try:
                return normalize_net_proxy_url(candidate)
            except ValueError:
                return _sanitize_text_for_log(candidate)
    return ""


def _save_generic_win32_secret(raw_value, target, comment="Whimbox Updater Secret"):
    if os.name != "nt":
        raise RuntimeError("Windows 凭据管理器仅支持 Windows 系统。")
    from ctypes import wintypes
    CREDENTIALW = _win32_credential_struct()
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    blob_bytes = raw_value.encode("utf-8")
    blob_buf = (ctypes.c_ubyte * len(blob_bytes))(*blob_bytes)
    cred = CREDENTIALW()
    cred.Flags = 0
    cred.Type = 1
    cred.TargetName = target
    cred.Comment = comment
    cred.CredentialBlobSize = len(blob_bytes)
    cred.CredentialBlob = ctypes.cast(blob_buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = 2
    cred.UserName = "whimbox-updater"
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(ctypes.get_last_error(), "写入 Windows 凭据管理器失败")
    return True


def _load_stored_net_proxy_auth_url():
    if _NET_PROXY_AUTH_MEM:
        return _NET_PROXY_AUTH_MEM
    try:
        return _read_win32_v7_secret(NET_PROXY_CREDENTIAL_TARGET)
    except OSError:
        return ""


def has_stored_net_proxy_auth(display_url=""):
    stored = _load_stored_net_proxy_auth_url()
    if not stored or not _net_proxy_has_credentials(stored):
        return False
    if display_url:
        return format_net_proxy_display(stored) == format_net_proxy_display(display_url)
    return True


def active_net_proxy_url(bypass_proxy=False):
    """Return active client network proxy URL for current settings, or '' for direct NIC."""
    if bypass_proxy or _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        return ""
    if _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        if _NET_PROXY_URL and not _net_proxy_has_credentials(_NET_PROXY_URL):
            stored_auth = _load_stored_net_proxy_auth_url()
            if stored_auth and format_net_proxy_display(stored_auth) == format_net_proxy_display(_NET_PROXY_URL):
                return stored_auth
        return _NET_PROXY_URL
    return detect_system_proxy()


def describe_net_proxy_status():
    """Human-readable sanitized summary of the active network proxy mode."""
    if _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        return "不使用代理（直连本机网卡）"
    if _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        disp = format_net_proxy_display(_NET_PROXY_URL)
        if not disp:
            return "手动指定代理（未填写地址，暂直连网卡）"
        has_auth = _net_proxy_has_credentials(_NET_PROXY_URL) or has_stored_net_proxy_auth(disp)
        return "手动代理 %s%s" % (disp, "（已启用认证）" if has_auth else "")
    sp = detect_system_proxy()
    if sp:
        return "跟随系统代理（%s；国内公共镜像自动直连网卡）" % format_net_proxy_display(sp)
    return "跟随系统代理（未检测到系统代理，直连网卡）"


def _recv_exact(sock, count):
    chunks = []
    remaining = count
    while remaining > 0:
        data = sock.recv(remaining)
        if not data:
            raise OSError("SOCKS5 代理连接提前关闭")
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks)


def _socks5_connect(proxy_url, target_host, target_port, timeout=20):
    """Establish a TCP tunnel via a SOCKS5/SOCKS5H proxy using pure Python stdlib (RFC 1928/1929)."""
    parsed = urllib.parse.urlsplit(proxy_url)
    proxy_host = parsed.hostname
    proxy_port = parsed.port
    username = urllib.parse.unquote(parsed.username) if parsed.username is not None else None
    password = urllib.parse.unquote(parsed.password) if parsed.password is not None else ""

    sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        if username is not None:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2)
        if ver != 5:
            raise OSError("无效的 SOCKS5 响应版本：%d" % ver)
        if method == 0xFF:
            raise OSError("SOCKS5 代理拒绝了可用的认证方式")
        if method == 0x02:
            if username is None:
                raise OSError("SOCKS5 代理需要用户名和密码认证")
            ub = username.encode("utf-8")
            pb = password.encode("utf-8")
            if len(ub) > 255 or len(pb) > 255:
                raise ValueError("SOCKS5 代理用户名或密码过长")
            sock.sendall(bytes([1, len(ub)]) + ub + bytes([len(pb)]) + pb)
            auth_ver, auth_status = _recv_exact(sock, 2)
            if auth_ver != 1 or auth_status != 0:
                raise OSError("SOCKS5 代理用户名或密码认证失败")
        elif method != 0x00:
            raise OSError("不支持的 SOCKS5 认证方式：%d" % method)

        # Build CONNECT request (ATYP=1 IPv4, ATYP=4 IPv6, ATYP=3 remote domain resolution).
        addr_part = None
        for family, atyp in ((socket.AF_INET, 1), (socket.AF_INET6, 4)):
            try:
                addr_part = bytes([atyp]) + socket.inet_pton(family, target_host)
                break
            except OSError:
                continue
        if addr_part is None:
            host_bytes = target_host.encode("idna")
            if len(host_bytes) > 255:
                raise ValueError("目标主机名过长")
            addr_part = bytes([3, len(host_bytes)]) + host_bytes
        sock.sendall(b"\x05\x01\x00" + addr_part + struct.pack("!H", int(target_port)))

        rep_ver, rep_code, _rsv, rep_atyp = _recv_exact(sock, 4)
        if rep_ver != 5:
            raise OSError("无效的 SOCKS5 连接响应版本")
        if rep_code != 0:
            raise OSError("SOCKS5 代理连接目标失败（错误码 %d）" % rep_code)
        if rep_atyp == 1:
            _recv_exact(sock, 6)
        elif rep_atyp == 4:
            _recv_exact(sock, 18)
        elif rep_atyp == 3:
            alen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, alen + 2)
        else:
            raise OSError("未知的 SOCKS5 返回地址类型：%d" % rep_atyp)
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def _build_socks5_opener(proxy_url):
    class _Socks5HTTPConn(http.client.HTTPConnection):
        def connect(self):
            self.sock = _socks5_connect(proxy_url, self.host, self.port, timeout=self.timeout)

    class _Socks5HTTPSConn(http.client.HTTPSConnection):
        def connect(self):
            raw = _socks5_connect(proxy_url, self.host, self.port, timeout=self.timeout)
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

    class _Socks5HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(_Socks5HTTPConn, req)

    class _Socks5HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_Socks5HTTPSConn, req, context=self._context)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _Socks5HTTPHandler(), _Socks5HTTPSHandler())


def _build_manual_http_proxy_opener(proxy_url):
    """Build an HTTP/HTTPS proxy opener that honors manual proxy even when OS ProxyOverride is set."""
    parsed = urllib.parse.urlsplit(proxy_url)
    proxy_type = parsed.scheme.lower()
    host = parsed.hostname
    port = parsed.port
    hostport = ("[%s]:%d" % (host, port)) if ":" in host else ("%s:%d" % (host, port))
    auth_header = None
    if parsed.username is not None:
        user_pass = "%s:%s" % (
            urllib.parse.unquote(parsed.username),
            urllib.parse.unquote(parsed.password or ""),
        )
        auth_header = "Basic " + base64.b64encode(user_pass.encode("utf-8")).decode("ascii")

    class _ManualProxyHandler(urllib.request.ProxyHandler):
        def proxy_open(self, req, proxy, type):
            orig_type = req.type
            if auth_header:
                req.add_header("Proxy-authorization", auth_header)
            req.set_proxy(hostport, proxy_type)
            if orig_type == proxy_type or orig_type == "https":
                return None
            return self.parent.open(req, timeout=req.timeout)

    return urllib.request.build_opener(_ManualProxyHandler({"http": proxy_url, "https": proxy_url}))


def _urlopen(request, timeout=20, bypass_proxy=False):
    """Unified urlopen honoring system / manual (HTTP/HTTPS/SOCKS5) / no-proxy settings."""
    # Preserve full compatibility with unit tests that patch urllib.request.urlopen directly.
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(request, timeout=timeout)

    if bypass_proxy or _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)

    if _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        proxy_url = active_net_proxy_url(bypass_proxy=False)
        if not proxy_url:
            return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)
        scheme = urllib.parse.urlsplit(proxy_url).scheme.lower()
        if scheme in ("socks5", "socks5h"):
            return _build_socks5_opener(proxy_url).open(request, timeout=timeout)
        return _build_manual_http_proxy_opener(proxy_url).open(request, timeout=timeout)

    # System mode: support SOCKS5 system proxy if OS configured one; otherwise use standard urllib.
    sys_proxy = detect_system_proxy()
    req_host = (urllib.parse.urlsplit(request.full_url).hostname or "").lower()
    if (sys_proxy
            and urllib.parse.urlsplit(sys_proxy).scheme.lower() in ("socks5", "socks5h")
            and req_host not in ("127.0.0.1", "localhost", "::1")
            and not urllib.request.proxy_bypass(req_host)):
        return _build_socks5_opener(sys_proxy).open(request, timeout=timeout)
    return _ORIG_URLOPEN(request, timeout=timeout)


def _should_bypass_proxy_for_channel(channel):
    """Bypass system proxy automatically for domestic public mirrors so overseas proxies don't cause 429/detours."""
    if _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        return True
    if _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        return False
    # System proxy mode: domestic public mirrors connect directly via local NIC to avoid proxy detour & 429.
    return channel.kind == "public"


def _should_bypass_proxy_for_prefix(prefix):
    if _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        return True
    if _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        return False
    return bool(prefix) and prefix in PROXIES


def _normalize_prefix_list(raw, include_direct=False):
    if raw is None:
        return []
    entries = raw if isinstance(raw, (list, tuple)) else str(raw).split(",")
    result = []
    for entry in entries:
        for part in str(entry).split(","):
            stripped = part.strip()
            if not stripped:
                continue
            norm = _normalize_proxy_url(stripped)
            if norm:
                result.append(norm)
            elif include_direct:
                result.append("")
    result = list(dict.fromkeys(result))
    if include_direct and "" not in result:
        result.append("")
    return result


def normalize_v7_origin(raw):
    """Validate and canonicalize a private EdgeOne V7 HTTPS custom origin."""
    value = (raw or "").strip().rstrip("/")
    if not value:
        raise ValueError("EdgeOne V7 加速域名不能为空")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme.lower() != "https":
        raise ValueError("EdgeOne V7 加速地址必须使用 HTTPS 协议")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("EdgeOne V7 加速地址不能包含凭据、查询参数或锚点")
    if parsed.path not in ("", "/"):
        raise ValueError("EdgeOne V7 加速地址只填写域名本身（例如 https://gh.example.com），不要带路径")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("EdgeOne V7 加速地址缺少有效域名")
    if host == "edgeone.dev" or host.endswith(".edgeone.dev"):
        raise ValueError("EdgeOne V7 拒绝默认预览域名 (*.edgeone.dev)，请绑定自己的自定义 HTTPS 子域名")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("EdgeOne V7 端口无效") from exc
    if port and port != 443:
        return "https://%s:%d" % (host, port)
    return "https://%s" % host


def validate_v7_secret(secret):
    value = (secret or "").strip()
    if not re.fullmatch(r"[a-f0-9]{32,64}", value, re.I):
        raise ValueError("WB_KEY 须为 32 至 64 位十六进制字符")
    return value


def _win32_credential_struct():
    from ctypes import wintypes

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    return CREDENTIALW


def save_v7_secret(secret, target=V7_CREDENTIAL_TARGET):
    """Store WB_KEY securely in Windows Credential Manager (DPAPI-protected, never in settings.json)."""
    cleaned = validate_v7_secret(secret)
    if os.name != "nt":
        raise RuntimeError("持久化密钥存储仅支持 Windows 凭据管理器；非 Windows 请使用环境变量 WHIMBOX_V7_KEY。")
    from ctypes import wintypes
    CREDENTIALW = _win32_credential_struct()
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    blob_bytes = cleaned.encode("utf-8")
    blob_buf = (ctypes.c_ubyte * len(blob_bytes))(*blob_bytes)
    cred = CREDENTIALW()
    cred.Flags = 0
    cred.Type = 1  # CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.Comment = "Whimbox Updater EdgeOne V7 WB_KEY"
    cred.CredentialBlobSize = len(blob_bytes)
    cred.CredentialBlob = ctypes.cast(blob_buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE (current Windows user profile, survives UAC)
    cred.UserName = "whimbox-updater"
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(ctypes.get_last_error(), "写入 Windows 凭据管理器失败")
    return True


def _read_win32_v7_secret(target=V7_CREDENTIAL_TARGET):
    if os.name != "nt":
        return ""
    from ctypes import wintypes
    CREDENTIALW = _win32_credential_struct()
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    pcred = ctypes.POINTER(CREDENTIALW)()
    if not advapi.CredReadW(target, 1, 0, ctypes.byref(pcred)):
        return ""
    try:
        size = int(pcred.contents.CredentialBlobSize)
        if size <= 0 or not pcred.contents.CredentialBlob:
            return ""
        raw = bytes(ctypes.string_at(pcred.contents.CredentialBlob, size))
        return raw.decode("utf-8", errors="ignore").strip()
    finally:
        advapi.CredFree(pcred)


def delete_v7_secret(target=V7_CREDENTIAL_TARGET):
    if os.name != "nt":
        return False
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredDeleteW.restype = wintypes.BOOL
    return bool(advapi.CredDeleteW(target, 1, 0))


def load_v7_secret(target=V7_CREDENTIAL_TARGET):
    """Load WB_KEY from in-memory override, WHIMBOX_V7_KEY env var, or Windows Credential Manager."""
    if _V7_SECRET_MEM is not None:
        return str(_V7_SECRET_MEM).strip()
    env_key = (os.environ.get("WHIMBOX_V7_KEY") or "").strip()
    if env_key:
        return env_key
    try:
        return _read_win32_v7_secret(target)
    except OSError:
        return ""


def has_stored_v7_secret(target=V7_CREDENTIAL_TARGET):
    """Return (exists, source_description) without exposing secret content."""
    if _V7_SECRET_MEM:
        return True, "内存会话"
    if (os.environ.get("WHIMBOX_V7_KEY") or "").strip():
        return True, "环境变量 (WHIMBOX_V7_KEY)"
    try:
        if _read_win32_v7_secret(target):
            return True, "Windows 凭据管理器"
    except OSError:
        pass
    return False, "未配置"


def _canonicalize_github_artifact_url(raw_url):
    """Canonicalize raw_url to match WHATWG new URL(raw).href semantics used by wb7."""
    if not isinstance(raw_url, str) or len(raw_url) > 1800 or re.search(r"[\s\\?#]", raw_url):
        return None
    parsed = urllib.parse.urlsplit(raw_url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if host not in ("github.com", "raw.githubusercontent.com"):
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port not in (None, 443):
        return None
    # Percent-encode non-ASCII while keeping valid %XX escapes and standard URL path characters intact.
    path_chars = []
    idx = 0
    path = parsed.path
    while idx < len(path):
        ch = path[idx]
        if ch == "%" and idx + 2 < len(path) and re.fullmatch(r"[0-9a-fA-F]{2}", path[idx + 1:idx + 3]):
            path_chars.append(path[idx:idx + 3])
            idx += 3
        elif 0x21 <= ord(ch) <= 0x7E and ch not in '<>"`{}^\\?#':
            path_chars.append(ch)
            idx += 1
        else:
            path_chars.append(urllib.parse.quote(ch, safe=""))
            idx += 1
    canonical_path = "".join(path_chars)
    canonical = "https://%s%s" % (host, canonical_path)
    if len(canonical) > 1800 or re.search(r"[\s\\?#]", canonical):
        return None
    return canonical


def parse_v7_artifact(raw_url, extra_repos=None):
    """Mirror wb7/edge-functions/d/[[default]].js artifact() validation rules."""
    canonical = _canonicalize_github_artifact_url(raw_url)
    if not canonical:
        return None
    parsed = urllib.parse.urlsplit(canonical)
    raw_segments = parsed.path.lstrip("/").split("/")
    if len(raw_segments) < 3:
        return None
    try:
        decoded = [urllib.parse.unquote(seg, errors="strict") for seg in raw_segments]
    except UnicodeDecodeError:
        return None
    owner, repo = decoded[0], decoded[1]
    rest = decoded[2:]
    repo_id = ("%s/%s" % (owner, repo)).lower()
    allowed_repos = set(V7_DEFAULT_REPOS)
    if extra_repos:
        for item in extra_repos:
            cleaned = str(item or "").strip().lower()
            if cleaned:
                allowed_repos.add(cleaned)
    if repo_id not in allowed_repos:
        return None
    if not (re.fullmatch(r"[\w.-]{1,100}", owner) and re.fullmatch(r"[\w.-]{1,100}", repo)):
        return None
    if not rest or any(
        (not seg) or seg in (".", "..") or re.search(r"[\x00-\x1f\x7f\\/%?#]", seg)
        for seg in rest
    ):
        return None
    host = (parsed.hostname or "").lower()
    if host == "raw.githubusercontent.com" and len(rest) >= 2:
        kind = "raw"
    elif host == "github.com" and len(rest) == 4 and rest[0] == "releases" and rest[1] == "download":
        kind = "release"
    elif host == "github.com" and rest[0] == "archive" and len(rest) >= 2 and re.search(r"\.(?:zip|tar\.gz)$", rest[-1], re.I):
        kind = "archive"
    else:
        return None
    filename = re.sub(r'[<>:"|*\u202a-\u202e\u2066-\u2069]', "_", rest[-1])
    filename = re.sub(r"[. ]+$", "", filename)
    if not filename or len(filename.encode("utf-8")) > 210:
        return None
    return {"dest": canonical, "kind": kind, "filename": filename}


def sign_v7_url(origin, raw_url, secret, ttl_seconds=V7_DEFAULT_TTL_SECONDS, now_ts=None, extra_repos=None):
    """Build a wb7 short-lived HMAC-SHA256 signed download URL compatible with wb7/edge-functions/d/[[default]].js."""
    norm_origin = normalize_v7_origin(origin)
    clean_secret = validate_v7_secret(secret)
    info = parse_v7_artifact(raw_url, extra_repos=extra_repos)
    if not info:
        raise ValueError("该链接不受 EdgeOne V7 协议支持")
    ttl = max(60, min(86400, int(ttl_seconds)))
    base_now = int(now_ts if now_ts is not None else time.time())
    exp = str(base_now + ttl)
    if not re.fullmatch(r"\d{10}", exp):
        raise ValueError("签名到期时间戳无效")
    # wb7 signs with the UTF-8 bytes of the hex secret string itself (not hex-decoded).
    message = "\n".join(("wb7", norm_origin, exp, info["dest"])).encode("utf-8")
    sig = hmac.new(clean_secret.encode("utf-8"), message, hashlib.sha256).hexdigest().lower()
    encoded_filename = urllib.parse.quote(info["filename"], safe="-_.!~*'()")
    query = urllib.parse.urlencode({"url": info["dest"], "exp": exp, "sig": sig})
    return "%s/d/%s?%s" % (norm_origin, encoded_filename, query)


def normalize_source_mode(raw):
    val = str(raw or SOURCE_MODE_AUTO).strip().lower()
    if val not in VALID_SOURCE_MODES:
        raise ValueError("不支持的下载通道模式：%s（可选：%s）" % (val, ", ".join(VALID_SOURCE_MODES)))
    return val


def normalize_concurrency(raw):
    if raw is None or str(raw).strip() == "":
        return CONCURRENCY_AUTO
    text = str(raw).strip().lower()
    if text == "auto":
        return CONCURRENCY_AUTO
    try:
        num = int(text)
    except ValueError as exc:
        raise ValueError("并发段数无效：%s（可选：auto, 1, 2, 4, 8）" % raw) from exc
    if num not in VALID_CONCURRENCIES:
        raise ValueError("并发段数不支持：%d（可选：auto, 1, 2, 4, 8）" % num)
    return num


def normalize_custom_type(raw):
    val = str(raw or CUSTOM_TYPE_PREFIX).strip().lower()
    if val not in VALID_CUSTOM_TYPES:
        raise ValueError("不支持的自定义加速类型：%s（可选：prefix, edgeone_v7）" % val)
    return val


def load_download_config(settings_path=None):
    """Read persisted non-secret download preferences from settings.json (safe defaults if absent)."""
    data = load_user_settings(settings_path)
    try:
        mode = normalize_source_mode(data.get("download_mode", SOURCE_MODE_AUTO))
    except ValueError:
        mode = SOURCE_MODE_AUTO
    try:
        concurrency = normalize_concurrency(data.get("download_concurrency", CONCURRENCY_AUTO))
    except ValueError:
        concurrency = CONCURRENCY_AUTO
    try:
        custom_type = normalize_custom_type(data.get("custom_type", CUSTOM_TYPE_PREFIX))
    except ValueError:
        custom_type = CUSTOM_TYPE_PREFIX
    try:
        net_proxy_mode = normalize_net_proxy_mode(data.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM))
    except ValueError:
        net_proxy_mode = NET_PROXY_MODE_SYSTEM
    try:
        net_proxy_url = normalize_net_proxy_url(data.get("net_proxy_url", ""))
    except ValueError:
        net_proxy_url = ""
    custom_endpoint = str(data.get("custom_endpoint") or "").strip()
    fallback = data.get("fallback_on_failure")
    fallback_on_failure = True if fallback is None else bool(fallback)
    return {
        "download_mode": mode,
        "download_concurrency": concurrency,
        "fallback_on_failure": fallback_on_failure,
        "custom_type": custom_type,
        "custom_endpoint": custom_endpoint,
        "net_proxy_mode": net_proxy_mode,
        "net_proxy_url": net_proxy_url,
    }


def save_download_config(config, settings_path=None, replace_proxy_auth=False):
    """Persist validated non-secret download preferences (secrets/auth passwords are NEVER written plaintext)."""
    global _NET_PROXY_AUTH_MEM
    mode = normalize_source_mode(config.get("download_mode", SOURCE_MODE_AUTO))
    concurrency = normalize_concurrency(config.get("download_concurrency", CONCURRENCY_AUTO))
    custom_type = normalize_custom_type(config.get("custom_type", CUSTOM_TYPE_PREFIX))
    net_proxy_mode = normalize_net_proxy_mode(config.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM))
    net_proxy_url = normalize_net_proxy_url(config.get("net_proxy_url", ""))
    if net_proxy_url and _net_proxy_has_credentials(net_proxy_url):
        _NET_PROXY_AUTH_MEM = net_proxy_url
        if os.name == "nt":
            _save_generic_win32_secret(net_proxy_url, NET_PROXY_CREDENTIAL_TARGET, "Whimbox Updater Manual Net Proxy")
        persisted_proxy_url = format_net_proxy_display(net_proxy_url)
    else:
        persisted_proxy_url = net_proxy_url
        should_clear = (not net_proxy_url) or bool(replace_proxy_auth)
        if not should_clear:
            stored = _load_stored_net_proxy_auth_url()
            if stored and format_net_proxy_display(stored) != format_net_proxy_display(net_proxy_url):
                should_clear = True
        if should_clear:
            _NET_PROXY_AUTH_MEM = None
            if os.name == "nt":
                delete_v7_secret(NET_PROXY_CREDENTIAL_TARGET)
    endpoint = str(config.get("custom_endpoint") or "").strip()
    if endpoint:
        if custom_type == CUSTOM_TYPE_EDGEONE_V7:
            endpoint = normalize_v7_origin(endpoint)
        else:
            endpoint = ",".join(_normalize_prefix_list(endpoint, include_direct=False))
    payload = {
        "download_mode": mode,
        "download_concurrency": concurrency,
        "fallback_on_failure": bool(config.get("fallback_on_failure", True)),
        "custom_type": custom_type,
        "custom_endpoint": endpoint,
        "net_proxy_mode": net_proxy_mode,
        "net_proxy_url": persisted_proxy_url,
    }
    save_user_settings(payload, settings_path=settings_path)
    return dict(payload)


def apply_download_config(config):
    global _SOURCE_MODE, _DIRECT_ONLY, _DOWNLOAD_CONCURRENCY, _FALLBACK_ON_FAILURE
    global _CUSTOM_TYPE, _CUSTOM_ENDPOINT, _NET_PROXY_MODE, _NET_PROXY_URL
    mode = normalize_source_mode(config.get("download_mode", SOURCE_MODE_AUTO))
    _SOURCE_MODE = mode
    _DIRECT_ONLY = (mode == SOURCE_MODE_DIRECT)
    _DOWNLOAD_CONCURRENCY = normalize_concurrency(config.get("download_concurrency", CONCURRENCY_AUTO))
    _FALLBACK_ON_FAILURE = bool(config.get("fallback_on_failure", True))
    _CUSTOM_TYPE = normalize_custom_type(config.get("custom_type", CUSTOM_TYPE_PREFIX))
    _CUSTOM_ENDPOINT = str(config.get("custom_endpoint") or "").strip()
    _NET_PROXY_MODE = normalize_net_proxy_mode(config.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM))
    _NET_PROXY_URL = normalize_net_proxy_url(config.get("net_proxy_url", ""))


def reset_download_runtime_state():
    global _DIRECT_ONLY, _CUSTOM_PROXIES, _SOURCE_MODE, _DOWNLOAD_CONCURRENCY
    global _FALLBACK_ON_FAILURE, _CUSTOM_TYPE, _CUSTOM_ENDPOINT, _V7_SECRET_MEM
    global _NET_PROXY_MODE, _NET_PROXY_URL, _NET_PROXY_AUTH_MEM
    _DIRECT_ONLY = False
    _CUSTOM_PROXIES = None
    _SOURCE_MODE = SOURCE_MODE_AUTO
    _DOWNLOAD_CONCURRENCY = CONCURRENCY_AUTO
    _FALLBACK_ON_FAILURE = True
    _CUSTOM_TYPE = CUSTOM_TYPE_PREFIX
    _CUSTOM_ENDPOINT = ""
    _NET_PROXY_MODE = NET_PROXY_MODE_SYSTEM
    _NET_PROXY_URL = ""
    _NET_PROXY_AUTH_MEM = None
    _V7_SECRET_MEM = None
    _FAILED_PROXIES.clear()
    _FAILED_CHANNELS.clear()


def effective_source_mode():
    if _DIRECT_ONLY:
        return SOURCE_MODE_DIRECT
    if _SOURCE_MODE in VALID_SOURCE_MODES:
        return _SOURCE_MODE
    return SOURCE_MODE_AUTO


def resolve_effective_concurrency(expected_size=None):
    """Determine segment count for a download based on user setting and file size."""
    if expected_size is not None and expected_size < MULTIPART_MIN_BYTES:
        return 1
    if _DOWNLOAD_CONCURRENCY == CONCURRENCY_AUTO:
        return DEFAULT_MULTIPART_CONCURRENCY
    return max(1, int(_DOWNLOAD_CONCURRENCY))


class DownloadChannel:
    """Transport-only channel for downloading public GitHub artifacts (never a trust root)."""

    def __init__(self, channel_id, kind, label, prefix="", v7_origin=""):
        self.channel_id = channel_id
        self.kind = kind  # direct | public | custom_prefix | custom_v7
        self.label = label
        self.prefix = prefix
        self.v7_origin = v7_origin

    def supports_url(self, raw_url):
        if self.kind == "custom_v7":
            return parse_v7_artifact(raw_url) is not None
        return isinstance(raw_url, str) and raw_url.startswith("https://")

    def build_request_url(self, raw_url, ttl_seconds=V7_DEFAULT_TTL_SECONDS):
        if self.kind == "custom_v7":
            secret = load_v7_secret()
            if not secret:
                raise RuntimeError("未找到自建 EdgeOne V7 密钥（WB_KEY），请在加速设置中配置或设置 WHIMBOX_V7_KEY。")
            return sign_v7_url(self.v7_origin, raw_url, secret, ttl_seconds=ttl_seconds)
        if _is_url_template(self.prefix):
            parsed = urllib.parse.urlsplit(raw_url)
            host_part = parsed.hostname or ""
            path_part = parsed.path.lstrip("/")
            if parsed.query:
                path_part += "?" + parsed.query
            return (
                self.prefix
                .replace("{url_encoded}", urllib.parse.quote(raw_url, safe=""))
                .replace("{url}", raw_url)
                .replace("{host}", host_part)
                .replace("{path}", path_part)
            )
        return self.prefix + raw_url


def _channel_for_prefix(prefix, kind=None):
    if not prefix:
        return DownloadChannel("direct", "direct", "GitHub 直连", prefix="")
    host = (urllib.parse.urlsplit(prefix).hostname or prefix).lower()
    if kind is None:
        kind = "public" if prefix in PROXIES else "custom_prefix"
    label = ("公共加速源 (%s)" if kind == "public" else "自定义代理 (%s)") % host
    return DownloadChannel("%s:%s" % (kind, prefix), kind, label, prefix=prefix)


def _configured_custom_channels(raw_url=None):
    channels = []
    if _CUSTOM_TYPE == CUSTOM_TYPE_EDGEONE_V7:
        endpoint = (_CUSTOM_ENDPOINT or os.environ.get("WHIMBOX_V7_ENDPOINT") or "").strip()
        if endpoint:
            try:
                norm_origin = normalize_v7_origin(endpoint)
                if load_v7_secret():
                    host = (urllib.parse.urlsplit(norm_origin).hostname or norm_origin).lower()
                    ch = DownloadChannel(
                        "custom_v7:" + norm_origin,
                        "custom_v7",
                        "自建 EdgeOne V7 (%s)" % host,
                        v7_origin=norm_origin,
                    )
                    if raw_url is None or ch.supports_url(raw_url):
                        channels.append(ch)
            except ValueError:
                pass
    elif _CUSTOM_TYPE == CUSTOM_TYPE_PREFIX and _CUSTOM_ENDPOINT:
        try:
            for pref in _normalize_prefix_list(_CUSTOM_ENDPOINT, include_direct=False):
                channels.append(_channel_for_prefix(pref, kind="custom_prefix"))
        except ValueError:
            pass
    return channels


def _is_channel_failed(channel):
    if channel.channel_id in _FAILED_CHANNELS:
        return True
    if channel.prefix and channel.prefix in _FAILED_PROXIES:
        return True
    return False


def _mark_channel_failed(channel, exc):
    if channel.kind == "direct":
        return
    if _is_transport_failure(exc):
        _FAILED_CHANNELS.add(channel.channel_id)
        if channel.prefix:
            _FAILED_PROXIES.add(channel.prefix)


def build_download_channels(raw_url, include_failed_fallback=True):
    """Build ordered transport channels for raw_url according to active mode and fallback policy."""
    mode = effective_source_mode()
    if mode == SOURCE_MODE_DIRECT:
        return [_channel_for_prefix("", kind="direct")]

    # Explicit legacy --proxy list or unit-test _CUSTOM_PROXIES injection preserves exact order.
    if _CUSTOM_PROXIES is not None:
        channels = [_channel_for_prefix(p, kind=("direct" if not p else "custom_prefix")) for p in _CUSTOM_PROXIES]
        active = [ch for ch in channels if not _is_channel_failed(ch)]
        return active or (channels if include_failed_fallback else [])

    # Respect WHIMBOX_PROXIES env override when mode is default auto and no explicit custom endpoint overrides it.
    env_value = os.environ.get("WHIMBOX_PROXIES")
    if env_value is not None and mode == SOURCE_MODE_AUTO and not _CUSTOM_ENDPOINT:
        stripped = env_value.strip()
        if stripped.lower() in ("direct", "none"):
            return [_channel_for_prefix("", kind="direct")]
        if stripped:
            items = _normalize_prefix_list(stripped, include_direct=True)
            channels = [_channel_for_prefix(p, kind=("direct" if not p else "custom_prefix")) for p in items]
            active = [ch for ch in channels if not _is_channel_failed(ch)]
            return active or (channels if include_failed_fallback else [])

    public_channels = [_channel_for_prefix(p, kind="public") for p in PROXIES if p]
    direct_channel = _channel_for_prefix("", kind="direct")
    custom_channels = _configured_custom_channels(raw_url=raw_url)

    ordered = []
    if mode == SOURCE_MODE_PUBLIC:
        ordered.extend(public_channels)
        if _FALLBACK_ON_FAILURE:
            ordered.append(direct_channel)
    elif mode == SOURCE_MODE_CUSTOM:
        ordered.extend(custom_channels)
        if _FALLBACK_ON_FAILURE:
            ordered.append(direct_channel)
            ordered.extend(public_channels)
    else:  # SOURCE_MODE_AUTO
        ordered.extend(custom_channels)
        ordered.extend(public_channels)
        ordered.append(direct_channel)

    # Deduplicate by channel_id while preserving order.
    dedup = []
    seen = set()
    for ch in ordered:
        if ch.channel_id not in seen and ch.supports_url(raw_url):
            seen.add(ch.channel_id)
            dedup.append(ch)
    if not dedup:
        if mode == SOURCE_MODE_CUSTOM and not _FALLBACK_ON_FAILURE:
            return []
        dedup.append(direct_channel)
    active = [ch for ch in dedup if not _is_channel_failed(ch)]
    return active or (dedup if include_failed_fallback else [])


def get_proxies():
    """Return metadata-compatible HTTPS prefix proxies (never includes V7 signed or template endpoints)."""
    if effective_source_mode() == SOURCE_MODE_DIRECT:
        return [""]
    if _CUSTOM_PROXIES is not None:
        filtered = [p for p in _CUSTOM_PROXIES if not _is_url_template(p)]
        return filtered or [""]
    env_value = os.environ.get("WHIMBOX_PROXIES")
    if env_value is not None:
        stripped = env_value.strip()
        if stripped.lower() in ("direct", "none"):
            return [""]
        if stripped:
            filtered = [p for p in _normalize_prefix_list(stripped, include_direct=True) if not _is_url_template(p)]
            return filtered or [""]
    if _CUSTOM_TYPE == CUSTOM_TYPE_PREFIX and _CUSTOM_ENDPOINT:
        try:
            custom_list = [
                p for p in _normalize_prefix_list(_CUSTOM_ENDPOINT, include_direct=False)
                if not _is_url_template(p)
            ]
            if custom_list:
                combined = list(dict.fromkeys([*custom_list, *PROXIES]))
                if "" not in combined:
                    combined.append("")
                return combined
        except ValueError:
            pass
    return list(PROXIES)


def _is_transport_failure(exc):
    """Return True for connection/timeout/5xx failures; False for 4xx endpoint restrictions."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500
    return isinstance(exc, (TimeoutError, urllib.error.URLError, ConnectionError, OSError))


def _mark_proxy_failed(prefix, exc):
    if prefix and _is_transport_failure(exc):
        _FAILED_PROXIES.add(prefix)


def _active_proxies(include_direct=True):
    proxies = get_proxies()
    if not include_direct:
        proxies = [prefix for prefix in proxies if prefix]
    active = [prefix for prefix in proxies if not prefix or prefix not in _FAILED_PROXIES]
    return active or proxies


def _proxy_host_group(prefix):
    host = (urllib.parse.urlparse(prefix).hostname or "").lower()
    parts = [part for part in host.split(".") if part]
    if len(parts) >= 2 and not all(part.isdigit() for part in parts):
        return parts[-2]
    return host


def _github_token():
    return (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()


def _is_official_github_api(url):
    return isinstance(url, str) and url.startswith("https://api.github.com/")


class UpdateLock:
    """OS-managed lock: released on exit/crash; covers manual and scheduled runs."""
    def __init__(self, lock_path):
        self.path = os.path.abspath(lock_path)
        self.file = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.file = open(self.path, "a+b")
        try:
            self.file.seek(0, os.SEEK_END)
            if self.file.tell() == 0:
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            self.file = None
            raise RuntimeError("另一个更新器正在运行，请等待其结束。") from exc
        return self

    def release(self):
        if self.file is not None:
            try:
                self.file.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
            finally:
                self.file.close()
                self.file = None

    def __exit__(self, *args):
        self.release()


def env_for_pip():
    """Build an isolated environment matching Whimbox's embedded Python setup."""
    environment = os.environ.copy()
    for var in ("PYTHONPATH", "_MEIPASS", "_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY"):
        environment.pop(var, None)
    if _NET_PROXY_MODE == NET_PROXY_MODE_NONE:
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            environment.pop(var, None)
        environment["NO_PROXY"] = "*"
        environment["no_proxy"] = "*"
    elif _NET_PROXY_MODE == NET_PROXY_MODE_MANUAL:
        proxy_url = active_net_proxy_url(bypass_proxy=False)
        if proxy_url and urllib.parse.urlsplit(proxy_url).scheme.lower() in ("http", "https"):
            environment["HTTP_PROXY"] = proxy_url
            environment["HTTPS_PROXY"] = proxy_url
            environment["http_proxy"] = proxy_url
            environment["https_proxy"] = proxy_url
    python_dir = os.path.dirname(os.path.abspath(PY_EXE))
    scripts_dir = os.path.join(python_dir, "Scripts")
    existing_path = environment.get("PATH", "")
    path_parts = [python_dir, scripts_dir]
    if existing_path:
        path_parts.append(existing_path)
    environment["PATH"] = os.pathsep.join(path_parts)
    environment["PYTHONHOME"] = python_dir
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def _env_for_frontend():
    """Clean environment for official NSIS frontend installer (strip PyInstaller/Python vars)."""
    environment = os.environ.copy()
    for var in ("PYTHONPATH", "PYTHONHOME", "_MEIPASS", "_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY"):
        environment.pop(var, None)
    return environment


def _subprocess_window_kwargs():
    if os.name == "nt" and _SUPPRESS_SUBPROCESS_WINDOW:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def run_cmd(args, timeout=300, cwd=None):
    log("$ " + subprocess.list2cmdline([str(arg) for arg in args]))
    popen_kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "env": env_for_pip(),
        "cwd": cwd,
        **_subprocess_window_kwargs(),
    }
    try:
        proc = subprocess.Popen(args, **popen_kwargs)
    except OSError as exc:
        return False, str(exc)

    collected = []
    interesting_prefixes = (
        "Collecting ", "Downloading ", "Installing collected packages",
        "Successfully installed", "Requirement already satisfied", "ERROR:", "WARNING:",
    )
    last_detail_time = [0.0]

    def _reader():
        try:
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\r\n")
                if not line.strip():
                    continue
                collected.append(line)
                stripped = line.strip()
                now = time.monotonic()
                if stripped.startswith(interesting_prefixes):
                    log("  | " + stripped[:180], "CMD")
                    if now - last_detail_time[0] >= 0.25:
                        emit_progress(detail=stripped[:120], indeterminate=True)
                        last_detail_time[0] = now
                elif (_PROGRESS_CALLBACK is not None or _PROGRESS_LOG_PATH) and now - last_detail_time[0] >= 1.0:
                    emit_progress(detail=stripped[:120], indeterminate=True)
                    last_detail_time[0] = now
        except (OSError, ValueError):
            pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        reader_thread.join(timeout=3.0)
        return False, "命令执行超时"
    reader_thread.join(timeout=5.0)
    output = "\n".join(collected).strip()
    if returncode != 0:
        for line in collected[-25:]:
            if not line.strip().startswith(interesting_prefixes):
                log("  | " + line, "CMD")
    return returncode == 0, output


def _dir_is_writable(path):
    target = os.path.abspath(path)
    while not os.path.isdir(target):
        parent = os.path.dirname(target)
        if parent == target:
            return False
        target = parent
    try:
        fd, probe = tempfile.mkstemp(prefix=".updater-perm-", suffix=".tmp", dir=target)
        os.close(fd)
        os.remove(probe)
        return True
    except OSError:
        return False


def _path_is_within(path, root):
    try:
        norm_path = os.path.normcase(os.path.abspath(path))
        norm_root = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([norm_path, norm_root]) == norm_root
    except ValueError:
        return False


def find_running_whimbox_processes(app_dir=None):
    """Detect running Whimbox frontend/backend processes under APP_DIR on Windows."""
    if os.name != "nt":
        return []
    target_app_dir = os.path.abspath(app_dir or APP_DIR)
    updater_dir = os.path.abspath(SCRIPT_DIR)
    updater_subdir = (_path_is_within(updater_dir, target_app_dir)
                      and os.path.normcase(updater_dir) != os.path.normcase(target_app_dir))
    whimbox_exe_names = {"whimbox_app.exe", "whimbox_launcher.exe"}
    from ctypes import wintypes

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    invalid_handle = ctypes.c_void_p(-1).value
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot == invalid_handle or not snapshot:
        return []
    entries = {}
    try:
        entry = ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        if kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                entries[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
                if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel.CloseHandle(snapshot)

    # Exclude our own process and ancestor chain (important in source mode using embedded python).
    excluded = set()
    cur_pid = os.getpid()
    for _ in range(16):
        if cur_pid <= 0 or cur_pid in excluded:
            break
        excluded.add(cur_pid)
        cur_pid = entries.get(cur_pid, (0, ""))[0]

    running = []
    for pid, (_, exe_name) in entries.items():
        if pid in excluded or pid == 0:
            continue
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        image_path = None
        if handle:
            try:
                buf_len = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(buf_len.value)
                if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                    image_path = buf.value
            finally:
                kernel.CloseHandle(handle)
        if image_path:
            if updater_subdir and _path_is_within(image_path, updater_dir):
                continue
            if _path_is_within(image_path, target_app_dir):
                running.append((pid, exe_name, image_path))
        elif exe_name.lower() in whimbox_exe_names:
            running.append((pid, exe_name, None))
    return running


def _classify_running_processes(running, app_dir=None):
    """Split running processes into active frontend/other vs orphaned embedded backend python."""
    target_app_dir = os.path.abspath(app_dir or APP_DIR)
    python_dir = os.path.join(target_app_dir, "python-embedded")
    frontend_or_other = []
    orphan_backends = []
    for item in running:
        pid, exe_name, image_path = item
        if (image_path
                and _path_is_within(image_path, python_dir)
                and exe_name.lower() in {"python.exe", "pythonw.exe"}):
            orphan_backends.append(item)
        else:
            frontend_or_other.append(item)
    return frontend_or_other, orphan_backends


def _terminate_windows_processes(procs, timeout=8.0):
    """Terminate specified processes on Windows after re-verifying image path against PID reuse."""
    if os.name != "nt" or not procs:
        return []
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateProcess.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    access = 0x0001 | 0x00100000 | 0x1000  # PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    wait_ms = max(1000, int(timeout * 1000))
    failed = []
    for pid, exe_name, expected_path in procs:
        handle = kernel.OpenProcess(access, False, pid)
        if not handle:
            failed.append((pid, exe_name))
            continue
        try:
            if expected_path:
                buf_len = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(buf_len.value)
                if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                    if os.path.normcase(os.path.abspath(buf.value)) != os.path.normcase(os.path.abspath(expected_path)):
                        continue  # PID was reused by an unrelated process.
            if not kernel.TerminateProcess(handle, 1):
                failed.append((pid, exe_name))
                continue
            wait_rc = kernel.WaitForSingleObject(handle, wait_ms)
            if wait_rc != 0:  # WAIT_OBJECT_0
                failed.append((pid, exe_name))
        finally:
            kernel.CloseHandle(handle)
    return failed


def _ensure_whimbox_not_running(stop_orphans=True, stop_running=False):
    running = find_running_whimbox_processes(APP_DIR)
    if not running:
        return
    frontend_procs, backend_procs = _classify_running_processes(running, APP_DIR)
    if frontend_procs:
        summary = "、".join("%s (PID %d)" % (name, pid) for pid, name, _ in running[:5])
        if not stop_running:
            raise RuntimeError(
                "检测到奇想盒正在运行（%s），请先完全退出奇想盒后再更新或回滚（或传入 --stop-running 自动关闭）。"
                % summary
            )
        log("检测到奇想盒正在运行（%s），已启用 --stop-running，正在结束相关进程…" % summary, "WARN")
        targets = frontend_procs + backend_procs
    elif backend_procs:
        summary = "、".join("%s (PID %d)" % (name, pid) for pid, name, _ in backend_procs[:5])
        if not stop_orphans:
            raise RuntimeError(
                "检测到奇想盒后台进程残留（%s），请先结束该进程或去掉 --no-kill-orphan-backend 后重试。"
                % summary
            )
        log("检测到奇想盒前端已退出，但残留后台进程（%s），正在自动清理以继续更新…" % summary, "WARN")
        targets = backend_procs
    else:
        return

    failed = _terminate_windows_processes(targets)
    time.sleep(0.5)
    still_running = find_running_whimbox_processes(APP_DIR)
    if failed or still_running:
        rem = still_running or [(pid, name, None) for pid, name in failed]
        rem_summary = "、".join("%s (PID %d)" % (name, pid) for pid, name, _ in rem[:5])
        raise RuntimeError(
            "未能完全结束奇想盒进程（%s），请手动退出或在任务管理器结束后重试。" % rem_summary
        )
    log("已清理占用安装目录的奇想盒进程。")


class _ElevatedExit(SystemExit):
    """The elevated child owns interactive output and its final pause."""


def _child_args_after_config_edit(raw_args):
    """Strip --edit-subscriptions / --watch so an elevated child never opens Notepad again."""
    result = []
    index = 0
    saw_edit_or_watch = False
    while index < len(raw_args):
        token = raw_args[index]
        if token == "--edit-subscriptions":
            saw_edit_or_watch = True
            index += 1
        elif token == "--watch":
            saw_edit_or_watch = True
            index += 2
        elif token.startswith("--watch="):
            saw_edit_or_watch = True
            index += 1
        else:
            result.append(token)
            index += 1
    if saw_edit_or_watch and "--scripts-only" not in result:
        result.append("--scripts-only")
    return result


def _run_shell_execute_runas(arguments, show_window=1):
    """Run sys.executable elevated via ShellExecuteExW and return its exit code."""
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]
    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = sys.executable
    info.lpParameters = subprocess.list2cmdline(arguments)
    info.nShow = int(show_window)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        raise OSError(ctypes.get_last_error(), "管理员启动未完成，请允许 UAC 授权或右键以管理员身份运行。")
    try:
        kernel.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD(1)
        if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            raise OSError(ctypes.get_last_error(), "读取更新进程结果失败")
        return int(code.value)
    finally:
        kernel.CloseHandle(info.hProcess)


def ensure_admin(strip_config_edit=False):
    if os.name != "nt":
        return
    if ctypes.windll.shell32.IsUserAnAdmin():
        return
    log("正在以管理员身份重新启动更新器。")
    base_args = _child_args_after_config_edit(sys.argv[1:]) if strip_config_edit else list(sys.argv[1:])
    if getattr(sys, "frozen", False):
        arguments = list(base_args)
        if len(sys.argv) == 1 and not QUIET:
            arguments.append("--pause")
    else:
        arguments = [os.path.abspath(__file__), *base_args]
    if "--cli" not in arguments and "--gui" not in arguments:
        arguments.append("--cli")
    arguments += ["--no-elevate", "--app-dir", APP_DIR, "--data-dir", DATA_DIR]
    exit_code = _run_shell_execute_runas(arguments, show_window=1)
    raise _ElevatedExit(exit_code)


def vtuple(version):
    parts = re.findall(r"\d+", version or "")[:4]
    values = tuple(int(part) for part in parts)
    return values + (0,) * (4 - len(values))


def _scan_installed_packages():
    """Fast pure-file scan of installed package versions under SITE_PACKAGES."""
    packages = {}
    if not os.path.isdir(SITE_PACKAGES):
        return packages
    for path in glob.glob(os.path.join(SITE_PACKAGES, "*.dist-info", "METADATA")):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as source:
                head = source.read(4096)
            name_match = re.search(r"^Name:\s*(\S+)", head, re.M)
            ver_match = re.search(r"^Version:\s*(\S+)", head, re.M)
            if name_match and ver_match:
                packages[name_match.group(1).lower()] = ver_match.group(1)
        except OSError:
            continue
    return packages


def frontend_installed(app_dir=None):
    target = os.path.abspath(app_dir or APP_DIR)
    return (os.path.isfile(os.path.join(target, "resources", "app.asar"))
            or os.path.isfile(os.path.join(target, "whimbox_app.exe")))


def _find_bundled_python_zip(app_dir=None):
    assets_dir = os.path.join(os.path.abspath(app_dir or APP_DIR), "resources", "assets")
    if not os.path.isdir(assets_dir):
        return None
    matches = [
        os.path.join(assets_dir, name)
        for name in os.listdir(assets_dir)
        if re.fullmatch(r"python[\d._-]*\.zip", name, re.I)
        and os.path.isfile(os.path.join(assets_dir, name))
    ]
    if not matches:
        return None
    matches.sort(key=lambda p: vtuple(os.path.basename(p)), reverse=True)
    return matches[0]


def backend_version():
    dist_infos = glob.glob(os.path.join(SITE_PACKAGES, "whimbox-*.dist-info"))
    # Fast path: single dist-info with matching METADATA avoids spawning python.exe.
    if len(dist_infos) == 1:
        folder_ver = os.path.basename(dist_infos[0])[8:-10]
        if re.fullmatch(r"\d+(?:\.\d+){1,3}", folder_ver):
            meta_path = os.path.join(dist_infos[0], "METADATA")
            try:
                with open(meta_path, "r", encoding="utf-8", errors="replace") as source:
                    head = source.read(4096)
                ver_match = re.search(r"^Version:\s*(\S+)", head, re.M)
                if (ver_match
                        and re.search(r"^Name:\s*whimbox\s*$", head, re.M | re.I)
                        and ver_match.group(1) == folder_ver):
                    return folder_ver
            except OSError:
                pass
    if os.path.isfile(PY_EXE):
        try:
            process = subprocess.run(
                [PY_EXE, "-s", "-c", "import importlib.metadata as m; print(m.version('whimbox'))"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=40, env=env_for_pip(), **_subprocess_window_kwargs())
            lines = (process.stdout or "").strip().splitlines()
            if process.returncode == 0 and lines and re.fullmatch(r"\d+(?:\.\d+){1,3}", lines[-1].strip()):
                return lines[-1].strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    versions = [os.path.basename(path)[8:-10] for path in dist_infos]
    versions = [version for version in versions if re.fullmatch(r"\d+(?:\.\d+){1,3}", version)]
    if len(versions) > 1:
        log("检测到多份后端版本信息：%s；建议先修复安装环境。" % ", ".join(versions), "WARN")
    return max(versions, key=vtuple) if versions else "unknown"


def frontend_version():
    try:
        with open(ASAR, "rb") as source:
            header = source.read(16)
            if len(header) != 16:
                raise ValueError("ASAR header too short")
            _, length, _, json_size = struct.unpack("<4I", header)
            if not 8 <= length <= 32 * 1024 * 1024:
                raise ValueError("ASAR header length")
            if not 0 < json_size <= length - 8:
                raise ValueError("ASAR JSON length")
            base = 8 + length
            data = json.loads(source.read(json_size).decode("utf-8"))
            package = data["files"]["package.json"]
            size = int(package["size"])
            if not 0 < size < 1024 * 1024:
                raise ValueError("package.json length")
            source.seek(base + int(package["offset"]))
            return str(json.loads(source.read(size).decode("utf-8"))["version"])
    except (OSError, ValueError, KeyError, struct.error):
        pass
    for path in sorted(glob.glob(LOG_DIR_GLOB), reverse=True)[:7]:
        try:
            with open(path, encoding="utf-8", errors="replace") as source:
                versions = re.findall(r"Whimbox App version=(\d+\.\d+\.\d+)", source.read())
            if versions:
                return versions[-1]
        except OSError:
            pass
    return "unknown"


def inspect_installation(app_dir=None):
    """Inspect all 4 Whimbox components under app_dir without modifying disk."""
    target = os.path.abspath(app_dir or APP_DIR)
    same_target = os.path.normcase(target) == os.path.normcase(APP_DIR)
    fe_ok = frontend_installed(target)
    py_exe = os.path.join(target, "python-embedded", "python.exe")
    site_pkgs = os.path.join(target, "python-embedded", "Lib", "site-packages")
    scripts_dir = os.path.join(target, "scripts")
    py_ok = os.path.isfile(py_exe)
    pip_ok = py_ok and (
        os.path.isdir(os.path.join(site_pkgs, "pip"))
        or bool(glob.glob(os.path.join(site_pkgs, "pip-*.dist-info")))
    )
    py_zip = _find_bundled_python_zip(target)
    if same_target:
        fver = frontend_version() if fe_ok else "unknown"
        bver = backend_version() if (py_ok or os.path.isdir(site_pkgs)) else "unknown"
    else:
        fver = "unknown"
        bver = "unknown"
    scripts_count = 0
    if os.path.isdir(scripts_dir):
        try:
            scripts_count = sum(
                1 for name in os.listdir(scripts_dir)
                if name.lower().endswith(".json") and os.path.isfile(os.path.join(scripts_dir, name))
            )
        except OSError:
            scripts_count = 0
    return {
        "app_dir": target,
        "source": APP_DIR_SOURCE if same_target else "自定义路径",
        "ascii_ok": is_ascii_app_dir(target),
        "app_exe_exists": os.path.isfile(os.path.join(target, "whimbox_app.exe")),
        "frontend_installed": fe_ok,
        "frontend_version": fver,
        "python_installed": py_ok,
        "pip_ready": pip_ok,
        "python_zip": py_zip,
        "backend_installed": bver != "unknown",
        "backend_version": bver,
        "scripts_count": scripts_count,
        "any_installed": bool(fe_ok or py_ok or bver != "unknown" or scripts_count > 0),
    }


def http_get(url, timeout=20, headers=None, bypass_proxy=False):
    request_headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if _is_official_github_api(url):
        token = _github_token()
        if token:
            request_headers["Authorization"] = "Bearer " + token
    request_headers.update(headers or {})
    return _urlopen(urllib.request.Request(url, headers=request_headers), timeout=timeout, bypass_proxy=bypass_proxy)


def _http_bytes_conditional(url, etag=None, timeout=20, headers=None, max_bytes=4 * 1024 * 1024, bypass_proxy=False):
    req_headers = dict(headers or {})
    if etag:
        req_headers["If-None-Match"] = etag
    try:
        with http_get(url, timeout=timeout, headers=req_headers, bypass_proxy=bypass_proxy) as response:
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("远端响应超过大小限制")
            return raw, response.headers.get("ETag"), False
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, etag, True
        raise


def http_json(url, timeout=20, headers=None, bypass_proxy=False):
    raw, _, _ = _http_bytes_conditional(url, etag=None, timeout=timeout, headers=headers, bypass_proxy=bypass_proxy)
    return json.loads(raw.decode("utf-8"))


def _http_json_conditional(url, etag=None, timeout=20, headers=None, bypass_proxy=False):
    raw, new_etag, not_modified = _http_bytes_conditional(
        url, etag=etag, timeout=timeout, headers=headers, bypass_proxy=bypass_proxy,
    )
    if not_modified:
        return None, new_etag, True
    return json.loads(raw.decode("utf-8")), new_etag, False


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_releases(data):
    if not isinstance(data, list):
        raise ValueError("Release 响应类型异常")
    valid = [release for release in data if isinstance(release, dict)
             and not release.get("draft") and not release.get("prerelease")]
    valid.sort(key=lambda release: release.get("published_at") or "", reverse=True)
    return valid


def _parse_releases_atom(xml_bytes):
    """Parse GitHub releases.atom feed (not subject to REST API 60 req/hr limit)."""
    root = ET.fromstring(xml_bytes)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    releases = []
    for entry in root.findall("a:entry", ns):
        tag_name = ""
        for link in entry.findall("a:link", ns):
            href = link.attrib.get("href") or ""
            if "/releases/tag/" in href:
                tag_name = urllib.parse.unquote(href.rsplit("/releases/tag/", 1)[-1].split("?")[0].split("#")[0])
                break
        if not tag_name:
            continue
        is_prerelease = bool(re.search(r"(?:^|[-._])(alpha|beta|rc|dev|pre)\d*(?:$|[-._])", tag_name, re.I))
        title = (entry.findtext("a:title", "", ns) or tag_name).strip()
        updated = (entry.findtext("a:updated", "", ns) or "").strip()
        body = (entry.findtext("a:content", "", ns) or "").strip()
        releases.append({
            "tag_name": tag_name,
            "name": title,
            "published_at": updated,
            "body": body,
            "draft": False,
            "prerelease": is_prerelease,
            "assets": [],
        })
    return _normalize_releases(releases)


def _parse_expanded_assets(html_text):
    """Parse GitHub releases/expanded_assets/<tag> HTML for official asset URLs and SHA256 digests."""
    assets = []
    seen = set()
    for match in re.finditer(r"<li\b[^>]*>(.*?)</li>", html_text, re.S | re.I):
        block = match.group(1)
        href_match = re.search(r'href="(/nikkigallery/Whimbox/releases/download/[^"]+)"', block)
        if not href_match:
            continue
        rel_url = html.unescape(href_match.group(1))
        name = urllib.parse.unquote(rel_url.rsplit("/", 1)[-1])
        if not _safe_filename(name) or name in seen:
            continue
        sha_match = re.search(r"sha256:([0-9a-fA-F]{64})", block)
        assets.append({
            "name": name,
            "size": None,  # HTML only shows rounded human-readable sizes; SHA256 verifies exact bytes.
            "digest": ("sha256:" + sha_match.group(1).lower()) if sha_match else "",
            "browser_download_url": "https://github.com" + rel_url,
        })
        seen.add(name)
    return assets


def _fetch_releases_via_web(prefix="", tag_hints=None, etag=None, max_tags=10):
    """Fetch releases + SHA256 digests via GitHub releases.atom and expanded_assets (zero API quota)."""
    new_etag = None
    bypass = _should_bypass_proxy_for_prefix(prefix)
    if tag_hints is not None:
        candidates = [dict(item, assets=[]) for item in tag_hints[:max_tags]]
    else:
        raw_atom, new_etag, not_modified = _http_bytes_conditional(
            prefix + RELEASES_ATOM_URL,
            etag=etag if not prefix else None,
            timeout=15 if not prefix else 20,
            headers={"Accept": "application/atom+xml, application/xml, text/xml"},
            bypass_proxy=bypass,
        )
        if not_modified:
            return None, etag, True
        candidates = _parse_releases_atom(raw_atom)[:max_tags]
    if not candidates:
        raise ValueError("Atom Feed 中没有可用 Release")

    populated = []
    found_whl = False
    found_exe = False
    for release in candidates:
        tag = release.get("tag_name") or ""
        if not tag:
            continue
        assets_url = prefix + RELEASES_EXPANDED_ASSETS_PREFIX + urllib.parse.quote(tag, safe="")
        raw_html, _, _ = _http_bytes_conditional(
            assets_url,
            etag=None,
            timeout=15 if not prefix else 20,
            headers={"Accept": "text/html"},
            bypass_proxy=bypass,
        )
        assets = _parse_expanded_assets(raw_html.decode("utf-8", errors="replace"))
        if not assets:
            continue
        entry = dict(release)
        entry["assets"] = assets
        populated.append(entry)
        if not found_whl and pick_asset([entry], ".whl", _WHL_PATTERNS)[1] is not None:
            found_whl = True
        if not found_exe and pick_asset([entry], ".exe", _EXE_PATTERNS)[1] is not None:
            found_exe = True
        if found_whl and found_exe:
            break
    valid = _normalize_releases(populated)
    if not valid:
        raise ValueError("未从 Release 页面解析到有效附件")
    return valid, new_etag, False


def cache_releases(releases, etag=None, source="direct"):
    slim = [{key: release.get(key) for key in ("tag_name", "name", "published_at", "body", "draft", "prerelease", "assets")}
            for release in releases[:30]]
    atomic_write_json(RELEASE_CACHE, slim)
    atomic_write_json(RELEASE_META, {
        "etag": etag,
        "source": source,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    })


def _load_cached_releases():
    try:
        cached = _read_json(RELEASE_CACHE)
        if isinstance(cached, list) and cached:
            return cached
    except (OSError, ValueError):
        pass
    return None


def _load_release_meta():
    try:
        meta = _read_json(RELEASE_META)
        if isinstance(meta, dict):
            return meta
    except (OSError, ValueError):
        pass
    return {}


def _asset_digest_map(releases):
    mapping = {}
    for release in releases[:15]:
        tag = release.get("tag_name") or ""
        for asset in release.get("assets", []):
            name = asset.get("name") or ""
            digest = asset_digest(asset)
            if name and digest:
                mapping[(tag, name)] = digest
    return mapping


def _select_verified_proxy_releases(first_releases, second_releases):
    first_map = _asset_digest_map(first_releases)
    second_map = _asset_digest_map(second_releases)
    common = set(first_map) & set(second_map)
    for key in common:
        if first_map[key] != second_map[key]:
            raise RuntimeError(
                "不同代理通道返回的 %s (%s) SHA256 摘要不一致，已中止以防篡改。" % (key[1], key[0])
            )
    if not common:
        raise RuntimeError("不同代理通道返回的 Release 列表无共同可验证条目，已中止。")
    corroborated = []
    for release in first_releases:
        tag = release.get("tag_name") or ""
        assets = release.get("assets", [])
        if any((tag, asset.get("name") or "") in common for asset in assets):
            corroborated.append(release)
    return corroborated or first_releases


def _append_proxy_result(proxy_results, prefix, releases):
    """Keep up to 2 proxy results, preferring distinct proxy operator groups for consensus."""
    if not proxy_results:
        proxy_results.append((prefix, releases))
        return
    if len(proxy_results) == 1:
        proxy_results.append((prefix, releases))
        return
    first_group = _proxy_host_group(proxy_results[0][0])
    second_group = _proxy_host_group(proxy_results[1][0])
    new_group = _proxy_host_group(prefix)
    if second_group == first_group and new_group != first_group:
        proxy_results[1] = (prefix, releases)


def _has_independent_pair(proxy_results):
    return (len(proxy_results) >= 2
            and _proxy_host_group(proxy_results[0][0]) != _proxy_host_group(proxy_results[1][0]))


def fetch_releases():
    last_error = None
    cached = _load_cached_releases()
    meta = _load_release_meta()
    cached_api_etag = meta.get("etag") if cached and meta.get("source") == "direct" else None
    cached_web_etag = meta.get("etag") if cached and meta.get("source") == "direct-web" else None

    # 1. Prefer official GitHub REST API directly (ETag 304 free cache + optional GITHUB_TOKEN).
    try:
        data, new_etag, not_modified = _http_json_conditional(RELEASES_API, etag=cached_api_etag)
        if not_modified and cached:
            log("Release 信息未变更（304 缓存命中）。")
            return cached
        valid = _normalize_releases(data)
        if valid:
            cache_releases(valid, etag=new_etag, source="direct")
            return valid
    except (OSError, ValueError) as exc:
        last_error = exc

    # 2. Direct GitHub Web Feed + expanded_assets (zero REST API rate limit, official SHA256).
    try:
        valid_web, web_etag, web_not_modified = _fetch_releases_via_web(prefix="", etag=cached_web_etag)
        if web_not_modified and cached:
            log("Release 信息未变更（直连页面 304 缓存命中）。")
            return cached
        if valid_web:
            log("GitHub REST API 暂不可用，已直连 GitHub Releases 页面获取版本与 SHA256 摘要（不消耗 API 配额）。")
            cache_releases(valid_web, etag=web_etag, source="direct-web")
            return valid_web
    except (OSError, ValueError, ET.ParseError) as exc:
        last_error = exc

    # 3. Fallback to proxy channels (API + Web expanded_assets) with cross-channel SHA256 consensus.
    proxy_prefixes = _active_proxies(include_direct=False)
    proxy_results = []
    used_prefixes = set()
    for prefix in proxy_prefixes:
        try:
            data = http_json(prefix + RELEASES_API, timeout=15, bypass_proxy=_should_bypass_proxy_for_prefix(prefix))
            valid = _normalize_releases(data)
            if valid:
                _append_proxy_result(proxy_results, prefix, valid)
                used_prefixes.add(prefix)
                if _has_independent_pair(proxy_results):
                    break
        except (OSError, ValueError) as exc:
            _mark_proxy_failed(prefix, exc)
            last_error = exc

    if not _has_independent_pair(proxy_results) and proxy_prefixes:
        tag_hints = proxy_results[0][1] if proxy_results else None
        if tag_hints is None:
            for prefix in _active_proxies(include_direct=False):
                try:
                    raw_atom, _, _ = _http_bytes_conditional(
                        prefix + RELEASES_ATOM_URL,
                        timeout=15,
                        headers={"Accept": "application/atom+xml, application/xml, text/xml"},
                        bypass_proxy=_should_bypass_proxy_for_prefix(prefix),
                    )
                    parsed_tags = _parse_releases_atom(raw_atom)
                    if parsed_tags:
                        tag_hints = parsed_tags
                        break
                except (OSError, ValueError, ET.ParseError) as exc:
                    _mark_proxy_failed(prefix, exc)
                    last_error = exc
        if tag_hints:
            first_group = _proxy_host_group(proxy_results[0][0]) if proxy_results else None
            remaining = [p for p in _active_proxies(include_direct=False) if p not in used_prefixes]
            remaining.sort(key=lambda p: (0 if (first_group and _proxy_host_group(p) != first_group) else 1))
            for prefix in remaining:
                try:
                    valid_web, _, _ = _fetch_releases_via_web(prefix=prefix, tag_hints=tag_hints)
                    if valid_web:
                        _append_proxy_result(proxy_results, prefix, valid_web)
                        used_prefixes.add(prefix)
                        if _has_independent_pair(proxy_results):
                            break
                except (OSError, ValueError, ET.ParseError) as exc:
                    _mark_proxy_failed(prefix, exc)
                    last_error = exc

    if proxy_results:
        first_prefix, first_releases = proxy_results[0]
        if len(proxy_results) >= 2:
            second_prefix, second_releases = proxy_results[1]
            chosen = _select_verified_proxy_releases(first_releases, second_releases)
            log("直连 GitHub 失败，已通过两个代理通道交叉验证 Release 摘要（%s、%s）。"
                % (first_prefix, second_prefix), "WARN")
        else:
            chosen = first_releases
            log("直连 GitHub 失败，仅通过单个代理通道获取 Release 摘要（%s）；建议直连或设置 GITHUB_TOKEN。"
                % first_prefix, "WARN")
        cache_releases(chosen, etag=None, source="proxy")
        return chosen

    log("版本查询通道暂不可用，尝试本地缓存：%s" % last_error, "WARN")
    if cached:
        log("正在使用缓存版本信息，可能不是最新发布。", "WARN")
        return cached
    raise RuntimeError("版本查询失败且没有有效缓存")


def asset_version(release, asset, patterns):
    for pattern in patterns:
        match = re.search(pattern, asset.get("name", ""), re.I)
        if match:
            return match.group(1)
    return (release.get("tag_name") or "unknown").lstrip("v")


def pick_asset(releases, suffix, patterns):
    for release in releases:
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if (name.lower().endswith(suffix) and _safe_filename(name)
                    and any(re.fullmatch(pattern, name, re.I) for pattern in patterns)):
                return release, asset, asset_version(release, asset, patterns)
    return None, None, None


def asset_digest(asset):
    digest = asset.get("digest") or ""
    return digest[7:].lower() if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) else None


def _safe_filename(name):
    return (isinstance(name, str) and name not in ("", ".", "..")
            and not any(char in name for char in '/\\:\x00<>"|?*')
            and name == name.strip() and not name.endswith("."))


def _summarize_release_notes(body, max_lines=5):
    if not body:
        return []
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", body)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[:max_lines]


def _read_wheel_metadata_text(path):
    with zipfile.ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 512 * 1024 * 1024:
            raise ValueError("wheel 解压大小超过限制")
        if archive.testzip() is not None:
            raise ValueError("wheel 压缩包损坏")
        metadata = [name for name in archive.namelist() if re.fullmatch(r"whimbox-[^/]+\.dist-info/METADATA", name, re.I)]
        if len(metadata) != 1:
            raise ValueError("wheel 缺少唯一的 whimbox METADATA")
        return archive.read(metadata[0]).decode("utf-8")


def verify_wheel(path):
    text = _read_wheel_metadata_text(path)
    version = re.search(r"^Version:\s*(\S+)", text, re.M)
    if not version or not re.search(r"^Name:\s*whimbox\s*$", text, re.M | re.I):
        raise ValueError("wheel 不是 whimbox 包")
    return version.group(1)


def read_wheel_requires(path):
    """Extract non-extra Requires-Dist entries from a verified whimbox wheel."""
    text = _read_wheel_metadata_text(path)
    requires = []
    for line in text.splitlines():
        if not line.strip():
            break  # End of RFC 822 headers.
        match = re.match(r"^Requires-Dist:\s*(.+)$", line, re.I)
        if match:
            req = match.group(1).strip()
            if "extra ==" in req or "extra==" in req:
                continue
            requires.append(req)
    return requires


def check_wheel_dependencies(wheel_path):
    """Pre-flight check wheel Requires-Dist against embedded Python BEFORE mutating site-packages.

    Returns a list of missing/mismatched requirement descriptions, [] if satisfied, or None if
    the embedded Python could not run the probe (e.g., mocked binary in unit tests).
    """
    if not os.path.isfile(wheel_path) or not os.path.isfile(PY_EXE):
        return None
    try:
        requires = read_wheel_requires(wheel_path)
    except (OSError, ValueError, zipfile.BadZipFile):
        return None
    if not requires:
        return []
    probe = (
        "import importlib.metadata as m, json, sys\n"
        "try:\n"
        "    from packaging.requirements import Requirement\n"
        "except Exception:\n"
        "    from pip._vendor.packaging.requirements import Requirement\n"
        "issues = []\n"
        "for raw in json.loads(sys.argv[1]):\n"
        "    req = Requirement(raw)\n"
        "    if req.marker and not req.marker.evaluate():\n"
        "        continue\n"
        "    try:\n"
        "        installed = m.version(req.name)\n"
        "    except m.PackageNotFoundError:\n"
        "        issues.append([raw, None])\n"
        "        continue\n"
        "    if req.specifier and not req.specifier.contains(installed, prereleases=True):\n"
        "        issues.append([raw, installed])\n"
        "print(json.dumps(issues, ensure_ascii=True))\n"
    )
    try:
        process = subprocess.run(
            [PY_EXE, "-s", "-c", probe, json.dumps(requires, ensure_ascii=True)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45, env=env_for_pip(), **_subprocess_window_kwargs(),
        )
        if process.returncode != 0:
            return None
        parsed = json.loads((process.stdout or "").strip().splitlines()[-1])
        if not isinstance(parsed, list):
            return None
        formatted = []
        for item in parsed:
            if isinstance(item, list) and len(item) == 2:
                raw_req, cur_ver = item
                if cur_ver is None:
                    formatted.append("%s (未安装)" % raw_req)
                else:
                    formatted.append("%s (当前 %s)" % (raw_req, cur_ver))
        return formatted
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def _format_size(num_bytes):
    if num_bytes >= 1024 * 1024:
        return "%.1f MB" % (num_bytes / (1024 * 1024))
    if num_bytes >= 1024:
        return "%.1f KB" % (num_bytes / 1024)
    return "%d B" % num_bytes


def _format_speed(bytes_per_sec):
    if bytes_per_sec >= 1024 * 1024:
        return "%.2f MB/s" % (bytes_per_sec / (1024 * 1024))
    if bytes_per_sec >= 1024:
        return "%.0f KB/s" % (bytes_per_sec / 1024)
    return "%d B/s" % max(0, int(bytes_per_sec))


class _RangeUnsupportedError(RuntimeError):
    """Raised when an upstream channel ignores Range or returns 200 instead of 206."""


class _RangeResetError(RuntimeError):
    """Raised when an upstream returns HTTP 416 and partial state must be discarded."""


class _DiskSpaceError(OSError):
    """Raised when destination filesystem lacks sufficient free disk space."""


class _SlowChannelError(TimeoutError):
    """Raised when a channel crawls below minimum rolling throughput while backup channels exist."""


MULTIPART_DYNAMIC_MIN_BYTES = 8 * 1024 * 1024
MULTIPART_CHUNK_TARGET_BYTES = 4 * 1024 * 1024
SLOW_FAILOVER_WINDOW_SEC = 12.0
SLOW_FAILOVER_MIN_BPS = 64 * 1024


_CONTENT_RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$", re.I)


def _response_status(response):
    status = getattr(response, "status", None)
    if status is None and hasattr(response, "getcode"):
        status = response.getcode()
    return status


def _response_header(response, name):
    headers = getattr(response, "headers", None)
    if not headers:
        return ""
    return headers.get(name) or ""


def _parse_content_range(header_val):
    match = _CONTENT_RANGE_RE.fullmatch((header_val or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _is_strong_etag(etag):
    text = (etag or "").strip()
    return len(text) >= 2 and text.startswith('"') and text.endswith('"')


def _parse_retry_after(headers, default_delay=1.5):
    raw = (headers.get("Retry-After") or "").strip() if headers else ""
    if raw.isdigit():
        return max(0.5, min(6.0, float(int(raw))))
    return max(0.5, min(6.0, float(default_delay)))


def probe_channel_range(channel, raw_url, expected_size=None, timeout=6):
    """Probe a transport channel using a real 1-byte GET Range request (not HEAD)."""
    started = time.monotonic()
    try:
        req_url = channel.build_request_url(raw_url)
    except Exception as exc:
        return {
            "ok": False, "supports_range": False, "total_size": None, "etag": "",
            "last_modified": "", "status": None, "latency_ms": 0,
            "error": _sanitize_text_for_log(str(exc)), "exc": exc,
        }
    req = urllib.request.Request(
        req_url,
        headers={
            "User-Agent": UA,
            "Accept-Encoding": "identity",
            "Range": "bytes=0-0",
        },
    )
    try:
        with _urlopen(req, timeout=timeout, bypass_proxy=_should_bypass_proxy_for_channel(channel)) as response:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            status = _response_status(response)
            encoding = _response_header(response, "Content-Encoding").strip().lower()
            if encoding and encoding != "identity":
                return {
                    "ok": False, "supports_range": False, "total_size": None, "etag": "",
                    "last_modified": "", "status": status, "latency_ms": elapsed_ms,
                    "error": "上游返回压缩编码 (%s)" % encoding, "exc": None,
                }
            etag = _response_header(response, "ETag").strip()
            last_mod = _response_header(response, "Last-Modified").strip()
            if status == 206:
                parsed = _parse_content_range(_response_header(response, "Content-Range"))
                body = response.read(2)
                if not parsed or parsed[0] != 0 or parsed[1] != 0 or len(body) != 1:
                    return {
                        "ok": False, "supports_range": False, "total_size": None, "etag": etag,
                        "last_modified": last_mod, "status": 206, "latency_ms": elapsed_ms,
                        "error": "206 分段探测响应无效", "exc": None,
                    }
                total_size = parsed[2]
                if expected_size and total_size != expected_size:
                    return {
                        "ok": False, "supports_range": False, "total_size": total_size, "etag": etag,
                        "last_modified": last_mod, "status": 206, "latency_ms": elapsed_ms,
                        "error": "文件大小不符（期望 %d，返回 %d）" % (expected_size, total_size), "exc": None,
                    }
                return {
                    "ok": True, "supports_range": True, "total_size": total_size, "etag": etag,
                    "last_modified": last_mod, "status": 206, "latency_ms": elapsed_ms,
                    "error": None, "exc": None,
                }
            if status == 200:
                cl_raw = _response_header(response, "Content-Length").strip()
                cl_size = int(cl_raw) if cl_raw.isdigit() else None
                if expected_size and cl_size and cl_size != expected_size:
                    return {
                        "ok": False, "supports_range": False, "total_size": cl_size, "etag": etag,
                        "last_modified": last_mod, "status": 200, "latency_ms": elapsed_ms,
                        "error": "文件大小不符", "exc": None,
                    }
                return {
                    "ok": True, "supports_range": False, "total_size": expected_size or cl_size,
                    "etag": etag, "last_modified": last_mod, "status": 200, "latency_ms": elapsed_ms,
                    "error": None, "exc": None,
                }
            return {
                "ok": False, "supports_range": False, "total_size": None, "etag": etag,
                "last_modified": last_mod, "status": status, "latency_ms": elapsed_ms,
                "error": "HTTP %s" % status, "exc": None,
            }
    except urllib.error.HTTPError as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        code = exc.code
        try:
            exc.close()
        except Exception:
            pass
        return {
            "ok": False, "supports_range": False, "total_size": None, "etag": "",
            "last_modified": "", "status": code, "latency_ms": elapsed_ms,
            "error": "HTTP %d" % code, "exc": urllib.error.HTTPError(req_url, code, "HTTP %d" % code, {}, None),
        }
    except (OSError, ValueError) as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False, "supports_range": False, "total_size": None, "etag": "",
            "last_modified": "", "status": None, "latency_ms": elapsed_ms,
            "error": _sanitize_text_for_log(str(exc)[:120]), "exc": exc,
        }


def select_smart_channels(channels, raw_url, expected_size=None, timeout=5):
    """Probe candidate channels in parallel and rank reachable 206-capable channels by TTFB."""
    if len(channels) <= 1:
        return list(channels), {}
    probes = {}
    max_workers = min(6, len(channels))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(probe_channel_range, ch, raw_url, expected_size, timeout): ch
            for ch in channels
        }
        for fut in concurrent.futures.as_completed(future_map):
            ch = future_map[fut]
            try:
                probes[ch.channel_id] = fut.result()
            except Exception as exc:
                probes[ch.channel_id] = {
                    "ok": False, "supports_range": False, "total_size": None,
                    "status": None, "latency_ms": 99999, "error": _sanitize_text_for_log(str(exc)),
                }

    reachable = []
    unreachable = []
    direct_tier_ms = 4000 if active_net_proxy_url(bypass_proxy=False) else 3000
    for idx, ch in enumerate(channels):
        info = probes.get(ch.channel_id) or {}
        if info.get("ok"):
            is_custom = ch.kind in ("custom_v7", "custom_prefix")
            latency = info.get("latency_ms", 99999)
            if is_custom and info.get("supports_range"):
                tier = 0
            elif ch.kind == "direct" and info.get("supports_range") and latency <= direct_tier_ms:
                tier = 1
            elif info.get("supports_range"):
                tier = 2
            else:
                tier = 3
            reachable.append((tier, latency, idx, ch))
        else:
            unreachable.append((idx, ch))
    reachable.sort(key=lambda item: (item[0], item[1], item[2]))
    ranked = [item[3] for item in reachable] + [item[1] for item in unreachable]
    return ranked, probes


def test_download_connectivity(raw_url=VERIFY_SAMPLE_WHL_URL, expected_size=VERIFY_SAMPLE_WHL_SIZE, timeout=6):
    """Test active download channels via 1-byte Range GET and return sanitized diagnostics."""
    channels = build_download_channels(raw_url, include_failed_fallback=True)
    if not channels:
        return []
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(channels))) as pool:
        future_map = {
            pool.submit(probe_channel_range, ch, raw_url, expected_size, timeout): ch
            for ch in channels
        }
        res_by_id = {}
        for fut in concurrent.futures.as_completed(future_map):
            ch = future_map[fut]
            res_by_id[ch.channel_id] = fut.result()
    for ch in channels:
        info = res_by_id.get(ch.channel_id, {})
        results.append({
            "channel_id": ch.channel_id,
            "label": ch.label,
            "kind": ch.kind,
            "bypass_proxy": _should_bypass_proxy_for_channel(ch),
            "ok": bool(info.get("ok")),
            "supports_range": bool(info.get("supports_range")),
            "status": info.get("status"),
            "latency_ms": info.get("latency_ms", 0),
            "error": _sanitize_text_for_log(info.get("error") or ""),
        })
    return results


def _split_byte_ranges(total_size, parts):
    parts = max(1, min(int(parts), total_size))
    if total_size >= MULTIPART_DYNAMIC_MIN_BYTES and parts > 1:
        num_chunks = max(
            parts,
            min(32, (total_size + MULTIPART_CHUNK_TARGET_BYTES - 1) // MULTIPART_CHUNK_TARGET_BYTES),
        )
    else:
        num_chunks = parts
    segments = []
    for idx in range(num_chunks):
        start = (total_size * idx) // num_chunks
        end = (total_size * (idx + 1)) // num_chunks - 1
        segments.append({"id": idx, "start": start, "end": end, "done": 0})
    return segments


def _remove_file_quiet(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _load_or_init_mpart_state(mpart_path, state_path, expected_sha, total_size, parts):
    """Load resumable multi-part state matching expected_sha & total_size, or initialize cleanly."""
    if os.path.isfile(mpart_path) and os.path.isfile(state_path):
        try:
            state = _read_json(state_path)
            if (isinstance(state, dict)
                    and state.get("sha256") == expected_sha
                    and state.get("total_size") == total_size
                    and os.path.getsize(mpart_path) == total_size
                    and isinstance(state.get("segments"), list)
                    and state["segments"]):
                segs = state["segments"]
                cursor = 0
                valid = True
                clean_segs = []
                for idx, seg in enumerate(segs):
                    if not isinstance(seg, dict):
                        valid = False
                        break
                    start = int(seg["start"])
                    end = int(seg["end"])
                    done = int(seg.get("done", 0))
                    seg_len = end - start + 1
                    if start != cursor or end < start or not (0 <= done <= seg_len):
                        valid = False
                        break
                    clean_segs.append({"id": idx, "start": start, "end": end, "done": done})
                    cursor = end + 1
                if valid and cursor == total_size:
                    return clean_segs, True
        except (OSError, ValueError, KeyError, TypeError):
            pass

    _remove_file_quiet(mpart_path)
    _remove_file_quiet(state_path)
    dest_dir = os.path.dirname(os.path.abspath(mpart_path))
    try:
        free_bytes = shutil.disk_usage(dest_dir).free
    except OSError:
        free_bytes = None
    if free_bytes is not None and free_bytes < total_size + 4 * 1024 * 1024:
        raise _DiskSpaceError(
            "磁盘可用空间不足（需要 %s，当前剩余 %s）" % (_format_size(total_size), _format_size(free_bytes))
        )
    segments = _split_byte_ranges(total_size, parts)
    with open(mpart_path, "wb") as out:
        out.truncate(total_size)
    atomic_write_json(state_path, {
        "sha256": expected_sha,
        "total_size": total_size,
        "segments": segments,
    })
    return segments, False


def _download_asset_single(channel, url, dest, part_path, fname, expected_size, max_bytes, max_total_seconds, verify):
    """Single-connection download with HTTP 206 resume and streaming SHA-256 verification."""
    existing_size = 0
    if os.path.isfile(part_path):
        try:
            existing_size = os.path.getsize(part_path)
            if existing_size > max_bytes:
                _remove_file_quiet(part_path)
                existing_size = 0
            elif existing_size > 0 and (expected_size is None or existing_size == expected_size):
                try:
                    version = verify(part_path)
                    _retry_fs(os.replace, part_path, dest)
                    log("已从断点缓存校验完成：%s" % fname)
                    emit_progress(percent=100, detail="断点缓存已就绪：%s" % fname, indeterminate=False)
                    return version, {"bytes": os.path.getsize(dest), "elapsed": 0.0, "parts": 1, "resumed": True}
                except (OSError, ValueError, zipfile.BadZipFile):
                    if expected_size and existing_size == expected_size:
                        _remove_file_quiet(part_path)
                        existing_size = 0
        except OSError:
            existing_size = 0

    log("下载通道：%s（单连接）" % channel.label)
    emit_progress(detail="正在连接 %s 下载 %s…" % (channel.label, fname), indeterminate=True)
    req_headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if existing_size > 0:
        req_headers["Range"] = "bytes=%d-" % existing_size
    req_url = channel.build_request_url(url)
    request = urllib.request.Request(req_url, headers=req_headers)
    timeout = 25 if channel.kind != "direct" else 15
    started = time.monotonic()
    with _urlopen(request, timeout=timeout, bypass_proxy=_should_bypass_proxy_for_channel(channel)) as response:
        status = _response_status(response)
        encoding = _response_header(response, "Content-Encoding").strip().lower()
        if encoding and encoding != "identity":
            raise ValueError("上游返回不支持字节校验的编码 (%s)" % encoding)
        content_range = _response_header(response, "Content-Range")
        content_len_hdr = _response_header(response, "Content-Length")
        resuming = (
            existing_size > 0
            and status == 206
            and content_range.lower().startswith("bytes %d-" % existing_size)
        )
        display_total = expected_size
        if not display_total and content_len_hdr.isdigit():
            rem_len = int(content_len_hdr)
            if rem_len > 0:
                display_total = (existing_size + rem_len) if resuming else rem_len
        stream_hash = hashlib.sha256()
        if resuming:
            with open(part_path, "rb") as prior:
                for block in iter(lambda: prior.read(1024 * 1024), b""):
                    stream_hash.update(block)
            total = existing_size
            mode = "ab"
            log("断点续传：从 %s 继续下载" % _format_size(existing_size))
        else:
            total = 0
            mode = "wb"
        base_downloaded = total
        with open(part_path, mode) as output:
            last_progress = started
            last_report = started
            last_ui_emit = 0.0
            while True:
                now = time.monotonic()
                if now - last_progress > STALL_TIMEOUT:
                    raise TimeoutError("下载停滞超过 %d 秒" % STALL_TIMEOUT)
                if now - started > max_total_seconds:
                    raise TimeoutError("下载超过单通道最大时长")
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                last_progress = time.monotonic()
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("下载内容超过预期大小")
                stream_hash.update(chunk)
                output.write(chunk)
                elapsed = max(0.05, last_progress - started)
                speed = (total - base_downloaded) / elapsed
                if last_progress - last_ui_emit >= 0.2:
                    if display_total:
                        pct = min(100, int(total * 100 / display_total))
                        emit_progress(
                            percent=pct,
                            detail="%s · %d%% (%s / %s) · %s · 1段" % (
                                fname, pct, _format_size(total), _format_size(display_total), _format_speed(speed)
                            ),
                            indeterminate=False,
                        )
                    else:
                        emit_progress(
                            detail="%s · 已下载 %s · %s · 1段" % (fname, _format_size(total), _format_speed(speed)),
                            indeterminate=True,
                        )
                    last_ui_emit = last_progress
                if not QUIET and last_progress - last_report >= 3.0:
                    if display_total:
                        pct = min(100, int(total * 100 / display_total))
                        print("  下载进度：%d%% (%s / %s · %s · 1段)"
                              % (pct, _format_size(total), _format_size(display_total), _format_speed(speed)), flush=True)
                    else:
                        print("  已下载：%s (%s)" % (_format_size(total), _format_speed(speed)), flush=True)
                    last_report = last_progress
    elapsed_total = max(0.001, time.monotonic() - started)
    try:
        version = verify(part_path, computed_sha=stream_hash.hexdigest())
    except (ValueError, zipfile.BadZipFile):
        _remove_file_quiet(part_path)
        raise
    _retry_fs(os.replace, part_path, dest)
    size_done = os.path.getsize(dest)
    log("下载与 SHA256 校验完成：%s（%s，单连接，%.2f 秒）" % (fname, _format_size(size_done), elapsed_total))
    emit_progress(percent=100, detail="校验通过：%s" % fname, indeterminate=False)
    return version, {"bytes": size_done, "elapsed": elapsed_total, "parts": 1, "resumed": resuming}


def _download_asset_multipart(channel, url, dest, mpart_path, state_path, fname, expected_sha, total_size,
                              parts, probe_info, max_total_seconds, verify, allow_slow_failover=False):
    """Concurrent multi-part Range download with dynamic work-queue chunks, slow-tail failover, and atomic finalize."""
    segments, resumed_state = _load_or_init_mpart_state(mpart_path, state_path, expected_sha, total_size, parts)
    worker_count = max(1, min(int(parts), len(segments)))
    initial_done = sum(seg["done"] for seg in segments)
    if resumed_state and initial_done > 0:
        log("下载通道：%s（%d 线程并发 / %d 分片 · 断点续传，已完成 %s / %s）" % (
            channel.label, worker_count, len(segments), _format_size(initial_done), _format_size(total_size)
        ))
    else:
        log("下载通道：%s（%d 线程并发 / %d 分片）" % (channel.label, worker_count, len(segments)))
    emit_progress(
        percent=min(99, int(initial_done * 100 / max(1, total_size))),
        detail="正在连接 %s（%d 段并发）下载 %s…" % (channel.label, worker_count, fname),
        indeterminate=False,
    )

    state_lock = threading.Lock()
    cancel_event = threading.Event()
    started = time.monotonic()
    shared = {
        "completed": initial_done,
        "session_bytes": 0,
        "last_progress": started,
        "last_ui_emit": 0.0,
        "last_report": started,
        "last_state_save": started,
        "window_ts": started,
        "window_bytes": initial_done,
        "fatal_exc": None,
    }
    etag = (probe_info or {}).get("etag") or ""
    strong_etag = etag if _is_strong_etag(etag) else ""
    req_timeout = 20 if channel.kind != "direct" else 20

    def _save_state_locked():
        try:
            atomic_write_json(state_path, {
                "sha256": expected_sha,
                "total_size": total_size,
                "segments": segments,
            })
        except OSError:
            pass

    def _record_fatal(exc):
        with state_lock:
            if shared["fatal_exc"] is None:
                shared["fatal_exc"] = exc
        cancel_event.set()

    def _check_slow_channel_locked(now_ts):
        if not allow_slow_failover:
            return None
        win_elapsed = now_ts - shared["window_ts"]
        if win_elapsed < SLOW_FAILOVER_WINDOW_SEC:
            return None
        win_bytes = shared["completed"] - shared["window_bytes"]
        win_bps = win_bytes / max(0.05, win_elapsed)
        remaining = total_size - shared["completed"]
        shared["window_ts"] = now_ts
        shared["window_bytes"] = shared["completed"]
        if remaining > 512 * 1024 and win_bps < SLOW_FAILOVER_MIN_BPS:
            return _SlowChannelError(
                "通道滚动速率过低（%s），保留已下载进度并切换备用通道" % _format_speed(win_bps)
            )
        return None

    def _run_segment(seg):
        seg_len = seg["end"] - seg["start"] + 1
        retries = 0
        max_retries = 3
        while not cancel_event.is_set():
            with state_lock:
                cur_done = seg["done"]
            if cur_done >= seg_len:
                return
            cur_start = seg["start"] + cur_done
            cur_end = seg["end"]
            want_bytes = cur_end - cur_start + 1
            if time.monotonic() - started > max_total_seconds:
                _record_fatal(TimeoutError("下载超过单通道最大时长"))
                return
            try:
                req_url = channel.build_request_url(url)
                req_headers = {
                    "User-Agent": UA,
                    "Accept-Encoding": "identity",
                    "Range": "bytes=%d-%d" % (cur_start, cur_end),
                }
                if strong_etag:
                    req_headers["If-Range"] = strong_etag
                request = urllib.request.Request(req_url, headers=req_headers)
                with _urlopen(request, timeout=req_timeout, bypass_proxy=_should_bypass_proxy_for_channel(channel)) as response:
                    status = _response_status(response)
                    if status == 200:
                        _record_fatal(_RangeUnsupportedError("通道未遵循 Range 返回 HTTP 200"))
                        return
                    if status != 206:
                        raise ValueError("分段返回异常状态码 HTTP %s" % status)
                    encoding = _response_header(response, "Content-Encoding").strip().lower()
                    if encoding and encoding != "identity":
                        raise ValueError("上游返回不支持字节校验的编码 (%s)" % encoding)
                    parsed_cr = _parse_content_range(_response_header(response, "Content-Range"))
                    if not parsed_cr or parsed_cr != (cur_start, cur_end, total_size):
                        raise ValueError("分段 Content-Range 与请求不匹配")
                    cl_raw = _response_header(response, "Content-Length").strip()
                    if cl_raw.isdigit() and int(cl_raw) != want_bytes:
                        raise ValueError("分段 Content-Length 与请求区间长度不符")

                    seg_received = 0
                    with open(mpart_path, "r+b") as out_fh:
                        out_fh.seek(cur_start)
                        while not cancel_event.is_set():
                            now = time.monotonic()
                            with state_lock:
                                stalled = (now - shared["last_progress"]) > STALL_TIMEOUT
                            if stalled:
                                _record_fatal(TimeoutError("并发下载停滞超过 %d 秒" % STALL_TIMEOUT))
                                return
                            if now - started > max_total_seconds:
                                _record_fatal(TimeoutError("下载超过单通道最大时长"))
                                return
                            chunk = response.read(CHUNK)
                            if not chunk:
                                break
                            seg_received += len(chunk)
                            if seg_received > want_bytes:
                                _record_fatal(ValueError("分段响应字节数超过请求区间"))
                                return
                            out_fh.write(chunk)
                            now_after = time.monotonic()
                            slow_err = None
                            with state_lock:
                                seg["done"] += len(chunk)
                                shared["completed"] += len(chunk)
                                shared["session_bytes"] += len(chunk)
                                shared["last_progress"] = now_after
                                comp = shared["completed"]
                                sess = shared["session_bytes"]
                                elapsed = max(0.05, now_after - started)
                                speed = sess / elapsed
                                pct = min(99, int(comp * 100 / total_size))
                                if now_after - shared["last_ui_emit"] >= 0.2:
                                    emit_progress(
                                        percent=pct,
                                        detail="%s · %d%% (%s / %s) · %s · %d段" % (
                                            fname, pct, _format_size(comp), _format_size(total_size),
                                            _format_speed(speed), worker_count,
                                        ),
                                        indeterminate=False,
                                    )
                                    shared["last_ui_emit"] = now_after
                                if not QUIET and now_after - shared["last_report"] >= 3.0:
                                    print("  下载进度：%d%% (%s / %s · %s · %d段)" % (
                                        pct, _format_size(comp), _format_size(total_size),
                                        _format_speed(speed), worker_count,
                                    ), flush=True)
                                    shared["last_report"] = now_after
                                if now_after - shared["last_state_save"] >= 1.5:
                                    out_fh.flush()
                                    _save_state_locked()
                                    shared["last_state_save"] = now_after
                                slow_err = _check_slow_channel_locked(now_after)
                            if slow_err is not None:
                                out_fh.flush()
                                _record_fatal(slow_err)
                                return
                        out_fh.flush()
                    with state_lock:
                        _save_state_locked()
                        seg_finished = seg["done"] >= seg_len
                    if seg_finished:
                        return
                    # Early EOF before finishing requested byte range: retry remaining tail.
                    retries += 1
                    if retries > max_retries:
                        _record_fatal(TimeoutError("分段连接提前中断且重试耗尽"))
                        return
                    cancel_event.wait(min(2.0, 0.4 * retries))
            except urllib.error.HTTPError as exc:
                if exc.code == 416:
                    _record_fatal(_RangeResetError("分段范围失效 (HTTP 416)"))
                    return
                if exc.code == 429 and retries < max_retries:
                    retries += 1
                    delay = _parse_retry_after(getattr(exc, "headers", None), default_delay=1.5 * retries)
                    cancel_event.wait(delay)
                    continue
                if exc.code in (403, 404):
                    _record_fatal(exc)
                    return
                retries += 1
                if retries > max_retries:
                    _record_fatal(exc)
                    return
                cancel_event.wait(min(2.5, 0.5 * retries))
            except (OSError, ValueError) as exc:
                if isinstance(exc, _DiskSpaceError):
                    _record_fatal(exc)
                    return
                retries += 1
                if retries > max_retries:
                    _record_fatal(exc)
                    return
                cancel_event.wait(min(2.5, 0.5 * retries))

    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(_run_segment, seg) for seg in segments]
        for fut in futures:
            try:
                fut.result()
            except Exception as exc:
                _record_fatal(exc)

    with state_lock:
        _save_state_locked()
        fatal = shared["fatal_exc"]

    if fatal is not None:
        if isinstance(fatal, (_RangeUnsupportedError, _RangeResetError)):
            _remove_file_quiet(mpart_path)
            _remove_file_quiet(state_path)
        raise fatal

    if not all(seg["done"] == seg["end"] - seg["start"] + 1 for seg in segments):
        raise TimeoutError("并发分段未完整下载")
    if os.path.getsize(mpart_path) != total_size:
        _remove_file_quiet(mpart_path)
        _remove_file_quiet(state_path)
        raise ValueError("并发分段总大小与预期不符")

    elapsed_total = max(0.001, time.monotonic() - started)
    try:
        version = verify(mpart_path)
    except (ValueError, zipfile.BadZipFile):
        _remove_file_quiet(mpart_path)
        _remove_file_quiet(state_path)
        raise
    _retry_fs(os.replace, mpart_path, dest)
    _remove_file_quiet(state_path)
    size_done = os.path.getsize(dest)
    speed_avg = shared["session_bytes"] / elapsed_total if shared["session_bytes"] > 0 else size_done / elapsed_total
    log("下载与 SHA256 校验完成：%s（%s，%d 段并发，%.2f 秒，%s）" % (
        fname, _format_size(size_done), worker_count, elapsed_total, _format_speed(speed_avg)
    ))
    emit_progress(percent=100, detail="校验通过：%s" % fname, indeterminate=False)
    return version, {
        "bytes": size_done, "elapsed": elapsed_total, "parts": worker_count,
        "chunks": len(segments),
        "resumed": bool(resumed_state and initial_done > 0),
    }


def download_asset(url, dest, expected_size=None, expected_sha=None, is_whl=False, stats_out=None):
    if not expected_sha or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha):
        raise RuntimeError("安装包缺少有效 SHA256，已保留当前安装；请检查上游 Release。")
    if not url.startswith("https://github.com/nikkigallery/Whimbox/releases/download/"):
        raise ValueError("安装包地址不是预期的官方 Release 地址")
    dest_dir = os.path.dirname(os.path.abspath(dest))
    os.makedirs(dest_dir, exist_ok=True)
    expected_sha = expected_sha.lower()
    fname = os.path.basename(dest)

    def verify(path, computed_sha=None):
        if expected_size and os.path.getsize(path) != expected_size:
            raise ValueError("安装包文件大小不符")
        actual_sha = computed_sha if computed_sha is not None else sha256_file(path)
        if actual_sha != expected_sha:
            raise ValueError("安装包 SHA256 校验失败")
        return verify_wheel(path) if is_whl else None

    if os.path.isfile(dest):
        try:
            version = verify(dest)
            log("已验证下载缓存：%s" % fname)
            emit_progress(percent=100, detail="命中下载缓存：%s" % fname, indeterminate=False)
            if isinstance(stats_out, dict):
                stats_out.update({"channel": "本地缓存", "parts": 0, "elapsed": 0.0, "bytes": os.path.getsize(dest), "cached": True})
            return version
        except (OSError, ValueError, zipfile.BadZipFile):
            pass

    part_path = os.path.join(dest_dir, ".%s.part" % expected_sha[:16])
    mpart_path = os.path.join(dest_dir, ".%s.mpart" % expected_sha[:16])
    mpart_state = os.path.join(dest_dir, ".%s.mpart.json" % expected_sha[:16])
    max_bytes = expected_size or 512 * 1024 * 1024
    max_total_seconds = 900 if (expected_size or 0) > 64 * 1024 * 1024 else 300
    parts = resolve_effective_concurrency(expected_size)
    channels = build_download_channels(url)
    if not channels:
        raise RuntimeError("未找到可用的下载通道（请检查自定义加速源配置或开启失败自动回退）。")

    probes = {}
    mode = effective_source_mode()
    if (len(channels) > 1
            and (expected_size is None or expected_size >= MULTIPART_MIN_BYTES)
            and mode in (SOURCE_MODE_AUTO, SOURCE_MODE_PUBLIC)
            and _CUSTOM_PROXIES is None):
        emit_progress(detail="正在智能探测可用下载通道…", indeterminate=True)
        channels, probes = select_smart_channels(channels, url, expected_size=expected_size, timeout=5)
        summary = "、".join(
            "%s(%s)" % (
                ch.label,
                ("%dms/206" % probes[ch.channel_id]["latency_ms"])
                if probes.get(ch.channel_id, {}).get("ok") and probes[ch.channel_id].get("supports_range")
                else ("200" if probes.get(ch.channel_id, {}).get("ok") else "不可达"),
            )
            for ch in channels[:4]
        )
        log("通道探测排序：%s" % summary)

    for ch_idx, channel in enumerate(channels):
        has_backup_channel = (ch_idx + 1) < len(channels)
        try:
            use_multipart = parts > 1 and (expected_size is None or expected_size >= MULTIPART_MIN_BYTES)
            if use_multipart:
                probe = probes.get(channel.channel_id)
                if probe is None:
                    probe = probe_channel_range(channel, url, expected_size=expected_size, timeout=8)
                if not probe.get("ok"):
                    exc_obj = probe.get("exc")
                    if exc_obj is not None:
                        _mark_channel_failed(channel, exc_obj)
                    log("下载通道探测失败（%s）：%s" % (channel.label, probe.get("error") or "不可达"), "WARN")
                    continue
                total_size = probe.get("total_size") or expected_size
                if probe.get("supports_range") and total_size and total_size >= MULTIPART_MIN_BYTES and total_size <= max_bytes:
                    try:
                        version, run_stats = _download_asset_multipart(
                            channel, url, dest, mpart_path, mpart_state, fname, expected_sha,
                            total_size, parts, probe, max_total_seconds, verify,
                            allow_slow_failover=has_backup_channel,
                        )
                        _remove_file_quiet(part_path)
                        if isinstance(stats_out, dict):
                            stats_out.update({"channel": channel.label, "cached": False, **run_stats})
                        return version
                    except _RangeUnsupportedError as exc:
                        log("%s 不支持稳定分段 Range（%s），自动切换为单连接下载…" % (channel.label, exc), "WARN")
                else:
                    if not probe.get("supports_range"):
                        log("%s 不支持分段 Range（返回 HTTP 200），自动使用单连接下载。" % channel.label)

            version, run_stats = _download_asset_single(
                channel, url, dest, part_path, fname, expected_size, max_bytes, max_total_seconds, verify,
            )
            _remove_file_quiet(mpart_path)
            _remove_file_quiet(mpart_state)
            if isinstance(stats_out, dict):
                stats_out.update({"channel": channel.label, "cached": False, **run_stats})
            return version
        except _DiskSpaceError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 416:
                _remove_file_quiet(part_path)
                _remove_file_quiet(mpart_path)
                _remove_file_quiet(mpart_state)
            _mark_channel_failed(channel, exc)
            log("下载通道失败（%s）：%s" % (channel.label, str(exc)[:200]), "WARN")
        except (OSError, ValueError, zipfile.BadZipFile, _RangeResetError) as exc:
            _mark_channel_failed(channel, exc)
            if isinstance(exc, (ValueError, zipfile.BadZipFile, _RangeResetError)):
                _remove_file_quiet(part_path)
                _remove_file_quiet(mpart_path)
                _remove_file_quiet(mpart_state)
            log("下载通道失败（%s）：%s" % (channel.label, str(exc)[:200]), "WARN")
    raise RuntimeError("所有安装包下载通道均失败；当前安装保持原状。")


def verify_sample_download():
    """Download fixed WHL sample into an isolated temp directory, verify SHA-256, and report metrics."""
    log("开始下载验证试点（固定样本 whimbox 3.3.6 WHL，不修改任何已安装奇想盒目录）")
    log("当前模式：%s · 并发配置：%s · 网络代理：%s" % (
        SOURCE_MODE_LABELS.get(effective_source_mode(), effective_source_mode()),
        CONCURRENCY_LABELS.get(_DOWNLOAD_CONCURRENCY, "%d 段" % _DOWNLOAD_CONCURRENCY),
        describe_net_proxy_status(),
    ))
    temp_dir = tempfile.mkdtemp(prefix="whimbox-verify-")
    try:
        dest = os.path.join(temp_dir, "whimbox-3.3.6-py3-none-any.whl")
        stats = {}
        ver = download_asset(
            VERIFY_SAMPLE_WHL_URL,
            dest,
            expected_size=VERIFY_SAMPLE_WHL_SIZE,
            expected_sha=VERIFY_SAMPLE_WHL_SHA256,
            is_whl=True,
            stats_out=stats,
        )
        elapsed = max(0.001, float(stats.get("elapsed") or 0.001))
        size_bytes = int(stats.get("bytes") or os.path.getsize(dest))
        mib_s = (size_bytes / (1024 * 1024)) / elapsed
        mbps = (size_bytes * 8 / 1_000_000) / elapsed
        log("验证通过：wheel=%s · 通道=%s · %d段 · 耗时 %.2f 秒 · %.2f MiB/s (%.1f Mbps)" % (
            ver, stats.get("channel") or "-", stats.get("parts") or 1, elapsed, mib_s, mbps
        ))
        return 0
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _copytree(src, dst):
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _snapshot_hashes(directory):
    output = {}
    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(name for name in dirs if name != "__pycache__")
        for name in sorted(files):
            if name == "backup.json" or name.endswith(".pyc"):
                continue
            path = os.path.join(root, name)
            output[os.path.relpath(path, directory).replace(os.sep, "/")] = sha256_file(path)
    return output


def backup_backend(ver):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    identifier = "backend-%s-from-%s-%s" % (stamp, ver, uuid.uuid4().hex[:8])
    final = os.path.join(BACKUP_DIR, identifier)
    temporary = tempfile.mkdtemp(prefix=".pending-", dir=BACKUP_DIR)
    try:
        package = os.path.join(SITE_PACKAGES, "whimbox")
        info = os.path.join(SITE_PACKAGES, "whimbox-%s.dist-info" % ver)
        existed = os.path.isdir(package) or bool(glob.glob(os.path.join(SITE_PACKAGES, "whimbox-*.dist-info")))
        if existed:
            if not (os.path.isdir(package) and os.path.isdir(info)):
                raise RuntimeError("现有后端目录或版本信息不完整，已停止安装以保留当前环境。")
            _copytree(package, os.path.join(temporary, "whimbox"))
            _copytree(info, os.path.join(temporary, os.path.basename(info)))
        atomic_write_json(os.path.join(temporary, "backup.json"), {
            "version": ver, "created": stamp, "type": "backend", "format": 2,
            "had_backend": existed, "files": _snapshot_hashes(temporary),
            "app_dir": APP_DIR, "dependency_policy": "unchanged --no-deps",
            "installed_packages": _scan_installed_packages(),
        })
        _retry_fs(os.replace, temporary, final)
        log("已完成并校验后端备份：%s" % final)
        return final
    finally:
        if os.path.isdir(temporary):
            shutil.rmtree(temporary)


def _backup_candidates():
    output = []
    for directory in dict.fromkeys((BACKUP_DIR, LEGACY_BACKUP_DIR)):
        output.extend(path for path in glob.glob(os.path.join(directory, "backend-*"))
                      if os.path.isfile(os.path.join(path, "backup.json")))
    return output


def _backup_sort_key(path):
    created = ""
    try:
        meta = _read_json(os.path.join(path, "backup.json"))
        if isinstance(meta, dict) and isinstance(meta.get("created"), str):
            created = meta["created"]
    except (OSError, ValueError):
        pass
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    return (created, mtime)


def latest_backup():
    candidates = _backup_candidates()
    return max(candidates, key=_backup_sort_key) if candidates else None


def rollback_backend(new_ver=None, backup_dir=None):
    directory = backup_dir or latest_backup()
    if directory is None:
        log("没有可用后端备份。", "ERROR")
        return False
    stage = None
    preserve_stage = False
    moved = []
    installed = []
    try:
        metadata = _read_json(os.path.join(directory, "backup.json"))
        old = metadata["version"]
        if metadata.get("app_dir") and os.path.normcase(os.path.abspath(metadata["app_dir"])) != os.path.normcase(APP_DIR):
            raise ValueError("备份属于另一个安装目录")
        had_backend = metadata.get("had_backend", True)
        names = ["whimbox", "whimbox-%s.dist-info" % old] if had_backend else []
        if names and not all(os.path.isdir(os.path.join(directory, name)) for name in names):
            raise ValueError("备份缺少后端目录或版本信息，停止恢复")
        if "files" in metadata and _snapshot_hashes(directory) != metadata["files"]:
            raise ValueError("备份完整性校验失败，停止恢复")
        os.makedirs(SITE_PACKAGES, exist_ok=True)
        stage = tempfile.mkdtemp(prefix=".whimbox-restore-", dir=SITE_PACKAGES)
        for name in names:
            _copytree(os.path.join(directory, name), os.path.join(stage, name))
        current = [os.path.join(SITE_PACKAGES, "whimbox"),
                   *glob.glob(os.path.join(SITE_PACKAGES, "whimbox-*.dist-info"))]
        for index, path in enumerate(current):
            if os.path.exists(path):
                saved = os.path.join(stage, "previous-%d" % index)
                _retry_fs(os.replace, path, saved)
                moved.append((path, saved))
        for name in names:
            destination = os.path.join(SITE_PACKAGES, name)
            _retry_fs(os.replace, os.path.join(stage, name), destination)
            installed.append(destination)
        got = backend_version()
        if (had_backend and vtuple(got) != vtuple(old)) or (not had_backend and got != "unknown"):
            raise RuntimeError("恢复后版本验证失败：期望 %s，实际 %s" % (old, got))
        log("后端已恢复：%s（备份 %s）" % (old, directory))
        return True
    except Exception as exc:
        log("后端恢复失败：%s" % exc, "ERROR")
        recovery_errors = []
        for path in installed:
            try:
                if os.path.isdir(path):
                    _retry_fs(shutil.rmtree, path)
            except OSError as recovery_error:
                recovery_errors.append(str(recovery_error))
                log("清理未完成的恢复目录失败：%s：%s" % (path, recovery_error), "ERROR")
        for path, saved in reversed(moved):
            try:
                if os.path.exists(saved):
                    _retry_fs(os.replace, saved, path)
            except OSError as recovery_error:
                recovery_errors.append(str(recovery_error))
                log("撤回恢复操作失败，暂存 %s -> %s：%s" % (saved, path, recovery_error), "ERROR")
        preserve_stage = bool(recovery_errors)
        if preserve_stage:
            try:
                atomic_write_json(os.path.join(stage, "recovery.json"), {
                    "app_dir": APP_DIR, "backup_dir": directory,
                    "previous_paths": [{"destination": path, "saved": saved} for path, saved in moved],
                    "errors": recovery_errors,
                })
            except OSError as recovery_error:
                log("恢复说明写入失败：%s" % recovery_error, "ERROR")
            log("撤回未完成，已保留当前后端的恢复目录：%s。请勿删除，并退出奇想盒后修复安装。" % stage, "ERROR")
        return False
    finally:
        if stage and not preserve_stage and os.path.isdir(stage):
            shutil.rmtree(stage, ignore_errors=True)


def _prune_backups(protected=None):
    candidates = [path for path in _backup_candidates() if os.path.dirname(path) == BACKUP_DIR]
    candidates.sort(key=_backup_sort_key, reverse=True)
    for path in candidates[BACKUP_KEEP:]:
        if path != protected:
            try:
                shutil.rmtree(path)
            except OSError as exc:
                log("旧备份清理失败：%s" % exc, "WARN")


def _prune_script_backups():
    candidates = [path for path in glob.glob(os.path.join(BACKUP_DIR, "scripts-*")) if os.path.isdir(path)]
    candidates.sort(key=lambda path: (os.path.basename(path), os.path.getmtime(path)), reverse=True)
    for path in candidates[SCRIPT_BACKUP_KEEP:]:
        try:
            shutil.rmtree(path)
        except OSError as exc:
            log("旧路线备份清理失败：%s" % exc, "WARN")


def _prune_downloads(protected=None):
    keep_set = {os.path.normcase(os.path.abspath(p)) for p in (protected or ()) if p}
    for pattern in ("*.whl", "*.exe"):
        files = [path for path in glob.glob(os.path.join(DOWNLOAD_DIR, pattern)) if os.path.isfile(path)]
        files.sort(key=os.path.getmtime, reverse=True)
        for path in files[DOWNLOAD_KEEP:]:
            if os.path.normcase(os.path.abspath(path)) not in keep_set:
                try:
                    os.remove(path)
                except OSError as exc:
                    log("旧下载缓存清理失败：%s" % exc, "WARN")
    cutoff = time.time() - PART_KEEP_DAYS * 86400
    for pattern in (".*.part", ".*.mpart", ".*.mpart.json"):
        for path in glob.glob(os.path.join(DOWNLOAD_DIR, pattern)):
            if os.path.isfile(path) and os.path.normcase(os.path.abspath(path)) not in keep_set:
                try:
                    if os.path.getmtime(path) < cutoff:
                        os.remove(path)
                except OSError:
                    pass


def _prune_logs():
    cutoff = (datetime.now() - timedelta(days=LOG_KEEP_DAYS)).strftime("%Y-%m-%d")
    current = os.path.normcase(os.path.abspath(_LOG_PATH)) if _LOG_PATH else None
    for path in glob.glob(os.path.join(LOG_DIR, "updater-*.log")):
        if current and os.path.normcase(os.path.abspath(path)) == current:
            continue
        match = re.fullmatch(r"updater-(\d{4}-\d{2}-\d{2})\.log", os.path.basename(path))
        if match and match.group(1) < cutoff:
            try:
                os.remove(path)
            except OSError:
                pass


def _parse_pip_check_issues(output):
    issues = []
    for line in (output or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower() == "no broken requirements found.":
            continue
        issues.append(stripped)
    return issues


def _is_whimbox_dep_issue(line):
    return bool(re.search(r"\bwhimbox\b", line, re.I))


def install_whl(path, force=False, sync_deps=False):
    emit_progress(stage="正在检查 Python 依赖环境…", indeterminate=True)
    _, pre_check_output = run_cmd([PY_EXE, "-s", "-m", "pip", "check"], timeout=90)
    pre_issues = set(_parse_pip_check_issues(pre_check_output))

    if sync_deps:
        log("已启用依赖同步：将通过国内 PyPI 镜像安装后端及第三方运行依赖（首次完整安装可能需要数分钟，请耐心等待）。", "WARN")
        emit_progress(stage="正在通过国内镜像安装后端与运行依赖…", detail=os.path.basename(path), indeterminate=True)
        installed_ok = False
        for mirror in [*PIP_MIRRORS, ""]:
            command = [PY_EXE, "-s", "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location"]
            if mirror:
                command += ["-i", mirror]
            if force:
                command.append("--force-reinstall")
            ok, pip_out = run_cmd(command + [path], timeout=1200)
            if ok:
                installed_ok = True
                break
            if "Windows Long Path support" in (pip_out or "") or "No space left on device" in (pip_out or ""):
                log("检测到本机文件系统限制（安装目录路径过长超过 Windows 260 字符限制，或磁盘空间不足），已停止换源重试；建议将奇想盒安装到较短英文路径（如 D:\\Games\\whimbox_app）。", "ERROR")
                break
            log("pip 源安装失败（%s），尝试下一个源…" % (mirror or "PyPI 默认源"), "WARN")
        if not installed_ok:
            return False
    else:
        # Install only the application package. A rollback must leave dependencies intact.
        emit_progress(stage="正在安装奇想盒后端包…", detail=os.path.basename(path), indeterminate=True)
        command = [PY_EXE, "-s", "-m", "pip", "install", "--no-index", "--no-deps",
                   "--disable-pip-version-check", "--no-warn-script-location"]
        if force:
            command.append("--force-reinstall")
        ok, _ = run_cmd(command + [path], timeout=300)
        if not ok:
            return False
    emit_progress(stage="正在验证后端依赖与模块完整性…", indeterminate=True)
    ok, check_output = run_cmd([PY_EXE, "-s", "-m", "pip", "check"], timeout=90)
    if not ok:
        post_issues = _parse_pip_check_issues(check_output)
        blocking = [line for line in post_issues if _is_whimbox_dep_issue(line) or line not in pre_issues]
        if blocking or not post_issues:
            details = "; ".join(blocking or post_issues)[:300]
            if sync_deps:
                log("依赖检查未通过（%s），将恢复更新前版本。" % (details or "详见命令输出"), "ERROR")
            else:
                log("依赖检查未通过（%s），将恢复更新前版本。如需同步更新第三方依赖，请去掉 --no-sync-deps 或添加 --sync-deps，或在奇想盒设置中手动安装：%s"
                    % (details or "详见命令输出", path), "ERROR")
            return False
        log("检测到更新前已存在的无关第三方包依赖提示（不影响奇想盒）：%s"
            % "; ".join(post_issues)[:300], "WARN")
    verify_script = (
        "import importlib.util, whimbox; "
        "assert importlib.util.find_spec('whimbox.main') is not None, 'missing whimbox.main'; "
        "print('whimbox import OK')"
    )
    ok, _ = run_cmd([PY_EXE, "-s", "-c", verify_script], timeout=60, cwd=APP_DIR)
    return ok


def _load_scripts_state():
    try:
        state = _read_json(SCRIPTS_STATE)
        if isinstance(state, dict):
            return state
    except (OSError, ValueError):
        pass
    return {}


def _parse_git_refs_main_sha(raw_bytes):
    """Extract main/HEAD 40-hex commit SHA from Git Smart-HTTP info/refs output."""
    text = raw_bytes.decode("utf-8", errors="replace")
    main_match = re.search(r"([0-9a-f]{40}) refs/heads/main(?:\x00|\s|$)", text)
    if main_match:
        return main_match.group(1)
    head_match = re.search(r"([0-9a-f]{40}) HEAD(?:\x00|\s|$)", text)
    return head_match.group(1) if head_match else None


def fetch_scripts_commit():
    """Fetch latest commit SHA of WhimboxScripts (API ETag -> direct git info/refs -> proxies)."""
    state = _load_scripts_state()
    cached_sha = state.get("commit_sha") if isinstance(state.get("commit_sha"), str) else None
    cached_etag = state.get("etag") if cached_sha and isinstance(state.get("etag"), str) else None

    # 1. Official GitHub API with ETag 304.
    try:
        data, new_etag, not_modified = _http_json_conditional(SCRIPTS_COMMIT_API, etag=cached_etag, timeout=10)
        if not_modified and cached_sha:
            return cached_sha, cached_etag
        if isinstance(data, dict) and isinstance(data.get("sha"), str) and data["sha"]:
            return data["sha"], new_etag
    except (OSError, ValueError):
        pass

    # 2. Direct Git Smart-HTTP info/refs (~300 bytes, zero REST API rate limit).
    try:
        raw, _, _ = _http_bytes_conditional(
            SCRIPTS_GIT_REFS_URL,
            timeout=10,
            headers={"Accept": "application/x-git-upload-pack-advertisement"},
            max_bytes=256 * 1024,
        )
        sha = _parse_git_refs_main_sha(raw)
        if sha:
            return sha, None
    except (OSError, ValueError):
        pass

    # 3. Proxy fallback via Git Smart-HTTP info/refs (works across gh-proxy/ghfast) then API.
    for prefix in _active_proxies(include_direct=False):
        try:
            raw, _, _ = _http_bytes_conditional(
                prefix + SCRIPTS_GIT_REFS_URL,
                timeout=10,
                headers={"Accept": "application/x-git-upload-pack-advertisement"},
                max_bytes=256 * 1024,
                bypass_proxy=_should_bypass_proxy_for_prefix(prefix),
            )
            sha = _parse_git_refs_main_sha(raw)
            if sha:
                return sha, None
        except (OSError, ValueError) as exc:
            _mark_proxy_failed(prefix, exc)

    for prefix in _active_proxies(include_direct=False):
        try:
            data = http_json(
                prefix + SCRIPTS_COMMIT_API,
                timeout=10,
                bypass_proxy=_should_bypass_proxy_for_prefix(prefix),
            )
            if isinstance(data, dict) and isinstance(data.get("sha"), str) and data["sha"]:
                return data["sha"], None
        except (OSError, ValueError) as exc:
            _mark_proxy_failed(prefix, exc)
    return None, None


def _download_scripts_targeted(commit_sha, only):
    """Fetch a small list of exact filename subscriptions via raw.githubusercontent.com."""
    if not commit_sha or not only or len(only) > 8:
        return None
    if not all(isinstance(name, str) and name.lower().endswith(".json") and _safe_filename(name) for name in only):
        return None
    fetched = {}
    for name in only:
        raw_url = SCRIPTS_RAW_PREFIX + urllib.parse.quote(commit_sha, safe="") + "/" + urllib.parse.quote(name, safe="")
        data = None
        for channel in build_download_channels(raw_url):
            try:
                req_url = channel.build_request_url(raw_url)
                raw, _, _ = _http_bytes_conditional(
                    req_url,
                    timeout=15 if channel.kind != "direct" else 10,
                    headers={"Accept": "application/json, text/plain"},
                    max_bytes=MAX_SCRIPT_BYTES,
                    bypass_proxy=_should_bypass_proxy_for_channel(channel),
                )
                parsed = json.loads(raw.decode("utf-8-sig"))
                if not isinstance(parsed, dict):
                    raise ValueError("路线 JSON 根节点应为对象")
                data = raw
                break
            except urllib.error.HTTPError as exc:
                _mark_channel_failed(channel, exc)
                if exc.code == 404:
                    # Likely a UI info.name or different filename casing; fall back to full archive.
                    return None
            except (OSError, ValueError) as exc:
                _mark_channel_failed(channel, exc)
        if data is None:
            return None
        fetched[name] = data
    log("已按订阅精准拉取 %d 条路线（跳过整仓归档下载）。" % len(fetched))
    return fetched


_IGNORED_REPO_JSON = {"package.json", "package-lock.json", "tsconfig.json", "manifest.json"}


def download_scripts_archive(commit_sha=None):
    os.makedirs(DATA_DIR, exist_ok=True)
    if isinstance(commit_sha, str) and re.fullmatch(r"[0-9a-f]{40}", commit_sha, re.I):
        archive_url = SCRIPTS_ARCHIVE_COMMIT_PREFIX + commit_sha.lower() + ".zip"
    else:
        archive_url = SCRIPTS_ARCHIVE_URL
    channels = build_download_channels(archive_url)
    if not channels:
        raise RuntimeError("路线仓库无可用下载通道，已保留本地脚本。")
    for channel in channels:
        fd, temporary = tempfile.mkstemp(prefix=".scripts-", suffix=".zip", dir=DATA_DIR)
        os.close(fd)
        try:
            log("拉取路线仓库：%s" % channel.label)
            req_url = channel.build_request_url(archive_url)
            request = urllib.request.Request(req_url, headers={"User-Agent": UA})
            timeout = 25 if channel.kind != "direct" else 15
            with _urlopen(request, timeout=timeout, bypass_proxy=_should_bypass_proxy_for_channel(channel)) as response, open(temporary, "wb") as output:
                total = 0
                deadline = time.monotonic() + 90
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES or time.monotonic() > deadline:
                        raise ValueError("路线归档超过大小或时间预算")
                    output.write(chunk)
            with zipfile.ZipFile(temporary) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_ARCHIVE_BYTES:
                    raise ValueError("路线归档解压大小超过限制")
                if archive.testzip() is not None:
                    raise ValueError("路线归档压缩包损坏")
                scripts = {}
                for entry in archive.infolist():
                    parts = entry.filename.split("/")
                    if len(parts) != 2 or not parts[1].lower().endswith(".json"):
                        continue
                    name = parts[1]
                    if name.startswith(".") or name.lower() in _IGNORED_REPO_JSON:
                        continue
                    if not _safe_filename(name) or entry.file_size > MAX_SCRIPT_BYTES:
                        raise ValueError("路线文件名或大小异常")
                    scripts[name] = archive.read(entry)
            if not scripts:
                raise ValueError("归档中没有有效路线脚本")
            return scripts
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            _mark_channel_failed(channel, exc)
            log("路线通道失败（%s）：%s" % (channel.label, str(exc)[:200]), "WARN")
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    raise RuntimeError("路线仓库下载失败，已保留本地脚本。")


def load_watchlist():
    if not os.path.isfile(WATCHLIST_FILE):
        return []
    try:
        data = _read_json(WATCHLIST_FILE)
        names = data.get("scripts") if isinstance(data, dict) else data
        if not isinstance(names, list) or not all(isinstance(name, str) and _safe_filename(name) for name in names):
            raise ValueError("scripts 应为路线文件名或显示名称的字符串列表")
        return list(dict.fromkeys(names))
    except (OSError, ValueError) as exc:
        raise ValueError("订阅清单读取失败，本次路线同步已停止：%s" % exc) from exc


def save_watchlist(names):
    if not all(isinstance(name, str) and _safe_filename(name) for name in names):
        raise ValueError("订阅名称应是有效路线文件名或显示名，如 家园日常.json 或 祈愿树林 星荧草")
    atomic_write_json(WATCHLIST_FILE, {
        "scripts": list(dict.fromkeys(names)), "updated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "scripts 留空 [] 表示全量同步；支持填写仓库文件名（如 家园日常.json）或奇想盒内显示名称（info.name）。配置损坏时停止同步。",
    })


def _extract_script_meta(raw_bytes):
    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
        if isinstance(parsed, dict) and isinstance(parsed.get("info"), dict):
            info = parsed["info"]
            name = info.get("name")
            return {
                "name": name.strip() if isinstance(name, str) else "",
                "type": str(info.get("type") or "").strip(),
                "update_time": str(info.get("update_time") or "").strip(),
            }
    except (UnicodeDecodeError, ValueError):
        pass
    return {"name": "", "type": "", "update_time": ""}


def _match_wanted_scripts(remote_files, only):
    """Match wanted subscriptions by exact filename, stem, Windows case-insensitive name, or info.name."""
    selected = {}
    missing = set()
    fold_map = {name.casefold(): name for name in remote_files}
    stem_map = {name[:-5]: name for name in remote_files if name.lower().endswith(".json")}
    stem_fold_map = {stem.casefold(): fname for stem, fname in stem_map.items()}
    info_name_map = {}
    info_name_fold_map = {}
    for fname, raw in remote_files.items():
        display_name = _extract_script_meta(raw)["name"]
        if display_name:
            info_name_map.setdefault(display_name, fname)
            info_name_fold_map.setdefault(display_name.casefold(), fname)

    for wanted in only:
        bare = wanted[:-5] if wanted.lower().endswith(".json") else wanted
        canonical = None
        if wanted in remote_files:
            canonical = wanted
        elif bare in stem_map:
            canonical = stem_map[bare]
        elif bare in info_name_map:
            canonical = info_name_map[bare]
        elif os.name == "nt":
            if wanted.casefold() in fold_map:
                canonical = fold_map[wanted.casefold()]
            elif bare.casefold() in stem_fold_map:
                canonical = stem_fold_map[bare.casefold()]
            elif bare.casefold() in info_name_fold_map:
                canonical = info_name_fold_map[bare.casefold()]
        if canonical is not None:
            selected[canonical] = remote_files[canonical]
        else:
            missing.add(wanted)
    return selected, missing


def _local_script_exists(name):
    if os.path.isfile(os.path.join(SCRIPTS_DIR, name)):
        return True
    if os.name == "nt" and os.path.isdir(SCRIPTS_DIR):
        target = name.casefold()
        return any(entry.casefold() == target for entry in os.listdir(SCRIPTS_DIR))
    return False


def sync_scripts(force=False, only=None):
    # Validate the subscription before starting network/file operations.
    if only is not None and not all(_safe_filename(name) for name in only):
        raise ValueError("订阅名称无效")

    saved = _load_scripts_state()
    remote_sha, remote_etag = fetch_scripts_commit()
    if remote_sha and not force:
        if saved.get("commit_sha") == remote_sha:
            saved_files = saved.get("files") if isinstance(saved.get("files"), list) else []
            if only:
                if (saved.get("scope") == "only" and saved.get("wanted") == list(only)
                        and saved_files and all(_local_script_exists(name) for name in saved_files)):
                    log("路线仓库无新提交（%s），订阅脚本已是最新，跳过下载。" % remote_sha[:7])
                    return {"added": 0, "updated": 0, "same": len(saved_files), "failed": 0, "skipped_download": True}
                if all(_local_script_exists(name) for name in only):
                    log("路线仓库无新提交（%s），订阅脚本已是最新，跳过下载。" % remote_sha[:7])
                    return {"added": 0, "updated": 0, "same": len(only), "failed": 0, "skipped_download": True}
            else:
                if saved.get("scope") == "all" and saved_files and all(_local_script_exists(name) for name in saved_files):
                    log("路线仓库无新提交（%s），全部 %d 条路线已是最新，跳过下载。" % (remote_sha[:7], len(saved_files)))
                    return {"added": 0, "updated": 0, "same": len(saved_files), "failed": 0, "skipped_download": True}

    targeted = _download_scripts_targeted(remote_sha, only) if (only and remote_sha) else None
    if targeted is not None:
        remote_files = targeted
        missing = set()
    else:
        remote_files = download_scripts_archive(commit_sha=remote_sha) if remote_sha else download_scripts_archive()
        if only:
            remote_files, missing = _match_wanted_scripts(remote_files, only)
        else:
            missing = set()
    counts = {"added": 0, "updated": 0, "same": 0, "removed": 0, "failed": len(missing)}
    if missing:
        log("订阅脚本在上游缺失：%s" % "、".join(sorted(missing)), "WARN")
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    backup = os.path.join(BACKUP_DIR, "scripts-%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:8]))
    backed_up_any = False
    synced_hashes = {}
    for name, remote in remote_files.items():
        try:
            if not _safe_filename(name):
                raise ValueError("路线文件名无效")
            parsed = json.loads(remote.decode("utf-8-sig"))
            if not isinstance(parsed, dict):
                raise ValueError("路线 JSON 根节点应为对象")
            if "info" in parsed and not isinstance(parsed["info"], dict):
                raise ValueError("路线 info 字段格式异常")
            destination = os.path.join(SCRIPTS_DIR, name)
            remote_hash = hashlib.sha256(remote).hexdigest()
            if os.path.isfile(destination):
                with open(destination, "rb") as source:
                    previous = source.read()
                if previous == remote and not force:
                    counts["same"] += 1
                    synced_hashes[name] = remote_hash
                    continue
                atomic_write_bytes(os.path.join(backup, name), previous)
                backed_up_any = True
                action = "updated"
            else:
                action = "added"
            atomic_write_bytes(destination, remote)
            synced_hashes[name] = remote_hash
            counts[action] += 1
            log("%s路线：%s" % ("新增" if action == "added" else "更新", name))
        except (OSError, ValueError) as exc:
            counts["failed"] += 1
            log("路线 %s 同步失败，原文件已保留：%s" % (name, exc), "ERROR")

    # On full sync, safely archive obsolete upstream-removed scripts only if untouched locally.
    if not only and counts["failed"] == 0:
        prev_hashes = saved.get("file_hashes") if isinstance(saved.get("file_hashes"), dict) else {}
        for old_name, old_sha in prev_hashes.items():
            if old_name in remote_files or not _safe_filename(old_name):
                continue
            old_path = os.path.join(SCRIPTS_DIR, old_name)
            if not os.path.isfile(old_path):
                continue
            try:
                if sha256_file(old_path) == old_sha:
                    with open(old_path, "rb") as source:
                        atomic_write_bytes(os.path.join(backup, old_name), source.read())
                    backed_up_any = True
                    _retry_fs(os.remove, old_path)
                    counts["removed"] += 1
                    log("归档上游已移除路线：%s" % old_name)
                else:
                    log("上游已移除 %s，但本地已修改，保留本地文件。" % old_name)
            except OSError as exc:
                log("清理旧路线 %s 失败：%s" % (old_name, exc), "WARN")

    if backed_up_any:
        _prune_script_backups()
    if remote_sha and counts["failed"] == 0:
        state_payload = {
            "commit_sha": remote_sha,
            "etag": remote_etag,
            "scope": "only" if only else "all",
            "files": sorted(remote_files.keys()),
            "file_hashes": synced_hashes,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        if only:
            state_payload["wanted"] = list(only)
        atomic_write_json(SCRIPTS_STATE, state_payload)
    summary = "路线同步：新增 %(added)d / 更新 %(updated)d / 相同 %(same)d"
    if counts["removed"]:
        summary += " / 归档清理 %(removed)d"
    summary += " / 失败 %(failed)d"
    log(summary % counts)
    return counts


def list_remote_scripts():
    """Fetch and display all available scripts from WhimboxScripts with UI info.name."""
    remote_files = download_scripts_archive()
    log("远端公开路线共 %d 条（支持按文件名或显示名称订阅）：" % len(remote_files))
    for fname in sorted(remote_files):
        meta = _extract_script_meta(remote_files[fname])
        display = meta["name"] or "-"
        kind = meta["type"] or "-"
        updated = meta["update_time"] or "-"
        print("  %s | 显示名: %s | 类型: %s | 更新: %s" % (fname, display, kind, updated), flush=True)
    return 0


def check_self_update():
    """Check tesly03/whimbox-updater releases.atom for newer updater versions (zero API quota)."""
    last_error = None
    for prefix in _active_proxies(include_direct=True):
        try:
            raw, _, _ = _http_bytes_conditional(
                prefix + SELF_RELEASES_ATOM_URL,
                timeout=12,
                headers={"Accept": "application/atom+xml, application/xml, text/xml"},
                bypass_proxy=_should_bypass_proxy_for_prefix(prefix),
            )
            releases = _parse_releases_atom(raw)
            if releases:
                latest_tag = (releases[0].get("tag_name") or "").lstrip("v")
                if latest_tag and vtuple(latest_tag) > vtuple(VERSION):
                    log("发现新版更新器：%s -> %s（https://github.com/tesly03/whimbox-updater/releases）"
                        % (VERSION, latest_tag))
                else:
                    log("更新器已是最新版本（%s）。" % VERSION)
                return 0
        except (OSError, ValueError, ET.ParseError) as exc:
            _mark_proxy_failed(prefix, exc)
            last_error = exc
    log("检查更新器自身版本失败：%s" % last_error, "WARN")
    return 1


def _frontend_install_cmdline(exe_path, app_dir):
    """Build NSIS silent installer command line. /D= must be final and unquoted per NSIS spec."""
    target = os.path.abspath(app_dir)
    if any(ord(ch) >= 128 for ch in target) or any(ch in target for ch in '"\r\n\x00'):
        raise ValueError("官方前端安装器仅支持纯英文且不含引号的路径：%s" % target)
    return '"%s" /S /D=%s' % (os.path.abspath(exe_path), target)


def install_frontend(exe_path, expected_ver):
    if not os.path.isfile(exe_path):
        return False
    log("正在静默安装前端到 %s，请等待安装进程结束。" % APP_DIR)
    emit_progress(stage="正在静默安装奇想盒前端客户端…", detail=APP_DIR, indeterminate=True)
    installer_cwd = os.path.dirname(os.path.abspath(exe_path))
    installer_env = _env_for_frontend()
    try:
        cmdline = _frontend_install_cmdline(exe_path, APP_DIR)
        if os.name == "nt":
            process = subprocess.run(
                cmdline, timeout=420, env=installer_env, cwd=installer_cwd,
                **_subprocess_window_kwargs(),
            )
        else:
            process = subprocess.run(
                [exe_path, "/S", "/D=" + APP_DIR], timeout=420, env=installer_env, cwd=installer_cwd,
                **_subprocess_window_kwargs(),
            )
        if process.returncode != 0:
            log("前端安装器返回错误：%s" % process.returncode, "ERROR")
            return False
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        log("前端安装进程异常：%s" % exc, "ERROR")
        return False
    got = frontend_version()
    ok = got != "unknown" and vtuple(got) >= vtuple(expected_ver)
    log("前端安装%s：当前 %s，目标 %s" % ("已验证" if ok else "验证失败", got, expected_ver), "INFO" if ok else "ERROR")
    return ok


def _safe_extract_zip(zip_path, target_dir, max_bytes=1536 * 1024 * 1024):
    """Safely extract zip archive into target_dir with Zip-Slip protection and progress updates."""
    norm_root = os.path.normcase(os.path.abspath(target_dir))
    os.makedirs(target_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as archive:
        entries = archive.infolist()
        total_uncompressed = sum(max(0, item.file_size) for item in entries)
        if total_uncompressed > max_bytes:
            raise ValueError("压缩包解压大小超过安全上限：%s" % zip_path)
        if archive.testzip() is not None:
            raise ValueError("压缩包校验损坏：%s" % zip_path)
        extracted_bytes = 0
        last_emit = 0.0
        for item in entries:
            rel_name = item.filename.replace("\\", "/")
            if not rel_name or rel_name.startswith("/"):
                raise ValueError("压缩包包含非法绝对路径：%s" % item.filename)
            dest_path = os.path.abspath(os.path.join(target_dir, *rel_name.split("/")))
            if os.path.commonpath([os.path.normcase(dest_path), norm_root]) != norm_root:
                raise ValueError("压缩包包含越界路径：%s" % item.filename)
            if item.is_dir() or rel_name.endswith("/"):
                os.makedirs(dest_path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            with archive.open(item, "r") as src, open(dest_path, "wb") as dst:
                while True:
                    block = src.read(CHUNK)
                    if not block:
                        break
                    dst.write(block)
                    extracted_bytes += len(block)
            now = time.monotonic()
            if total_uncompressed > 0 and now - last_emit >= 0.2:
                pct = min(100, int(extracted_bytes * 100 / total_uncompressed))
                emit_progress(
                    percent=pct,
                    detail="正在解压内置 Python 环境 · %d%% (%s / %s)" % (
                        pct, _format_size(extracted_bytes), _format_size(total_uncompressed)
                    ),
                    indeterminate=False,
                )
                last_emit = now
    emit_progress(percent=100, detail="内置 Python 压缩包解压完成", indeterminate=False)


def _enable_site_in_pth(python_dir):
    """Ensure python*._pth enables site-packages (matching whimbox_app build-app.yml)."""
    os.makedirs(os.path.join(python_dir, "Lib", "site-packages"), exist_ok=True)
    for pth_path in glob.glob(os.path.join(python_dir, "python*._pth")):
        try:
            with open(pth_path, "r", encoding="utf-8", errors="replace") as src:
                lines = src.read().splitlines()
            changed = False
            new_lines = []
            saw_import_site = False
            for line in lines:
                stripped = line.strip()
                if re.fullmatch(r"#\s*import\s+site", stripped):
                    new_lines.append("import site")
                    changed = True
                    saw_import_site = True
                else:
                    if stripped == "import site":
                        saw_import_site = True
                    new_lines.append(line)
            if not saw_import_site:
                new_lines.append("import site")
                changed = True
            if changed:
                atomic_write_bytes(pth_path, ("\n".join(new_lines) + "\n").encode("utf-8"))
        except OSError:
            continue


def _download_generic_file(urls, dest_path, expected_sha256=None, max_bytes=64 * 1024 * 1024, label="运行组件"):
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    if expected_sha256 and os.path.isfile(dest_path):
        try:
            if sha256_file(dest_path).lower() == expected_sha256.lower():
                return dest_path
        except OSError:
            pass

    expanded_entries = []
    seen_urls = set()
    for raw_url in urls:
        if "githubusercontent.com/" in raw_url or "github.com/" in raw_url:
            for prefix in _active_proxies(include_direct=True):
                cand = prefix + raw_url
                if cand not in seen_urls:
                    seen_urls.add(cand)
                    expanded_entries.append((cand, _should_bypass_proxy_for_prefix(prefix)))
        else:
            if raw_url not in seen_urls:
                seen_urls.add(raw_url)
                expanded_entries.append((raw_url, _NET_PROXY_MODE == NET_PROXY_MODE_NONE))

    last_exc = None
    part_path = dest_path + ".part"
    for candidate_url, bypass in expanded_entries:
        try:
            log("正在下载%s：%s" % (label, candidate_url))
            emit_progress(detail="正在下载%s…" % label, indeterminate=True)
            req = urllib.request.Request(candidate_url, headers={"User-Agent": UA})
            digest = hashlib.sha256()
            total = 0
            with _urlopen(req, timeout=25, bypass_proxy=bypass) as resp, open(part_path, "wb") as out:
                content_len = (resp.headers.get("Content-Length") or "") if getattr(resp, "headers", None) else ""
                expected_len = int(content_len) if content_len.isdigit() else 0
                started = time.monotonic()
                last_emit = 0.0
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("%s超过预期大小限制" % label)
                    digest.update(chunk)
                    out.write(chunk)
                    now = time.monotonic()
                    if now - last_emit >= 0.25:
                        speed = total / max(0.05, now - started)
                        if expected_len > 0:
                            pct = min(100, int(total * 100 / expected_len))
                            emit_progress(
                                percent=pct,
                                detail="%s · %d%% (%s / %s) · %s" % (
                                    label, pct, _format_size(total), _format_size(expected_len), _format_speed(speed)
                                ),
                                indeterminate=False,
                            )
                        else:
                            emit_progress(
                                detail="%s · %s · %s" % (label, _format_size(total), _format_speed(speed)),
                                indeterminate=True,
                            )
                        last_emit = now
            if expected_sha256 and digest.hexdigest().lower() != expected_sha256.lower():
                raise ValueError("%s SHA256 校验不匹配" % label)
            _retry_fs(os.replace, part_path, dest_path)
            return dest_path
        except (OSError, ValueError) as exc:
            last_exc = exc
            log("%s下载通道失败：%s" % (label, str(exc)[:180]), "WARN")
            if os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
    raise RuntimeError("无法下载%s：%s" % (label, last_exc))


def _bootstrap_pip_in_embedded_python():
    """Install pip, setuptools, and wheel into PY_EXE using get-pip.py and domestic PyPI mirrors."""
    emit_progress(stage="正在初始化内置 Python 的 pip 工具链…", indeterminate=True)
    get_pip_path = os.path.join(DOWNLOAD_DIR, "get-pip.py")
    _download_generic_file(GET_PIP_URLS, get_pip_path, expected_sha256=None, max_bytes=16 * 1024 * 1024, label="pip 引导脚本")
    for mirror in [*PIP_MIRRORS, ""]:
        cmd = [PY_EXE, "-s", get_pip_path, "--disable-pip-version-check", "--no-warn-script-location"]
        if mirror:
            cmd += ["-i", mirror]
        cmd += ["pip", "setuptools", "wheel"]
        ok, _ = run_cmd(cmd, timeout=360)
        if ok:
            return True
        log("通过镜像初始化 pip 失败（%s），尝试下一个源…" % (mirror or "PyPI 默认源"), "WARN")
    raise RuntimeError("内置 Python 的 pip 工具链初始化失败，请检查网络连接。")


def _embedded_python_needs_repair():
    """Return True if PY_EXE is missing, or if a bundled Python*.zip exists while pip is missing."""
    if not os.path.isfile(PY_EXE):
        return True
    if _find_bundled_python_zip(APP_DIR) is not None:
        has_pip = (
            os.path.isdir(os.path.join(SITE_PACKAGES, "pip"))
            or bool(glob.glob(os.path.join(SITE_PACKAGES, "pip-*.dist-info")))
        )
        if not has_pip:
            return True
    return False


def ensure_embedded_python():
    """Ensure APP_DIR/python-embedded/python.exe + pip are ready (extract bundled zip or download official embeddable)."""
    if not _embedded_python_needs_repair():
        return True

    os.makedirs(APP_DIR, exist_ok=True)
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    python_dir = os.path.dirname(os.path.abspath(PY_EXE))
    bundled_zip = _find_bundled_python_zip(APP_DIR)

    if bundled_zip:
        log("检测到前端自带 Python 运行包（%s），正在自动解压部署 python-embedded…" % os.path.basename(bundled_zip))
        emit_progress(stage="正在解压内置 Python 运行环境…", percent=0, detail=os.path.basename(bundled_zip), indeterminate=False)
        archive_to_extract = bundled_zip
        need_pip_bootstrap = False
    else:
        if os.name != "nt":
            raise RuntimeError("未找到内置 Python 环境（%s），独立下载 Windows 嵌入式 Python 仅支持在 Windows 上执行。" % PY_EXE)
        log("未发现前端内置 Python312.zip，正在下载官方 Python %s 嵌入式运行时…" % EMBED_PYTHON_VERSION)
        emit_progress(stage="正在下载官方 Python %s 嵌入式环境…" % EMBED_PYTHON_VERSION, percent=0, indeterminate=False)
        embed_dest = os.path.join(DOWNLOAD_DIR, "python-%s-embed-amd64.zip" % EMBED_PYTHON_VERSION)
        archive_to_extract = _download_generic_file(
            EMBED_PYTHON_URLS,
            embed_dest,
            expected_sha256=EMBED_PYTHON_SHA256,
            max_bytes=64 * 1024 * 1024,
            label="Python %s 嵌入式运行时" % EMBED_PYTHON_VERSION,
        )
        need_pip_bootstrap = True

    stage_root = tempfile.mkdtemp(prefix=".python-stage-", dir=APP_DIR)
    backup_old = None
    try:
        _safe_extract_zip(archive_to_extract, stage_root)
        inner_dir = stage_root
        entries = os.listdir(stage_root)
        if len(entries) == 1 and os.path.isdir(os.path.join(stage_root, entries[0])):
            candidate_inner = os.path.join(stage_root, entries[0])
            if os.path.isfile(os.path.join(candidate_inner, "python.exe")):
                inner_dir = candidate_inner
        stage_py = os.path.join(inner_dir, os.path.basename(PY_EXE))
        if not os.path.isfile(stage_py):
            raise RuntimeError("解压后的内置 Python 目录缺少 %s" % os.path.basename(PY_EXE))
        _enable_site_in_pth(inner_dir)

        if os.path.isdir(python_dir):
            backup_old = os.path.join(APP_DIR, ".python-old-%s" % uuid.uuid4().hex[:8])
            _retry_fs(os.replace, python_dir, backup_old)
        _retry_fs(os.replace, inner_dir, python_dir)
        if backup_old and os.path.isdir(backup_old):
            shutil.rmtree(backup_old, ignore_errors=True)
            backup_old = None
    except Exception:
        if backup_old and os.path.isdir(backup_old) and not os.path.exists(python_dir):
            try:
                _retry_fs(os.replace, backup_old, python_dir)
            except OSError:
                pass
        raise
    finally:
        if os.path.isdir(stage_root):
            shutil.rmtree(stage_root, ignore_errors=True)

    has_pip = (
        os.path.isdir(os.path.join(SITE_PACKAGES, "pip"))
        or bool(glob.glob(os.path.join(SITE_PACKAGES, "pip-*.dist-info")))
    )
    if need_pip_bootstrap or (os.name == "nt" and not has_pip):
        _bootstrap_pip_in_embedded_python()
    log("内置 Python 运行环境已就绪：%s" % PY_EXE)
    return True


def save_state(data):
    try:
        old = _read_json(STATE_FILE)
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}
    for key in ("backend_error", "frontend_error", "scripts_error", "rollback_error", "scripts"):
        old.pop(key, None)
    old.update(data)
    old["last_check"] = datetime.now().isoformat(timespec="seconds")
    old["updater_version"] = VERSION
    atomic_write_json(STATE_FILE, old)


def _migrate_legacy_data():
    legacy = os.path.join(SCRIPT_DIR, "_data")
    if os.path.abspath(legacy) == DATA_DIR:
        return
    for name in ("watchlist.json", "releases_cache.json"):
        source = os.path.join(legacy, name)
        target = os.path.join(DATA_DIR, name)
        if os.path.isfile(source) and not os.path.exists(target):
            with open(source, "rb") as stream:
                atomic_write_bytes(target, stream.read())
            log("已迁移旧版配置：%s" % name)


def _validate_app():
    missing = [path for path in (PY_EXE, ASAR) if not os.path.isfile(path)]
    if missing:
        raise ValueError("未找到奇想盒安装：%s。请先执行完整安装，或使用 --app-dir 指定已有安装目录。" % APP_DIR)


def _needs_elevation(args):
    if (os.name != "nt" or args.no_elevate or args.check or args.list_scripts
            or args.check_self or getattr(args, "verify_download", False)
            or getattr(args, "test_channels", False)):
        return False
    if args.install_frontend:
        return True
    if not args.rollback and not args.scripts_only and not getattr(args, "no_frontend", False):
        if not frontend_installed(APP_DIR):
            return True
    if args.rollback:
        targets = [SITE_PACKAGES]
    elif args.scripts_only:
        targets = [SCRIPTS_DIR]
    else:
        targets = [APP_DIR]
        if not args.no_backend:
            targets.append(SITE_PACKAGES)
        if not args.no_scripts:
            targets.append(SCRIPTS_DIR)
    return not all(_dir_is_writable(path) for path in targets)


def _parser():
    parser = argparse.ArgumentParser(
        description="Whimbox 奇想盒完整安装与更新助手（图形界面 + 命令行双模独立版）",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version="Whimbox Updater " + VERSION)
    parser.add_argument("--gui", action="store_true", help="打开原生图形界面（直接双击 EXE 时默认启用）")
    parser.add_argument("--cli", action="store_true", help="使用命令行模式执行自动检测、完整安装或更新")
    parser.add_argument("--smoke-test-gui", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--progress-log", help=argparse.SUPPRESS)
    parser.add_argument("--app-dir", help="奇想盒安装目录；默认全盘与注册表自动检测（未安装时默认 C:\\Program Files\\whimbox_app）")
    parser.add_argument("--data-dir", help="配置、缓存、日志和备份目录；默认使用用户数据目录")
    parser.add_argument("--print-app-dir", action="store_true", help="输出自动识别到的奇想盒安装目录路径并退出")
    parser.add_argument("--print-data-dir", action="store_true", help="输出数据目录路径并退出")
    parser.add_argument("--check", action="store_true", help="仅检查本地与远端前后端版本，不修改安装")
    parser.add_argument("--check-self", action="store_true", help="检查更新器本身是否有新版本并退出")
    parser.add_argument("--list-scripts", action="store_true", help="列出远端可用公开路线（含文件名与界面显示名）并退出")
    parser.add_argument("--verify-download", action="store_true", help="下载固定公开样本到临时目录并校验 SHA256（不修改奇想盒目录）")
    parser.add_argument("--test-channels", action="store_true", help="检测当前配置下各下载通道的连通性、延迟与 HTTP 206 分段能力")
    parser.add_argument("--no-frontend", action="store_true", help="跳过 Electron 前端检查与安装（默认自动安装缺失或过期前端）")
    parser.add_argument("--no-backend", action="store_true", help="跳过内置 Python 与后端 wheel 安装/更新")
    parser.add_argument("--no-scripts", action="store_true", help="跳过路线同步")
    parser.add_argument("--scripts-only", action="store_true", help="仅同步路线脚本，不更新前后端")
    parser.add_argument("--watch", metavar="名字,名字", help="设置订阅（支持文件名或界面显示名）；空字符串表示全量")
    parser.add_argument("--all-scripts", action="store_true", help="本次忽略订阅，进行全量同步")
    parser.add_argument("--edit-subscriptions", action="store_true", help="打开订阅配置，保存关闭后仅同步路线")
    parser.add_argument("--force", action="store_true", help="相同版本也强制重装后端或强制重拉路线")
    parser.add_argument("--sync-deps", action="store_true", help="强制通过国内 PyPI 镜像同步第三方依赖（全新安装与新增依赖时默认自动启用）")
    parser.add_argument("--no-sync-deps", action="store_true", help="严格禁止联网同步第三方依赖（仅离线安装 wheel 本体）")
    parser.add_argument("--install-frontend", action="store_true", help="兼容参数：确保检查并安装新版前端（v2.0 起默认开启）")
    parser.add_argument("--rollback", action="store_true", help="恢复最近一次完整后端备份")
    parser.add_argument("--stop-running", action="store_true", help="更新或回滚前自动结束运行中的奇想盒前后端进程")
    parser.add_argument("--no-kill-orphan-backend", action="store_true", help="禁止自动清理前端退出后残留的后台 python.exe 进程")
    parser.add_argument("--direct", action="store_true", help="仅直连 GitHub，不使用第三方下载代理")
    parser.add_argument("--proxy", action="append", metavar="URL", help="自定义 HTTPS 下载代理前缀（可多次指定）")
    parser.add_argument(
        "--source-mode",
        choices=VALID_SOURCE_MODES,
        help="下载通道模式：auto（智能选择）、direct（官方直连）、public（公共加速源）、custom（自定义加速源）",
    )
    parser.add_argument(
        "--concurrency",
        choices=("auto", "1", "2", "4", "8"),
        help="大文件下载并发分段数：auto（默认 4 段）、1、2、4、8",
    )
    parser.add_argument(
        "--custom-type",
        choices=VALID_CUSTOM_TYPES,
        help="自定义加速源类型：prefix（HTTPS 代理前缀）或 edgeone_v7（自建 EdgeOne V7 短期签名）",
    )
    parser.add_argument(
        "--custom-endpoint",
        metavar="URL",
        help="自定义加速源地址（prefix 填 HTTPS 前缀或含 {url}/{url_encoded}/{host}/{path} 模板；edgeone_v7 填自定义 HTTPS 域名）",
    )
    parser.add_argument(
        "--net-proxy",
        metavar="system|none|URL",
        help="网络代理：system（跟随系统代理，默认）、none（直连本机网卡）或手动地址（如 127.0.0.1:10809、socks5://127.0.0.1:10808）",
    )
    parser.add_argument("--no-fallback", action="store_true", help="公共/自定义加速源失败时不回退其他通道")
    parser.add_argument("--quiet", action="store_true", help="减少控制台输出，仍记录日志")
    parser.add_argument("--no-elevate", action="store_true", help="跳过自动提权，供已提权任务使用")
    parser.add_argument("--pause", action="store_true", help="完成后等待回车，供批处理或控制台双击使用（--quiet 时自动跳过）")
    return parser


def _execute(args):
    if args.install_frontend and args.no_frontend:
        raise ValueError("--install-frontend 与 --no-frontend 不能同时使用。")
    if args.sync_deps and args.no_sync_deps:
        raise ValueError("--sync-deps 与 --no-sync-deps 不能同时使用。")

    if args.check_self:
        return check_self_update()
    if args.list_scripts:
        os.makedirs(DATA_DIR, exist_ok=True)
        return list_remote_scripts()
    if getattr(args, "test_channels", False):
        log("网络代理：%s" % describe_net_proxy_status())
        results = test_download_connectivity()
        if not results:
            log("当前模式下没有可测试的下载通道，请检查自定义加速源设置。", "WARN")
            return 1
        any_ok = False
        for item in results:
            route = "直连网卡" if item.get("bypass_proxy") else ("走代理" if active_net_proxy_url(bypass_proxy=False) else "直连网卡")
            if item["ok"]:
                any_ok = True
                cap = "支持 206 分段" if item["supports_range"] else "仅单连接 (HTTP 200)"
                log("通道可用：%s（%s） · %s · %d ms" % (item["label"], route, cap, item["latency_ms"]))
            else:
                log("通道不可用：%s（%s） · %s" % (item["label"], route, item["error"] or "失败"), "WARN")
        return 0 if any_ok else 1
    if getattr(args, "verify_download", False):
        return verify_sample_download()

    if args.check and (args.rollback or args.watch is not None or args.edit_subscriptions
                       or args.install_frontend or args.sync_deps):
        raise ValueError("--check 请单独使用，避免与安装、配置或回滚操作混用。")
    if args.scripts_only and (args.no_scripts or args.install_frontend or args.rollback):
        raise ValueError("--scripts-only 不能与 --no-scripts、--install-frontend 或 --rollback 同时使用。")
    if args.rollback:
        _validate_app()

    os.makedirs(DATA_DIR, exist_ok=True)

    # Edit/save user configuration BEFORE any elevation so Notepad never runs as Administrator.
    did_config_edit = False
    if args.edit_subscriptions or args.watch is not None:
        with UpdateLock(os.path.join(DATA_DIR, "updater.lock")):
            _migrate_legacy_data()
            if args.edit_subscriptions:
                if os.name != "nt":
                    raise ValueError("订阅编辑器入口用于 Windows；其他平台可直接编辑配置。")
                if not os.path.isfile(WATCHLIST_FILE):
                    save_watchlist([])
                subprocess.run(["notepad.exe", WATCHLIST_FILE], check=True)
                load_watchlist()  # Stop before elevation or sync if the saved JSON is invalid.
                args.scripts_only = True
                args.no_scripts = False
                did_config_edit = True
            if args.watch is not None:
                names = [name.strip() for name in args.watch.replace("，", ",").split(",") if name.strip()]
                save_watchlist(names)
                if not names:
                    log("已清空订阅限制（切换为全量同步，下次同步或执行 --scripts-only 时生效）：%s" % WATCHLIST_FILE)
                    return 0
                log("订阅已保存：%s" % WATCHLIST_FILE)
                if args.no_scripts:
                    return 0
                args.scripts_only = True
                did_config_edit = True

    if _needs_elevation(args):
        ensure_admin(strip_config_edit=did_config_edit)

    with UpdateLock(os.path.join(DATA_DIR, "updater.lock")) as lock:
        _migrate_legacy_data()
        _prune_logs()
        if args.rollback:
            emit_progress(stage="正在回滚后端至最近一次完整备份…", indeterminate=True)
            _ensure_whimbox_not_running(
                stop_orphans=not args.no_kill_orphan_backend,
                stop_running=args.stop_running,
            )
            ok = rollback_backend(backend_version())
            save_state({
                "run_id": uuid.uuid4().hex,
                "backend_version": backend_version(),
                "frontend_version": frontend_version(),
                "status": "rolled_back" if ok else "failed",
                **({"last_rollback": datetime.now().isoformat(timespec="seconds")}
                   if ok else {"rollback_error": "手动回滚失败，请查看日志。"}),
            })
            emit_progress(
                stage="后端回滚完成" if ok else "后端回滚失败",
                percent=100 if ok else 0,
                indeterminate=False,
                status="success" if ok else "failed",
            )
            return 0 if ok else 1
        if args.scripts_only:
            return _sync_scripts_only(args)
        return _update(args, lock=lock)


def _sync_scripts_only(args):
    emit_progress(stage="正在同步公开路线脚本…", indeterminate=True)
    result = {
        "run_id": uuid.uuid4().hex,
        "backend_version": backend_version(),
        "frontend_version": frontend_version(),
        "status": "success",
    }
    try:
        only = None if args.all_scripts else (load_watchlist() or None)
        result["scripts"] = sync_scripts(force=args.force, only=only)
        if result["scripts"]["failed"]:
            result["scripts_error"] = "%d 个路线脚本同步失败" % result["scripts"]["failed"]
    except Exception as exc:
        result["scripts_error"] = str(exc)
        log("路线同步失败：%s" % exc, "ERROR")
    failed = "scripts_error" in result
    result["status"] = "failed" if failed else "success"
    save_state(result)
    emit_progress(
        stage="路线同步存在失败" if failed else "路线同步完成",
        percent=100,
        indeterminate=False,
        status="failed" if failed else "success",
    )
    log("%s。日志与状态目录：%s" % ("路线同步存在失败" if failed else "路线同步完成", DATA_DIR),
        "ERROR" if failed else "INFO")
    return 1 if failed else 0


def _update(args, lock=None):
    fe_present = frontend_installed(APP_DIR)
    py_present = os.path.isfile(PY_EXE)
    fver = frontend_version() if fe_present else "unknown"
    bver = backend_version() if (py_present or os.path.isdir(SITE_PACKAGES)) else "unknown"
    if not fe_present and not py_present and bver == "unknown":
        log("本地尚未安装奇想盒（目标目录：%s），准备执行从零自动安装。" % APP_DIR)
    else:
        log("本地版本：前端 %s / 后端 %s（目录：%s）" % (fver, bver, APP_DIR))

    emit_progress(stage="正在查询奇想盒最新 Release 版本…", indeterminate=True)
    releases = fetch_releases()
    whl_release, wheel, wheel_version = pick_asset(releases, ".whl", _WHL_PATTERNS)
    exe_release, executable, exe_version = pick_asset(releases, ".exe", _EXE_PATTERNS)
    if wheel is None and not args.no_backend:
        raise RuntimeError("Release 中没有找到有效后端 wheel；已保留当前安装。")

    result = {
        "run_id": uuid.uuid4().hex,
        "backend_version": bver,
        "frontend_version": fver,
        "latest_release": releases[0].get("tag_name"),
        "latest_whl": wheel_version,
        "latest_exe": exe_version,
        "status": "success",
    }

    want_frontend = bool(args.install_frontend or not getattr(args, "no_frontend", False))
    fe_update_available = bool(
        executable is not None and (not fe_present or vtuple(exe_version) > vtuple(fver))
    )
    force_fe = bool(
        executable is not None
        and args.force
        and (args.install_frontend or (args.no_backend and args.no_scripts))
    )
    need_frontend = bool(want_frontend and (fe_update_available or force_fe))
    need_python = bool((not args.no_backend) and _embedded_python_needs_repair())
    need_backend = bool(
        (not args.no_backend)
        and (wheel is not None)
        and (not py_present or bver == "unknown" or args.force or vtuple(wheel_version) > vtuple(bver))
    )
    log("远端版本：前端 %s / 后端 %s" % (exe_version or "无安装包", wheel_version or "无安装包"))

    if need_frontend and exe_release:
        notes = _summarize_release_notes(exe_release.get("body"))
        if notes:
            log("前端 %s 更新说明：" % exe_version)
            for line in notes:
                log("  " + line)
    if need_backend and whl_release and whl_release is not exe_release:
        notes = _summarize_release_notes(whl_release.get("body"))
        if notes:
            log("后端 %s 更新说明：" % wheel_version)
            for line in notes:
                log("  " + line)

    if args.check:
        result["backend_update_available"] = need_backend
        result["frontend_update_available"] = fe_update_available
        save_state(result)
        emit_progress(stage="版本检查完成", percent=100, indeterminate=False, status="success")
        log("检查完成，奇想盒安装未修改。")
        return 0

    if need_frontend and not is_ascii_app_dir(APP_DIR):
        raise ValueError("官方前端安装器仅支持纯英文且不含引号的路径：%s（请改用纯英文安装目录，如 D:\\Games\\whimbox_app）" % APP_DIR)

    # Dynamic UAC elevation when an existing writable folder turns out to need NSIS frontend upgrade.
    if (need_frontend
            and os.name == "nt"
            and not args.no_elevate
            and not ctypes.windll.shell32.IsUserAnAdmin()):
        if lock is not None:
            lock.release()
        ensure_admin()

    if need_frontend or need_python or need_backend:
        _ensure_whimbox_not_running(
            stop_orphans=not args.no_kill_orphan_backend,
            stop_running=args.stop_running,
        )

    protected_downloads = []

    # Step 1: Install or upgrade Electron Frontend FIRST (lays down whimbox_app.exe + resources/assets/Python312.zip).
    if need_frontend:
        try:
            emit_progress(stage="正在下载奇想盒前端安装包 (%s)…" % exe_version, percent=0, indeterminate=False)
            destination = os.path.join(DOWNLOAD_DIR, executable["name"])
            protected_downloads.append(destination)
            download_asset(executable["browser_download_url"], destination,
                           executable.get("size"), asset_digest(executable))
            if not install_frontend(destination, exe_version):
                raise RuntimeError("前端安装器或安装后版本验证失败")
            fver = frontend_version()
            result["frontend_version"] = fver
            result["last_frontend_update"] = datetime.now().isoformat(timespec="seconds")
        except Exception as exc:
            result["frontend_error"] = str(exc)
            log("前端安装/更新失败：%s" % exc, "ERROR")
    elif want_frontend and executable is not None:
        log("前端已是最新版本（%s）。" % fver)
    elif fe_update_available:
        log("前端可更新至 %s（当前已传 --no-frontend 跳过前端）。" % exe_version)

    # Step 2: Bootstrap Embedded Python + pip (from resources/assets/Python312.zip or official embeddable fallback).
    abort_backend_after_fresh_fe_failure = (
        "frontend_error" in result and not os.path.isfile(PY_EXE) and _find_bundled_python_zip(APP_DIR) is None
    )
    if abort_backend_after_fresh_fe_failure and not args.no_backend:
        result["backend_error"] = "前端全新安装未完成，已停止后续内置 Python 与后端部署。"
        log(result["backend_error"], "ERROR")
    elif not args.no_backend and _embedded_python_needs_repair():
        try:
            ensure_embedded_python()
            bver = backend_version()
            result["backend_version"] = bver
            need_backend = bool(
                wheel is not None and (bver == "unknown" or args.force or vtuple(wheel_version) > vtuple(bver))
            )
        except Exception as exc:
            result["backend_error"] = str(exc)
            log("内置 Python 运行环境部署失败：%s" % exc, "ERROR")

    # Step 3: Install or upgrade Backend wheel + runtime dependencies.
    if need_backend and "backend_error" not in result:
        backup = None
        installation_started = False
        try:
            emit_progress(stage="正在下载奇想盒后端包 (%s)…" % wheel_version, percent=0, indeterminate=False)
            destination = os.path.join(DOWNLOAD_DIR, wheel["name"])
            protected_downloads.append(destination)
            verified_version = download_asset(wheel["browser_download_url"], destination,
                                              wheel.get("size"), asset_digest(wheel), is_whl=True)
            if verified_version and vtuple(verified_version) != vtuple(wheel_version):
                raise ValueError("wheel 内部版本与文件名不一致，已停止安装。")

            fresh_install = (bver == "unknown")
            if getattr(args, "no_sync_deps", False):
                effective_sync_deps = False
                missing_deps = check_wheel_dependencies(destination)
                if missing_deps:
                    raise RuntimeError(
                        "新版本依赖预检未通过（%s），且已指定 --no-sync-deps；当前后端保持原状。去掉 --no-sync-deps 可自动通过国内镜像补齐依赖。"
                        % "; ".join(missing_deps[:8])
                    )
            elif args.sync_deps:
                effective_sync_deps = True
            elif fresh_install:
                effective_sync_deps = True
                log("检测到全新环境（尚未安装奇想盒后端），将自动通过国内 PyPI 镜像安装后端及全部运行依赖。")
            else:
                missing_deps = check_wheel_dependencies(destination)
                if missing_deps:
                    effective_sync_deps = True
                    log("检测到新版后端新增或更新了运行依赖（%s），将自动通过国内 PyPI 镜像补齐。"
                        % "; ".join(missing_deps[:6]))
                else:
                    effective_sync_deps = False

            backup = backup_backend(bver)
            installation_started = True
            if not install_whl(destination, force=args.force, sync_deps=effective_sync_deps):
                raise RuntimeError("后端安装或健康检查失败")
            got = backend_version()
            if vtuple(got) != vtuple(wheel_version):
                raise RuntimeError("安装后版本不符：期望 %s，实际 %s" % (wheel_version, got))
            result.update(backend_version=got, last_backup=backup,
                          last_backend_update=datetime.now().isoformat(timespec="seconds"))
            log("后端安装/更新已完成并验证：%s -> %s" % (bver, got))
            _prune_backups(protected=backup)
        except Exception as exc:
            result["backend_error"] = str(exc)
            log("后端更新失败：%s" % exc, "ERROR")
            if installation_started and backup:
                if not rollback_backend(wheel_version, backup_dir=backup):
                    result["rollback_error"] = "本次备份恢复失败，请查看日志并使用官方安装器修复。"
            else:
                log("安装尚未开始，当前后端保持原状。")
            result["backend_version"] = backend_version()
    elif not args.no_backend and "backend_error" not in result:
        log("后端已是最新版本（%s）。" % bver)

    if protected_downloads:
        _prune_downloads(protected=protected_downloads)

    # Step 4: Sync WhimboxScripts routes.
    if not args.no_scripts:
        try:
            emit_progress(stage="正在增量同步公开路线脚本…", indeterminate=True)
            only = None if args.all_scripts else (load_watchlist() or None)
            result["scripts"] = sync_scripts(force=args.force, only=only)
            if result["scripts"]["failed"]:
                result["scripts_error"] = "%d 个路线脚本同步失败" % result["scripts"]["failed"]
        except Exception as exc:
            result["scripts_error"] = str(exc)
            log("路线同步失败：%s" % exc, "ERROR")

    if _looks_like_whimbox_dir(APP_DIR):
        save_user_settings({"last_app_dir": APP_DIR})

    failed = any(key in result for key in ("backend_error", "frontend_error", "scripts_error", "rollback_error"))
    result["status"] = "failed" if failed else "success"
    save_state(result)
    emit_progress(
        stage="部分步骤失败，请查看下方日志" if failed else "奇想盒已完整安装/更新至最新状态！",
        percent=100,
        detail=APP_DIR,
        indeterminate=False,
        status="failed" if failed else "success",
    )
    log("%s。日志与状态目录：%s" % ("本次存在失败步骤" if failed else "全部操作已完成", DATA_DIR),
        "ERROR" if failed else "INFO")
    if (need_backend and "backend_error" not in result) or (need_frontend and "frontend_error" not in result):
        log("现在可以直接启动奇想盒使用最新版本。")
    return 1 if failed else 0


# ==============================================================================
# Native Windows / Cross-Platform Graphical User Interface (tkinter + ttk)
# ==============================================================================

def _enable_windows_dpi_awareness():
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _hide_own_console_if_standalone():
    """Hide the auto-created console window when double-clicking whimbox-updater.exe in Explorer.

    Never hides the console if launched from an existing cmd.exe / PowerShell session (>1 attached processes).
    """
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        pids = (wintypes.DWORD * 4)()
        count = kernel.GetConsoleProcessList(pids, 4)
        if count == 1:
            hwnd = kernel.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def _open_directory_in_shell(path):
    target = os.path.abspath(path)
    if not os.path.isdir(target):
        parent = os.path.dirname(target)
        if os.path.isdir(parent):
            target = parent
        else:
            os.makedirs(target, exist_ok=True)
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def _launch_whimbox_app(app_dir=None):
    exe = os.path.join(os.path.abspath(app_dir or APP_DIR), "whimbox_app.exe")
    if not os.path.isfile(exe):
        raise FileNotFoundError("未找到奇想盒主程序：%s" % exe)
    clean_env = _env_for_frontend()
    cwd = os.path.dirname(exe)
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        subprocess.Popen([exe], cwd=cwd, env=clean_env, close_fds=True, creationflags=flags)
    else:
        subprocess.Popen([exe], cwd=cwd, env=clean_env, close_fds=True)


def _register_or_remove_daily_task(app_dir, data_dir, time_str="09:00", stop_running=False, no_frontend=False, remove=False):
    """Register or remove WhimboxAutoUpdate scheduled task on Windows (works even from standalone single EXE)."""
    if os.name != "nt":
        raise RuntimeError("每日计划任务仅支持 Windows 系统。")
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", time_str):
        raise ValueError("时间格式必须为 HH:MM（24 小时制），例如 09:00")

    if remove:
        ps_body = "Unregister-ScheduledTask -TaskName 'WhimboxAutoUpdate' -Confirm:$false -ErrorAction Stop"
    else:
        exe_path = sys.executable
        cmd_tokens = []
        if not getattr(sys, "frozen", False):
            cmd_tokens.append(os.path.abspath(__file__))
        cmd_tokens += ["--cli", "--app-dir", os.path.abspath(app_dir), "--data-dir", os.path.abspath(data_dir), "--quiet", "--no-elevate"]
        if stop_running:
            cmd_tokens.append("--stop-running")
        if no_frontend:
            cmd_tokens.append("--no-frontend")
        arg_line = subprocess.list2cmdline(cmd_tokens)
        work_dir = runtime_dir()
        user_id = "%s\\%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", ""))
        user_id = user_id.lstrip("\\")

        def _ps_quote(val):
            return "'" + str(val).replace("'", "''") + "'"

        ps_body = (
            "$ErrorActionPreference = 'Stop'; "
            "$trigger = New-ScheduledTaskTrigger -Daily -At %s; "
            "$action = New-ScheduledTaskAction -Execute %s -Argument %s -WorkingDirectory %s; "
            "$principal = New-ScheduledTaskPrincipal -UserId %s -LogonType Interactive -RunLevel Highest; "
            "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
            "-StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1); "
            "Register-ScheduledTask -TaskName 'WhimboxAutoUpdate' -Action $action -Trigger $trigger "
            "-Principal $principal -Settings $settings -Force | Out-Null"
        ) % (_ps_quote(time_str), _ps_quote(exe_path), _ps_quote(arg_line), _ps_quote(work_dir), _ps_quote(user_id))

    is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    if is_admin:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_body],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            **_subprocess_window_kwargs(),
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "计划任务操作失败").strip())
        return

    fd, temp_ps1 = tempfile.mkstemp(prefix="whimbox-task-", suffix=".ps1")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as out:
            out.write(ps_body + "\n")
        launcher = (
            "$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden "
            "-ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','%s') -Wait -PassThru; "
            "exit $p.ExitCode"
        ) % temp_ps1.replace("'", "''")
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", launcher],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            **_subprocess_window_kwargs(),
        )
        if proc.returncode != 0:
            raise RuntimeError("计划任务管理员授权未完成或注册失败（退出码 %d）。" % proc.returncode)
    finally:
        if os.path.exists(temp_ps1):
            try:
                os.remove(temp_ps1)
            except OSError:
                pass


def _build_gui_classes(tk, ttk, filedialog, messagebox):
    def _fit_window_geometry(win, base_w, base_h, max_ratio=0.90):
        """Auto-fit Tk window to DPI-scaled content so bottom labels/buttons are never clipped."""
        win.update_idletasks()
        req_w = win.winfo_reqwidth()
        req_h = win.winfo_reqheight()
        sw = max(800, win.winfo_screenwidth())
        sh = max(600, win.winfo_screenheight())
        w = min(int(sw * max_ratio), max(base_w, req_w + 28))
        h = min(int(sh * max_ratio), max(base_h, req_h + 28))
        win.geometry("%dx%d" % (w, h))
        win.minsize(min(w, max(480, int(base_w * 0.85))), min(h, max(360, int(base_h * 0.85))))

    class SubscriptionDialog:
        """Searchable multi-select modal for WhimboxScripts subscriptions."""

        def __init__(self, parent_app):
            self.parent_app = parent_app
            self.win = tk.Toplevel(parent_app.root)
            self.win.title("管理公开路线订阅")
            self.win.geometry("760x540")
            self.win.minsize(640, 420)
            self.win.configure(bg="#F4F6FA")
            self.win.transient(parent_app.root)
            self.win.grab_set()

            os.makedirs(DATA_DIR, exist_ok=True)
            try:
                initial_watchlist = load_watchlist()
            except ValueError:
                initial_watchlist = []
            self.mode_var = tk.StringVar(value="selected" if initial_watchlist else "all")
            self.search_var = tk.StringVar(value="")
            self.status_var = tk.StringVar(value="正在加载远端公开路线列表…")
            self.selected_keys = set(initial_watchlist)
            self.all_items = []

            top = tk.Frame(self.win, bg="#F4F6FA", padx=16, pady=12)
            top.pack(fill="x")
            tk.Label(
                top, text="路线脚本同步范围", bg="#F4F6FA", fg="#0F172A",
                font=(parent_app.font_family, 12, "bold"),
            ).pack(anchor="w")

            mode_frame = tk.Frame(top, bg="#F4F6FA", pady=6)
            mode_frame.pack(fill="x")
            ttk.Radiobutton(
                mode_frame, text="全量同步全部公开路线（推荐，省心不漏新路线）",
                variable=self.mode_var, value="all", command=self._refresh_tree_state,
            ).pack(side="left", padx=(0, 18))
            ttk.Radiobutton(
                mode_frame, text="仅同步勾选的订阅路线",
                variable=self.mode_var, value="selected", command=self._refresh_tree_state,
            ).pack(side="left")

            search_bar = tk.Frame(self.win, bg="#F4F6FA", padx=16, pady=4)
            search_bar.pack(fill="x")
            tk.Label(search_bar, text="搜索筛选：", bg="#F4F6FA", fg="#334155", font=(parent_app.font_family, 9)).pack(side="left")
            search_entry = ttk.Entry(search_bar, textvariable=self.search_var)
            search_entry.pack(side="left", fill="x", expand=True, padx=(4, 8))
            self.search_var.trace_add("write", lambda *_: self._populate_tree())
            ttk.Button(search_bar, text="全选当前列表", command=self._select_filtered).pack(side="left", padx=2)
            ttk.Button(search_bar, text="清空选择", command=self._clear_selection).pack(side="left", padx=2)

            table_wrap = tk.Frame(self.win, bg="#FFFFFF", padx=16, pady=6)
            table_wrap.pack(fill="both", expand=True)
            columns = ("checked", "display", "kind", "fname", "updated")
            self.tree = ttk.Treeview(table_wrap, columns=columns, show="headings", selectmode="browse")
            self.tree.heading("checked", text="订阅")
            self.tree.heading("display", text="奇想盒显示名称 (info.name)")
            self.tree.heading("kind", text="类型")
            self.tree.heading("fname", text="仓库文件名")
            self.tree.heading("updated", text="更新时间")
            self.tree.column("checked", width=56, anchor="center", stretch=False)
            self.tree.column("display", width=220, anchor="w")
            self.tree.column("kind", width=80, anchor="center", stretch=False)
            self.tree.column("fname", width=230, anchor="w")
            self.tree.column("updated", width=110, anchor="center", stretch=False)
            yscroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
            self.tree.configure(yscrollcommand=yscroll.set)
            self.tree.pack(side="left", fill="both", expand=True)
            yscroll.pack(side="right", fill="y")
            self.tree.bind("<ButtonRelease-1>", self._on_tree_click)
            self.tree.bind("<space>", self._on_tree_toggle_selected)

            bottom = tk.Frame(self.win, bg="#F4F6FA", padx=16, pady=12)
            bottom.pack(fill="x")
            tk.Label(bottom, textvariable=self.status_var, bg="#F4F6FA", fg="#475569", font=(parent_app.font_family, 9)).pack(side="left")
            ttk.Button(bottom, text="取消", command=self.win.destroy).pack(side="right", padx=(6, 0))
            ttk.Button(bottom, text="保存并立即同步路线", style="Primary.TButton", command=lambda: self._save(sync_now=True)).pack(side="right", padx=6)
            ttk.Button(bottom, text="仅保存设置", command=lambda: self._save(sync_now=False)).pack(side="right")

            threading.Thread(target=self._fetch_remote_worker, daemon=True).start()

        def _fetch_remote_worker(self):
            items = []
            err = None
            try:
                remote_files = download_scripts_archive()
                for fname in sorted(remote_files):
                    meta = _extract_script_meta(remote_files[fname])
                    items.append({
                        "fname": fname,
                        "display": meta["name"] or fname[:-5],
                        "kind": meta["type"] or "-",
                        "updated": meta["update_time"] or "-",
                    })
            except Exception as exc:
                err = str(exc)
                if os.path.isdir(SCRIPTS_DIR):
                    for fname in sorted(os.listdir(SCRIPTS_DIR)):
                        full = os.path.join(SCRIPTS_DIR, fname)
                        if fname.lower().endswith(".json") and os.path.isfile(full):
                            try:
                                raw = open(full, "rb").read()
                            except OSError:
                                raw = b""
                            meta = _extract_script_meta(raw)
                            items.append({
                                "fname": fname,
                                "display": meta["name"] or fname[:-5],
                                "kind": meta["type"] or "-",
                                "updated": meta["update_time"] or "-",
                            })
            try:
                self.win.after(0, lambda: self._on_loaded(items, err))
            except Exception:
                pass

        def _on_loaded(self, items, err):
            if not self.win.winfo_exists():
                return
            self.all_items = items
            # Normalize pre-existing watchlist entries (stem / info.name) to canonical filenames when matched.
            normalized = set()
            by_fname = {it["fname"]: it["fname"] for it in items}
            by_stem = {it["fname"][:-5]: it["fname"] for it in items if it["fname"].lower().endswith(".json")}
            by_disp = {it["display"]: it["fname"] for it in items if it["display"]}
            for key in self.selected_keys:
                bare = key[:-5] if key.lower().endswith(".json") else key
                normalized.add(by_fname.get(key) or by_stem.get(bare) or by_disp.get(bare) or key)
            self.selected_keys = normalized
            self._populate_tree()
            if err:
                self.status_var.set("远端列表拉取失败（已回退显示本地 %d 条路线）：%s" % (len(items), err[:60]))
            else:
                self._update_count_label()

        def _update_count_label(self):
            if self.mode_var.get() == "all":
                self.status_var.set("当前模式：全量同步全部 %d 条公开路线" % len(self.all_items))
            else:
                self.status_var.set("当前模式：已勾选 %d / %d 条订阅路线（点击任意行切换勾选）" % (len(self.selected_keys), len(self.all_items)))

        def _refresh_tree_state(self):
            self._populate_tree()
            self._update_count_label()

        def _populate_tree(self):
            if not self.win.winfo_exists():
                return
            query = self.search_var.get().strip().lower()
            self.tree.delete(*self.tree.get_children())
            for item in self.all_items:
                if query and not any(query in item[field].lower() for field in ("fname", "display", "kind")):
                    continue
                is_checked = (self.mode_var.get() == "all") or (item["fname"] in self.selected_keys)
                mark = "☑" if is_checked else "☐"
                self.tree.insert("", "end", iid=item["fname"], values=(mark, item["display"], item["kind"], item["fname"], item["updated"]))
            self._update_count_label()

        def _toggle_iid(self, iid):
            if not iid:
                return
            if self.mode_var.get() == "all":
                self.mode_var.set("selected")
                self.selected_keys = {iid}
            elif iid in self.selected_keys:
                self.selected_keys.remove(iid)
            else:
                self.selected_keys.add(iid)
            self._populate_tree()

        def _on_tree_click(self, event):
            iid = self.tree.identify_row(event.y)
            if iid:
                self._toggle_iid(iid)

        def _on_tree_toggle_selected(self, _event=None):
            sel = self.tree.selection()
            if sel:
                self._toggle_iid(sel[0])

        def _select_filtered(self):
            self.mode_var.set("selected")
            for iid in self.tree.get_children():
                self.selected_keys.add(iid)
            self._populate_tree()

        def _clear_selection(self):
            self.mode_var.set("selected")
            self.selected_keys.clear()
            self._populate_tree()

        def _save(self, sync_now=False):
            if self.mode_var.get() == "all":
                names = []
            else:
                names = sorted(self.selected_keys)
                if not names:
                    if not messagebox.askyesno("未勾选路线", "当前未勾选任何路线，是否切换为全量同步全部路线？", parent=self.win):
                        return
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                save_watchlist(names)
            except Exception as exc:
                messagebox.showerror("保存订阅失败", str(exc), parent=self.win)
                return
            self.parent_app.refresh_local_cards()
            self.win.destroy()
            if sync_now:
                self.parent_app.start_scripts_only_sync()

    class TaskScheduleDialog:
        """Modal dialog to register or remove the daily WhimboxAutoUpdate scheduled task."""

        def __init__(self, parent_app):
            self.parent_app = parent_app
            self.win = tk.Toplevel(parent_app.root)
            self.win.title("配置每日自动更新任务")
            self.win.geometry("460x290")
            self.win.resizable(False, False)
            self.win.configure(bg="#F4F6FA")
            self.win.transient(parent_app.root)
            self.win.grab_set()

            self.time_var = tk.StringVar(value="09:00")
            self.stop_running_var = tk.BooleanVar(value=False)
            self.include_fe_var = tk.BooleanVar(value=True)

            body = tk.Frame(self.win, bg="#F4F6FA", padx=20, pady=16)
            body.pack(fill="both", expand=True)
            tk.Label(
                body, text="Windows 每日定时自动更新 (WhimboxAutoUpdate)",
                bg="#F4F6FA", fg="#0F172A", font=(parent_app.font_family, 11, "bold"),
            ).pack(anchor="w")
            tk.Label(
                body, text="错过设定时间开机登录时会自动补跑，静默记录日志。",
                bg="#F4F6FA", fg="#475569", font=(parent_app.font_family, 9), pady=4,
            ).pack(anchor="w")

            row = tk.Frame(body, bg="#F4F6FA", pady=8)
            row.pack(fill="x")
            tk.Label(row, text="每日运行时间 (HH:MM)：", bg="#F4F6FA", fg="#1E293B", font=(parent_app.font_family, 9)).pack(side="left")
            ttk.Entry(row, textvariable=self.time_var, width=10).pack(side="left", padx=6)

            ttk.Checkbutton(
                body, text="同时自动更新官方 Electron 前端客户端",
                variable=self.include_fe_var,
            ).pack(anchor="w", pady=3)
            ttk.Checkbutton(
                body, text="若奇想盒正在运行，更新前自动关闭奇想盒 (--stop-running)",
                variable=self.stop_running_var,
            ).pack(anchor="w", pady=3)

            btns = tk.Frame(body, bg="#F4F6FA", pady=12)
            btns.pack(fill="x", side="bottom")
            ttk.Button(btns, text="移除已有任务", command=lambda: self._apply(remove=True)).pack(side="left")
            ttk.Button(btns, text="取消", command=self.win.destroy).pack(side="right", padx=(6, 0))
            ttk.Button(btns, text="保存并注册任务", style="Primary.TButton", command=lambda: self._apply(remove=False)).pack(side="right")
            self.win.resizable(True, True)
            _fit_window_geometry(self.win, 480, 300)

        def _apply(self, remove=False):
            app_dir = self.parent_app.apply_selected_app_dir()
            try:
                _register_or_remove_daily_task(
                    app_dir=app_dir,
                    data_dir=DATA_DIR,
                    time_str=self.time_var.get().strip(),
                    stop_running=self.stop_running_var.get(),
                    no_frontend=not self.include_fe_var.get(),
                    remove=remove,
                )
                msg = "已移除每日自动更新计划任务。" if remove else ("已注册每日 %s 自动更新任务（WhimboxAutoUpdate）。" % self.time_var.get().strip())
                log(msg)
                messagebox.showinfo("计划任务已生效", msg, parent=self.win)
                self.win.destroy()
            except Exception as exc:
                log("计划任务操作失败：%s" % exc, "ERROR")
                messagebox.showerror("计划任务操作失败", str(exc), parent=self.win)

    class DownloadSettingsDialog:
        """Optional advanced dialog for fallback policy, EdgeOne V7 secret storage, and channel diagnostics."""

        def __init__(self, parent_app):
            self.parent_app = parent_app
            self.win = tk.Toplevel(parent_app.root)
            self.win.title("高级下载与加速设置")
            self.win.configure(bg="#F4F6FA")
            self.win.transient(parent_app.root)
            self.win.grab_set()

            cfg = dict(parent_app.download_cfg)
            self.mode_var = tk.StringVar(value=cfg["download_mode"])
            self.conc_label_to_val = {CONCURRENCY_LABELS[v]: v for v in VALID_CONCURRENCIES}
            self.conc_var = tk.StringVar(value=CONCURRENCY_LABELS.get(cfg["download_concurrency"], CONCURRENCY_LABELS[0]))
            self.fallback_var = tk.BooleanVar(value=bool(cfg.get("fallback_on_failure", True)))
            self.custom_type_var = tk.StringVar(value=cfg.get("custom_type", CUSTOM_TYPE_PREFIX))
            self.custom_endpoint_var = tk.StringVar(value=cfg.get("custom_endpoint", ""))
            self.v7_key_var = tk.StringVar(value="")
            self.v7_key_status_var = tk.StringVar(value="")
            self.endpoint_hint_var = tk.StringVar(value="")

            body = tk.Frame(self.win, bg="#F4F6FA", padx=16, pady=12)
            body.pack(fill="both", expand=True)

            # Pack bottom button bar FIRST so it can never be clipped at high DPI.
            bottom = tk.Frame(body, bg="#F4F6FA", pady=4)
            bottom.pack(side="bottom", fill="x")
            ttk.Button(bottom, text="取消", command=self.win.destroy).pack(side="right", padx=(6, 0))
            ttk.Button(bottom, text="保存设置", style="Primary.TButton", command=self._save).pack(side="right")

            tk.Label(
                body, text="下载加速高级设置（普通自定义代理直接填网址即可，无需 V7 密钥）",
                bg="#F4F6FA", fg="#0F172A", font=(parent_app.font_family, 10, "bold"),
            ).pack(anchor="w", pady=(0, 8))

            mode_card = tk.Frame(body, bg="#FFFFFF", padx=12, pady=8, highlightthickness=1, highlightbackground="#E2E8F0")
            mode_card.pack(fill="x", pady=(0, 8))
            row1 = tk.Frame(mode_card, bg="#FFFFFF")
            row1.pack(fill="x", pady=(0, 6))
            tk.Label(row1, text="下载通道：", bg="#FFFFFF", fg="#1E293B", font=(parent_app.font_family, 9, "bold")).pack(side="left")
            self._dlg_mode_label_to_val = {SOURCE_MODE_LABELS[m]: m for m in VALID_SOURCE_MODES}
            self.dlg_mode_var = tk.StringVar(value=SOURCE_MODE_LABELS[cfg["download_mode"]])
            self.dlg_mode_combo = ttk.Combobox(
                row1, textvariable=self.dlg_mode_var, state="readonly", width=16,
                values=[SOURCE_MODE_LABELS[m] for m in VALID_SOURCE_MODES],
            )
            self.dlg_mode_combo.pack(side="left", padx=(6, 14))
            self.dlg_mode_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_dlg_mode_change())

            tk.Label(row1, text="大文件并发：", bg="#FFFFFF", fg="#1E293B", font=(parent_app.font_family, 9, "bold")).pack(side="left")
            self.conc_combo = ttk.Combobox(
                row1, textvariable=self.conc_var, state="readonly", width=18,
                values=[CONCURRENCY_LABELS[v] for v in VALID_CONCURRENCIES],
            )
            self.conc_combo.pack(side="left", padx=(6, 0))

            self.chk_fallback = ttk.Checkbutton(
                mode_card, text="所选加速源失败时自动回退其他可用通道（官方直连模式绝不访问第三方）",
                variable=self.fallback_var,
            )
            self.chk_fallback.pack(anchor="w")

            custom_card = tk.Frame(body, bg="#FFFFFF", padx=12, pady=8, highlightthickness=1, highlightbackground="#E2E8F0")
            custom_card.pack(fill="x", pady=(0, 8))
            tk.Label(custom_card, text="自定义加速源协议（默认普通代理前缀，无需密钥）：", bg="#FFFFFF", fg="#1E293B", font=(parent_app.font_family, 9, "bold")).pack(anchor="w")

            type_row = tk.Frame(custom_card, bg="#FFFFFF", pady=4)
            type_row.pack(fill="x")
            type_labels = {
                CUSTOM_TYPE_PREFIX: "普通 HTTPS 代理前缀（无需密钥）",
                CUSTOM_TYPE_EDGEONE_V7: "自建 EdgeOne V7 签名（需 WB_KEY，未部署可忽略）",
            }
            for ctype in VALID_CUSTOM_TYPES:
                tk.Radiobutton(
                    type_row, text=type_labels[ctype], variable=self.custom_type_var, value=ctype,
                    bg="#FFFFFF", fg="#1E293B", activebackground="#FFFFFF",
                    font=(parent_app.font_family, 9), command=self._sync_field_states,
                ).pack(anchor="w", pady=1)

            ep_row = tk.Frame(custom_card, bg="#FFFFFF", pady=3)
            ep_row.pack(fill="x")
            tk.Label(ep_row, text="加速源地址：", bg="#FFFFFF", fg="#334155", font=(parent_app.font_family, 9)).pack(side="left")
            self.ep_entry = ttk.Entry(ep_row, textvariable=self.custom_endpoint_var)
            self.ep_entry.pack(side="left", fill="x", expand=True, padx=(6, 0))

            tk.Label(
                custom_card, textvariable=self.endpoint_hint_var,
                bg="#FFFFFF", fg="#64748B", font=(parent_app.font_family, 8), anchor="w", justify="left",
            ).pack(fill="x", pady=(2, 2))

            # V7 secret block is hidden completely unless EdgeOne V7 is explicitly selected.
            self.v7_frame = tk.Frame(custom_card, bg="#FFFFFF")
            key_row = tk.Frame(self.v7_frame, bg="#FFFFFF", pady=2)
            key_row.pack(fill="x")
            tk.Label(key_row, text="WB_KEY 密钥：", bg="#FFFFFF", fg="#334155", font=(parent_app.font_family, 9)).pack(side="left")
            self.v7_key_entry = ttk.Entry(key_row, textvariable=self.v7_key_var, show="*")
            self.v7_key_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))
            self.btn_clear_key = ttk.Button(key_row, text="清除密钥", command=self._clear_v7_secret)
            self.btn_clear_key.pack(side="right")
            tk.Label(
                self.v7_frame, textvariable=self.v7_key_status_var,
                bg="#FFFFFF", fg="#475569", font=(parent_app.font_family, 8), anchor="w",
            ).pack(fill="x", pady=(2, 0))

            # Connectivity Test Card
            test_card = tk.Frame(body, bg="#FFFFFF", padx=12, pady=8, highlightthickness=1, highlightbackground="#E2E8F0")
            test_card.pack(fill="both", expand=True, pady=(0, 4))
            test_top = tk.Frame(test_card, bg="#FFFFFF")
            test_top.pack(fill="x", pady=(0, 4))
            tk.Label(test_top, text="连通性与分段探测", bg="#FFFFFF", fg="#1E293B", font=(parent_app.font_family, 9, "bold")).pack(side="left")
            self.btn_test = ttk.Button(test_top, text="测试连通性", command=self._run_connectivity_test)
            self.btn_test.pack(side="right")
            self.test_output = tk.Text(
                test_card, height=4, bg="#F8FAFC", fg="#334155", relief="flat",
                wrap="word", font=(parent_app.mono_family, 8), padx=8, pady=6, state="disabled",
            )
            self.test_output.pack(fill="both", expand=True)
            self._set_test_output("点击“测试连通性”发送 1 字节 Range 探测，检查延迟与 206 分段支持。")

            self._refresh_secret_status()
            self._sync_field_states(resize=True)

        def _on_dlg_mode_change(self):
            self.mode_var.set(self._dlg_mode_label_to_val.get(self.dlg_mode_var.get(), SOURCE_MODE_AUTO))
            self._sync_field_states(resize=False)

        def _set_test_output(self, text):
            if not self.win.winfo_exists():
                return
            self.test_output.configure(state="normal")
            self.test_output.delete("1.0", "end")
            self.test_output.insert("end", _sanitize_text_for_log(text))
            self.test_output.configure(state="disabled")

        def _refresh_secret_status(self):
            exists, src = has_stored_v7_secret()
            if exists:
                self.v7_key_status_var.set("密钥状态：已保存（%s），留空保持不变；绝不写入 settings.json。" % src)
            else:
                self.v7_key_status_var.set("密钥状态：未配置（仅存 Windows 凭据管理器，绝不写进配置明文或日志）。")

        def _sync_field_states(self, resize=True):
            is_direct = self.mode_var.get() == SOURCE_MODE_DIRECT
            self.chk_fallback.configure(state="disabled" if is_direct else "normal")
            ctype = self.custom_type_var.get()
            if ctype == CUSTOM_TYPE_EDGEONE_V7:
                self.endpoint_hint_var.set("填写个人自定义 HTTPS 域名，如 https://gh.example.com（拒绝 *.edgeone.dev）")
                if not self.v7_frame.winfo_ismapped():
                    self.v7_frame.pack(fill="x", pady=(4, 0))
            else:
                self.endpoint_hint_var.set("支持普通 HTTPS 前缀（如 https://a.com/）或模板（如 https://a.com/?url={url}），多个用逗号分隔，无需密钥")
                if self.v7_frame.winfo_ismapped():
                    self.v7_frame.pack_forget()
            if resize:
                _fit_window_geometry(self.win, 600, 440)

        def _clear_v7_secret(self):
            if os.name == "nt":
                delete_v7_secret()
            self.v7_key_var.set("")
            self._refresh_secret_status()
            self._set_test_output("已清除 Windows 凭据管理器中保存的 WB_KEY。")

        def _collect_validated_config(self, require_saved_secret=False):
            mode = normalize_source_mode(self.mode_var.get())
            conc = self.conc_label_to_val.get(self.conc_var.get(), CONCURRENCY_AUTO)
            ctype = normalize_custom_type(self.custom_type_var.get())
            endpoint = self.custom_endpoint_var.get().strip()
            fallback = bool(self.fallback_var.get())
            entered_key = self.v7_key_var.get().strip()
            if endpoint:
                if ctype == CUSTOM_TYPE_EDGEONE_V7:
                    endpoint = normalize_v7_origin(endpoint)
                else:
                    endpoint = ",".join(_normalize_prefix_list(endpoint, include_direct=False))
            if entered_key:
                entered_key = validate_v7_secret(entered_key)
            if mode == SOURCE_MODE_CUSTOM and not endpoint:
                raise ValueError("已选择“自定义加速源”，请先填写加速源地址。")
            if ctype == CUSTOM_TYPE_EDGEONE_V7 and endpoint and not entered_key and not has_stored_v7_secret()[0]:
                if mode == SOURCE_MODE_CUSTOM or require_saved_secret:
                    raise ValueError("EdgeOne V7 模式需要提供 32–64 位十六进制 WB_KEY。")
            return {
                "download_mode": mode,
                "download_concurrency": conc,
                "fallback_on_failure": fallback,
                "custom_type": ctype,
                "custom_endpoint": endpoint,
                "net_proxy_mode": self.parent_app.download_cfg.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM),
                "net_proxy_url": self.parent_app.download_cfg.get("net_proxy_url", ""),
            }, entered_key

        def _run_connectivity_test(self):
            try:
                cfg, entered_key = self._collect_validated_config(require_saved_secret=False)
            except ValueError as exc:
                messagebox.showerror("配置无效", str(exc), parent=self.win)
                return
            self.btn_test.configure(state="disabled")
            self._set_test_output("正在执行 1 字节 Range 连通性探测，请稍候…")

            def _worker():
                global _V7_SECRET_MEM
                snapshot = (
                    _SOURCE_MODE, _DIRECT_ONLY, _DOWNLOAD_CONCURRENCY, _FALLBACK_ON_FAILURE,
                    _CUSTOM_TYPE, _CUSTOM_ENDPOINT, _V7_SECRET_MEM, _NET_PROXY_MODE, _NET_PROXY_URL,
                )
                try:
                    apply_download_config(cfg)
                    if entered_key:
                        _V7_SECRET_MEM = entered_key
                    results = test_download_connectivity()
                    lines = ["网络代理：%s" % describe_net_proxy_status()]
                    for item in results:
                        route = "直连网卡" if item.get("bypass_proxy") else ("走代理" if active_net_proxy_url(bypass_proxy=False) else "直连网卡")
                        if item["ok"]:
                            cap = "支持 206 分段" if item["supports_range"] else "仅单连接 (200)"
                            lines.append("[OK] %s（%s） · %s · %d ms" % (item["label"], route, cap, item["latency_ms"]))
                        else:
                            lines.append("[FAIL] %s（%s） · %s" % (item["label"], route, item["error"] or "不可达"))
                    report = "\n".join(lines) if len(lines) > 1 else "当前配置下没有可探测的下载通道。"
                except Exception as exc:
                    report = "探测失败：%s" % _sanitize_text_for_log(str(exc))
                finally:
                    apply_download_config({
                        "download_mode": snapshot[0],
                        "download_concurrency": snapshot[2],
                        "fallback_on_failure": snapshot[3],
                        "custom_type": snapshot[4],
                        "custom_endpoint": snapshot[5],
                        "net_proxy_mode": snapshot[7],
                        "net_proxy_url": snapshot[8],
                    })
                    _V7_SECRET_MEM = snapshot[6]
                try:
                    self.win.after(0, lambda: self._on_test_done(report))
                except Exception:
                    pass

            threading.Thread(target=_worker, daemon=True).start()

        def _on_test_done(self, report):
            if not self.win.winfo_exists():
                return
            self.btn_test.configure(state="normal")
            self._set_test_output(report)

        def _save(self):
            try:
                cfg, entered_key = self._collect_validated_config(require_saved_secret=False)
                if entered_key:
                    save_v7_secret(entered_key)
                    self.v7_key_var.set("")
                saved = save_download_config(cfg)
            except Exception as exc:
                messagebox.showerror("保存失败", str(exc), parent=self.win)
                return
            self.parent_app.apply_gui_download_config(saved, persist=False)
            self.win.destroy()

    class WhimboxUpdaterApp:
        """Main graphical installer & updater window."""

        def __init__(self, initial_args=None, smoke_test=False):
            self.initial_args = initial_args
            self.smoke_test = smoke_test
            self._closing = False
            self._busy = False
            self._indeterminate_active = False
            self._event_queue = []
            self._queue_lock = threading.Lock()
            self.remote_info = {"checked": False, "whl_ver": None, "exe_ver": None, "notes": [], "error": None}

            self.root = tk.Tk()
            self.font_family = "Microsoft YaHei UI" if os.name == "nt" else "DejaVu Sans"
            self.mono_family = "Consolas" if os.name == "nt" else "Monospace"
            self.root.title("奇想盒完整安装与更新助手 v%s" % VERSION)
            self.root.geometry("900x730")
            self.root.minsize(800, 650)
            self.root.configure(bg="#F4F6FA")
            self.root.protocol("WM_DELETE_WINDOW", self._on_close)

            self._configure_styles()

            self.app_dir_var = tk.StringVar(value=APP_DIR)
            self.subtitle_var = tk.StringVar(value="")
            self.ascii_warn_var = tk.StringVar(value="")
            self.opt_frontend = tk.BooleanVar(value=not getattr(initial_args, "no_frontend", False))
            self.opt_backend = tk.BooleanVar(value=not getattr(initial_args, "no_backend", False))
            self.opt_scripts = tk.BooleanVar(value=not getattr(initial_args, "no_scripts", False))
            self.opt_force = tk.BooleanVar(value=bool(getattr(initial_args, "force", False)))

            self.download_cfg = {
                "download_mode": effective_source_mode(),
                "download_concurrency": _DOWNLOAD_CONCURRENCY,
                "fallback_on_failure": _FALLBACK_ON_FAILURE,
                "custom_type": _CUSTOM_TYPE,
                "custom_endpoint": _CUSTOM_ENDPOINT,
                "net_proxy_mode": _NET_PROXY_MODE,
                "net_proxy_url": format_net_proxy_display(_NET_PROXY_URL),
            }
            self.opt_direct = tk.BooleanVar(value=(self.download_cfg["download_mode"] == SOURCE_MODE_DIRECT))
            self._mode_label_to_val = {SOURCE_MODE_LABELS[m]: m for m in VALID_SOURCE_MODES}
            self._conc_label_to_val = {CONCURRENCY_LABELS[c]: c for c in VALID_CONCURRENCIES}
            self._net_proxy_label_to_val = {NET_PROXY_MODE_LABELS[m]: m for m in VALID_NET_PROXY_MODES}
            self.source_mode_var = tk.StringVar(value=SOURCE_MODE_LABELS[self.download_cfg["download_mode"]])
            self.concurrency_var = tk.StringVar(value=CONCURRENCY_LABELS.get(self.download_cfg["download_concurrency"], CONCURRENCY_LABELS[0]))
            self.custom_inline_var = tk.StringVar(value=self.download_cfg.get("custom_endpoint", ""))
            self.net_summary_var = tk.StringVar(value="")
            self.net_proxy_mode_var = tk.StringVar(value=NET_PROXY_MODE_LABELS[self.download_cfg["net_proxy_mode"]])
            self.net_proxy_var = tk.StringVar(value=self.download_cfg.get("net_proxy_url", ""))
            self.net_proxy_status_var = tk.StringVar(value="")

            self.stage_var = tk.StringVar(value="准备就绪")
            self.detail_var = tk.StringVar(value="自动检测本地环境与远端最新版本…")
            self.progress_var = tk.DoubleVar(value=0.0)

            self._build_layout()
            self._sync_custom_inline_row()
            self._sync_net_proxy_row()
            self._refresh_download_summary()
            self.refresh_local_cards()
            _fit_window_geometry(self.root, 930, 770)
            self._append_log("INFO", "奇想盒完整安装与更新助手 v%s 已启动（%s）。" % (VERSION, describe_net_proxy_status()))

            if not self.smoke_test:
                self.root.after(80, self._poll_events)
                self.start_remote_check()

        def _configure_styles(self):
            style = ttk.Style(self.root)
            for candidate in ("vista", "clam", "default"):
                if candidate in style.theme_names():
                    try:
                        style.theme_use(candidate)
                        break
                    except tk.TclError:
                        continue
            style.configure("TButton", font=(self.font_family, 9), padding=(10, 5))
            style.configure("Primary.TButton", font=(self.font_family, 10, "bold"), padding=(18, 8))
            style.configure("TCheckbutton", background="#FFFFFF", foreground="#1E293B", font=(self.font_family, 9))
            style.configure("TRadiobutton", background="#F4F6FA", foreground="#1E293B", font=(self.font_family, 9))
            style.configure("Horizontal.TProgressbar", thickness=12)

        def _build_layout(self):
            # Header
            header = tk.Frame(self.root, bg="#FFFFFF", padx=22, pady=14, highlightthickness=1, highlightbackground="#E2E8F0")
            header.pack(fill="x")
            title_col = tk.Frame(header, bg="#FFFFFF")
            title_col.pack(side="left", fill="x", expand=True)
            tk.Label(
                title_col, text="奇想盒完整安装与更新助手",
                bg="#FFFFFF", fg="#0F172A", font=(self.font_family, 15, "bold"),
            ).pack(anchor="w")
            tk.Label(
                title_col, textvariable=self.subtitle_var,
                bg="#FFFFFF", fg="#475569", font=(self.font_family, 9), pady=2,
            ).pack(anchor="w")
            header_btns = tk.Frame(header, bg="#FFFFFF")
            header_btns.pack(side="right")
            self.btn_check = ttk.Button(header_btns, text="刷新检查版本", command=self.start_remote_check)
            self.btn_check.pack(side="right")

            main_wrap = tk.Frame(self.root, bg="#F4F6FA", padx=18, pady=12)
            main_wrap.pack(fill="both", expand=True)

            # Path Selector Card
            path_card = tk.Frame(main_wrap, bg="#FFFFFF", padx=14, pady=10, highlightthickness=1, highlightbackground="#E2E8F0")
            path_card.pack(fill="x", pady=(0, 10))
            path_row = tk.Frame(path_card, bg="#FFFFFF")
            path_row.pack(fill="x")
            tk.Label(
                path_row, text="奇想盒目录：", bg="#FFFFFF", fg="#1E293B",
                font=(self.font_family, 9, "bold"),
            ).pack(side="left")
            self.path_entry = ttk.Entry(path_row, textvariable=self.app_dir_var)
            self.path_entry.pack(side="left", fill="x", expand=True, padx=(6, 8))
            self.path_entry.bind("<Return>", lambda _e: self.on_manual_dir_change())
            self.path_entry.bind("<FocusOut>", lambda _e: self.on_manual_dir_change())

            self.btn_browse = ttk.Button(path_row, text="浏览选择…", command=self.on_browse_dir)
            self.btn_browse.pack(side="left", padx=2)
            self.btn_autodetect = ttk.Button(path_row, text="自动检测", command=self.on_auto_detect_dir)
            self.btn_autodetect.pack(side="left", padx=2)
            ttk.Button(path_row, text="打开目录", command=lambda: _open_directory_in_shell(self.apply_selected_app_dir())).pack(side="left", padx=2)
            ttk.Button(path_row, text="日志与备份", command=lambda: _open_directory_in_shell(DATA_DIR)).pack(side="left", padx=(2, 0))

            self.ascii_warn_label = tk.Label(
                path_card, textvariable=self.ascii_warn_var,
                bg="#FFFFFF", fg="#DC2626", font=(self.font_family, 8, "bold"),
            )

            # 4 Component Status Cards (2x2 Grid)
            cards_grid = tk.Frame(main_wrap, bg="#F4F6FA")
            cards_grid.pack(fill="x", pady=(0, 10))
            cards_grid.columnconfigure(0, weight=1, uniform="card")
            cards_grid.columnconfigure(1, weight=1, uniform="card")

            self.cards = {}
            card_specs = [
                ("frontend", 0, 0, "Electron 前端客户端 (whimbox_app)", False),
                ("python", 0, 1, "内置 Python 运行环境 (python-embedded)", False),
                ("backend", 1, 0, "Python 后端核心与依赖 (whimbox)", False),
                ("scripts", 1, 1, "公开路线脚本库 (WhimboxScripts)", True),
            ]
            for key, r, c, title_text, with_sub_btn in card_specs:
                pad_x = (0, 5) if c == 0 else (5, 0)
                pad_y = (0, 5) if r == 0 else (5, 0)
                card = tk.Frame(cards_grid, bg="#FFFFFF", padx=14, pady=10, highlightthickness=1, highlightbackground="#E2E8F0")
                card.grid(row=r, column=c, sticky="nsew", padx=pad_x, pady=pad_y)
                top_line = tk.Frame(card, bg="#FFFFFF")
                top_line.pack(fill="x")
                tk.Label(
                    top_line, text=title_text, bg="#FFFFFF", fg="#0F172A",
                    font=(self.font_family, 9, "bold"),
                ).pack(side="left")
                badge = tk.Label(
                    top_line, text="检测中", bg="#E2E8F0", fg="#334155",
                    font=(self.font_family, 8, "bold"), padx=7, pady=1,
                )
                badge.pack(side="right")
                mid_line = tk.Frame(card, bg="#FFFFFF", pady=4)
                mid_line.pack(fill="x")
                local_lbl = tk.Label(
                    mid_line, text="本地：-", bg="#FFFFFF", fg="#334155",
                    font=(self.font_family, 9),
                )
                local_lbl.pack(side="left")
                if with_sub_btn:
                    self.btn_subscriptions = ttk.Button(mid_line, text="管理订阅…", command=self.open_subscription_dialog)
                    self.btn_subscriptions.pack(side="right")
                remote_lbl = tk.Label(
                    card, text="远端：等待检查", bg="#FFFFFF", fg="#64748B",
                    font=(self.font_family, 8),
                )
                remote_lbl.pack(anchor="w")
                self.cards[key] = {"badge": badge, "local": local_lbl, "remote": remote_lbl}

            # Options + Action Bar Card
            ctrl_card = tk.Frame(main_wrap, bg="#FFFFFF", padx=14, pady=10, highlightthickness=1, highlightbackground="#E2E8F0")
            ctrl_card.pack(fill="x", pady=(0, 10))
            opts_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            opts_row.pack(fill="x", pady=(0, 6))
            tk.Label(opts_row, text="执行范围：", bg="#FFFFFF", fg="#1E293B", font=(self.font_family, 9, "bold")).pack(side="left", padx=(0, 6))
            self.chk_fe = ttk.Checkbutton(opts_row, text="前端客户端", variable=self.opt_frontend, command=self._update_cta_label)
            self.chk_fe.pack(side="left", padx=(0, 12))
            self.chk_be = ttk.Checkbutton(opts_row, text="内置 Python + 后端与依赖", variable=self.opt_backend, command=self._update_cta_label)
            self.chk_be.pack(side="left", padx=(0, 12))
            self.chk_sc = ttk.Checkbutton(opts_row, text="公开路线脚本", variable=self.opt_scripts, command=self._update_cta_label)
            self.chk_sc.pack(side="left", padx=(0, 18))
            self.chk_force = ttk.Checkbutton(opts_row, text="强制重装", variable=self.opt_force, command=self._update_cta_label)
            self.chk_force.pack(side="left", padx=(0, 12))

            net_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            net_row.pack(fill="x", pady=(0, 8))
            tk.Label(net_row, text="下载通道：", bg="#FFFFFF", fg="#1E293B", font=(self.font_family, 9, "bold")).pack(side="left", padx=(0, 6))
            self.source_mode_combo = ttk.Combobox(
                net_row, textvariable=self.source_mode_var, state="readonly", width=16,
                values=[SOURCE_MODE_LABELS[m] for m in VALID_SOURCE_MODES],
            )
            self.source_mode_combo.pack(side="left", padx=(0, 12))
            self.source_mode_combo.bind("<<ComboboxSelected>>", self._on_quick_download_change)

            tk.Label(net_row, text="下载并发：", bg="#FFFFFF", fg="#1E293B", font=(self.font_family, 9, "bold")).pack(side="left", padx=(0, 6))
            self.concurrency_combo = ttk.Combobox(
                net_row, textvariable=self.concurrency_var, state="readonly", width=16,
                values=[CONCURRENCY_LABELS[c] for c in VALID_CONCURRENCIES],
            )
            self.concurrency_combo.pack(side="left", padx=(0, 10))
            self.concurrency_combo.bind("<<ComboboxSelected>>", self._on_quick_download_change)

            self.btn_test_channels = ttk.Button(net_row, text="测试通道", command=self.start_channel_test)
            self.btn_test_channels.pack(side="left", padx=(0, 6))
            self.btn_download_settings = ttk.Button(net_row, text="高级设置…", command=self.open_download_settings_dialog)
            self.btn_download_settings.pack(side="left", padx=(0, 8))
            tk.Label(
                net_row, textvariable=self.net_summary_var, bg="#FFFFFF", fg="#64748B",
                font=(self.font_family, 8), anchor="w",
            ).pack(side="left", fill="x", expand=True)

            # Network proxy row: independent client proxy layer (system / manual HTTP+SOCKS5 / direct NIC).
            self.proxy_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            self.proxy_row.pack(fill="x", pady=(0, 8))
            tk.Label(self.proxy_row, text="网络代理：", bg="#FFFFFF", fg="#1E293B", font=(self.font_family, 9, "bold")).pack(side="left", padx=(0, 6))
            self.net_proxy_mode_combo = ttk.Combobox(
                self.proxy_row, textvariable=self.net_proxy_mode_var, state="readonly", width=22,
                values=[NET_PROXY_MODE_LABELS[m] for m in VALID_NET_PROXY_MODES],
            )
            self.net_proxy_mode_combo.pack(side="left", padx=(0, 8))
            self.net_proxy_mode_combo.bind("<<ComboboxSelected>>", self._on_net_proxy_mode_change)

            self.net_proxy_manual_wrap = tk.Frame(self.proxy_row, bg="#FFFFFF")
            self.net_proxy_entry = ttk.Entry(self.net_proxy_manual_wrap, textvariable=self.net_proxy_var, width=28)
            self.net_proxy_entry.pack(side="left", padx=(0, 6))
            self.net_proxy_entry.bind("<Return>", lambda _e: self._apply_inline_net_proxy(show_feedback=True))
            self.btn_net_proxy_apply = ttk.Button(
                self.net_proxy_manual_wrap, text="应用",
                command=lambda: self._apply_inline_net_proxy(show_feedback=True),
            )
            self.btn_net_proxy_apply.pack(side="left")

            self.net_proxy_status_label = tk.Label(
                self.proxy_row, textvariable=self.net_proxy_status_var, bg="#FFFFFF", fg="#64748B",
                font=(self.font_family, 8), anchor="w",
            )
            self.net_proxy_status_label.pack(side="left", fill="x", expand=True)

            # Inline custom accelerator row: shown ONLY when "自定义加速源" is chosen (no annoying popup!).
            self.custom_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            tk.Label(
                self.custom_row, text="自定义地址：", bg="#FFFFFF", fg="#1E293B",
                font=(self.font_family, 9, "bold"),
            ).pack(side="left", padx=(0, 6))
            self.custom_inline_entry = ttk.Entry(self.custom_row, textvariable=self.custom_inline_var)
            self.custom_inline_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
            self.custom_inline_entry.bind("<Return>", lambda _e: self._apply_inline_custom_endpoint(show_feedback=True))
            self.btn_custom_apply = ttk.Button(
                self.custom_row, text="应用",
                command=lambda: self._apply_inline_custom_endpoint(show_feedback=True),
            )
            self.btn_custom_apply.pack(side="left", padx=(0, 6))
            tk.Label(
                self.custom_row, text="支持前缀 https://a.com/ 或模板 https://a.com/?url={url}，无需密钥",
                bg="#FFFFFF", fg="#64748B", font=(self.font_family, 8),
            ).pack(side="left")

            self.action_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            self.action_row.pack(fill="x")
            action_row = self.action_row
            self.btn_primary = tk.Button(
                action_row, text="一键完整安装 / 更新",
                bg="#2563EB", fg="#FFFFFF", activebackground="#1D4ED8", activeforeground="#FFFFFF",
                disabledforeground="#CBD5E1", relief="flat", cursor="hand2",
                font=(self.font_family, 10, "bold"), padx=22, pady=7,
                command=self.start_full_install_or_update,
            )
            self.btn_primary.pack(side="left", padx=(0, 10))

            self.btn_launch = ttk.Button(action_row, text="启动奇想盒", command=self.on_launch_whimbox)
            self.btn_launch.pack(side="left", padx=3)
            self.btn_rollback = ttk.Button(action_row, text="回滚后端备份", command=self.on_rollback_backend)
            self.btn_rollback.pack(side="left", padx=3)
            if os.name == "nt":
                self.btn_task = ttk.Button(action_row, text="每日自动更新…", command=self.open_task_dialog)
                self.btn_task.pack(side="left", padx=3)
            ttk.Button(action_row, text="复制日志", command=self.copy_logs).pack(side="right")

            # Progress + Console Card
            prog_card = tk.Frame(main_wrap, bg="#FFFFFF", padx=14, pady=10, highlightthickness=1, highlightbackground="#E2E8F0")
            prog_card.pack(fill="both", expand=True)
            prog_top = tk.Frame(prog_card, bg="#FFFFFF")
            prog_top.pack(fill="x", pady=(0, 4))
            tk.Label(
                prog_top, textvariable=self.stage_var, bg="#FFFFFF", fg="#0F172A",
                font=(self.font_family, 9, "bold"),
            ).pack(side="left")
            tk.Label(
                prog_top, textvariable=self.detail_var, bg="#FFFFFF", fg="#475569",
                font=(self.font_family, 8),
            ).pack(side="right")

            self.progressbar = ttk.Progressbar(prog_card, variable=self.progress_var, maximum=100.0, mode="determinate")
            self.progressbar.pack(fill="x", pady=(0, 8))

            log_frame = tk.Frame(prog_card, bg="#0F172A")
            log_frame.pack(fill="both", expand=True)
            self.log_text = tk.Text(
                log_frame, height=9, bg="#0F172A", fg="#E2E8F0", insertbackground="#E2E8F0",
                relief="flat", wrap="word", font=(self.mono_family, 9), padx=10, pady=8, state="disabled",
            )
            log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
            self.log_text.configure(yscrollcommand=log_scroll.set)
            self.log_text.pack(side="left", fill="both", expand=True)
            log_scroll.pack(side="right", fill="y")
            self.log_text.tag_configure("INFO", foreground="#E2E8F0")
            self.log_text.tag_configure("WARN", foreground="#FBBF24")
            self.log_text.tag_configure("ERROR", foreground="#F87171")
            self.log_text.tag_configure("CMD", foreground="#94A3B8")

        def _set_badge(self, card_key, text, palette="neutral"):
            colors = {
                "ok": ("#DCFCE7", "#15803D"),
                "warn": ("#FEF3C7", "#B45309"),
                "info": ("#DBEAFE", "#1D4ED8"),
                "err": ("#FEE2E2", "#B91C1C"),
                "neutral": ("#E2E8F0", "#475569"),
            }
            bg, fg = colors.get(palette, colors["neutral"])
            self.cards[card_key]["badge"].configure(text=text, bg=bg, fg=fg)

        def apply_selected_app_dir(self):
            chosen = self.app_dir_var.get().strip() or DEFAULT_APP_DIR
            chosen_abs = os.path.abspath(chosen)
            if os.path.normcase(chosen_abs) != os.path.normcase(APP_DIR):
                explicit_data = getattr(self.initial_args, "data_dir", None) if self.initial_args else None
                configure_paths(app_dir=chosen_abs, data_dir=explicit_data)
            self.app_dir_var.set(APP_DIR)
            return APP_DIR

        def on_manual_dir_change(self):
            if self._busy:
                return
            self.apply_selected_app_dir()
            self.refresh_local_cards()

        def on_browse_dir(self):
            if self._busy:
                return
            initial = self.app_dir_var.get().strip()
            if not os.path.isdir(initial):
                initial = os.path.dirname(initial) or "C:\\"
            picked = filedialog.askdirectory(parent=self.root, initialdir=initial, title="选择奇想盒安装目录（建议纯英文路径）")
            if picked:
                self.app_dir_var.set(os.path.abspath(picked))
                self.apply_selected_app_dir()
                self.refresh_local_cards()

        def on_auto_detect_dir(self):
            if self._busy:
                return
            explicit_data = getattr(self.initial_args, "data_dir", None) if self.initial_args else None
            configure_paths(app_dir=None, data_dir=explicit_data)
            self.app_dir_var.set(APP_DIR)
            self.refresh_local_cards()
            self._append_log("INFO", "自动识别目录：%s（来源：%s）" % (APP_DIR, APP_DIR_SOURCE))

        def refresh_local_cards(self):
            info = inspect_installation(APP_DIR)
            if info["any_installed"]:
                self.subtitle_var.set("已识别奇想盒目录（来源：%s） · 支持前端 + Python 环境 + 后端 + 路线一键完整更新" % info["source"])
            else:
                self.subtitle_var.set("当前机器未检测到已安装的奇想盒 · 点击下方按钮即可从零自动下载并完整安装全部组件")

            if not info["ascii_ok"]:
                self.ascii_warn_var.set("⚠ 注意：官方前端安装器不支持含中文或特殊字符的路径，请改为纯英文路径（例如 D:\\Games\\whimbox_app）")
                self.ascii_warn_label.pack(anchor="w", pady=(6, 0))
            else:
                self.ascii_warn_var.set("")
                self.ascii_warn_label.pack_forget()

            # 1. Frontend card
            fver = info["frontend_version"]
            exe_ver = self.remote_info.get("exe_ver")
            if not info["frontend_installed"]:
                self.cards["frontend"]["local"].configure(text="本地：未安装")
                self._set_badge("frontend", "待全新安装", "info")
            else:
                self.cards["frontend"]["local"].configure(text="本地：v%s" % fver if fver != "unknown" else "本地：已安装")
                if exe_ver and fver != "unknown" and vtuple(exe_ver) > vtuple(fver):
                    self._set_badge("frontend", "可更新 -> v%s" % exe_ver, "warn")
                else:
                    self._set_badge("frontend", "已就绪", "ok")
            if self.remote_info["checked"]:
                self.cards["frontend"]["remote"].configure(
                    text="远端最新：%s" % (("v" + exe_ver) if exe_ver else "暂无前端安装包")
                )

            # 2. Embedded Python card
            if info["python_installed"] and info["pip_ready"]:
                self.cards["python"]["local"].configure(text="本地：Python 3.12 + pip 已就绪")
                self.cards["python"]["remote"].configure(text="位置：python-embedded\\python.exe")
                self._set_badge("python", "已就绪", "ok")
            elif info["python_zip"]:
                self.cards["python"]["local"].configure(text="本地：待解压 %s" % os.path.basename(info["python_zip"]))
                self.cards["python"]["remote"].configure(text="安装时将自动解压初始化 python-embedded")
                self._set_badge("python", "待自动解压", "info")
            elif info["python_installed"]:
                self.cards["python"]["local"].configure(text="本地：python.exe 已存在")
                self.cards["python"]["remote"].configure(text="位置：python-embedded\\python.exe")
                self._set_badge("python", "已部署", "ok")
            else:
                self.cards["python"]["local"].configure(text="本地：未部署")
                self.cards["python"]["remote"].configure(text="安装时随前端包或官方镜像自动部署")
                self._set_badge("python", "待自动部署", "info")

            # 3. Backend card
            bver = info["backend_version"]
            whl_ver = self.remote_info.get("whl_ver")
            if not info["backend_installed"]:
                self.cards["backend"]["local"].configure(text="本地：未安装")
                self._set_badge("backend", "待全新安装", "info")
            else:
                self.cards["backend"]["local"].configure(text="本地：v%s" % bver)
                if whl_ver and vtuple(whl_ver) > vtuple(bver):
                    self._set_badge("backend", "可更新 -> v%s" % whl_ver, "warn")
                else:
                    self._set_badge("backend", "已就绪", "ok")
            if self.remote_info["checked"]:
                self.cards["backend"]["remote"].configure(
                    text="远端最新：%s" % (("v" + whl_ver) if whl_ver else "暂无后端包")
                )

            # 4. Scripts card
            try:
                wl = load_watchlist()
                sub_desc = ("仅订阅 %d 条路线" % len(wl)) if wl else "全量同步全部路线"
            except ValueError:
                sub_desc = "订阅配置异常（点击管理订阅修复）"
            self.cards["scripts"]["local"].configure(text="本地：%d 条路线 JSON" % info["scripts_count"])
            self.cards["scripts"]["remote"].configure(text="策略：%s" % sub_desc)
            self._set_badge("scripts", "已就绪" if info["scripts_count"] > 0 else "待同步", "ok" if info["scripts_count"] > 0 else "info")

            if not self._busy:
                self.btn_launch.configure(state="normal" if info["app_exe_exists"] else "disabled")
                self.btn_rollback.configure(state="normal" if latest_backup() else "disabled")
            self._update_cta_label(info)

        def _update_cta_label(self, info=None):
            if self._busy:
                return
            info = info or inspect_installation(APP_DIR)
            if not info["any_installed"]:
                self.btn_primary.configure(text="一键完整安装奇想盒", bg="#2563EB")
                return
            fe_need = (
                self.opt_frontend.get()
                and self.remote_info.get("exe_ver")
                and (not info["frontend_installed"] or vtuple(self.remote_info["exe_ver"]) > vtuple(info["frontend_version"]))
            )
            be_need = (
                self.opt_backend.get()
                and self.remote_info.get("whl_ver")
                and (not info["backend_installed"] or vtuple(self.remote_info["whl_ver"]) > vtuple(info["backend_version"]))
            )
            if not info["frontend_installed"] or not info["backend_installed"]:
                self.btn_primary.configure(text="一键补齐并更新奇想盒", bg="#2563EB")
            elif fe_need or be_need:
                self.btn_primary.configure(text="一键完整更新奇想盒", bg="#2563EB")
            elif self.opt_force.get():
                self.btn_primary.configure(text="强制重装 / 同步所选组件", bg="#2563EB")
            else:
                self.btn_primary.configure(text="一键检查并同步最新路线", bg="#2563EB")

        def _enqueue(self, item):
            with self._queue_lock:
                self._event_queue.append(item)

        def _poll_events(self):
            if self._closing or not self.root.winfo_exists():
                return
            with self._queue_lock:
                batch = list(self._event_queue)
                self._event_queue.clear()
            for kind, payload in batch:
                if kind == "event":
                    self._handle_worker_event(payload)
                elif kind == "remote_check_done":
                    self._on_remote_check_done(payload)
                elif kind == "worker_done":
                    self._on_worker_done(*payload)
            if not self._closing and self.root.winfo_exists():
                self.root.after(70, self._poll_events)

        def _set_progress_mode(self, indeterminate):
            want = bool(indeterminate)
            if want and not self._indeterminate_active:
                self.progressbar.configure(mode="indeterminate")
                self.progressbar.start(12)
                self._indeterminate_active = True
            elif not want and self._indeterminate_active:
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate")
                self._indeterminate_active = False

        def _handle_worker_event(self, ev):
            etype = ev.get("type")
            if etype == "log":
                self._append_log(ev.get("level", "INFO"), ev.get("msg", ""), ev.get("ts"))
            elif etype == "progress":
                if "stage" in ev:
                    self.stage_var.set(ev["stage"])
                if "detail" in ev:
                    self.detail_var.set(ev["detail"])
                if "indeterminate" in ev:
                    self._set_progress_mode(ev["indeterminate"])
                if "percent" in ev and not ev.get("indeterminate"):
                    self._set_progress_mode(False)
                    self.progress_var.set(float(ev["percent"]))

        def _append_log(self, level, msg, ts=None):
            if not self.root.winfo_exists():
                return
            stamp = ts or datetime.now().strftime("%H:%M:%S")
            tag = level if level in ("INFO", "WARN", "ERROR", "CMD") else "INFO"
            self.log_text.configure(state="normal")
            self.log_text.insert("end", "[%s] [%s] %s\n" % (stamp, level, msg), tag)
            line_count = int(self.log_text.index("end-1c").split(".")[0])
            if line_count > 800:
                self.log_text.delete("1.0", "%d.0" % (line_count - 600))
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        def copy_logs(self):
            text = self.log_text.get("1.0", "end-1c")
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.detail_var.set("已复制日志到剪贴板")

        def _set_busy(self, busy):
            self._busy = busy
            state = "disabled" if busy else "normal"
            for widget in (self.btn_primary, self.btn_check, self.btn_browse, self.btn_autodetect,
                           self.chk_fe, self.chk_be, self.chk_sc, self.chk_force,
                           self.btn_test_channels, self.btn_download_settings,
                           self.custom_inline_entry, self.btn_custom_apply,
                           self.net_proxy_entry, self.btn_net_proxy_apply):
                widget.configure(state=state)
            combo_state = "disabled" if busy else "readonly"
            self.source_mode_combo.configure(state=combo_state)
            self.concurrency_combo.configure(state=combo_state)
            self.net_proxy_mode_combo.configure(state=combo_state)
            if busy:
                self.btn_launch.configure(state="disabled")
                self.btn_rollback.configure(state="disabled")
            else:
                self.refresh_local_cards()

        def _sync_custom_inline_row(self):
            show = self.download_cfg["download_mode"] == SOURCE_MODE_CUSTOM
            if show and not self.custom_row.winfo_ismapped():
                self.custom_row.pack(fill="x", pady=(0, 8), before=self.action_row)
            elif not show and self.custom_row.winfo_ismapped():
                self.custom_row.pack_forget()

        def _sync_net_proxy_row(self):
            pmode = self.download_cfg["net_proxy_mode"]
            if pmode == NET_PROXY_MODE_MANUAL:
                if not self.net_proxy_manual_wrap.winfo_ismapped():
                    self.net_proxy_manual_wrap.pack(side="left", padx=(0, 8), before=self.net_proxy_status_label)
                purl = self.download_cfg.get("net_proxy_url") or ""
                if purl:
                    suffix = " · 已保存认证" if has_stored_net_proxy_auth(purl) else ""
                    self.net_proxy_status_var.set("支持 http / https / socks5" + suffix)
                else:
                    self.net_proxy_status_var.set("示例：127.0.0.1:10809 或 socks5://127.0.0.1:10808")
            else:
                if self.net_proxy_manual_wrap.winfo_ismapped():
                    self.net_proxy_manual_wrap.pack_forget()
                if pmode == NET_PROXY_MODE_NONE:
                    self.net_proxy_status_var.set("已禁用代理，全部通道直连本机网卡")
                else:
                    sp = detect_system_proxy()
                    if sp:
                        self.net_proxy_status_var.set("已检测到系统代理：%s（国内镜像自动直连）" % format_net_proxy_display(sp))
                    else:
                        self.net_proxy_status_var.set("未检测到系统代理（直连本机网卡）")

        def _apply_inline_net_proxy(self, show_feedback=False):
            if self._busy:
                return True
            raw = self.net_proxy_var.get().strip()
            try:
                normalized = normalize_net_proxy_url(raw) if raw else ""
            except ValueError as exc:
                if show_feedback:
                    messagebox.showerror("手动代理地址无效", str(exc), parent=self.root)
                return False
            same_as_saved = (normalized == (self.download_cfg.get("net_proxy_url") or ""))
            replace_auth = bool(show_feedback) or (not same_as_saved)
            updated = dict(self.download_cfg, net_proxy_mode=NET_PROXY_MODE_MANUAL, net_proxy_url=normalized)
            self.apply_gui_download_config(updated, persist=True, replace_proxy_auth=replace_auth)
            if show_feedback:
                disp = format_net_proxy_display(normalized)
                if disp:
                    self._append_log("INFO", "已保存手动网络代理：%s" % disp)
                else:
                    self._append_log("INFO", "已清空手动网络代理地址（暂直连本机网卡）。")
            return True

        def _commit_inline_inputs(self, show_feedback=False):
            if self.download_cfg["download_mode"] == SOURCE_MODE_CUSTOM:
                if not self._apply_inline_custom_endpoint(show_feedback=show_feedback):
                    return False
            if self.download_cfg["net_proxy_mode"] == NET_PROXY_MODE_MANUAL:
                if not self._apply_inline_net_proxy(show_feedback=show_feedback):
                    return False
            return True

        def _on_net_proxy_mode_change(self, _event=None):
            if self._busy:
                return
            pmode = self._net_proxy_label_to_val.get(self.net_proxy_mode_var.get(), NET_PROXY_MODE_SYSTEM)
            updated = dict(self.download_cfg, net_proxy_mode=pmode)
            self.apply_gui_download_config(updated, persist=True)
            if pmode == NET_PROXY_MODE_MANUAL:
                self.net_proxy_entry.focus_set()

        def _apply_inline_custom_endpoint(self, show_feedback=False):
            if self._busy:
                return True
            raw = self.custom_inline_var.get().strip()
            ctype = self.download_cfg.get("custom_type", CUSTOM_TYPE_PREFIX)
            try:
                if raw:
                    if ctype == CUSTOM_TYPE_EDGEONE_V7:
                        normalized = normalize_v7_origin(raw)
                    else:
                        normalized = ",".join(_normalize_prefix_list(raw, include_direct=False))
                else:
                    normalized = ""
            except ValueError as exc:
                if show_feedback:
                    messagebox.showerror("自定义加速地址无效", str(exc), parent=self.root)
                return False
            updated = dict(self.download_cfg, custom_endpoint=normalized)
            self.apply_gui_download_config(updated, persist=True)
            if show_feedback:
                if normalized:
                    self._append_log("INFO", "已保存自定义加速源地址：%s" % normalized)
                else:
                    self._append_log("INFO", "已清空自定义加速源地址。")
            return True

        def _refresh_download_summary(self):
            cfg = self.download_cfg
            mode = cfg["download_mode"]
            if mode == SOURCE_MODE_DIRECT:
                self.net_summary_var.set("仅直连 GitHub")
            elif mode == SOURCE_MODE_CUSTOM:
                ep = cfg.get("custom_endpoint") or ""
                if not ep:
                    self.net_summary_var.set("请在下方填入加速地址")
                elif cfg.get("custom_type") == CUSTOM_TYPE_EDGEONE_V7:
                    host = (urllib.parse.urlsplit(ep).hostname or ep).lower()
                    has_key, _ = has_stored_v7_secret()
                    self.net_summary_var.set("V7 (%s · %s)" % (host, "就绪" if has_key else "缺密钥"))
                else:
                    self.net_summary_var.set("自定义前缀已就绪")
            elif mode == SOURCE_MODE_PUBLIC:
                self.net_summary_var.set("优先公共镜像")
            else:
                self.net_summary_var.set("自动择优 · 智能回退")

        def apply_gui_download_config(self, cfg, persist=True, replace_proxy_auth=False):
            raw_proxy_url = normalize_net_proxy_url(cfg.get("net_proxy_url", "")) if str(cfg.get("net_proxy_url") or "").strip() else ""
            persisted_proxy_url = format_net_proxy_display(raw_proxy_url)
            full_cfg = {
                "download_mode": normalize_source_mode(cfg.get("download_mode", SOURCE_MODE_AUTO)),
                "download_concurrency": normalize_concurrency(cfg.get("download_concurrency", CONCURRENCY_AUTO)),
                "fallback_on_failure": bool(cfg.get("fallback_on_failure", True)),
                "custom_type": normalize_custom_type(cfg.get("custom_type", CUSTOM_TYPE_PREFIX)),
                "custom_endpoint": str(cfg.get("custom_endpoint") or "").strip(),
                "net_proxy_mode": normalize_net_proxy_mode(cfg.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM)),
                "net_proxy_url": raw_proxy_url,
            }
            if persist:
                try:
                    saved = save_download_config(full_cfg, replace_proxy_auth=replace_proxy_auth)
                    persisted_proxy_url = saved.get("net_proxy_url", persisted_proxy_url)
                except ValueError:
                    pass
            self.download_cfg = dict(full_cfg, net_proxy_url=persisted_proxy_url)
            self.opt_direct.set(self.download_cfg["download_mode"] == SOURCE_MODE_DIRECT)
            self.source_mode_var.set(SOURCE_MODE_LABELS[self.download_cfg["download_mode"]])
            self.concurrency_var.set(CONCURRENCY_LABELS.get(self.download_cfg["download_concurrency"], CONCURRENCY_LABELS[0]))
            self.custom_inline_var.set(self.download_cfg["custom_endpoint"])
            self.net_proxy_mode_var.set(NET_PROXY_MODE_LABELS[self.download_cfg["net_proxy_mode"]])
            self.net_proxy_var.set(self.download_cfg["net_proxy_url"])
            apply_download_config(self.download_cfg)
            self._sync_custom_inline_row()
            self._sync_net_proxy_row()
            self._refresh_download_summary()

        def _on_quick_download_change(self, _event=None):
            if self._busy:
                return
            mode = self._mode_label_to_val.get(self.source_mode_var.get(), SOURCE_MODE_AUTO)
            conc = self._conc_label_to_val.get(self.concurrency_var.get(), CONCURRENCY_AUTO)
            updated = dict(self.download_cfg, download_mode=mode, download_concurrency=conc)
            self.apply_gui_download_config(updated, persist=True)
            if mode == SOURCE_MODE_CUSTOM:
                self.custom_inline_entry.focus_set()

        def start_channel_test(self):
            if self._busy:
                return
            if not self._commit_inline_inputs(show_feedback=True):
                return
            cfg_snapshot = dict(self.download_cfg)
            self.btn_test_channels.configure(state="disabled")
            self._append_log("INFO", "正在测试当前下载通道（1 字节 Range 探测 · %s）…" % describe_net_proxy_status())

            def _worker():
                _FAILED_PROXIES.clear()
                _FAILED_CHANNELS.clear()
                apply_download_config(cfg_snapshot)
                try:
                    results = test_download_connectivity()
                    if not results:
                        self._enqueue(("event", {"type": "log", "level": "WARN", "msg": "当前模式下没有可测试的通道，请先填写自定义加速源地址。"}))
                    for item in results:
                        route = "直连网卡" if item.get("bypass_proxy") else ("走代理" if active_net_proxy_url(bypass_proxy=False) else "直连网卡")
                        if item["ok"]:
                            cap = "支持 206 分段" if item["supports_range"] else "仅单连接 (200)"
                            self._enqueue(("event", {"type": "log", "level": "INFO", "msg": "  [可用] %s（%s） · %s · %d ms" % (item["label"], route, cap, item["latency_ms"])}))
                        else:
                            self._enqueue(("event", {"type": "log", "level": "WARN", "msg": "  [不可用] %s（%s） · %s" % (item["label"], route, item["error"] or "失败")}))
                except Exception as exc:
                    self._enqueue(("event", {"type": "log", "level": "ERROR", "msg": "通道测试失败：%s" % _sanitize_text_for_log(str(exc))}))
                try:
                    self.root.after(0, lambda: self.btn_test_channels.configure(state="disabled" if self._busy else "normal"))
                except Exception:
                    pass

            threading.Thread(target=_worker, daemon=True).start()

        def open_download_settings_dialog(self):
            if self._busy:
                return
            self._commit_inline_inputs(show_feedback=False)
            self.apply_selected_app_dir()
            DownloadSettingsDialog(self)

        def start_remote_check(self):
            if self._busy:
                return
            self._commit_inline_inputs(show_feedback=False)
            self.apply_selected_app_dir()
            self.stage_var.set("正在检查 GitHub 最新版本…")
            self.detail_var.set("支持 API / Releases 页面免配额直连 / 多镜像回退")
            self._set_progress_mode(True)
            self.btn_check.configure(state="disabled")

            cfg_snapshot = dict(self.download_cfg)

            def _worker():
                _FAILED_PROXIES.clear()
                _FAILED_CHANNELS.clear()
                apply_download_config(cfg_snapshot)
                os.makedirs(DATA_DIR, exist_ok=True)
                try:
                    rels = fetch_releases()
                    whl_rel, _, whl_ver = pick_asset(rels, ".whl", _WHL_PATTERNS)
                    exe_rel, _, exe_ver = pick_asset(rels, ".exe", _EXE_PATTERNS)
                    notes = _summarize_release_notes((whl_rel or exe_rel or rels[0]).get("body"), max_lines=4)
                    self._enqueue(("remote_check_done", {
                        "checked": True, "whl_ver": whl_ver, "exe_ver": exe_ver, "notes": notes, "error": None,
                    }))
                except Exception as exc:
                    self._enqueue(("remote_check_done", {
                        "checked": True, "whl_ver": None, "exe_ver": None, "notes": [], "error": str(exc),
                    }))

            threading.Thread(target=_worker, daemon=True).start()

        def _on_remote_check_done(self, info):
            self.remote_info = info
            if not self._busy:
                self.btn_check.configure(state="normal")
                self._set_progress_mode(False)
                if info.get("error"):
                    self.stage_var.set("版本检查失败")
                    self.detail_var.set(info["error"][:90])
                    self._append_log("WARN", "远端版本查询失败：%s" % info["error"])
                else:
                    self.progress_var.set(100.0)
                    self.stage_var.set("版本检查完成")
                    self.detail_var.set("最新前端 v%s · 最新后端 v%s" % (info["exe_ver"] or "-", info["whl_ver"] or "-"))
                    self._append_log("INFO", "远端最新版本：前端 %s / 后端 %s" % (info["exe_ver"] or "无", info["whl_ver"] or "无"))
                    for line in info.get("notes") or []:
                        self._append_log("INFO", "  更新说明：" + line)
            self.refresh_local_cards()

        def _confirm_running_processes(self, app_dir):
            running = find_running_whimbox_processes(app_dir)
            if not running:
                return False, True
            fe_procs, _ = _classify_running_processes(running, app_dir)
            if not fe_procs:
                return False, True  # Orphan backend python.exe is auto-cleaned seamlessly.
            summary = "、".join("%s (PID %d)" % (name, pid) for pid, name, _ in fe_procs[:4])
            ok = messagebox.askyesno(
                "检测到奇想盒正在运行",
                "检测到奇想盒客户端正在运行：\n%s\n\n是否自动关闭奇想盒并继续操作？" % summary,
                parent=self.root,
            )
            return ok, ok

        def _build_worker_cli_flags(self, extra_flags):
            """Build non-secret CLI flags for worker / UAC child (WB_KEY & proxy passwords are NEVER passed via argv)."""
            cfg = self.download_cfg
            mode = cfg["download_mode"]
            conc = cfg["download_concurrency"]
            pmode = cfg.get("net_proxy_mode", NET_PROXY_MODE_SYSTEM)
            if pmode == NET_PROXY_MODE_NONE:
                net_proxy_arg = "none"
            elif pmode == NET_PROXY_MODE_MANUAL:
                disp = format_net_proxy_display(cfg.get("net_proxy_url") or "")
                net_proxy_arg = disp if disp else "none"
            else:
                net_proxy_arg = "system"
            flags = [
                "--cli", "--no-elevate", "--app-dir", APP_DIR, "--data-dir", DATA_DIR,
                "--source-mode", mode,
                "--concurrency", "auto" if conc == CONCURRENCY_AUTO else str(conc),
                "--net-proxy", net_proxy_arg,
            ]
            if not cfg.get("fallback_on_failure", True) and mode != SOURCE_MODE_DIRECT:
                flags.append("--no-fallback")
            if mode != SOURCE_MODE_DIRECT:
                if _CUSTOM_PROXIES:
                    for p in _CUSTOM_PROXIES:
                        if p:
                            flags += ["--proxy", p]
                elif cfg.get("custom_endpoint"):
                    flags += ["--custom-type", cfg.get("custom_type", CUSTOM_TYPE_PREFIX),
                              "--custom-endpoint", cfg["custom_endpoint"]]
            flags.extend(extra_flags)
            return flags

        def _run_task_in_background(self, extra_flags, action_title):
            if self._busy:
                return
            if not self._commit_inline_inputs(show_feedback=True):
                return
            self.apply_selected_app_dir()
            self._set_busy(True)
            self.progress_var.set(0.0)
            self.stage_var.set("正在启动：%s…" % action_title)
            self.detail_var.set(APP_DIR)

            cfg_snapshot = dict(self.download_cfg)
            cli_flags = self._build_worker_cli_flags(extra_flags)

            def _runner():
                global _PROGRESS_CALLBACK, QUIET
                _FAILED_PROXIES.clear()
                _FAILED_CHANNELS.clear()
                apply_download_config(cfg_snapshot)
                prev_quiet = QUIET
                QUIET = True
                rc = 1
                try:
                    parsed = _parser().parse_args(cli_flags)
                    need_uac = False
                    if os.name == "nt" and not ctypes.windll.shell32.IsUserAnAdmin():
                        if parsed.rollback:
                            need_uac = not _dir_is_writable(SITE_PACKAGES)
                        elif parsed.scripts_only:
                            need_uac = not _dir_is_writable(SCRIPTS_DIR)
                        else:
                            fe_check = inspect_installation(APP_DIR)
                            want_fe = not parsed.no_frontend
                            remote_exe = self.remote_info.get("exe_ver")
                            if want_fe and (
                                not fe_check["frontend_installed"]
                                or (remote_exe and vtuple(remote_exe) > vtuple(fe_check["frontend_version"]))
                                or not self.remote_info.get("checked")
                            ):
                                need_uac = True
                            elif not _dir_is_writable(APP_DIR):
                                need_uac = True

                    if need_uac:
                        rc = self._run_elevated_worker_streamed(cli_flags)
                    else:
                        _PROGRESS_CALLBACK = lambda ev: self._enqueue(("event", ev))
                        try:
                            rc = _execute(parsed)
                        finally:
                            _PROGRESS_CALLBACK = None
                except Exception as exc:
                    self._enqueue(("event", {"type": "log", "level": "ERROR", "msg": str(exc)}))
                    rc = 1
                finally:
                    QUIET = prev_quiet
                self._enqueue(("worker_done", (rc, action_title)))

            threading.Thread(target=_runner, daemon=True).start()

        def _run_elevated_worker_streamed(self, cli_flags):
            self._enqueue(("event", {
                "type": "log", "level": "INFO",
                "msg": "需要管理员权限写入安装目录或运行官方前端安装器，请在弹出的 UAC 窗口点击“是”…",
            }))
            self._enqueue(("event", {
                "type": "progress", "stage": "等待 Windows 管理员权限 (UAC) 授权…", "indeterminate": True,
            }))
            os.makedirs(DATA_DIR, exist_ok=True)
            fd, progress_file = tempfile.mkstemp(prefix=".gui-progress-", suffix=".jsonl", dir=DATA_DIR)
            os.close(fd)
            stop_tail = threading.Event()
            read_offset = [0]

            def _drain_file():
                try:
                    with open(progress_file, "r", encoding="utf-8", errors="replace") as src:
                        src.seek(read_offset[0])
                        while True:
                            pos = src.tell()
                            line = src.readline()
                            if not line:
                                read_offset[0] = pos
                                break
                            if not line.endswith("\n") and not stop_tail.is_set():
                                read_offset[0] = pos
                                break
                            read_offset[0] = src.tell()
                            stripped = line.strip()
                            if stripped:
                                try:
                                    self._enqueue(("event", json.loads(stripped)))
                                except ValueError:
                                    pass
                except OSError:
                    pass

            def _tail_loop():
                while not stop_tail.wait(0.1):
                    _drain_file()
                _drain_file()

            tail_thread = threading.Thread(target=_tail_loop, daemon=True)
            tail_thread.start()
            try:
                child_args = list(cli_flags) + ["--quiet", "--progress-log", progress_file]
                if not getattr(sys, "frozen", False):
                    child_args = [os.path.abspath(__file__)] + child_args
                return _run_shell_execute_runas(child_args, show_window=0)
            finally:
                stop_tail.set()
                tail_thread.join(timeout=2.0)
                if os.path.exists(progress_file):
                    try:
                        os.remove(progress_file)
                    except OSError:
                        pass

        def _on_worker_done(self, rc, action_title):
            self._set_progress_mode(False)
            self._set_busy(False)
            if rc == 0:
                self.progress_var.set(100.0)
                self.stage_var.set("%s已完成！" % action_title)
                info = inspect_installation(APP_DIR)
                self.detail_var.set("前端 v%s · 后端 v%s · 路线 %d 条" % (
                    info["frontend_version"], info["backend_version"], info["scripts_count"]
                ))
            else:
                self.stage_var.set("%s未完成（退出码 %d）" % (action_title, rc))
                self.detail_var.set("请查看下方日志了解详细原因")

        def start_full_install_or_update(self):
            if self._busy:
                return
            app_dir = self.apply_selected_app_dir()
            want_fe = self.opt_frontend.get()
            want_be = self.opt_backend.get()
            want_sc = self.opt_scripts.get()
            if not (want_fe or want_be or want_sc):
                messagebox.showwarning("未勾选组件", "请至少勾选一个需要安装或更新的组件。", parent=self.root)
                return
            if want_fe and not is_ascii_app_dir(app_dir):
                messagebox.showerror(
                    "安装路径不支持中文",
                    "奇想盒官方前端安装器要求纯英文安装路径（不能包含中文字符）：\n%s\n\n请点击“浏览选择…”更改为纯英文路径（例如 D:\\Games\\whimbox_app）。" % app_dir,
                    parent=self.root,
                )
                return

            stop_running = False
            if want_fe or want_be:
                stop_running, proceed = self._confirm_running_processes(app_dir)
                if not proceed:
                    return

            extra = []
            if not want_fe:
                extra.append("--no-frontend")
            if not want_be:
                extra.append("--no-backend")
            if not want_sc:
                extra.append("--no-scripts")
            if self.opt_force.get():
                extra.append("--force")
            if stop_running:
                extra.append("--stop-running")
            info = inspect_installation(app_dir)
            title = "完整安装奇想盒" if not info["any_installed"] else "更新与同步奇想盒"
            self._run_task_in_background(extra, title)

        def start_scripts_only_sync(self):
            extra = ["--scripts-only"]
            if self.opt_force.get():
                extra.append("--force")
            self._run_task_in_background(extra, "路线脚本同步")

        def on_rollback_backend(self):
            if self._busy:
                return
            app_dir = self.apply_selected_app_dir()
            bkp = latest_backup()
            if not bkp:
                messagebox.showinfo("无可用备份", "当前数据目录下尚无后端历史备份可供恢复。", parent=self.root)
                return
            if not messagebox.askyesno("确认回滚后端", "确定要恢复最近一次完整后端备份吗？\n\n备份目录：%s" % os.path.basename(bkp), parent=self.root):
                return
            stop_running, proceed = self._confirm_running_processes(app_dir)
            if not proceed:
                return
            extra = ["--rollback"]
            if stop_running:
                extra.append("--stop-running")
            self._run_task_in_background(extra, "回滚后端版本")

        def on_launch_whimbox(self):
            app_dir = self.apply_selected_app_dir()
            try:
                _launch_whimbox_app(app_dir)
                self._append_log("INFO", "已启动奇想盒客户端：%s" % os.path.join(app_dir, "whimbox_app.exe"))
            except Exception as exc:
                messagebox.showerror("启动奇想盒失败", str(exc), parent=self.root)

        def open_subscription_dialog(self):
            if self._busy:
                return
            self.apply_selected_app_dir()
            SubscriptionDialog(self)

        def open_task_dialog(self):
            if self._busy:
                return
            self.apply_selected_app_dir()
            TaskScheduleDialog(self)

        def _on_close(self):
            if self._busy:
                if not messagebox.askyesno("任务进行中", "当前正在执行安装或更新任务，强行关闭可能导致本次操作中断。\n\n确定要关闭窗口吗？", parent=self.root):
                    return
            self._closing = True
            self.root.destroy()

        def run(self):
            self.root.mainloop()
            return 0

    return WhimboxUpdaterApp


def smoke_test_gui(args=None):
    """Instantiate the full Tkinter/ttk GUI widget tree, verify layout & controls, and exit 0."""
    _enable_windows_dpi_awareness()
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    AppClass = _build_gui_classes(tk, ttk, filedialog, messagebox)
    app = AppClass(initial_args=args, smoke_test=True)
    try:
        app.root.update_idletasks()
        assert set(app.cards.keys()) == {"frontend", "python", "backend", "scripts"}
        assert app.btn_primary.winfo_exists()
        assert app.progressbar.winfo_exists()
        assert app.log_text.winfo_exists()
        assert app.source_mode_combo.winfo_exists()
        assert app.concurrency_combo.winfo_exists()
        assert app.btn_test_channels.winfo_exists()
        assert app.btn_download_settings.winfo_exists()
        assert app.custom_inline_entry.winfo_exists()
        assert app.net_proxy_mode_combo.winfo_exists()
        assert app.net_proxy_entry.winfo_exists()
    finally:
        app._closing = True
        app.root.destroy()
    print("GUI smoke test OK")
    return 0


def run_gui(args):
    global _GUI_USED, _SUPPRESS_SUBPROCESS_WINDOW
    _enable_windows_dpi_awareness()
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    _hide_own_console_if_standalone()
    _SUPPRESS_SUBPROCESS_WINDOW = True
    _GUI_USED = True
    AppClass = _build_gui_classes(tk, ttk, filedialog, messagebox)
    app = AppClass(initial_args=args, smoke_test=False)
    return app.run()


def _should_open_gui(args):
    if args.cli:
        return False
    if args.gui:
        return True
    cli_indicators = (
        args.quiet, args.check, args.check_self, args.list_scripts,
        getattr(args, "verify_download", False), getattr(args, "test_channels", False),
        args.print_app_dir, args.print_data_dir,
        args.rollback, args.scripts_only, args.edit_subscriptions,
        args.watch is not None, args.all_scripts,
        args.no_frontend, args.no_backend, args.no_scripts, args.install_frontend,
        args.force, args.sync_deps, args.no_sync_deps,
        args.stop_running, args.no_kill_orphan_backend,
        args.direct, bool(args.proxy),
        getattr(args, "source_mode", None) is not None,
        getattr(args, "concurrency", None) is not None,
        getattr(args, "custom_type", None) is not None,
        getattr(args, "custom_endpoint", None) is not None,
        getattr(args, "net_proxy", None) is not None,
        getattr(args, "no_fallback", False),
        args.no_elevate, args.pause, bool(args.progress_log),
    )
    return not any(cli_indicators)


def _parse_net_proxy_spec(raw):
    val = (raw or "").strip()
    low = val.lower()
    if not val or low == "system":
        return NET_PROXY_MODE_SYSTEM, ""
    if low in ("none", "direct", "off", "no"):
        return NET_PROXY_MODE_NONE, ""
    return NET_PROXY_MODE_MANUAL, normalize_net_proxy_url(val)


def _configure_download_from_args(args):
    """Resolve download mode, concurrency, network proxy, and custom accelerator (CLI > ENV > settings.json)."""
    global _CUSTOM_PROXIES
    if args.direct and args.proxy:
        raise ValueError("--direct 与 --proxy 不能同时使用。")
    if args.direct and args.source_mode and args.source_mode != SOURCE_MODE_DIRECT:
        raise ValueError("--direct 与 --source-mode %s 不能同时使用。" % args.source_mode)
    if args.source_mode == SOURCE_MODE_DIRECT and (args.proxy or args.custom_endpoint):
        raise ValueError("官方直连模式不能与 --proxy 或 --custom-endpoint 同时使用。")

    cfg = load_download_config()

    env_mode = (os.environ.get("WHIMBOX_SOURCE_MODE") or "").strip()
    if env_mode:
        cfg["download_mode"] = normalize_source_mode(env_mode)
    env_conc = (os.environ.get("WHIMBOX_CONCURRENCY") or "").strip()
    if env_conc:
        cfg["download_concurrency"] = normalize_concurrency(env_conc)
    env_v7_ep = (os.environ.get("WHIMBOX_V7_ENDPOINT") or "").strip()
    if env_v7_ep and not args.custom_endpoint:
        cfg["custom_type"] = CUSTOM_TYPE_EDGEONE_V7
        cfg["custom_endpoint"] = normalize_v7_origin(env_v7_ep)
    env_net_proxy = (os.environ.get("WHIMBOX_NET_PROXY") or "").strip()
    if env_net_proxy:
        cfg["net_proxy_mode"], cfg["net_proxy_url"] = _parse_net_proxy_spec(env_net_proxy)

    if args.source_mode:
        cfg["download_mode"] = normalize_source_mode(args.source_mode)
    if args.direct:
        cfg["download_mode"] = SOURCE_MODE_DIRECT
    if args.concurrency is not None:
        cfg["download_concurrency"] = normalize_concurrency(args.concurrency)
    if args.no_fallback:
        cfg["fallback_on_failure"] = False
    if args.custom_type:
        cfg["custom_type"] = normalize_custom_type(args.custom_type)
    if getattr(args, "net_proxy", None) is not None:
        cfg["net_proxy_mode"], cfg["net_proxy_url"] = _parse_net_proxy_spec(args.net_proxy)
    if args.custom_endpoint is not None:
        raw_ep = args.custom_endpoint.strip()
        if raw_ep:
            if cfg["custom_type"] == CUSTOM_TYPE_EDGEONE_V7:
                cfg["custom_endpoint"] = normalize_v7_origin(raw_ep)
            else:
                cfg["custom_endpoint"] = ",".join(_normalize_prefix_list(raw_ep, include_direct=False))
        else:
            cfg["custom_endpoint"] = ""

    _CUSTOM_PROXIES = None
    if args.proxy:
        normalized = []
        for entry in args.proxy:
            for item in entry.split(","):
                normalized.append(_normalize_proxy_url(item))
        normalized = list(dict.fromkeys(normalized))
        if "" not in normalized and not args.no_fallback:
            normalized.append("")
        _CUSTOM_PROXIES = normalized

    apply_download_config(cfg)


def main():
    global QUIET, _PROGRESS_LOG_PATH, _SUPPRESS_SUBPROCESS_WINDOW, _GUI_USED
    _FAILED_PROXIES.clear()
    _FAILED_CHANNELS.clear()
    _GUI_USED = False
    args = _parser().parse_args()
    QUIET = args.quiet
    _PROGRESS_LOG_PATH = args.progress_log
    _SUPPRESS_SUBPROCESS_WINDOW = bool(args.progress_log)
    # Preserve explicitly configured module paths for embedding/tests; normal CLI
    # starts with the default configuration initialized at import time.
    if args.app_dir or args.data_dir:
        configure_paths(args.app_dir or APP_DIR, args.data_dir)
    if args.print_app_dir:
        print(APP_DIR)
        return 0
    if args.print_data_dir:
        print(DATA_DIR)
        return 0
    try:
        _configure_download_from_args(args)
        if args.smoke_test_gui:
            return smoke_test_gui(args)
        if _should_open_gui(args):
            try:
                return run_gui(args)
            except Exception as gui_exc:
                if args.gui:
                    raise RuntimeError("图形界面启动失败：%s" % gui_exc) from gui_exc
                log("当前环境无法打开图形界面（%s），自动切换为命令行模式。" % gui_exc, "WARN")
        log("Whimbox Updater %s" % VERSION)
        return _execute(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        log(str(exc), "ERROR")
        return 1
    finally:
        _PROGRESS_LOG_PATH = None


def entrypoint():
    code = 1
    elevated_parent = False
    skip_pause = False
    try:
        code = main()
    except _ElevatedExit as exc:
        code = exc.code
        elevated_parent = True
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        if any(flag in sys.argv[1:] for flag in ("-h", "--help", "--version")):
            skip_pause = True
    except KeyboardInterrupt:
        log("用户中断。", "WARN")
        code = 130
    except Exception as exc:
        import traceback
        log("未预期异常：%s\n%s" % (exc, traceback.format_exc()), "ERROR")
    finally:
        double_click = getattr(sys, "frozen", False) and len(sys.argv) == 1 and not _GUI_USED
        quiet_flag = QUIET or ("--quiet" in sys.argv[1:]) or _GUI_USED
        if not elevated_parent and not skip_pause and not quiet_flag and ("--pause" in sys.argv[1:] or double_click):
            try:
                input("\n按回车关闭窗口…")
            except (EOFError, KeyboardInterrupt):
                pass
    return code


if __name__ == "__main__":
    sys.exit(entrypoint())
