# -*- coding: utf-8 -*-
"""Whimbox all-in-one installer & updater: GUI + CLI, full bootstrap, recovery and script sync.

Run the standalone Windows executable (double-click for native GUI, or pass --cli),
or run the source with Python 3.10+. Zero third-party runtime dependencies.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timedelta
import glob
import hashlib
import html
import json
import ntpath
import os
import re
import shutil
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

VERSION = "2.0.0"
DEFAULT_APP_DIR = r"C:\Program Files\whimbox_app"
RELEASES_API = "https://api.github.com/repos/nikkigallery/Whimbox/releases?per_page=30"
RELEASES_ATOM_URL = "https://github.com/nikkigallery/Whimbox/releases.atom"
RELEASES_EXPANDED_ASSETS_PREFIX = "https://github.com/nikkigallery/Whimbox/releases/expanded_assets/"
SCRIPTS_ARCHIVE_URL = "https://github.com/nikkigallery/WhimboxScripts/archive/refs/heads/main.zip"
SCRIPTS_COMMIT_API = "https://api.github.com/repos/nikkigallery/WhimboxScripts/commits/main"
SCRIPTS_GIT_REFS_URL = "https://github.com/nikkigallery/WhimboxScripts.git/info/refs?service=git-upload-pack"
SCRIPTS_RAW_PREFIX = "https://raw.githubusercontent.com/nikkigallery/WhimboxScripts/"
SELF_RELEASES_ATOM_URL = "https://github.com/tesly03/whimbox-updater/releases.atom"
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


def configure_paths(app_dir=None, data_dir=None):
    global APP_DIR, APP_DIR_SOURCE, APP_EXE, PY_EXE, SITE_PACKAGES, ASAR, SCRIPTS_DIR, DOWNLOAD_DIR
    global LOG_DIR_GLOB, SCRIPT_DIR, DATA_DIR, BACKUP_DIR, LEGACY_BACKUP_DIR, USER_SETTINGS_FILE
    global LOG_DIR, WATCHLIST_FILE, STATE_FILE, RELEASE_CACHE, RELEASE_META, SCRIPTS_STATE, _LOG_PATH
    settings_hint = os.path.join(os.path.abspath(data_dir), "settings.json") if data_dir else _default_settings_file()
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
    updater_root = _default_user_updater_root()
    DATA_DIR = os.path.abspath(data_dir or os.path.join(updater_root, install_id))
    USER_SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json") if data_dir else _default_settings_file()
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


def emit_progress(stage=None, percent=None, detail=None, indeterminate=None, status=None):
    payload = {"type": "progress"}
    if stage is not None:
        payload["stage"] = stage
    if percent is not None:
        payload["percent"] = max(0, min(100, int(percent)))
    if detail is not None:
        payload["detail"] = detail
    if indeterminate is not None:
        payload["indeterminate"] = bool(indeterminate)
    if status is not None:
        payload["status"] = status
    _emit_event(payload)


def log(msg, level="INFO"):
    global _LOG_PATH
    stamp = datetime.now().strftime("%H:%M:%S")
    if not QUIET:
        try:
            print("[%s] [%s] %s" % (stamp, level, msg), flush=True)
        except OSError:
            pass
    try:
        if _LOG_PATH is None:
            os.makedirs(LOG_DIR, exist_ok=True)
            _LOG_PATH = os.path.join(LOG_DIR, "updater-%s.log" % datetime.now().strftime("%Y-%m-%d"))
        with open(_LOG_PATH, "a", encoding="utf-8") as output:
            output.write("[%s] [%s] %s\n" % (datetime.now().isoformat(timespec="seconds"), level, msg))
    except OSError:
        pass  # Logging must not prevent permission checks or error reporting.
    _emit_event({"type": "log", "ts": stamp, "level": level, "msg": str(msg)})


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


def _normalize_proxy_url(raw):
    value = (raw or "").strip()
    if not value or value.lower() in ("direct", "none"):
        return ""
    if not value.startswith("https://"):
        raise ValueError("代理地址必须以 https:// 开头：%s" % value)
    return value if value.endswith("/") else value + "/"


def get_proxies():
    if _DIRECT_ONLY:
        return [""]
    if _CUSTOM_PROXIES is not None:
        return list(_CUSTOM_PROXIES)
    env_value = os.environ.get("WHIMBOX_PROXIES")
    if env_value is not None:
        stripped = env_value.strip()
        if stripped.lower() in ("direct", "none"):
            return [""]
        if stripped:
            items = [_normalize_proxy_url(part) for part in stripped.split(",")]
            result = list(dict.fromkeys(items))
            if "" not in result:
                result.append("")
            return result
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


def http_get(url, timeout=20, headers=None):
    request_headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if _is_official_github_api(url):
        token = _github_token()
        if token:
            request_headers["Authorization"] = "Bearer " + token
    request_headers.update(headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=request_headers), timeout=timeout)


def _http_bytes_conditional(url, etag=None, timeout=20, headers=None, max_bytes=4 * 1024 * 1024):
    req_headers = dict(headers or {})
    if etag:
        req_headers["If-None-Match"] = etag
    try:
        with http_get(url, timeout=timeout, headers=req_headers) as response:
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("远端响应超过大小限制")
            return raw, response.headers.get("ETag"), False
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, etag, True
        raise


def http_json(url, timeout=20, headers=None):
    raw, _, _ = _http_bytes_conditional(url, etag=None, timeout=timeout, headers=headers)
    return json.loads(raw.decode("utf-8"))


def _http_json_conditional(url, etag=None, timeout=20, headers=None):
    raw, new_etag, not_modified = _http_bytes_conditional(url, etag=etag, timeout=timeout, headers=headers)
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
    if tag_hints is not None:
        candidates = [dict(item, assets=[]) for item in tag_hints[:max_tags]]
    else:
        raw_atom, new_etag, not_modified = _http_bytes_conditional(
            prefix + RELEASES_ATOM_URL,
            etag=etag if not prefix else None,
            timeout=15 if not prefix else 20,
            headers={"Accept": "application/atom+xml, application/xml, text/xml"},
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
            data = http_json(prefix + RELEASES_API, timeout=15)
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


def download_asset(url, dest, expected_size=None, expected_sha=None, is_whl=False):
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
            return version
        except (OSError, ValueError, zipfile.BadZipFile):
            pass

    part_path = os.path.join(dest_dir, ".%s.part" % expected_sha[:16])
    max_bytes = expected_size or 512 * 1024 * 1024
    max_total_seconds = 900 if (expected_size or 0) > 64 * 1024 * 1024 else 300

    for prefix in _active_proxies(include_direct=True):
        channel = prefix or "GitHub 直连"
        existing_size = 0
        if os.path.isfile(part_path):
            try:
                existing_size = os.path.getsize(part_path)
                if existing_size > max_bytes:
                    os.remove(part_path)
                    existing_size = 0
                elif existing_size > 0 and (expected_size is None or existing_size == expected_size):
                    try:
                        version = verify(part_path)
                        _retry_fs(os.replace, part_path, dest)
                        log("已从断点缓存校验完成：%s" % fname)
                        emit_progress(percent=100, detail="断点缓存已就绪：%s" % fname, indeterminate=False)
                        return version
                    except (OSError, ValueError, zipfile.BadZipFile):
                        if expected_size and existing_size == expected_size:
                            os.remove(part_path)
                            existing_size = 0
            except OSError:
                existing_size = 0

        try:
            log("下载通道：%s" % channel)
            emit_progress(detail="正在连接 %s 下载 %s…" % (channel, fname), indeterminate=True)
            req_headers = {"User-Agent": UA}
            if existing_size > 0:
                req_headers["Range"] = "bytes=%d-" % existing_size
            request = urllib.request.Request(prefix + url, headers=req_headers)
            with urllib.request.urlopen(request, timeout=25 if prefix else 15) as response:
                status = getattr(response, "status", None)
                if status is None and hasattr(response, "getcode"):
                    status = response.getcode()
                content_range = ""
                content_len_hdr = ""
                if hasattr(response, "headers") and response.headers:
                    content_range = response.headers.get("Content-Range") or ""
                    content_len_hdr = response.headers.get("Content-Length") or ""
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
                    started = time.monotonic()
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
                                    detail="%s · %d%% (%s / %s) · %s" % (
                                        fname, pct, _format_size(total), _format_size(display_total), _format_speed(speed)
                                    ),
                                    indeterminate=False,
                                )
                            else:
                                emit_progress(
                                    detail="%s · 已下载 %s · %s" % (fname, _format_size(total), _format_speed(speed)),
                                    indeterminate=True,
                                )
                            last_ui_emit = last_progress
                        if not QUIET and last_progress - last_report >= 3.0:
                            if display_total:
                                pct = min(100, int(total * 100 / display_total))
                                print("  下载进度：%d%% (%s / %s · %s)"
                                      % (pct, _format_size(total), _format_size(display_total), _format_speed(speed)), flush=True)
                            else:
                                print("  已下载：%s (%s)" % (_format_size(total), _format_speed(speed)), flush=True)
                            last_report = last_progress
            try:
                version = verify(part_path, computed_sha=stream_hash.hexdigest())
            except (ValueError, zipfile.BadZipFile):
                if os.path.exists(part_path):
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                raise
            _retry_fs(os.replace, part_path, dest)
            log("下载与 SHA256 校验完成：%s（%s）" % (fname, _format_size(os.path.getsize(dest))))
            emit_progress(percent=100, detail="校验通过：%s" % fname, indeterminate=False)
            return version
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
            _mark_proxy_failed(prefix, exc)
            log("下载通道失败：%s" % str(exc)[:200], "WARN")
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            _mark_proxy_failed(prefix, exc)
            if isinstance(exc, (ValueError, zipfile.BadZipFile)) and os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
            log("下载通道失败：%s" % str(exc)[:200], "WARN")
    raise RuntimeError("所有安装包下载通道均失败；当前安装保持原状。")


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
    for path in glob.glob(os.path.join(DOWNLOAD_DIR, ".*.part")):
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
            ok, _ = run_cmd(command + [path], timeout=1200)
            if ok:
                installed_ok = True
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
            )
            sha = _parse_git_refs_main_sha(raw)
            if sha:
                return sha, None
        except (OSError, ValueError) as exc:
            _mark_proxy_failed(prefix, exc)

    for prefix in _active_proxies(include_direct=False):
        try:
            data = http_json(prefix + SCRIPTS_COMMIT_API, timeout=10)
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
        for prefix in _active_proxies(include_direct=True):
            try:
                raw, _, _ = _http_bytes_conditional(
                    prefix + raw_url,
                    timeout=15 if prefix else 10,
                    headers={"Accept": "application/json, text/plain"},
                    max_bytes=MAX_SCRIPT_BYTES,
                )
                parsed = json.loads(raw.decode("utf-8-sig"))
                if not isinstance(parsed, dict):
                    raise ValueError("路线 JSON 根节点应为对象")
                data = raw
                break
            except urllib.error.HTTPError as exc:
                _mark_proxy_failed(prefix, exc)
                if exc.code == 404:
                    # Likely a UI info.name or different filename casing; fall back to full archive.
                    return None
            except (OSError, ValueError) as exc:
                _mark_proxy_failed(prefix, exc)
        if data is None:
            return None
        fetched[name] = data
    log("已按订阅精准拉取 %d 条路线（跳过整仓归档下载）。" % len(fetched))
    return fetched


_IGNORED_REPO_JSON = {"package.json", "package-lock.json", "tsconfig.json", "manifest.json"}


def download_scripts_archive():
    os.makedirs(DATA_DIR, exist_ok=True)
    for prefix in _active_proxies(include_direct=True):
        fd, temporary = tempfile.mkstemp(prefix=".scripts-", suffix=".zip", dir=DATA_DIR)
        os.close(fd)
        try:
            log("拉取路线仓库：%s" % (prefix or "GitHub 直连"))
            request = urllib.request.Request(prefix + SCRIPTS_ARCHIVE_URL, headers={"User-Agent": UA})
            with urllib.request.urlopen(request, timeout=25 if prefix else 15) as response, open(temporary, "wb") as output:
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
            _mark_proxy_failed(prefix, exc)
            log("路线通道失败：%s" % str(exc)[:200], "WARN")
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
        remote_files = download_scripts_archive()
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

    expanded_urls = []
    for raw_url in urls:
        if "githubusercontent.com/" in raw_url or "github.com/" in raw_url:
            for prefix in _active_proxies(include_direct=True):
                expanded_urls.append(prefix + raw_url)
        else:
            expanded_urls.append(raw_url)

    last_exc = None
    part_path = dest_path + ".part"
    for candidate_url in dict.fromkeys(expanded_urls):
        try:
            log("正在下载%s：%s" % (label, candidate_url))
            emit_progress(detail="正在下载%s…" % label, indeterminate=True)
            req = urllib.request.Request(candidate_url, headers={"User-Agent": UA})
            digest = hashlib.sha256()
            total = 0
            with urllib.request.urlopen(req, timeout=25) as resp, open(part_path, "wb") as out:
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
    if os.name != "nt" or args.no_elevate or args.check or args.list_scripts or args.check_self:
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

            btns = tk.Frame(body, bg="#F4F6FA", pady=16)
            btns.pack(fill="x", side="bottom")
            ttk.Button(btns, text="移除已有任务", command=lambda: self._apply(remove=True)).pack(side="left")
            ttk.Button(btns, text="取消", command=self.win.destroy).pack(side="right", padx=(6, 0))
            ttk.Button(btns, text="保存并注册任务", style="Primary.TButton", command=lambda: self._apply(remove=False)).pack(side="right")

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
            self.root.geometry("880x690")
            self.root.minsize(780, 610)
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
            self.opt_direct = tk.BooleanVar(value=bool(getattr(initial_args, "direct", False)))

            self.stage_var = tk.StringVar(value="准备就绪")
            self.detail_var = tk.StringVar(value="自动检测本地环境与远端最新版本…")
            self.progress_var = tk.DoubleVar(value=0.0)

            self._build_layout()
            self.refresh_local_cards()
            self._append_log("INFO", "奇想盒完整安装与更新助手 v%s 已启动（零配置自动检测模式）。" % VERSION)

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
            opts_row.pack(fill="x", pady=(0, 8))
            tk.Label(opts_row, text="执行范围：", bg="#FFFFFF", fg="#1E293B", font=(self.font_family, 9, "bold")).pack(side="left", padx=(0, 6))
            self.chk_fe = ttk.Checkbutton(opts_row, text="前端客户端", variable=self.opt_frontend, command=self._update_cta_label)
            self.chk_fe.pack(side="left", padx=(0, 12))
            self.chk_be = ttk.Checkbutton(opts_row, text="内置 Python + 后端与依赖", variable=self.opt_backend, command=self._update_cta_label)
            self.chk_be.pack(side="left", padx=(0, 12))
            self.chk_sc = ttk.Checkbutton(opts_row, text="公开路线脚本", variable=self.opt_scripts, command=self._update_cta_label)
            self.chk_sc.pack(side="left", padx=(0, 18))
            self.chk_force = ttk.Checkbutton(opts_row, text="强制重装", variable=self.opt_force, command=self._update_cta_label)
            self.chk_force.pack(side="left", padx=(0, 12))
            self.chk_direct = ttk.Checkbutton(opts_row, text="仅 GitHub 直连", variable=self.opt_direct)
            self.chk_direct.pack(side="left")

            action_row = tk.Frame(ctrl_card, bg="#FFFFFF")
            action_row.pack(fill="x")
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
                           self.chk_fe, self.chk_be, self.chk_sc, self.chk_force, self.chk_direct):
                widget.configure(state=state)
            if busy:
                self.btn_launch.configure(state="disabled")
                self.btn_rollback.configure(state="disabled")
            else:
                self.refresh_local_cards()

        def start_remote_check(self):
            if self._busy:
                return
            self.apply_selected_app_dir()
            self.stage_var.set("正在检查 GitHub 最新版本…")
            self.detail_var.set("支持 API / Releases 页面免配额直连 / 多镜像回退")
            self._set_progress_mode(True)
            self.btn_check.configure(state="disabled")

            direct_only = self.opt_direct.get()

            def _worker():
                global _DIRECT_ONLY
                _FAILED_PROXIES.clear()
                _DIRECT_ONLY = bool(direct_only)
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
            flags = ["--cli", "--no-elevate", "--app-dir", APP_DIR, "--data-dir", DATA_DIR]
            if self.opt_direct.get():
                flags.append("--direct")
            elif _CUSTOM_PROXIES:
                for p in _CUSTOM_PROXIES:
                    if p:
                        flags += ["--proxy", p]
            flags.extend(extra_flags)
            return flags

        def _run_task_in_background(self, extra_flags, action_title):
            if self._busy:
                return
            self.apply_selected_app_dir()
            self._set_busy(True)
            self.progress_var.set(0.0)
            self.stage_var.set("正在启动：%s…" % action_title)
            self.detail_var.set(APP_DIR)

            cli_flags = self._build_worker_cli_flags(extra_flags)

            def _runner():
                global _PROGRESS_CALLBACK, _DIRECT_ONLY, QUIET
                _FAILED_PROXIES.clear()
                _DIRECT_ONLY = bool(self.opt_direct.get())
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
        args.print_app_dir, args.print_data_dir,
        args.rollback, args.scripts_only, args.edit_subscriptions,
        args.watch is not None, args.all_scripts,
        args.no_frontend, args.no_backend, args.no_scripts, args.install_frontend,
        args.force, args.sync_deps, args.no_sync_deps,
        args.stop_running, args.no_kill_orphan_backend,
        args.direct, bool(args.proxy),
        args.no_elevate, args.pause, bool(args.progress_log),
    )
    return not any(cli_indicators)


def main():
    global QUIET, _DIRECT_ONLY, _CUSTOM_PROXIES, _PROGRESS_LOG_PATH, _SUPPRESS_SUBPROCESS_WINDOW, _GUI_USED
    _FAILED_PROXIES.clear()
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
        if args.direct and args.proxy:
            raise ValueError("--direct 与 --proxy 不能同时使用。")
        _DIRECT_ONLY = bool(args.direct)
        _CUSTOM_PROXIES = None
        if args.proxy:
            normalized = []
            for entry in args.proxy:
                for item in entry.split(","):
                    normalized.append(_normalize_proxy_url(item))
            normalized = list(dict.fromkeys(normalized))
            if "" not in normalized:
                normalized.append("")
            _CUSTOM_PROXIES = normalized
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
