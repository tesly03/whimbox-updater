from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import uuid
import zipfile


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import whimbox_updater as updater  # noqa: E402


class _MockHTTPResponse:
    def __init__(self, body: bytes, headers=None, status=200):
        self._buf = io.BytesIO(body)
        self.headers = headers or {}
        self.status = status

    def read(self, size=-1):
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._buf.close()


def _build_asar(package_version: str) -> bytes:
    pkg_bytes = json.dumps({"name": "whimbox_app", "version": package_version}).encode("utf-8")
    header_json = json.dumps({
        "files": {
            "package.json": {"size": len(pkg_bytes), "offset": "0"},
        }
    }).encode("utf-8")
    pad = (-len(header_json)) % 4
    padded_json = header_json + (b"\x00" * pad)
    inner_pickle_size = 4 + len(padded_json)
    header_size = 4 + inner_pickle_size
    prefix = struct.pack("<4I", 4, header_size, inner_pickle_size, len(header_json))
    return prefix + padded_json + pkg_bytes


def _build_wheel(path: Path, version: str = "2.0.0", name: str = "whimbox", extra_metadata: bool = False) -> bytes:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("whimbox/__init__.py", "")
        zf.writestr("whimbox/main.py", "def main(): pass\n")
        zf.writestr(f"whimbox-{version}.dist-info/METADATA", f"Name: {name}\nVersion: {version}\n")
        if extra_metadata:
            zf.writestr("whimbox-1.0.0.dist-info/METADATA", f"Name: {name}\nVersion: 1.0.0\n")
    return path.read_bytes()


class UpdaterTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="whimbox-updater-test-")
        self.root = Path(self.temp.name)
        self.app = self.root / "app"
        self.data = self.root / "data"
        self.app.mkdir()
        self.data.mkdir()
        self._globals = {
            name: getattr(updater, name)
            for name in (
                "APP_DIR", "APP_DIR_SOURCE", "APP_EXE", "PY_EXE", "SITE_PACKAGES", "ASAR", "SCRIPTS_DIR",
                "DOWNLOAD_DIR", "DATA_DIR", "BACKUP_DIR", "LEGACY_BACKUP_DIR", "LOG_DIR",
                "WATCHLIST_FILE", "STATE_FILE", "RELEASE_CACHE", "RELEASE_META", "SCRIPTS_STATE",
                "USER_SETTINGS_FILE", "LOG_DIR_GLOB", "SCRIPT_DIR", "QUIET", "_LOG_PATH",
                "_DIRECT_ONLY", "_CUSTOM_PROXIES", "_SOURCE_MODE", "_DOWNLOAD_CONCURRENCY",
                "_FALLBACK_ON_FAILURE", "_CUSTOM_TYPE", "_CUSTOM_ENDPOINT", "_V7_SECRET_MEM",
                "_NET_PROXY_MODE", "_NET_PROXY_URL", "_NET_PROXY_AUTH_MEM", "NET_PROXY_CREDENTIAL_TARGET",
                "MULTIPART_MIN_BYTES", "_PROGRESS_CALLBACK", "_PROGRESS_LOG_PATH",
                "_SUPPRESS_SUBPROCESS_WINDOW", "_GUI_USED",
            )
            if hasattr(updater, name)
        }
        updater.configure_paths(app_dir=str(self.app), data_dir=str(self.data))
        updater.LEGACY_BACKUP_DIR = str(self.data / "legacy-backups")
        Path(updater.LEGACY_BACKUP_DIR).mkdir(parents=True, exist_ok=True)
        self._make_app_layout()
        Path(updater.SITE_PACKAGES).mkdir(parents=True, exist_ok=True)
        Path(updater.SCRIPTS_DIR).mkdir(parents=True, exist_ok=True)
        Path(updater.BACKUP_DIR).mkdir(parents=True, exist_ok=True)
        Path(updater.LOG_DIR).mkdir(parents=True, exist_ok=True)
        updater.QUIET = True
        updater._LOG_PATH = None
        updater.reset_download_runtime_state()
        updater._PROGRESS_CALLBACK = None
        updater._PROGRESS_LOG_PATH = None
        updater._SUPPRESS_SUBPROCESS_WINDOW = False
        updater._GUI_USED = False

    def tearDown(self):
        updater._FAILED_PROXIES.clear()
        updater._FAILED_CHANNELS.clear()
        for name, value in self._globals.items():
            setattr(updater, name, value)
        self.temp.cleanup()

    def _make_app_layout(self):
        py = Path(updater.PY_EXE)
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"mock embedded python")
        asar = Path(updater.ASAR)
        asar.parent.mkdir(parents=True, exist_ok=True)
        asar.write_bytes(b"mock app.asar")
        Path(updater.SCRIPTS_DIR).mkdir(parents=True, exist_ok=True)

    def make_package(self, version: str, marker: str):
        site = Path(updater.SITE_PACKAGES)
        package = site / "whimbox"
        package.mkdir(parents=True, exist_ok=True)
        (package / "fixture-version.txt").write_text(marker, encoding="utf-8")
        info = site / f"whimbox-{version}.dist-info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "METADATA").write_text(
            f"Name: whimbox\nVersion: {version}\n", encoding="utf-8"
        )
        return package, info

    @staticmethod
    def release(backend="2.0.0", frontend=None, digest="a" * 64, body=""):
        assets = []
        if backend:
            assets.append({
                "name": f"whimbox-{backend}-py3-none-any.whl",
                "size": 16,
                "digest": f"sha256:{digest}",
                "browser_download_url": f"https://github.com/nikkigallery/Whimbox/releases/download/{backend}/whimbox-{backend}-py3-none-any.whl",
            })
        if frontend:
            assets.append({
                "name": f"whimbox_app-setup-{frontend}.exe",
                "size": 32,
                "digest": f"sha256:{digest}",
                "browser_download_url": f"https://github.com/nikkigallery/Whimbox/releases/download/{frontend}/whimbox_app-setup-{frontend}.exe",
            })
        return [{
            "tag_name": f"v{backend or frontend}",
            "published_at": "2026-01-01T00:00:00Z",
            "body": body,
            "assets": assets,
        }]

    def run_main(self, args):
        with mock.patch.object(sys, "argv", ["whimbox_updater.py", *args, "--quiet"]), \
                mock.patch.object(updater, "UpdateLock", return_value=contextlib.nullcontext()), \
                mock.patch.object(updater, "find_running_whimbox_processes", return_value=[]):
            return updater.main()

    # ------------------------------------------------------------------
    # Existing core regression tests
    # ------------------------------------------------------------------
    def test_configure_paths_does_not_create_data_files(self):
        app = self.root / "other-app"
        data = self.root / "not-created"
        updater.configure_paths(app_dir=str(app), data_dir=str(data))
        self.assertEqual(Path(updater.APP_DIR), app)
        self.assertEqual(Path(updater.DATA_DIR), data)
        self.assertFalse(data.exists())

    def test_runtime_dir_uses_executable_directory_when_frozen(self):
        executable = self.root / "bundle" / "updater.exe"
        with mock.patch.object(updater.sys, "frozen", True, create=True), \
                mock.patch.object(updater.sys, "executable", str(executable)):
            self.assertEqual(Path(updater.runtime_dir()), executable.parent)

    def test_entrypoint_elevated_parent_preserves_exit_code_without_pausing(self):
        for arguments in (["updater.exe"], ["updater.exe", "--pause"]):
            with self.subTest(arguments=arguments):
                with mock.patch.object(updater.sys, "frozen", True, create=True), \
                        mock.patch.object(updater.sys, "argv", arguments), \
                        mock.patch.object(updater, "QUIET", False), \
                        mock.patch.object(updater, "main", side_effect=updater._ElevatedExit(23)), \
                        mock.patch("builtins.input", return_value="") as pause:
                    self.assertEqual(updater.entrypoint(), 23)
                pause.assert_not_called()

    def test_frozen_no_argument_elevation_passes_pause_to_child(self):
        shell = mock.Mock()
        kernel = mock.Mock()
        windll = mock.Mock()
        windll.shell32.IsUserAnAdmin.return_value = False
        captured = {}

        def execute(info):
            captured["parameters"] = info._obj.lpParameters
            info._obj.hProcess = 42
            return True

        def exit_code(handle, code):
            code._obj.value = 7
            return True

        shell.ShellExecuteExW.side_effect = execute
        kernel.WaitForSingleObject.return_value = 0
        kernel.GetExitCodeProcess.side_effect = exit_code
        libraries = {"shell32": shell, "kernel32": kernel}
        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater.sys, "frozen", True, create=True), \
                mock.patch.object(updater.sys, "argv", ["updater.exe"]), \
                mock.patch.object(updater, "QUIET", False), \
                mock.patch.object(updater, "log"), \
                mock.patch.object(updater.ctypes, "windll", windll, create=True), \
                mock.patch.object(updater.ctypes, "WinDLL", side_effect=lambda name, **kwargs: libraries[name], create=True):
            with self.assertRaises(updater._ElevatedExit) as raised:
                updater.ensure_admin()
        self.assertEqual(raised.exception.code, 7)
        self.assertIn("--pause", captured["parameters"].split())
        kernel.CloseHandle.assert_called_once_with(42)

    def test_version_constant_matches_semver_and_changelog(self):
        self.assertRegex(updater.VERSION, r"^\d+\.\d+\.\d+$")
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## v{updater.VERSION}", changelog)

    def test_repo_batch_files_are_crlf_and_install_task_ps1_is_ascii(self):
        bat_files = list(REPO_ROOT.glob("*.bat"))
        self.assertTrue(bat_files)
        for bat in bat_files:
            raw = bat.read_bytes()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), f"{bat.name} must use CRLF")
        (REPO_ROOT / "install_task.ps1").read_bytes().decode("ascii")

    def test_backend_version_fallback_uses_semantic_order(self):
        site = Path(updater.SITE_PACKAGES)
        (site / "whimbox-1.9.0.dist-info").mkdir()
        (site / "whimbox-1.10.0.dist-info").mkdir()
        with mock.patch.object(updater.subprocess, "run", side_effect=OSError("offline")):
            self.assertEqual(updater.backend_version(), "1.10.0")

    def test_load_watchlist_empty_is_empty_but_invalid_input_raises(self):
        watchlist = Path(updater.WATCHLIST_FILE)
        self.assertEqual(updater.load_watchlist(), [])
        watchlist.parent.mkdir(parents=True, exist_ok=True)
        watchlist.write_text('{"scripts": []}', encoding="utf-8")
        self.assertEqual(updater.load_watchlist(), [])
        for invalid in ("{", '{"scripts": "all"}', "42"):
            with self.subTest(invalid=invalid):
                watchlist.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    updater.load_watchlist()

    def test_valid_watchlist_limits_script_sync(self):
        watchlist = Path(updater.WATCHLIST_FILE)
        watchlist.write_text('{"scripts": ["wanted.json"]}', encoding="utf-8")
        remote = {
            "wanted.json": b'{"route": "wanted"}',
            "other.json": b'{"route": "other"}',
        }
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=(None, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value=remote):
            counts = updater.sync_scripts(only=updater.load_watchlist())
        scripts = Path(updater.SCRIPTS_DIR)
        self.assertEqual((scripts / "wanted.json").read_bytes(), remote["wanted.json"])
        self.assertFalse((scripts / "other.json").exists())
        self.assertEqual(counts["added"], 1)
        self.assertEqual(counts["failed"], 0)

    def test_update_lock_rejects_second_owner_and_releases_after_exit(self):
        lock_path = self.data / "updater.lock"
        with updater.UpdateLock(str(lock_path)):
            with self.assertRaises(RuntimeError):
                with updater.UpdateLock(str(lock_path)):
                    pass
        with updater.UpdateLock(str(lock_path)):
            self.assertTrue(lock_path.is_file())

    def test_sync_scripts_failed_atomic_replace_preserves_original(self):
        scripts = Path(updater.SCRIPTS_DIR)
        target = scripts / "route.json"
        target.write_bytes(b'{"version": 1}')
        original_replace = updater.os.replace

        def replace(source, destination):
            if os.path.abspath(destination) == str(target):
                raise OSError("mock replace failure")
            return original_replace(source, destination)

        with mock.patch.object(updater, "fetch_scripts_commit", return_value=(None, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value={"route.json": b'{"version": 2}'}), \
                mock.patch.object(updater.os, "replace", side_effect=replace):
            counts = updater.sync_scripts()
        self.assertEqual(target.read_bytes(), b'{"version": 1}')
        self.assertGreater(counts["failed"], 0)

    def test_sync_scripts_reports_write_failure_and_keeps_previous_file(self):
        target = Path(updater.SCRIPTS_DIR) / "route.json"
        target.write_bytes(b'{"version": 1}')
        original_write = updater.atomic_write_bytes
        written_paths = []

        def write(path, data):
            written_paths.append(os.path.abspath(path))
            if os.path.abspath(path) == str(target):
                raise OSError("disk full")
            original_write(path, data)

        with mock.patch.object(updater, "fetch_scripts_commit", return_value=(None, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value={"route.json": b'{"version": 2}'}), \
                mock.patch.object(updater, "atomic_write_bytes", side_effect=write) as atomic_write:
            counts = updater.sync_scripts()
        self.assertEqual(target.read_bytes(), b'{"version": 1}')
        self.assertIn(str(target), written_paths)
        self.assertTrue(any(os.path.abspath(call.args[0]) == str(target) for call in atomic_write.call_args_list))
        self.assertGreater(counts["failed"], 0)

    def test_backup_and_explicit_rollback_restore_selected_backup(self):
        package, info = self.make_package("1.0.0", "old")
        backup = updater.backup_backend("1.0.0")
        self.assertTrue(Path(backup).is_dir())
        (package / "fixture-version.txt").write_text("new", encoding="utf-8")
        (info / "METADATA").write_text("Name: whimbox\nVersion: 2.0.0\n", encoding="utf-8")
        new_info = Path(updater.SITE_PACKAGES) / "whimbox-2.0.0.dist-info"
        new_info.mkdir()
        with mock.patch.object(updater.subprocess, "run", side_effect=OSError("no embedded python")):
            self.assertTrue(updater.rollback_backend("2.0.0", backup_dir=backup))
        self.assertEqual((package / "fixture-version.txt").read_text(encoding="utf-8"), "old")
        self.assertFalse(new_info.exists())

    def test_rollback_compensation_failure_preserves_previous_package(self):
        package, info = self.make_package("1.0.0", "known-good-old")
        backup = updater.backup_backend("1.0.0")
        new_info = info.with_name("whimbox-2.0.0.dist-info")
        info.rename(new_info)
        (new_info / "METADATA").write_text("Name: whimbox\nVersion: 2.0.0\n", encoding="utf-8")
        (package / "fixture-version.txt").write_text("current-only-copy", encoding="utf-8")
        original_replace = updater.os.replace

        def replace(source, destination):
            if (os.path.abspath(destination) == str(package)
                    and os.path.basename(source).startswith("previous-")):
                raise PermissionError("mock Windows lock during rollback compensation")
            return original_replace(source, destination)

        with mock.patch.object(updater, "backend_version", return_value="2.0.0"), \
                mock.patch.object(updater.os, "replace", side_effect=replace), \
                mock.patch.object(updater.time, "sleep"):
            self.assertFalse(updater.rollback_backend("2.0.0", backup_dir=backup))
        stages = list(Path(updater.SITE_PACKAGES).glob(".whimbox-restore-*"))
        self.assertEqual(len(stages), 1)
        retained = [path / "fixture-version.txt" for path in stages[0].glob("previous-*")
                    if (path / "fixture-version.txt").is_file()]
        self.assertEqual(len(retained), 1)
        self.assertEqual(retained[0].read_text(encoding="utf-8"), "current-only-copy")
        self.assertTrue((stages[0] / "recovery.json").is_file())
        self.assertTrue(new_info.is_dir())
        self.assertTrue(Path(backup).is_dir())

    def test_corrupt_backup_is_rejected_without_touching_live_package(self):
        package, _ = self.make_package("1.0.0", "original")
        backup = Path(updater.backup_backend("1.0.0"))
        (package / "fixture-version.txt").write_text("current", encoding="utf-8")
        new_info = Path(updater.SITE_PACKAGES) / "whimbox-2.0.0.dist-info"
        new_info.mkdir()
        (new_info / "METADATA").write_text("Name: whimbox\nVersion: 2.0.0\n", encoding="utf-8")
        (backup / "whimbox" / "fixture-version.txt").write_text("tampered", encoding="utf-8")
        with mock.patch.object(updater.subprocess, "run", side_effect=OSError("no embedded python")):
            self.assertFalse(updater.rollback_backend("2.0.0", backup_dir=str(backup)))
        self.assertEqual((package / "fixture-version.txt").read_text(encoding="utf-8"), "current")
        self.assertTrue(new_info.is_dir())

    def test_install_whl_uses_no_deps_and_pip_check_and_cwd(self):
        calls = []

        def run(args, timeout=600, cwd=None):
            calls.append((list(args), cwd))
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run):
            self.assertTrue(updater.install_whl("fixture.whl"))
        install_calls = [args for args, _ in calls if "install" in args]
        self.assertTrue(install_calls)
        self.assertTrue(all("--no-deps" in args for args in install_calls))
        self.assertFalse(any("setuptools" in args for args in install_calls))
        self.assertTrue(any("check" in args for args, _ in calls))
        import_calls = [(args, cwd) for args, cwd in calls if any("importlib.util, whimbox" in a for a in args)]
        self.assertEqual(len(import_calls), 1)
        self.assertEqual(import_calls[0][1], updater.APP_DIR)

    def test_install_whl_pip_check_failure_fails_install(self):
        calls = []

        def run(args, timeout=600, cwd=None):
            calls.append(list(args))
            if args[-1] == "check":
                return False, "whimbox 3.2.0 requires watchdog==6.0.0, which is not installed."
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run):
            self.assertFalse(updater.install_whl("fixture.whl"))
        self.assertTrue(any("check" in args for args in calls))
        self.assertFalse(any(any("whimbox" in item and "import" in item for item in args) for args in calls))

    def test_install_whl_force_adds_force_reinstall(self):
        calls = []

        def run(args, timeout=600, cwd=None):
            calls.append(list(args))
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run):
            self.assertTrue(updater.install_whl("fixture.whl", force=True))
        install_calls = [args for args in calls if "install" in args]
        self.assertEqual(len(install_calls), 1)
        self.assertIn("--force-reinstall", install_calls[0])
        self.assertIn("--no-deps", install_calls[0])

    def test_install_whl_sync_deps_uses_mirrors_with_fallback(self):
        calls = []

        def run(args, timeout=600, cwd=None):
            calls.append(list(args))
            if "install" in args and "-i" in args and args[args.index("-i") + 1] == updater.PIP_MIRRORS[0]:
                return False, "mirror 0 failed"
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run):
            self.assertTrue(updater.install_whl("fixture.whl", sync_deps=True))
        install_calls = [args for args in calls if "install" in args]
        self.assertEqual(len(install_calls), 2)
        self.assertFalse(any("--no-deps" in args for args in install_calls))
        self.assertIn(updater.PIP_MIRRORS[0], install_calls[0])
        self.assertIn(updater.PIP_MIRRORS[1], install_calls[1])

    def test_main_force_forwards_reinstall_flag(self):
        wheel_name = "whimbox-2.0.0-py3-none-any.whl"
        this_backup = str(self.root / "this-run-backup")
        with mock.patch.object(updater, "backend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("2.0.0")), \
                mock.patch.object(updater, "download_asset", return_value="2.0.0"), \
                mock.patch.object(updater, "backup_backend", return_value=this_backup), \
                mock.patch.object(updater, "install_whl", return_value=True) as install:
            rc = self.run_main(["--no-elevate", "--no-scripts", "--force"])
        self.assertEqual(rc, 0)
        install.assert_called_once_with(
            os.path.join(updater.DOWNLOAD_DIR, wheel_name), force=True, sync_deps=False
        )

    def test_download_failure_does_not_rollback_historical_backup(self):
        self.make_package("2.0.0", "current")
        with mock.patch.object(updater, "backend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release()), \
                mock.patch.object(updater, "download_asset", side_effect=RuntimeError("offline")), \
                mock.patch.object(updater, "rollback_backend") as rollback:
            rc = self.run_main(["--no-elevate", "--no-scripts"])
        self.assertNotEqual(rc, 0)
        rollback.assert_not_called()

    def test_backup_failure_does_not_rollback_historical_backup(self):
        self.make_package("1.0.0", "current")
        with mock.patch.object(updater, "backend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release()), \
                mock.patch.object(updater, "download_asset", return_value="2.0.0"), \
                mock.patch.object(updater, "backup_backend", side_effect=OSError("backup failed")), \
                mock.patch.object(updater, "rollback_backend") as rollback:
            rc = self.run_main(["--no-elevate", "--no-scripts"])
        self.assertNotEqual(rc, 0)
        rollback.assert_not_called()

    def test_install_failure_rolls_back_using_this_run_backup(self):
        self.make_package("1.0.0", "current")
        this_backup = str(self.root / "this-run-backup")
        with mock.patch.object(updater, "backend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release()), \
                mock.patch.object(updater, "download_asset", return_value="2.0.0"), \
                mock.patch.object(updater, "backup_backend", return_value=this_backup), \
                mock.patch.object(updater, "install_whl", return_value=False), \
                mock.patch.object(updater, "rollback_backend", return_value=True) as rollback:
            rc = self.run_main(["--no-elevate", "--no-scripts"])
        self.assertNotEqual(rc, 0)
        rollback.assert_called_once_with("2.0.0", backup_dir=this_backup)

    def test_invalid_watchlist_does_not_fall_back_to_full_sync(self):
        Path(updater.WATCHLIST_FILE).parent.mkdir(parents=True, exist_ok=True)
        Path(updater.WATCHLIST_FILE).write_text("{", encoding="utf-8")
        with mock.patch.object(updater, "backend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("2.0.0")), \
                mock.patch.object(updater, "sync_scripts") as sync:
            rc = self.run_main(["--no-elevate"])
        self.assertNotEqual(rc, 0)
        sync.assert_not_called()

    def test_script_sync_failure_causes_nonzero_exit(self):
        failed = {"added": 0, "updated": 0, "same": 0, "failed": 1}
        with mock.patch.object(updater, "backend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("2.0.0")), \
                mock.patch.object(updater, "load_watchlist", return_value=[]), \
                mock.patch.object(updater, "sync_scripts", return_value=failed):
            rc = self.run_main(["--no-elevate"])
        self.assertNotEqual(rc, 0)

    def test_frontend_failure_causes_nonzero_exit(self):
        releases = self.release("2.0.0", "2.0.0")
        with mock.patch.object(updater, "backend_version", return_value="2.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=releases), \
                mock.patch.object(updater, "download_asset", return_value=None), \
                mock.patch.object(updater, "install_frontend", return_value=False), \
                mock.patch.object(updater, "sync_scripts", return_value={"added": 0, "updated": 0, "same": 0, "failed": 0}):
            rc = self.run_main(["--no-elevate", "--no-scripts", "--install-frontend"])
        self.assertNotEqual(rc, 0)

    def test_save_state_clears_stale_errors_and_preserves_last_success(self):
        state = Path(updater.STATE_FILE)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({
            "last_backend_update": "2026-01-01 00:00:00",
            "backend_error": "old backend failure",
            "frontend_error": "old frontend failure",
            "scripts_error": "old scripts failure",
        }), encoding="utf-8")
        updater.save_state({"backend_version": "2.0.0"})
        saved = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(saved["last_backend_update"], "2026-01-01 00:00:00")
        self.assertNotIn("backend_error", saved)
        self.assertNotIn("frontend_error", saved)
        self.assertNotIn("scripts_error", saved)

    # ------------------------------------------------------------------
    # New v1.2.0 security, frontend/backend, sync, and hygiene tests
    # ------------------------------------------------------------------
    def test_frontend_version_parses_asar_and_falls_back_to_logs(self):
        Path(updater.ASAR).write_bytes(_build_asar("3.1.4"))
        self.assertEqual(updater.frontend_version(), "3.1.4")

        # Corrupt ASAR falls back to latest log file.
        Path(updater.ASAR).write_bytes(b"corrupt")
        logs_dir = self.app / "logs"
        logs_dir.mkdir(exist_ok=True)
        (logs_dir / "app-2026-11-01.log").write_text("Whimbox App version=3.1.0\n", encoding="utf-8")
        (logs_dir / "app-2026-11-08.log").write_text("Whimbox App version=3.1.3\n", encoding="utf-8")
        self.assertEqual(updater.frontend_version(), "3.1.3")

    def test_verify_wheel_validates_package_and_rejects_malformed(self):
        good = self.root / "good.whl"
        _build_wheel(good, version="3.1.5")
        self.assertEqual(updater.verify_wheel(str(good)), "3.1.5")

        wrong_name = self.root / "wrong.whl"
        _build_wheel(wrong_name, version="3.1.5", name="otherpkg")
        with self.assertRaises(ValueError):
            updater.verify_wheel(str(wrong_name))

        dup_meta = self.root / "dup.whl"
        _build_wheel(dup_meta, version="3.1.5", extra_metadata=True)
        with self.assertRaises(ValueError):
            updater.verify_wheel(str(dup_meta))

        bad_zip = self.root / "bad.whl"
        bad_zip.write_bytes(b"not a zip")
        with self.assertRaises(zipfile.BadZipFile):
            updater.verify_wheel(str(bad_zip))

    def test_download_asset_verifies_url_sha_size_cache_and_fallback(self):
        wheel_src = self.root / "src.whl"
        wheel_bytes = _build_wheel(wheel_src, version="3.1.5")
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = "https://github.com/nikkigallery/Whimbox/releases/download/3.1.5/whimbox-3.1.5-py3-none-any.whl"
        dest = self.data / "downloads" / "whimbox-3.1.5-py3-none-any.whl"

        # Reject missing SHA256 and non-official URL.
        with self.assertRaises(RuntimeError):
            updater.download_asset(official_url, str(dest), len(wheel_bytes), None, is_whl=True)
        with self.assertRaises(ValueError):
            updater.download_asset("https://evil.example/whimbox.whl", str(dest), len(wheel_bytes), wheel_sha, is_whl=True)

        # First proxy returns bad bytes; second returns valid wheel.
        attempts = []

        def fake_urlopen(req, timeout=20):
            attempts.append(req.full_url)
            if len(attempts) == 1:
                return _MockHTTPResponse(b"corrupted" * 10)
            return _MockHTTPResponse(wheel_bytes)

        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            version = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True)
        self.assertEqual(version, "3.1.5")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(dest.read_bytes(), wheel_bytes)

        # Cached file hits without network.
        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=AssertionError("should use cache")):
            self.assertEqual(
                updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True),
                "3.1.5",
            )

    def test_fetch_releases_uses_etag_304_and_never_sends_token_to_proxies(self):
        releases_payload = self.release("3.1.5", "3.1.4", digest="b" * 64)
        seen_requests = []

        def first_urlopen(req, timeout=20):
            seen_requests.append((req.full_url, dict(req.header_items())))
            return _MockHTTPResponse(json.dumps(releases_payload).encode("utf-8"), headers={"ETag": '"etag-v1"'})

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "secret-token"}, clear=False), \
                mock.patch.object(updater.urllib.request, "urlopen", side_effect=first_urlopen):
            got = updater.fetch_releases()
        self.assertEqual(got[0]["tag_name"], "v3.1.5")
        self.assertEqual(seen_requests[0][1].get("Authorization"), "Bearer secret-token")

        # Second call sends If-None-Match and handles 304 without re-downloading payload.
        seen_second = []

        def not_modified_urlopen(req, timeout=20):
            seen_second.append((req.full_url, dict(req.header_items())))
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)

        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=not_modified_urlopen):
            got_cached = updater.fetch_releases()
        self.assertEqual(got_cached[0]["tag_name"], "v3.1.5")
        self.assertEqual(seen_second[0][1].get("If-none-match"), '"etag-v1"')

        # When direct GitHub fails and proxies are used, Authorization header MUST NOT be sent.
        proxy_requests = []

        def proxy_only_urlopen(req, timeout=20):
            proxy_requests.append((req.full_url, dict(req.header_items())))
            if req.full_url.startswith("https://api.github.com/") or req.full_url.startswith("https://github.com/"):
                raise OSError("direct blocked")
            return _MockHTTPResponse(json.dumps(releases_payload).encode("utf-8"))

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "secret-token"}, clear=False), \
                mock.patch.object(updater.urllib.request, "urlopen", side_effect=proxy_only_urlopen):
            got_proxy = updater.fetch_releases()
        self.assertEqual(got_proxy[0]["tag_name"], "v3.1.5")
        non_api_calls = [
            hdrs for url, hdrs in proxy_requests
            if not url.startswith("https://api.github.com/")
        ]
        proxy_calls = [
            hdrs for url, hdrs in proxy_requests
            if not url.startswith("https://api.github.com/") and not url.startswith("https://github.com/")
        ]
        self.assertEqual(len(proxy_calls), 2)
        for hdrs in non_api_calls:
            self.assertNotIn("Authorization", hdrs)

    def test_fetch_releases_proxy_consensus_rejects_mismatched_digest(self):
        rel_a = self.release("3.1.5", digest="1" * 64)
        rel_b = self.release("3.1.5", digest="2" * 64)
        call_num = {"n": 0}

        def tampered_urlopen(req, timeout=20):
            if req.full_url.startswith("https://api.github.com/") or req.full_url.startswith("https://github.com/"):
                raise OSError("direct blocked")
            call_num["n"] += 1
            payload = rel_a if call_num["n"] == 1 else rel_b
            return _MockHTTPResponse(json.dumps(payload).encode("utf-8"))

        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=tampered_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                updater.fetch_releases()
        self.assertIn("摘要不一致", str(ctx.exception))

    def test_proxy_consensus_filters_uncorroborated_fake_tag(self):
        real = self.release("3.1.5", digest="a" * 64)[0]
        fake = self.release("9.9.9", digest="f" * 64)[0]
        chosen = updater._select_verified_proxy_releases([fake, real], [real])
        self.assertEqual([r["tag_name"] for r in chosen], ["v3.1.5"])

    def test_env_for_pip_isolates_embedded_python(self):
        with mock.patch.dict(os.environ, {
            "PYTHONPATH": "/some/external/path",
            "_MEIPASS": "/tmp/pyinstaller",
            "TCL_LIBRARY": "/tmp/tcl",
        }, clear=False):
            env = updater.env_for_pip()
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("_MEIPASS", env)
        self.assertNotIn("TCL_LIBRARY", env)
        py_dir = os.path.dirname(os.path.abspath(updater.PY_EXE))
        self.assertEqual(env["PYTHONHOME"], py_dir)
        self.assertTrue(env["PATH"].startswith(py_dir + os.pathsep))
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")

    def test_frontend_install_cmdline_uses_unquoted_nsis_dir_and_rejects_non_ascii(self):
        cmd = updater._frontend_install_cmdline(r"/tmp/setup.exe", r"/tmp/whimbox app")
        self.assertTrue(cmd.endswith("/S /D=" + os.path.abspath(r"/tmp/whimbox app")))
        self.assertNotIn('"/D=', cmd)
        with self.assertRaises(ValueError):
            updater._frontend_install_cmdline(r"/tmp/setup.exe", str(self.root / "奇想盒"))

    def test_running_whimbox_blocks_backend_update_and_rollback_but_allows_check_and_scripts(self):
        running = [(1234, "whimbox_app.exe", str(self.app / "whimbox_app.exe"))]
        with mock.patch.object(sys, "argv", ["whimbox_updater.py", "--no-elevate", "--no-scripts", "--quiet"]), \
                mock.patch.object(updater, "UpdateLock", return_value=contextlib.nullcontext()), \
                mock.patch.object(updater, "find_running_whimbox_processes", return_value=running), \
                mock.patch.object(updater, "backend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("2.0.0")), \
                mock.patch.object(updater, "download_asset") as dl:
            rc = updater.main()
        self.assertNotEqual(rc, 0)
        dl.assert_not_called()

        # --check is allowed even when Whimbox is running.
        with mock.patch.object(sys, "argv", ["whimbox_updater.py", "--check", "--quiet"]), \
                mock.patch.object(updater, "UpdateLock", return_value=contextlib.nullcontext()), \
                mock.patch.object(updater, "find_running_whimbox_processes", return_value=running), \
                mock.patch.object(updater, "backend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.0.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("2.0.0")):
            self.assertEqual(updater.main(), 0)

        # --scripts-only is allowed (Whimbox watches scripts/ for hot reload).
        with mock.patch.object(sys, "argv", ["whimbox_updater.py", "--no-elevate", "--scripts-only", "--quiet"]), \
                mock.patch.object(updater, "UpdateLock", return_value=contextlib.nullcontext()), \
                mock.patch.object(updater, "find_running_whimbox_processes", return_value=running), \
                mock.patch.object(updater, "sync_scripts", return_value={"added": 1, "updated": 0, "same": 0, "failed": 0}):
            self.assertEqual(updater.main(), 0)

    def test_incremental_script_sync_skips_download_when_commit_unchanged(self):
        remote = {"a.json": b'{"info": {"name": "a"}}'}
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("abc123456789", '"etag1"')), \
                mock.patch.object(updater, "download_scripts_archive", return_value=remote) as dl:
            first = updater.sync_scripts()
        self.assertEqual(first["added"], 1)
        self.assertEqual(dl.call_count, 1)

        # Second sync with same commit SHA and file present skips archive download.
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("abc123456789", '"etag1"')), \
                mock.patch.object(updater, "download_scripts_archive", side_effect=AssertionError("should skip")):
            second = updater.sync_scripts()
        self.assertTrue(second.get("skipped_download"))
        self.assertEqual(second["same"], 1)

        # Removing local file triggers re-download even with same commit SHA.
        (Path(updater.SCRIPTS_DIR) / "a.json").unlink()
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("abc123456789", '"etag1"')), \
                mock.patch.object(updater, "download_scripts_archive", return_value=remote) as dl2:
            third = updater.sync_scripts()
        self.assertEqual(dl2.call_count, 1)
        self.assertEqual(third["added"], 1)

        # --force bypasses commit cache.
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("abc123456789", '"etag1"')), \
                mock.patch.object(updater, "download_scripts_archive", return_value=remote) as dl3:
            fourth = updater.sync_scripts(force=True)
        self.assertEqual(dl3.call_count, 1)
        self.assertEqual(fourth["updated"], 1)

    def test_sync_scripts_isolates_bad_json_and_matches_case_insensitive_on_windows(self):
        remote = {
            "Good.json": b'{"info": {"name": "good"}}',
            "broken.json": b'{not valid json',
        }
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=(None, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value=remote):
            counts = updater.sync_scripts()
        self.assertEqual(counts["added"], 1)
        self.assertEqual(counts["failed"], 1)
        self.assertTrue((Path(updater.SCRIPTS_DIR) / "Good.json").is_file())

        with mock.patch.object(updater.os, "name", "nt"):
            matched, missing = updater._match_wanted_scripts(remote, ["good.json"])
        self.assertEqual(list(matched.keys()), ["Good.json"])
        self.assertEqual(missing, set())

    def test_smart_elevation_and_config_edit_before_elevation(self):
        args = updater._parser().parse_args(["--no-scripts"])
        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater, "_dir_is_writable", return_value=True):
            self.assertFalse(updater._needs_elevation(args))
        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater, "_dir_is_writable", return_value=False):
            self.assertTrue(updater._needs_elevation(args))

        # --install-frontend always requires elevation on Windows.
        fe_args = updater._parser().parse_args(["--install-frontend", "--no-backend", "--no-scripts"])
        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater, "_dir_is_writable", return_value=True):
            self.assertTrue(updater._needs_elevation(fe_args))

        # Stripping --edit-subscriptions / --watch replaces them with --scripts-only for elevated child.
        self.assertEqual(
            updater._child_args_after_config_edit(["--edit-subscriptions", "--pause"]),
            ["--pause", "--scripts-only"],
        )
        self.assertEqual(
            updater._child_args_after_config_edit(["--watch", "a.json", "--pause"]),
            ["--pause", "--scripts-only"],
        )

        # --watch "" saves watchlist and exits 0 without ever calling ensure_admin.
        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater, "ensure_admin") as elevate:
            rc = self.run_main(["--watch", ""])
        self.assertEqual(rc, 0)
        elevate.assert_not_called()

    def test_rollback_updates_state_and_latest_backup_prefers_created_timestamp(self):
        b1 = Path(updater.BACKUP_DIR) / "backend-20260101-010000-from-1.0.0-aaaa1111"
        b2 = Path(updater.BACKUP_DIR) / "backend-20260201-010000-from-1.5.0-bbbb2222"
        b1.mkdir(parents=True)
        b2.mkdir(parents=True)
        (b1 / "backup.json").write_text(json.dumps({"version": "1.0.0", "created": "20260101-010000"}), encoding="utf-8")
        (b2 / "backup.json").write_text(json.dumps({"version": "1.5.0", "created": "20260201-010000"}), encoding="utf-8")
        # Make older backup have newer filesystem mtime; latest_backup should still pick b2.
        os.utime(b1, (2000000000, 2000000000))
        os.utime(b2, (1700000000, 1700000000))
        self.assertEqual(Path(updater.latest_backup()), b2)

        with mock.patch.object(updater, "rollback_backend", return_value=True), \
                mock.patch.object(updater, "backend_version", return_value="1.5.0"), \
                mock.patch.object(updater, "frontend_version", return_value="1.5.0"):
            rc = self.run_main(["--no-elevate", "--rollback"])
        self.assertEqual(rc, 0)
        state = json.loads(Path(updater.STATE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "rolled_back")
        self.assertEqual(state["backend_version"], "1.5.0")
        self.assertIn("last_rollback", state)

    def test_pruning_downloads_script_backups_and_old_logs(self):
        dl_dir = Path(updater.DOWNLOAD_DIR)
        dl_dir.mkdir(parents=True, exist_ok=True)
        wheels = []
        for idx in range(5):
            p = dl_dir / f"whimbox-3.1.{idx}-py3-none-any.whl"
            p.write_bytes(b"whl")
            os.utime(p, (1700000000 + idx * 100, 1700000000 + idx * 100))
            wheels.append(p)
        updater._prune_downloads(protected=[str(wheels[0])])
        remaining = sorted(p.name for p in dl_dir.glob("*.whl"))
        self.assertIn(wheels[0].name, remaining)  # protected
        self.assertEqual(len(remaining), updater.DOWNLOAD_KEEP + 1)

        # Script backups keep latest SCRIPT_BACKUP_KEEP.
        for idx in range(updater.SCRIPT_BACKUP_KEEP + 3):
            (Path(updater.BACKUP_DIR) / f"scripts-202601{idx+1:02d}-000000-aaaa").mkdir(parents=True)
        updater._prune_script_backups()
        self.assertEqual(len(list(Path(updater.BACKUP_DIR).glob("scripts-*"))), updater.SCRIPT_BACKUP_KEEP)

        # Logs older than LOG_KEEP_DAYS are pruned.
        old_day = (datetime.now() - timedelta(days=updater.LOG_KEEP_DAYS + 5)).strftime("%Y-%m-%d")
        recent_day = datetime.now().strftime("%Y-%m-%d")
        old_log = Path(updater.LOG_DIR) / f"updater-{old_day}.log"
        recent_log = Path(updater.LOG_DIR) / f"updater-{recent_day}.log"
        old_log.write_text("old", encoding="utf-8")
        recent_log.write_text("recent", encoding="utf-8")
        updater._prune_logs()
        self.assertFalse(old_log.exists())
        self.assertTrue(recent_log.exists())

    def test_proxy_configuration_and_validation(self):
        with mock.patch.dict(os.environ, {"WHIMBOX_PROXIES": "direct"}, clear=False):
            self.assertEqual(updater.get_proxies(), [""])
        with mock.patch.dict(os.environ, {"WHIMBOX_PROXIES": "https://mirror.example"}, clear=False):
            self.assertEqual(updater.get_proxies(), ["https://mirror.example/", ""])
        with self.assertRaises(ValueError):
            updater._normalize_proxy_url("http://insecure.example")
        # Invalid --proxy and --direct+--proxy return exit code 1 cleanly.
        self.assertEqual(self.run_main(["--direct", "--proxy", "https://mirror.example/"]), 1)
        self.assertEqual(self.run_main(["--proxy", "http://insecure.example"]), 1)

    def test_frontend_only_mode_skips_backend_and_scripts(self):
        releases = self.release("3.1.5", "3.1.4")
        with mock.patch.object(updater, "backend_version", return_value="3.1.0"), \
                mock.patch.object(updater, "frontend_version", side_effect=["3.1.0", "3.1.4"]), \
                mock.patch.object(updater, "fetch_releases", return_value=releases), \
                mock.patch.object(updater, "download_asset", return_value=None) as dl, \
                mock.patch.object(updater, "install_whl") as whl_install, \
                mock.patch.object(updater, "install_frontend", return_value=True) as fe_install, \
                mock.patch.object(updater, "sync_scripts") as sync:
            rc = self.run_main(["--no-elevate", "--no-backend", "--no-scripts", "--install-frontend"])
        self.assertEqual(rc, 0)
        whl_install.assert_not_called()
        sync.assert_not_called()
        fe_install.assert_called_once()
        self.assertEqual(dl.call_count, 1)

    # ------------------------------------------------------------------
    # New v1.3.0 resilience, process guard, dependency, and script tests
    # ------------------------------------------------------------------
    def test_fetch_releases_falls_back_to_direct_atom_and_expanded_assets_on_api_403(self):
        atom_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry>'
            '<link rel="alternate" href="https://github.com/nikkigallery/Whimbox/releases/tag/3.1.5"/>'
            '<title>3.1.5 修复已知bug</title>'
            '<updated>2026-11-11T08:27:07Z</updated>'
            '<content type="html">&lt;p&gt;1.修复&amp;amp;优化&lt;br&gt;2.第二行&lt;/p&gt;</content>'
            '</entry>'
            '<entry>'
            '<link rel="alternate" href="https://github.com/nikkigallery/Whimbox/releases/tag/3.1.4"/>'
            '<title>3.1.4</title>'
            '<updated>2026-11-07T08:10:57Z</updated>'
            '<content type="html">&lt;p&gt;前端更新&lt;/p&gt;</content>'
            '</entry>'
            '</feed>'
        ).encode("utf-8")
        whl_sha = "a" * 64
        exe_sha = "b" * 64
        assets_315 = (
            '<ul><li>'
            '<a href="/nikkigallery/Whimbox/releases/download/3.1.5/whimbox-3.1.5-py3-none-any.whl">whl</a>'
            f'<span>sha256:{whl_sha}</span>'
            '</li></ul>'
        ).encode("utf-8")
        assets_314 = (
            '<ul><li>'
            '<a href="/nikkigallery/Whimbox/releases/download/3.1.4/whimbox_app-setup-3.1.4.exe">exe</a>'
            f'<span>sha256:{exe_sha}</span>'
            '</li></ul>'
        ).encode("utf-8")
        seen = []

        def fake_urlopen(req, timeout=20):
            seen.append((req.full_url, dict(req.header_items())))
            if req.full_url == updater.RELEASES_API:
                raise urllib.error.HTTPError(req.full_url, 403, "rate limit", {}, None)
            if req.full_url == updater.RELEASES_ATOM_URL:
                return _MockHTTPResponse(atom_xml, headers={"ETag": '"atom-e1"'})
            if req.full_url.endswith("/expanded_assets/3.1.5"):
                return _MockHTTPResponse(assets_315)
            if req.full_url.endswith("/expanded_assets/3.1.4"):
                return _MockHTTPResponse(assets_314)
            raise AssertionError("Unexpected URL: " + req.full_url)

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "top-secret"}, clear=False), \
                mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            rels = updater.fetch_releases()
        _, whl, wver = updater.pick_asset(rels, ".whl", updater._WHL_PATTERNS)
        _, exe, ever = updater.pick_asset(rels, ".exe", updater._EXE_PATTERNS)
        self.assertEqual(wver, "3.1.5")
        self.assertEqual(updater.asset_digest(whl), whl_sha)
        self.assertIsNone(whl["size"])
        self.assertEqual(ever, "3.1.4")
        self.assertEqual(updater.asset_digest(exe), exe_sha)
        notes = updater._summarize_release_notes(rels[0]["body"])
        self.assertEqual(notes, ["1.修复&优化", "2.第二行"])
        # Authorization header must never be sent to github.com web endpoints.
        for url, hdrs in seen:
            if not url.startswith("https://api.github.com/"):
                self.assertNotIn("Authorization", hdrs)

    def test_fetch_releases_cross_proxy_api_plus_web_consensus_and_circuit_breaker(self):
        sha = "c" * 64
        api_rel = self.release("3.1.5", digest=sha)
        api_rel[0]["tag_name"] = "3.1.5"
        assets_html = (
            '<ul><li>'
            '<a href="/nikkigallery/Whimbox/releases/download/3.1.5/whimbox-3.1.5-py3-none-any.whl">whl</a>'
            f'<span>sha256:{sha}</span>'
            '</li></ul>'
        ).encode("utf-8")

        def fake_urlopen(req, timeout=20):
            url = req.full_url
            if url.startswith("https://api.github.com/") or url.startswith("https://github.com/"):
                raise OSError("direct blocked")
            if url.startswith("https://dead.example/"):
                raise TimeoutError("dead proxy timeout")
            if url == "https://gh-proxy.org/" + updater.RELEASES_API:
                return _MockHTTPResponse(json.dumps(api_rel).encode("utf-8"))
            if url == "https://ghfast.top/" + updater.RELEASES_API:
                # 403 endpoint restriction must NOT trip circuit breaker!
                raise urllib.error.HTTPError(url, 403, "Invalid input", {}, None)
            if url == "https://ghfast.top/" + updater.RELEASES_EXPANDED_ASSETS_PREFIX + "3.1.5":
                return _MockHTTPResponse(assets_html)
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)

        updater._CUSTOM_PROXIES = ["https://dead.example/", "https://gh-proxy.org/", "https://ghfast.top/", ""]
        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            rels = updater.fetch_releases()
        self.assertEqual(rels[0]["tag_name"], "3.1.5")
        self.assertIn("https://dead.example/", updater._FAILED_PROXIES)
        self.assertNotIn("https://ghfast.top/", updater._FAILED_PROXIES)
        self.assertNotIn("https://dead.example/", updater._active_proxies())

    def test_fetch_scripts_commit_falls_back_to_git_smart_http_refs(self):
        sha = "e1e9d329fb2f47be3eb924457d756302afb70acc"
        pkt = f"001e# service=git-upload-pack\n00000040{sha} HEAD\x00multi_ack\n003f{sha} refs/heads/main\n0000".encode("utf-8")

        def fake_urlopen(req, timeout=10):
            if req.full_url == updater.SCRIPTS_COMMIT_API:
                raise urllib.error.HTTPError(req.full_url, 403, "rate limit", {}, None)
            if req.full_url == updater.SCRIPTS_GIT_REFS_URL:
                return _MockHTTPResponse(pkt)
            raise AssertionError("Unexpected URL: " + req.full_url)

        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            got_sha, got_etag = updater.fetch_scripts_commit()
        self.assertEqual(got_sha, sha)
        self.assertIsNone(got_etag)

    def test_orphan_backend_auto_cleanup_vs_active_frontend_protection(self):
        py_path = str(Path(updater.PY_EXE))
        fe_path = str(self.app / "whimbox_app.exe")
        orphan_only = [(5678, "python.exe", py_path)]
        active_fe = [(1234, "whimbox_app.exe", fe_path), (5678, "python.exe", py_path)]

        # 1. Orphan backend only: auto-cleaned by default.
        with mock.patch.object(updater, "find_running_whimbox_processes", side_effect=[orphan_only, []]), \
                mock.patch.object(updater, "_terminate_windows_processes", return_value=[]) as term, \
                mock.patch.object(updater.time, "sleep"):
            updater._ensure_whimbox_not_running(stop_orphans=True, stop_running=False)
        term.assert_called_once_with(orphan_only)

        # 2. Orphan backend with --no-kill-orphan-backend: raises cleanly without killing.
        with mock.patch.object(updater, "find_running_whimbox_processes", return_value=orphan_only), \
                mock.patch.object(updater, "_terminate_windows_processes") as term:
            with self.assertRaises(RuntimeError):
                updater._ensure_whimbox_not_running(stop_orphans=False, stop_running=False)
        term.assert_not_called()

        # 3. Active frontend: blocked unless --stop-running is explicitly set.
        with mock.patch.object(updater, "find_running_whimbox_processes", return_value=active_fe), \
                mock.patch.object(updater, "_terminate_windows_processes") as term:
            with self.assertRaises(RuntimeError) as ctx:
                updater._ensure_whimbox_not_running(stop_orphans=True, stop_running=False)
        self.assertIn("--stop-running", str(ctx.exception))
        term.assert_not_called()

        # 4. Active frontend with --stop-running: terminates both frontend and backend.
        with mock.patch.object(updater, "find_running_whimbox_processes", side_effect=[active_fe, []]), \
                mock.patch.object(updater, "_terminate_windows_processes", return_value=[]) as term, \
                mock.patch.object(updater.time, "sleep"):
            updater._ensure_whimbox_not_running(stop_orphans=True, stop_running=True)
        term.assert_called_once_with(active_fe)

    def test_fresh_install_auto_enables_sync_deps_and_preflight_blocks_missing_deps(self):
        # 1. Fresh install (bver == "unknown") automatically sets sync_deps=True.
        wheel_name = "whimbox-3.1.5-py3-none-any.whl"
        with mock.patch.object(updater, "backend_version", side_effect=["unknown", "3.1.5"]), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.4"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("3.1.5")), \
                mock.patch.object(updater, "download_asset", return_value="3.1.5"), \
                mock.patch.object(updater, "backup_backend", return_value=str(self.root / "bkp")), \
                mock.patch.object(updater, "install_whl", return_value=True) as install:
            rc = self.run_main(["--no-elevate", "--no-scripts"])
        self.assertEqual(rc, 0)
        install.assert_called_once_with(
            os.path.join(updater.DOWNLOAD_DIR, wheel_name), force=False, sync_deps=True
        )

        # 2. Existing install with newly added Requires-Dist auto-enables sync_deps=True by default in v2.0.
        with mock.patch.object(updater, "backend_version", side_effect=["3.1.4", "3.1.5"]), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.4"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("3.1.5")), \
                mock.patch.object(updater, "download_asset", return_value="3.1.5"), \
                mock.patch.object(updater, "check_wheel_dependencies", return_value=["watchdog==6.0.0 (未安装)"]), \
                mock.patch.object(updater, "backup_backend", return_value=str(self.root / "bkp2")), \
                mock.patch.object(updater, "install_whl", return_value=True) as install_auto:
            rc = self.run_main(["--no-elevate", "--no-scripts"])
        self.assertEqual(rc, 0)
        install_auto.assert_called_once_with(
            os.path.join(updater.DOWNLOAD_DIR, wheel_name), force=False, sync_deps=True
        )

        # 3. With explicit --no-sync-deps, missing dependencies stop BEFORE backup_backend.
        with mock.patch.object(updater, "backend_version", return_value="3.1.4"), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.4"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("3.1.5")), \
                mock.patch.object(updater, "download_asset", return_value="3.1.5"), \
                mock.patch.object(updater, "check_wheel_dependencies", return_value=["watchdog==6.0.0 (未安装)"]), \
                mock.patch.object(updater, "backup_backend") as backup, \
                mock.patch.object(updater, "install_whl") as install:
            rc = self.run_main(["--no-elevate", "--no-scripts", "--no-sync-deps"])
        self.assertEqual(rc, 1)
        backup.assert_not_called()
        install.assert_not_called()

    def test_differential_pip_check_ignores_preexisting_unrelated_warnings_but_blocks_new(self):
        pre_warn = "unrelated-pkg 1.0 requires foo>=2.0, which is not installed."

        # Pre-existing unrelated warning only: should NOT fail install.
        def run_preexisting_only(args, timeout=600, cwd=None):
            if args[-1] == "check":
                return False, pre_warn
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run_preexisting_only):
            self.assertTrue(updater.install_whl("fixture.whl"))

        # Newly introduced warning after install: MUST fail install.
        check_calls = {"n": 0}

        def run_new_issue(args, timeout=600, cwd=None):
            if args[-1] == "check":
                check_calls["n"] += 1
                if check_calls["n"] == 1:
                    return False, pre_warn
                return False, pre_warn + "\nother-pkg 2.0 requires bar==1.0, which is not installed."
            return True, "ok"

        with mock.patch.object(updater, "run_cmd", side_effect=run_new_issue):
            self.assertFalse(updater.install_whl("fixture.whl"))

    def test_fast_backend_version_reads_single_dist_info_without_spawning_python(self):
        self.make_package("3.1.5", "ok")
        with mock.patch.object(updater.subprocess, "run", side_effect=AssertionError("should use fast path")):
            self.assertEqual(updater.backend_version(), "3.1.5")

    def test_download_asset_supports_http_206_range_resume_and_prunes_old_part_files(self):
        wheel_src = self.root / "resume.whl"
        wheel_bytes = _build_wheel(wheel_src, version="3.1.5")
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = "https://github.com/nikkigallery/Whimbox/releases/download/3.1.5/whimbox-3.1.5-py3-none-any.whl"
        dest = self.data / "downloads" / "whimbox-3.1.5-py3-none-any.whl"
        split_at = len(wheel_bytes) // 2

        class _DroppingResponse:
            status = 200
            headers = {}

            def __init__(self, first_part: bytes):
                self._sent = False
                self._part = first_part

            def read(self, size=-1):
                if not self._sent:
                    self._sent = True
                    return self._part
                raise TimeoutError("mid-stream drop")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        seen_ranges = []

        def fake_urlopen(req, timeout=20):
            rng = dict(req.header_items()).get("Range")
            seen_ranges.append(rng)
            if len(seen_ranges) == 1:
                return _DroppingResponse(wheel_bytes[:split_at])
            self.assertEqual(rng, f"bytes={split_at}-")
            return _MockHTTPResponse(
                wheel_bytes[split_at:],
                headers={"Content-Range": f"bytes {split_at}-{len(wheel_bytes) - 1}/{len(wheel_bytes)}"},
                status=206,
            )

        updater._CUSTOM_PROXIES = ["https://mirror-a.example/", "https://mirror-b.example/", ""]
        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            ver = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True)
        self.assertEqual(ver, "3.1.5")
        self.assertEqual(dest.read_bytes(), wheel_bytes)
        self.assertEqual(len(seen_ranges), 2)

        # Stale .part files older than PART_KEEP_DAYS are pruned.
        stale_part = self.data / "downloads" / ".deadbeef12345678.part"
        stale_part.write_bytes(b"stale")
        old_ts = (datetime.now() - timedelta(days=updater.PART_KEEP_DAYS + 2)).timestamp()
        os.utime(stale_part, (old_ts, old_ts))
        updater._prune_downloads()
        self.assertFalse(stale_part.exists())

    def test_script_sync_matches_info_name_targeted_raw_and_archives_upstream_removed(self):
        # 1. Matching by UI info.name and bare stem.
        s1 = json.dumps({"info": {"name": "祈愿树林 星荧草", "type": "采集"}}).encode("utf-8")
        s2 = json.dumps({"info": {"name": "家园日常", "type": "综合"}}).encode("utf-8")
        remote = {"星荧草_祈愿树林_27_随缘.json": s1, "家园日常.json": s2}
        matched, missing = updater._match_wanted_scripts(remote, ["祈愿树林 星荧草", "家园日常"])
        self.assertEqual(set(matched.keys()), {"星荧草_祈愿树林_27_随缘.json", "家园日常.json"})
        self.assertEqual(missing, set())

        # 2. Targeted raw download skips full zip archive for small filename watchlists.
        sha = "1" * 40
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=(sha, None)), \
                mock.patch.object(updater.urllib.request, "urlopen", return_value=_MockHTTPResponse(s2)), \
                mock.patch.object(updater, "download_scripts_archive", side_effect=AssertionError("should use targeted raw")):
            counts = updater.sync_scripts(only=["家园日常.json"])
        self.assertEqual(counts["added"], 1)
        self.assertTrue((Path(updater.SCRIPTS_DIR) / "家园日常.json").is_file())

        # 3. Full sync archives unmodified upstream-removed scripts but preserves user-modified ones.
        r1 = {"keep.json": s1, "old_unmodified.json": s2, "old_edited.json": s2}
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("a" * 40, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value=r1):
            updater.sync_scripts()
        # User modifies old_edited.json locally.
        (Path(updater.SCRIPTS_DIR) / "old_edited.json").write_bytes(b'{"info": {"name": "custom"}}')
        # Upstream removes both old_unmodified.json and old_edited.json.
        with mock.patch.object(updater, "fetch_scripts_commit", return_value=("b" * 40, None)), \
                mock.patch.object(updater, "download_scripts_archive", return_value={"keep.json": s1}):
            counts2 = updater.sync_scripts()
        self.assertEqual(counts2["removed"], 1)
        self.assertFalse((Path(updater.SCRIPTS_DIR) / "old_unmodified.json").exists())
        self.assertTrue((Path(updater.SCRIPTS_DIR) / "old_edited.json").is_file())
        self.assertTrue((Path(updater.SCRIPTS_DIR) / "keep.json").is_file())

    def test_entrypoint_quiet_and_help_skip_pause_and_parser_disables_abbrev(self):
        # --quiet suppresses --pause.
        with mock.patch.object(updater.sys, "argv", ["updater.exe", "--quiet", "--pause"]), \
                mock.patch.object(updater, "main", return_value=0), \
                mock.patch("builtins.input", return_value="") as pause:
            self.assertEqual(updater.entrypoint(), 0)
        pause.assert_not_called()

        # --help with --pause suppresses pause cleanly.
        with mock.patch.object(updater.sys, "argv", ["updater.exe", "--help", "--pause"]), \
                mock.patch("builtins.input", return_value="") as pause, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(updater.entrypoint(), 0)
        pause.assert_not_called()

        # allow_abbrev=False rejects truncated flags like --edit-sub.
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                updater._parser().parse_args(["--edit-sub"])
        self.assertNotEqual(raised.exception.code, 0)

    def test_install_frontend_isolates_env_and_uses_download_cwd(self):
        exe = self.data / "downloads" / "whimbox_app-setup-3.1.4.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"mock-installer")
        captured = {}

        def fake_run(cmd, timeout=420, env=None, cwd=None):
            captured["env"] = env
            captured["cwd"] = cwd
            return mock.Mock(returncode=0)

        with mock.patch.dict(os.environ, {"_MEIPASS": "/tmp/pyi", "PYTHONHOME": "/tmp/py"}, clear=False), \
                mock.patch.object(updater.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.4"):
            self.assertTrue(updater.install_frontend(str(exe), "3.1.4"))
        self.assertEqual(Path(captured["cwd"]), exe.parent)
        self.assertNotIn("_MEIPASS", captured["env"])
        self.assertNotIn("PYTHONHOME", captured["env"])

    def test_check_self_update_and_list_scripts(self):
        self_atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry>'
            '<link rel="alternate" href="https://github.com/tesly03/whimbox-updater/releases/tag/v9.9.9"/>'
            '<title>v9.9.9</title><updated>2026-12-01T00:00:00Z</updated>'
            '</entry></feed>'
        ).encode("utf-8")
        with mock.patch.object(updater.urllib.request, "urlopen", return_value=_MockHTTPResponse(self_atom)):
            self.assertEqual(self.run_main(["--check-self"]), 0)

        sample_scripts = {"星荧草_祈愿树林_27_随缘.json": json.dumps({"info": {"name": "祈愿树林 星荧草", "type": "采集"}}).encode("utf-8")}
        buf = io.StringIO()
        with mock.patch.object(updater, "download_scripts_archive", return_value=sample_scripts), \
                contextlib.redirect_stdout(buf):
            self.assertEqual(self.run_main(["--list-scripts"]), 0)
        self.assertIn("祈愿树林 星荧草", buf.getvalue())

    def test_install_task_ps1_defaults_to_interactive_and_update_all_bat_exists(self):
        ps1 = (REPO_ROOT / "install_task.ps1").read_text(encoding="ascii")
        self.assertIn("-LogonType $logonType", ps1)
        self.assertIn("Interactive", ps1)
        self.assertIn("$BackgroundS4U", ps1)
        self.assertIn("$StopRunning", ps1)
        self.assertTrue((REPO_ROOT / "update_all.bat").is_file())

    def test_read_wheel_requires_and_preflight_probe_with_real_python(self):
        whl = self.root / "whimbox-3.1.5-py3-none-any.whl"
        with zipfile.ZipFile(whl, "w") as zf:
            zf.writestr("whimbox/__init__.py", "")
            zf.writestr(
                "whimbox-3.1.5.dist-info/METADATA",
                "Metadata-Version: 2.1\n"
                "Name: whimbox\n"
                "Version: 3.1.5\n"
                "Requires-Dist: definitely-not-installed-pkg-xyz==9.9.9\n"
                "Requires-Dist: some-extra==1.0; extra == 'dev'\n",
            )
        reqs = updater.read_wheel_requires(str(whl))
        self.assertEqual(reqs, ["definitely-not-installed-pkg-xyz==9.9.9"])
        with mock.patch.object(updater, "PY_EXE", sys.executable), \
                mock.patch.object(updater, "env_for_pip", return_value=os.environ.copy()):
            issues = updater.check_wheel_dependencies(str(whl))
        self.assertIsNotNone(issues)
        self.assertEqual(len(issues), 1)
        self.assertIn("definitely-not-installed-pkg-xyz==9.9.9", issues[0])

    # ------------------------------------------------------------------
    # New v2.0.0 full installer, auto-detection, Python bootstrap & GUI tests
    # ------------------------------------------------------------------
    def test_machine_wide_auto_detection_settings_registry_and_inspect(self):
        # 1. Registry hint cleaning handles quoted exe, unquoted DisplayIcon ,0, and directory paths.
        exe_hint = updater._clean_registry_path_hint(r'"D:\Games\whimbox_app\Uninstall whimbox_app.exe" /allusers')
        icon_hint = updater._clean_registry_path_hint(r"D:\Games\whimbox_app\whimbox_app.exe,0")
        self.assertTrue(exe_hint.endswith("whimbox_app"))
        self.assertTrue(icon_hint.endswith("whimbox_app"))

        # 2. Saved settings.json and registry fallback when updater runs outside APP_DIR.
        outside_runtime = self.root / "Desktop"
        outside_runtime.mkdir()
        custom_install = self.root / "CustomDrive" / "whimbox_app"
        (custom_install / "resources").mkdir(parents=True)
        (custom_install / "resources" / "app.asar").write_bytes(_build_asar("3.1.4"))
        settings_file = self.root / "settings.json"

        with mock.patch.object(updater, "runtime_dir", return_value=str(outside_runtime)), \
                mock.patch.object(updater, "_detect_app_dir_from_registry", return_value=str(custom_install)):
            detected, src = updater.detect_app_dir_with_source(str(settings_file))
        self.assertEqual(Path(detected), custom_install)
        self.assertIn("注册表", src)

        updater.save_user_settings({"last_app_dir": str(custom_install)}, str(settings_file))
        with mock.patch.object(updater, "runtime_dir", return_value=str(outside_runtime)), \
                mock.patch.object(updater, "_detect_app_dir_from_registry", return_value=None):
            detected2, src2 = updater.detect_app_dir_with_source(str(settings_file))
        self.assertEqual(Path(detected2), custom_install)
        self.assertIn("上次记录", src2)

        # 3. inspect_installation reports all 4 components accurately.
        updater.configure_paths(app_dir=str(custom_install), data_dir=str(self.data / "custom-data"))
        info = updater.inspect_installation()
        self.assertTrue(info["frontend_installed"])
        self.assertEqual(info["frontend_version"], "3.1.4")
        self.assertFalse(info["python_installed"])
        self.assertFalse(info["backend_installed"])
        self.assertEqual(info["scripts_count"], 0)
        self.assertTrue(info["any_installed"])

    def test_zero_to_ready_full_bootstrap_on_blank_machine(self):
        # Start with a completely empty target directory (Whimbox NEVER installed!).
        blank_app = self.root / "BlankMachine" / "whimbox_app"
        blank_data = self.root / "BlankData"
        updater.configure_paths(app_dir=str(blank_app), data_dir=str(blank_data))
        self.assertFalse(blank_app.exists())

        # Build a realistic Python312.zip matching whimbox_app's bundled asset.
        bundled_zip_bytes_io = io.BytesIO()
        with zipfile.ZipFile(bundled_zip_bytes_io, "w") as zf:
            zf.writestr("python.exe", b"real-extracted-python-exe")
            zf.writestr("python312._pth", "python312.zip\n.\n#import site\n")
            zf.writestr("Lib/site-packages/pip/__init__.py", "# pip ready\n")
        bundled_zip_bytes = bundled_zip_bytes_io.getvalue()

        step_order = []

        def fake_install_frontend(exe_path, expected_ver):
            step_order.append("frontend")
            # Simulate NSIS installer creating whimbox_app.exe, app.asar, and resources/assets/Python312.zip
            (blank_app / "resources" / "assets").mkdir(parents=True, exist_ok=True)
            (blank_app / "whimbox_app.exe").write_bytes(b"electron-exe")
            (blank_app / "resources" / "app.asar").write_bytes(_build_asar(expected_ver))
            (blank_app / "resources" / "assets" / "Python312.zip").write_bytes(bundled_zip_bytes)
            return True

        def fake_install_whl(path, force=False, sync_deps=False):
            step_order.append("backend")
            # Embedded Python MUST already have been extracted BEFORE install_whl runs!
            self.assertTrue(Path(updater.PY_EXE).is_file())
            self.assertIn("import site", (blank_app / "python-embedded" / "python312._pth").read_text(encoding="utf-8"))
            self.assertNotIn("#import site", (blank_app / "python-embedded" / "python312._pth").read_text(encoding="utf-8"))
            self.assertTrue(sync_deps, "Fresh bootstrap MUST enable sync_deps=True")
            self.make_package("3.1.5", "fresh-backend")
            return True

        def fake_sync_scripts(force=False, only=None):
            step_order.append("scripts")
            Path(updater.SCRIPTS_DIR).mkdir(parents=True, exist_ok=True)
            (Path(updater.SCRIPTS_DIR) / "家园日常.json").write_bytes(b'{"info": {"name": "daily"}}')
            return {"added": 1, "updated": 0, "same": 0, "removed": 0, "failed": 0}

        releases = self.release("3.1.5", "3.1.4")
        with mock.patch.object(updater, "fetch_releases", return_value=releases), \
                mock.patch.object(updater, "download_asset", side_effect=[None, "3.1.5"]), \
                mock.patch.object(updater, "install_frontend", side_effect=fake_install_frontend), \
                mock.patch.object(updater, "install_whl", side_effect=fake_install_whl), \
                mock.patch.object(updater, "sync_scripts", side_effect=fake_sync_scripts):
            rc = self.run_main(["--cli", "--no-elevate"])

        self.assertEqual(rc, 0)
        self.assertEqual(step_order, ["frontend", "backend", "scripts"])
        final_info = updater.inspect_installation()
        self.assertTrue(final_info["frontend_installed"])
        self.assertEqual(final_info["frontend_version"], "3.1.4")
        self.assertTrue(final_info["python_installed"])
        self.assertTrue(final_info["pip_ready"])
        self.assertTrue(final_info["backend_installed"])
        self.assertEqual(final_info["backend_version"], "3.1.5")
        self.assertEqual(final_info["scripts_count"], 1)
        saved_settings = updater.load_user_settings()
        self.assertEqual(Path(saved_settings["last_app_dir"]), blank_app)

    def test_standalone_embeddable_python_fallback_and_zip_slip_rejection(self):
        # 1. Zip-Slip path traversal archive is rejected before writing outside target_dir.
        evil_zip = self.root / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escaped.txt", "pwned")
        target = self.root / "safe-extract"
        with self.assertRaises(ValueError):
            updater._safe_extract_zip(str(evil_zip), str(target))
        self.assertFalse((self.root / "escaped.txt").exists())

        # 2. Standalone fallback downloads official embeddable zip + enables site + bootstraps pip on Windows.
        headless_app = self.root / "HeadlessBackendOnly"
        updater.configure_paths(app_dir=str(headless_app), data_dir=str(self.data / "headless-data"))
        embed_buf = io.BytesIO()
        with zipfile.ZipFile(embed_buf, "w") as zf:
            zf.writestr("python.exe", b"embed-py312")
            zf.writestr("python312._pth", "python312.zip\n.\n#import site\n")
        embed_bytes = embed_buf.getvalue()
        embed_sha = hashlib.sha256(embed_bytes).hexdigest()

        pip_bootstrapped = {"called": False}

        def fake_dl(urls, dest_path, expected_sha256=None, max_bytes=0, label=""):
            # os.name is patched to "nt" here, so avoid pathlib (WindowsPath cannot be built on POSIX).
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            if dest_path.endswith(".zip"):
                self.assertEqual(expected_sha256, embed_sha)
                with open(dest_path, "wb") as fh:
                    fh.write(embed_bytes)
            else:
                with open(dest_path, "w", encoding="utf-8") as fh:
                    fh.write("# get-pip\n")
            return dest_path

        def fake_run_cmd(cmd, timeout=360, cwd=None):
            if any(str(part).endswith("get-pip.py") for part in cmd):
                pip_bootstrapped["called"] = True
                os.makedirs(os.path.join(updater.SITE_PACKAGES, "pip"), exist_ok=True)
            return True, "ok"

        with mock.patch.object(updater.os, "name", "nt"), \
                mock.patch.object(updater, "EMBED_PYTHON_SHA256", embed_sha), \
                mock.patch.object(updater, "_download_generic_file", side_effect=fake_dl), \
                mock.patch.object(updater, "run_cmd", side_effect=fake_run_cmd):
            self.assertTrue(updater.ensure_embedded_python())

        self.assertTrue(pip_bootstrapped["called"])
        self.assertTrue(Path(updater.PY_EXE).is_file())
        pth_text = (headless_app / "python-embedded" / "python312._pth").read_text(encoding="utf-8")
        self.assertIn("import site", pth_text)

    def test_default_cli_updates_frontend_and_no_frontend_opts_out(self):
        releases = self.release("3.1.5", "3.1.4")
        # 1. Default CLI updates outdated frontend + backend together without needing --install-frontend.
        with mock.patch.object(updater, "backend_version", side_effect=["3.1.0", "3.1.5"]), \
                mock.patch.object(updater, "frontend_version", side_effect=["3.1.0", "3.1.4"]), \
                mock.patch.object(updater, "fetch_releases", return_value=releases), \
                mock.patch.object(updater, "download_asset", side_effect=[None, "3.1.5"]), \
                mock.patch.object(updater, "install_frontend", return_value=True) as fe_inst, \
                mock.patch.object(updater, "backup_backend", return_value=str(self.root / "bkp")), \
                mock.patch.object(updater, "install_whl", return_value=True) as be_inst:
            rc = self.run_main(["--cli", "--no-elevate", "--no-scripts"])
        self.assertEqual(rc, 0)
        fe_inst.assert_called_once()
        be_inst.assert_called_once()

        # 2. --no-frontend skips frontend even when outdated.
        with mock.patch.object(updater, "backend_version", return_value="3.1.5"), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.0"), \
                mock.patch.object(updater, "fetch_releases", return_value=releases), \
                mock.patch.object(updater, "install_frontend") as fe_inst2:
            rc2 = self.run_main(["--cli", "--no-elevate", "--no-frontend", "--no-scripts"])
        self.assertEqual(rc2, 0)
        fe_inst2.assert_not_called()

    def test_streaming_run_cmd_and_progress_log_jsonl_events(self):
        with mock.patch.object(updater, "env_for_pip", return_value=os.environ.copy()):
            ok, out = updater.run_cmd([sys.executable, "-c", "print('Collecting demo-pkg'); print('done-ok')"], timeout=15)
        self.assertTrue(ok)
        self.assertIn("Collecting demo-pkg", out)
        self.assertIn("done-ok", out)

        with mock.patch.object(updater, "env_for_pip", return_value=os.environ.copy()):
            ok_to, out_to = updater.run_cmd([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)
        self.assertFalse(ok_to)
        self.assertIn("超时", out_to)

        progress_jsonl = self.data / "worker-events.jsonl"
        with mock.patch.object(updater, "backend_version", return_value="3.1.5"), \
                mock.patch.object(updater, "frontend_version", return_value="3.1.4"), \
                mock.patch.object(updater, "fetch_releases", return_value=self.release("3.1.5", "3.1.4")):
            rc = self.run_main(["--check", "--progress-log", str(progress_jsonl)])
        self.assertEqual(rc, 0)
        events = [json.loads(line) for line in progress_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(ev.get("type") == "log" for ev in events))
        self.assertTrue(any(ev.get("type") == "progress" and ev.get("status") == "success" for ev in events))

    def test_gui_dispatch_rules_and_tkinter_smoke_test(self):
        # Zero arguments (e.g. double-clicking whimbox-updater.exe) opens GUI; CLI flags stay in CLI.
        self.assertTrue(updater._should_open_gui(updater._parser().parse_args([])))
        self.assertTrue(updater._should_open_gui(updater._parser().parse_args(["--app-dir", str(self.app)])))
        self.assertTrue(updater._should_open_gui(updater._parser().parse_args(["--gui"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--cli"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--check"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--quiet"])))

        # Verify Tkinter GUI widget tree instantiation (direct when display exists, or via xvfb-run on headless Linux).
        if os.name == "nt" or os.environ.get("DISPLAY"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(updater.smoke_test_gui(updater._parser().parse_args(["--smoke-test-gui"])), 0)
            self.assertIn("GUI smoke test OK", buf.getvalue())
        else:
            import shutil as _shutil
            import subprocess as _sp
            xvfb = _shutil.which("xvfb-run")
            if xvfb:
                proc = _sp.run(
                    [xvfb, "-a", sys.executable, str(REPO_ROOT / "whimbox_updater.py"), "--smoke-test-gui"],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("GUI smoke test OK", proc.stdout)

    # ------------------------------------------------------------------
    # New v2.1.0 download source modes, concurrency, Range & V7 tests
    # ------------------------------------------------------------------
    @staticmethod
    def _build_large_wheel(path: Path, version: str = "3.3.6", payload_size: int = 262144) -> bytes:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("whimbox/__init__.py", "")
            zf.writestr("whimbox/main.py", "def main(): pass\n")
            zf.writestr(f"whimbox-{version}.dist-info/METADATA", f"Name: whimbox\nVersion: {version}\n")
            zf.writestr("whimbox/payload.bin", bytes((i * 31) % 256 for i in range(payload_size)))
        return path.read_bytes()

    @contextlib.contextmanager
    def _start_range_server(self, payload: bytes, mode: str = "normal", fail_once_429: bool = False,
                            corrupt_range_hdr: bool = False, delay_sec: float = 0.0):
        state = {
            "requests": [],
            "429_fired": False,
            "mid_200_fired": False,
        }
        lock = threading.Lock()
        etag = '"test-etag-%d"' % len(payload)

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if delay_sec > 0:
                    time.sleep(delay_sec)
                rng = self.headers.get("Range")
                with lock:
                    state["requests"].append({"path": self.path, "range": rng, "if_range": self.headers.get("If-Range")})
                    should_429 = fail_once_429 and rng and rng != "bytes=0-0" and not state["429_fired"]
                    if should_429:
                        state["429_fired"] = True
                if mode == "dead":
                    self.send_response(502)
                    self.end_headers()
                    return
                if should_429:
                    self.send_response(429)
                    self.send_header("Retry-After", "0")
                    self.end_headers()
                    return
                if mode == "always_416" and rng and rng != "bytes=0-0":
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(payload)}")
                    self.end_headers()
                    return
                if mode == "ignore_range" or (mode == "mid_200" and rng and rng != "bytes=0-0"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("ETag", etag)
                    self.end_headers()
                    try:
                        self.wfile.write(payload)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return
                if rng:
                    m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng)
                    if not m:
                        self.send_response(416)
                        self.end_headers()
                        return
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else len(payload) - 1
                    if start >= len(payload) or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(payload)}")
                        self.end_headers()
                        return
                    end = min(end, len(payload) - 1)
                    body = payload[start:end + 1]
                    if mode == "corrupt_body" and rng != "bytes=0-0":
                        body = bytes([body[0] ^ 0xFF]) + body[1:]
                    self.send_response(206)
                    if corrupt_range_hdr and rng != "bytes=0-0":
                        self.send_header("Content-Range", f"bytes {start + 1}-{end}/{len(payload)}")
                    else:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", etag)
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{port}", state
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)

    def test_source_modes_cli_env_settings_and_direct_isolation(self):
        sample = updater.VERIFY_SAMPLE_WHL_URL

        # 1. Direct mode NEVER includes any public or custom proxy in download or metadata channels.
        updater.apply_download_config({
            "download_mode": "direct",
            "download_concurrency": 4,
            "fallback_on_failure": True,
            "custom_type": "prefix",
            "custom_endpoint": "https://mirror.example/",
        })
        self.assertEqual(updater.get_proxies(), [""])
        chs = updater.build_download_channels(sample)
        self.assertEqual([c.kind for c in chs], ["direct"])

        # 2. Public mode respects fallback_on_failure flag.
        updater.apply_download_config({"download_mode": "public", "fallback_on_failure": False})
        chs_pub_strict = updater.build_download_channels(sample)
        self.assertTrue(chs_pub_strict)
        self.assertTrue(all(c.kind == "public" for c in chs_pub_strict))
        updater.apply_download_config({"download_mode": "public", "fallback_on_failure": True})
        chs_pub_fb = updater.build_download_channels(sample)
        self.assertEqual(chs_pub_fb[-1].kind, "direct")

        # 3. Custom EdgeOne V7 is included for supported artifact URLs, NEVER in metadata get_proxies().
        updater._V7_SECRET_MEM = "a" * 64
        saved = updater.save_download_config({
            "download_mode": "custom",
            "download_concurrency": 8,
            "fallback_on_failure": False,
            "custom_type": "edgeone_v7",
            "custom_endpoint": "https://GH.Example.com:443/",
        })
        self.assertEqual(saved["custom_endpoint"], "https://gh.example.com")
        raw_settings_text = Path(updater.USER_SETTINGS_FILE).read_text(encoding="utf-8")
        self.assertNotIn("a" * 64, raw_settings_text)
        updater.apply_download_config(saved)
        self.assertEqual(updater.get_proxies(), list(updater.PROXIES))
        chs_v7 = updater.build_download_channels(sample)
        self.assertEqual([c.kind for c in chs_v7], ["custom_v7"])
        # API URL is unsupported by V7, so custom strict mode returns [] instead of sending API to V7.
        self.assertEqual(updater.build_download_channels(updater.RELEASES_API), [])

        # 4. Auto mode puts configured custom accelerator first, followed by public & direct.
        updater.apply_download_config(dict(saved, download_mode="auto", fallback_on_failure=True))
        chs_auto = updater.build_download_channels(sample)
        self.assertEqual(chs_auto[0].kind, "custom_v7")
        self.assertIn("direct", [c.kind for c in chs_auto])
        self.assertIn("public", [c.kind for c in chs_auto])

        # 5. CLI validation & precedence (CLI > ENV > settings.json).
        self.assertEqual(self.run_main(["--direct", "--source-mode", "public", "--check"]), 1)
        self.assertEqual(self.run_main(["--source-mode", "direct", "--custom-endpoint", "https://mirror.example/", "--check"]), 1)
        self.assertEqual(self.run_main(["--custom-type", "edgeone_v7", "--custom-endpoint", "https://demo.edgeone.dev", "--check"]), 1)
        with mock.patch.dict(os.environ, {"WHIMBOX_SOURCE_MODE": "public", "WHIMBOX_CONCURRENCY": "2"}, clear=False):
            args = updater._parser().parse_args(["--source-mode", "direct", "--concurrency", "8"])
            updater._configure_download_from_args(args)
        self.assertEqual(updater.effective_source_mode(), "direct")
        self.assertEqual(updater._DOWNLOAD_CONCURRENCY, 8)
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--source-mode", "direct"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--concurrency", "4"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--verify-download"])))
        self.assertFalse(updater._should_open_gui(updater._parser().parse_args(["--test-channels"])))

    def test_v7_protocol_signing_validation_and_log_sanitization(self):
        # 1. Origin normalization & preview domain rejection.
        self.assertEqual(updater.normalize_v7_origin("https://GH.Example.COM:443/"), "https://gh.example.com")
        for bad in ("http://gh.example.com", "https://abc.edgeone.dev", "https://gh.example.com/d", "https://u:p@gh.example.com"):
            with self.assertRaises(ValueError):
                updater.normalize_v7_origin(bad)

        # 2. Artifact allowlist matches wb7 rules (release, commit archive, Chinese raw; rejects API/atom/traversal).
        whl_url = updater.VERIFY_SAMPLE_WHL_URL
        raw_cn = "https://raw.githubusercontent.com/nikkigallery/WhimboxScripts/d4703c7eb334ac2f8fa6a5468e829a6540ef9daf/%E6%98%9F%E8%8D%A7%E8%8D%89_%E7%A5%88%E6%84%BF%E6%A0%91%E6%9E%97_27_%E9%9A%8F%E7%BC%98.json"
        commit_zip = "https://github.com/nikkigallery/WhimboxScripts/archive/d4703c7eb334ac2f8fa6a5468e829a6540ef9daf.zip"
        self.assertEqual(updater.parse_v7_artifact(whl_url)["kind"], "release")
        self.assertEqual(updater.parse_v7_artifact(raw_cn)["kind"], "raw")
        self.assertEqual(updater.parse_v7_artifact(raw_cn)["filename"], "星荧草_祈愿树林_27_随缘.json")
        self.assertEqual(updater.parse_v7_artifact(commit_zip)["kind"], "archive")
        for disallowed in (
            updater.RELEASES_API,
            updater.RELEASES_ATOM_URL,
            updater.SCRIPTS_GIT_REFS_URL,
            "https://github.com/evil/repo/releases/download/1.0/a.whl",
            "https://raw.githubusercontent.com/nikkigallery/WhimboxScripts/main/../secret.json",
            whl_url + "?foo=bar",
        ):
            self.assertIsNone(updater.parse_v7_artifact(disallowed), f"Must reject {disallowed}")

        # 3. Deterministic HMAC-SHA256 vector check (UTF-8 bytes of hex string, LF-joined, no trailing LF).
        secret = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        signed = updater.sign_v7_url("https://gh.example.com", raw_cn, secret, ttl_seconds=1800, now_ts=1797990000)
        parsed = urllib.parse.urlsplit(signed)
        qs = urllib.parse.parse_qs(parsed.query)
        expected_exp = str(1797990000 + 1800)
        expected_msg = f"wb7\nhttps://gh.example.com\n{expected_exp}\n{raw_cn}".encode("utf-8")
        expected_sig = hmac.new(secret.encode("utf-8"), expected_msg, hashlib.sha256).hexdigest().lower()
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "gh.example.com")
        self.assertEqual(urllib.parse.unquote(parsed.path[3:]), "星荧草_祈愿树林_27_随缘.json")
        self.assertEqual(qs["url"][0], raw_cn)
        self.assertEqual(qs["exp"][0], expected_exp)
        self.assertEqual(qs["sig"][0], expected_sig)

        # 4. Log & progress sanitization strips sig/exp/url and active secret.
        updater._V7_SECRET_MEM = secret
        scrubbed = updater._sanitize_text_for_log(f"GET {signed} X-Whimbox-Key: {secret}")
        self.assertNotIn(expected_sig, scrubbed)
        self.assertNotIn(secret, scrubbed)
        self.assertIn("<redacted>", scrubbed)

    def test_windows_credential_manager_roundtrip(self):
        if os.name != "nt":
            self.skipTest("Windows Credential Manager only exists on Windows")
        target = "WhimboxUpdater:UnitTest:" + uuid.uuid4().hex
        secret = "abcdef0123456789" * 4
        try:
            self.assertTrue(updater.save_v7_secret(secret, target=target))
            self.assertEqual(updater.load_v7_secret(target=target), secret)
            exists, src = updater.has_stored_v7_secret(target=target)
            self.assertTrue(exists)
            self.assertIn("凭据管理器", src)
            self.assertTrue(updater.delete_v7_secret(target=target))
            self.assertEqual(updater.load_v7_secret(target=target), "")
        finally:
            updater.delete_v7_secret(target=target)

    def test_multipart_range_download_206_4_and_8_parts_with_real_http_server(self):
        wheel_src = self.root / "large.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=262144)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = updater.VERIFY_SAMPLE_WHL_URL

        with self._start_range_server(wheel_bytes, mode="normal") as (base_url, srv_state):
            for parts in (4, 8):
                with self.subTest(parts=parts):
                    srv_state["requests"].clear()
                    dest = self.data / "downloads" / f"whimbox-3.3.6-p{parts}.whl"
                    stats = {}
                    ch = updater.DownloadChannel("test_local", "custom_prefix", "本地测试源", prefix=base_url + "/")
                    updater.MULTIPART_MIN_BYTES = 64 * 1024
                    updater._DOWNLOAD_CONCURRENCY = parts
                    with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                        ver = updater.download_asset(
                            official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats,
                        )
                    self.assertEqual(ver, "3.3.6")
                    self.assertEqual(dest.read_bytes(), wheel_bytes)
                    self.assertEqual(stats["parts"], parts)
                    ranges = [r["range"] for r in srv_state["requests"]]
                    self.assertIn("bytes=0-0", ranges)
                    self.assertEqual(len([r for r in ranges if r and r != "bytes=0-0"]), parts)
                    self.assertFalse((dest.parent / f".{wheel_sha[:16]}.mpart").exists())
                    self.assertFalse((dest.parent / f".{wheel_sha[:16]}.mpart.json").exists())

    def test_multipart_fallback_on_200_ignore_range_416_429_and_bad_content_range(self):
        wheel_src = self.root / "fallback.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=131072)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = updater.VERIFY_SAMPLE_WHL_URL
        updater.MULTIPART_MIN_BYTES = 32 * 1024
        updater._DOWNLOAD_CONCURRENCY = 4

        # 1. Server ignores Range (returns 200 on probe) -> cleanly falls back to 1-stream download.
        with self._start_range_server(wheel_bytes, mode="ignore_range") as (base_url, _):
            dest = self.data / "downloads" / "ignore-range.whl"
            stats = {}
            ch = updater.DownloadChannel("test_200", "custom_prefix", "单连接源", prefix=base_url + "/")
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats)
            self.assertEqual(ver, "3.3.6")
            self.assertEqual(stats["parts"], 1)
            self.assertEqual(dest.read_bytes(), wheel_bytes)

        # 2. Probe returns 206, but segment request returns 200 -> discards .mpart and falls back cleanly without corruption.
        with self._start_range_server(wheel_bytes, mode="mid_200") as (base_url, _):
            dest = self.data / "downloads" / "mid-200.whl"
            stats = {}
            ch = updater.DownloadChannel("test_mid200", "custom_prefix", "不稳定分段源", prefix=base_url + "/")
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats)
            self.assertEqual(ver, "3.3.6")
            self.assertEqual(stats["parts"], 1)
            self.assertEqual(dest.read_bytes(), wheel_bytes)
            self.assertFalse((dest.parent / f".{wheel_sha[:16]}.mpart").exists())

        # 3. Single 429 with Retry-After recovers automatically inside multi-part worker.
        with self._start_range_server(wheel_bytes, mode="normal", fail_once_429=True) as (base_url, srv_state):
            dest = self.data / "downloads" / "retry-429.whl"
            stats = {}
            ch = updater.DownloadChannel("test_429", "custom_prefix", "限流重试源", prefix=base_url + "/")
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats)
            self.assertEqual(ver, "3.3.6")
            self.assertTrue(srv_state["429_fired"])
            self.assertEqual(stats["parts"], 4)
            self.assertEqual(dest.read_bytes(), wheel_bytes)

        # 4. Mismatched Content-Range or corrupted payload is rejected and NEVER written to dest.
        for bad_mode, kwargs in (("normal", {"corrupt_range_hdr": True}), ("corrupt_body", {}), ("always_416", {})):
            with self.subTest(bad_mode=bad_mode, kwargs=kwargs):
                with self._start_range_server(wheel_bytes, mode=bad_mode, **kwargs) as (base_url, _):
                    dest = self.data / "downloads" / f"reject-{bad_mode}.whl"
                    ch = updater.DownloadChannel("test_bad", "custom_prefix", "异常源", prefix=base_url + "/")
                    with mock.patch.object(updater, "build_download_channels", return_value=[ch]), \
                            mock.patch.object(updater.time, "sleep"):
                        with self.assertRaises(RuntimeError):
                            updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True)
                    self.assertFalse(dest.exists())
                    self.assertFalse((dest.parent / f".{wheel_sha[:16]}.mpart").exists())

    def test_multipart_resumable_cross_channel_switch_and_mpart_pruning(self):
        wheel_src = self.root / "resume-mpart.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=131072)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = updater.VERIFY_SAMPLE_WHL_URL
        dest = self.data / "downloads" / "resume-mpart.whl"
        dest.parent.mkdir(parents=True, exist_ok=True)
        updater.MULTIPART_MIN_BYTES = 32 * 1024
        updater._DOWNLOAD_CONCURRENCY = 4

        # Pre-seed a half-finished .mpart (segments 0 and 1 completed, segments 2 and 3 remaining).
        total_size = len(wheel_bytes)
        mpart_path = dest.parent / f".{wheel_sha[:16]}.mpart"
        state_path = dest.parent / f".{wheel_sha[:16]}.mpart.json"
        segs = updater._split_byte_ranges(total_size, 4)
        buf = bytearray(total_size)
        for seg in segs[:2]:
            buf[seg["start"]:seg["end"] + 1] = wheel_bytes[seg["start"]:seg["end"] + 1]
            seg["done"] = seg["end"] - seg["start"] + 1
        mpart_path.write_bytes(bytes(buf))
        updater.atomic_write_json(str(state_path), {"sha256": wheel_sha, "total_size": total_size, "segments": segs})

        with self._start_range_server(wheel_bytes, mode="normal") as (base_url, srv_state):
            ch = updater.DownloadChannel("ch_b", "custom_prefix", "接续通道B", prefix=base_url + "/")
            stats = {}
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver = updater.download_asset(official_url, str(dest), total_size, wheel_sha, is_whl=True, stats_out=stats)
        self.assertEqual(ver, "3.3.6")
        self.assertTrue(stats["resumed"])
        self.assertEqual(dest.read_bytes(), wheel_bytes)
        seg_ranges = [r["range"] for r in srv_state["requests"] if r["range"] and r["range"] != "bytes=0-0"]
        # Only segments 2 and 3 should have been fetched; segments 0 and 1 were reused from .mpart!
        self.assertEqual(len(seg_ranges), 2)
        self.assertEqual(set(seg_ranges), {f"bytes={segs[2]['start']}-{segs[2]['end']}", f"bytes={segs[3]['start']}-{segs[3]['end']}"})

        # Verify _prune_downloads cleans stale .mpart and .mpart.json files.
        stale_mpart = dest.parent / ".1122334455667788.mpart"
        stale_meta = dest.parent / ".1122334455667788.mpart.json"
        stale_mpart.write_bytes(b"old")
        stale_meta.write_text("{}", encoding="utf-8")
        old_ts = (datetime.now() - timedelta(days=updater.PART_KEEP_DAYS + 2)).timestamp()
        os.utime(stale_mpart, (old_ts, old_ts))
        os.utime(stale_meta, (old_ts, old_ts))
        updater._prune_downloads()
        self.assertFalse(stale_mpart.exists())
        self.assertFalse(stale_meta.exists())

    def test_smart_channel_selection_ranks_206_fastest_and_skips_dead(self):
        payload = b"X" * 4096
        with self._start_range_server(payload, mode="dead") as (dead_url, _), \
                self._start_range_server(payload, mode="ignore_range") as (s200_url, _), \
                self._start_range_server(payload, mode="normal", delay_sec=0.18) as (slow_url, _), \
                self._start_range_server(payload, mode="normal", delay_sec=0.0) as (fast_url, _):
            channels = [
                updater.DownloadChannel("dead", "public", "失效源", prefix=dead_url + "/"),
                updater.DownloadChannel("only200", "public", "单连接源", prefix=s200_url + "/"),
                updater.DownloadChannel("slow206", "public", "慢速分段源", prefix=slow_url + "/"),
                updater.DownloadChannel("fast206", "direct", "快速分段源", prefix=fast_url + "/"),
            ]
            ranked, probes = updater.select_smart_channels(channels, updater.VERIFY_SAMPLE_WHL_URL, expected_size=len(payload), timeout=5)
            self.assertEqual([c.channel_id for c in ranked], ["fast206", "slow206", "only200", "dead"])
            self.assertTrue(probes["fast206"]["supports_range"])
            self.assertFalse(probes["only200"]["supports_range"])
            self.assertFalse(probes["dead"]["ok"])

            # Connectivity test returns clean sanitized diagnostics.
            with mock.patch.object(updater, "build_download_channels", return_value=channels):
                diag = updater.test_download_connectivity(updater.VERIFY_SAMPLE_WHL_URL, expected_size=len(payload), timeout=5)
            self.assertEqual(len(diag), 4)
            self.assertTrue(any(d["channel_id"] == "fast206" and d["ok"] and d["supports_range"] for d in diag))
            self.assertTrue(any(d["channel_id"] == "dead" and not d["ok"] for d in diag))

    def test_scripts_archive_locks_commit_sha_and_supports_v7_channel(self):
        commit_sha = "d4703c7eb334ac2f8fa6a5468e829a6540ef9daf"
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr(f"WhimboxScripts-{commit_sha}/家园日常.json", '{"info":{"name":"家园日常"}}')
        zip_bytes = zip_buf.getvalue()

        seen_urls = []

        def fake_urlopen(req, timeout=20):
            seen_urls.append(req.full_url)
            return _MockHTTPResponse(zip_bytes)

        updater._V7_SECRET_MEM = "f" * 64
        updater.apply_download_config({
            "download_mode": "custom",
            "fallback_on_failure": False,
            "custom_type": "edgeone_v7",
            "custom_endpoint": "https://gh.example.com",
        })
        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            scripts = updater.download_scripts_archive(commit_sha=commit_sha)
        self.assertIn("家园日常.json", scripts)
        self.assertEqual(len(seen_urls), 1)
        parsed = urllib.parse.urlsplit(seen_urls[0])
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(parsed.netloc, "gh.example.com")
        self.assertEqual(qs["url"][0], f"https://github.com/nikkigallery/WhimboxScripts/archive/{commit_sha}.zip")

    def test_gui_worker_flags_never_expose_v7_secret(self):
        if os.name != "nt" and not os.environ.get("DISPLAY"):
            self.skipTest("Requires GUI display")
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        secret = "9" * 64
        updater._V7_SECRET_MEM = secret
        updater.apply_download_config({
            "download_mode": "custom",
            "download_concurrency": 8,
            "fallback_on_failure": False,
            "custom_type": "edgeone_v7",
            "custom_endpoint": "https://gh.example.com",
        })
        AppClass = updater._build_gui_classes(tk, ttk, filedialog, messagebox)
        app = AppClass(initial_args=updater._parser().parse_args(["--smoke-test-gui"]), smoke_test=True)
        try:
            flags = app._build_worker_cli_flags(["--no-scripts"])
            joined = " ".join(flags)
            self.assertNotIn(secret, joined)
            self.assertIn("--source-mode", flags)
            self.assertIn("custom", flags)
            self.assertIn("--concurrency", flags)
            self.assertIn("8", flags)
            self.assertIn("--no-fallback", flags)
            self.assertIn("--custom-type", flags)
            self.assertIn("edgeone_v7", flags)
        finally:
            app._closing = True
            app.root.destroy()

    def test_dynamic_chunk_splitting_and_slow_channel_failover_preserves_progress(self):
        # 1. Dynamic chunk splitting creates more chunks than workers for large files (>= MULTIPART_DYNAMIC_MIN_BYTES).
        chunks = updater._split_byte_ranges(40 * 1024 * 1024, 4)
        self.assertEqual(len(chunks), 10)
        self.assertEqual(chunks[0]["start"], 0)
        self.assertEqual(chunks[-1]["end"], 40 * 1024 * 1024 - 1)

        # 2. Slow channel failover preserves partial .mpart progress and completes cleanly via backup channel.
        wheel_src = self.root / "slow-failover.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=700 * 1024)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        dest = self.data / "downloads" / "slow-failover.whl"

        with self._start_range_server(wheel_bytes, mode="normal", delay_sec=0.08) as (slow_url, _), \
                self._start_range_server(wheel_bytes, mode="normal", delay_sec=0.0) as (fast_url, fast_state):
            ch_slow = updater.DownloadChannel("slow_ch", "public", "慢速通道", prefix=slow_url + "/")
            ch_fast = updater.DownloadChannel("fast_ch", "direct", "快速备用通道", prefix=fast_url + "/")
            stats = {}
            with mock.patch.object(updater, "MULTIPART_MIN_BYTES", 64 * 1024), \
                    mock.patch.object(updater, "MULTIPART_DYNAMIC_MIN_BYTES", 128 * 1024), \
                    mock.patch.object(updater, "MULTIPART_CHUNK_TARGET_BYTES", 64 * 1024), \
                    mock.patch.object(updater, "SLOW_FAILOVER_WINDOW_SEC", 0.05), \
                    mock.patch.object(updater, "SLOW_FAILOVER_MIN_BPS", 100 * 1024 * 1024), \
                    mock.patch.object(updater, "CHUNK", 32 * 1024), \
                    mock.patch.object(updater, "_DOWNLOAD_CONCURRENCY", 4), \
                    mock.patch.object(updater, "_SOURCE_MODE", "custom"), \
                    mock.patch.object(updater, "build_download_channels", return_value=[ch_slow, ch_fast]):
                ver = updater.download_asset(
                    updater.VERIFY_SAMPLE_WHL_URL, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats,
                )
            self.assertEqual(ver, "3.3.6")
            self.assertEqual(dest.read_bytes(), wheel_bytes)
            self.assertEqual(stats["channel"], "快速备用通道")
            self.assertTrue(stats["resumed"])
            self.assertTrue(len(fast_state["requests"]) > 0)

    def test_gui_custom_source_inline_no_popup_and_v7_hidden_by_default(self):
        if os.name != "nt" and not os.environ.get("DISPLAY"):
            self.skipTest("Requires GUI display")
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        updater.reset_download_runtime_state()
        AppClass = updater._build_gui_classes(tk, ttk, filedialog, messagebox)
        app = AppClass(initial_args=updater._parser().parse_args(["--smoke-test-gui"]), smoke_test=True)
        try:
            app.root.update_idletasks()
            # 1. Default auto mode hides inline custom_row and opens no popup.
            self.assertFalse(app.custom_row.winfo_ismapped())
            toplevels_before = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
            self.assertEqual(len(toplevels_before), 0)

            # 2. Switching to custom mode expands inline input WITHOUT spawning any popup window.
            app.source_mode_var.set(updater.SOURCE_MODE_LABELS[updater.SOURCE_MODE_CUSTOM])
            app._on_quick_download_change()
            app.root.update_idletasks()
            toplevels_after = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
            self.assertEqual(len(toplevels_after), 0)
            self.assertEqual(app.custom_row.winfo_manager(), "pack")

            # 3. Inline URL saves cleanly without requiring any V7 key.
            app.custom_inline_var.set("https://mirror.example")
            self.assertTrue(app._apply_inline_custom_endpoint(show_feedback=False))
            self.assertEqual(app.download_cfg["custom_endpoint"], "https://mirror.example/")

            # 4. Opening advanced dialog keeps V7 key section hidden by default and fits all controls.
            app.open_download_settings_dialog()
            dlgs = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
            self.assertEqual(len(dlgs), 1)
            dlg_win = dlgs[0]
            dlg_win.update_idletasks()
            # Dialog height must be >= requested content height (nothing clipped at bottom).
            self.assertGreaterEqual(dlg_win.winfo_height(), dlg_win.winfo_reqheight() - 2)
            dlg_win.destroy()
        finally:
            app._closing = True
            app.root.destroy()

    @contextlib.contextmanager
    def _start_http_forward_proxy(self):
        """Real local HTTP forward proxy server for end-to-end manual HTTP proxy testing."""
        proxy_state = {"requests": []}

        class ProxyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                proxy_state["requests"].append({"url": self.path, "range": self.headers.get("Range")})
                parsed = urllib.parse.urlsplit(self.path)
                conn = updater.http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=10)
                try:
                    fwd_headers = {}
                    for key in ("Range", "User-Agent", "Accept-Encoding", "If-Range"):
                        if self.headers.get(key):
                            fwd_headers[key] = self.headers.get(key)
                    path_q = parsed.path or "/"
                    if parsed.query:
                        path_q += "?" + parsed.query
                    conn.request("GET", path_q, headers=fwd_headers)
                    resp = conn.getresponse()
                    body = resp.read()
                    self.send_response(resp.status)
                    for k, v in resp.getheaders():
                        if k.lower() in ("transfer-encoding", "connection", "content-length"):
                            continue
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    conn.close()

        server = ThreadingHTTPServer(("127.0.0.1", 0), ProxyHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield port, proxy_state
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    @contextlib.contextmanager
    def _start_socks5_proxy(self, require_auth=None):
        """Real local RFC 1928/1929 SOCKS5 TCP relay server (pure stdlib)."""
        state = {"connects": [], "auths": []}
        stop_ev = threading.Event()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(32)
        srv.settimeout(0.2)
        port = srv.getsockname()[1]

        def _relay(src, dst):
            try:
                while True:
                    chunk = src.recv(16384)
                    if not chunk:
                        break
                    dst.sendall(chunk)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        def _handle(client):
            remote = None
            try:
                client.settimeout(10)
                ver, nmethods = updater._recv_exact(client, 2)
                methods = updater._recv_exact(client, nmethods)
                if ver != 5:
                    return
                if require_auth is not None:
                    if 0x02 not in methods:
                        client.sendall(b"\x05\xff")
                        return
                    client.sendall(b"\x05\x02")
                    aver, ulen = updater._recv_exact(client, 2)
                    user = updater._recv_exact(client, ulen).decode("utf-8")
                    plen = updater._recv_exact(client, 1)[0]
                    pwd = updater._recv_exact(client, plen).decode("utf-8")
                    state["auths"].append((user, pwd))
                    if aver != 1 or (user, pwd) != require_auth:
                        client.sendall(b"\x01\x01")
                        return
                    client.sendall(b"\x01\x00")
                else:
                    client.sendall(b"\x05\x00")

                rver, cmd, _rsv, atyp = updater._recv_exact(client, 4)
                if rver != 5 or cmd != 1:
                    client.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                    return
                if atyp == 1:
                    host = socket.inet_ntop(socket.AF_INET, updater._recv_exact(client, 4))
                elif atyp == 4:
                    host = socket.inet_ntop(socket.AF_INET6, updater._recv_exact(client, 16))
                elif atyp == 3:
                    dlen = updater._recv_exact(client, 1)[0]
                    host = updater._recv_exact(client, dlen).decode("ascii")
                else:
                    client.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                    return
                tport = struct.unpack("!H", updater._recv_exact(client, 2))[0]
                state["connects"].append((host, tport))
                remote = socket.create_connection((host, tport), timeout=10)
                client.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                t1 = threading.Thread(target=_relay, args=(client, remote), daemon=True)
                t2 = threading.Thread(target=_relay, args=(remote, client), daemon=True)
                t1.start()
                t2.start()
                t1.join(timeout=15)
                t2.join(timeout=15)
            except OSError:
                pass
            finally:
                for s in (client, remote):
                    if s is not None:
                        try:
                            s.close()
                        except OSError:
                            pass

        def _accept_loop():
            while not stop_ev.is_set():
                try:
                    c, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                threading.Thread(target=_handle, args=(c,), daemon=True).start()

        loop_thread = threading.Thread(target=_accept_loop, daemon=True)
        loop_thread.start()
        try:
            yield port, state
        finally:
            stop_ev.set()
            srv.close()
            loop_thread.join(timeout=3)

    def test_custom_accelerator_url_templates_and_prefix_exclusion(self):
        raw = "https://github.com/nikkigallery/Whimbox/releases/download/3.3.6/whimbox-3.3.6-py3-none-any.whl"
        self.assertEqual(updater._normalize_proxy_url("https://mirror.example"), "https://mirror.example/")
        tpl_url = updater._normalize_proxy_url("https://cf.example.com/proxy?url={url}")
        tpl_enc = updater._normalize_proxy_url("https://cf.example.com/dl?t={url_encoded}")
        tpl_path = updater._normalize_proxy_url("https://cdn.example.com/gh/{path}")
        self.assertEqual(tpl_url, "https://cf.example.com/proxy?url={url}")

        ch_url = updater.DownloadChannel("t1", "custom_prefix", "CF模板", prefix=tpl_url)
        ch_enc = updater.DownloadChannel("t2", "custom_prefix", "编码模板", prefix=tpl_enc)
        ch_path = updater.DownloadChannel("t3", "custom_prefix", "路径模板", prefix=tpl_path)
        self.assertEqual(ch_url.build_request_url(raw), "https://cf.example.com/proxy?url=" + raw)
        self.assertEqual(
            ch_enc.build_request_url(raw),
            "https://cf.example.com/dl?t=" + urllib.parse.quote(raw, safe=""),
        )
        self.assertEqual(
            ch_path.build_request_url(raw),
            "https://cdn.example.com/gh/nikkigallery/Whimbox/releases/download/3.3.6/whimbox-3.3.6-py3-none-any.whl",
        )

        # Reject invalid template schemes / fragments / credentials.
        for bad in (
            "http://cf.example.com/?url={url}",
            "https://user:pass@cf.example.com/?url={url}",
            "https://cf.example.com/?url={url}#frag",
        ):
            with self.assertRaises(ValueError):
                updater._normalize_proxy_url(bad)

        # Templates appear in download channels, but are excluded from prefix-concatenated metadata get_proxies().
        updater.apply_download_config({
            "download_mode": "custom",
            "fallback_on_failure": False,
            "custom_type": "prefix",
            "custom_endpoint": tpl_url + ",https://plain.example/",
        })
        channels = updater.build_download_channels(raw)
        self.assertEqual(len(channels), 2)
        self.assertEqual(channels[0].prefix, tpl_url)
        self.assertEqual(channels[1].prefix, "https://plain.example/")
        proxies = updater.get_proxies()
        self.assertNotIn(tpl_url, proxies)
        self.assertIn("https://plain.example/", proxies)

    def test_net_proxy_normalization_sanitization_and_credential_persistence(self):
        self.assertEqual(updater.normalize_net_proxy_url("127.0.0.1:10809"), "http://127.0.0.1:10809")
        self.assertEqual(updater.normalize_net_proxy_url("http://127.0.0.1:10809/"), "http://127.0.0.1:10809")
        self.assertEqual(updater.normalize_net_proxy_url("socks5://127.0.0.1:10808"), "socks5://127.0.0.1:10808")
        self.assertEqual(updater.normalize_net_proxy_url("[::1]:10809"), "http://[::1]:10809")
        norm_auth = updater.normalize_net_proxy_url("socks5h://alice:s3cr3t@127.0.0.1:10808")
        self.assertEqual(norm_auth, "socks5h://alice:s3cr3t@127.0.0.1:10808")
        self.assertEqual(updater.format_net_proxy_display(norm_auth), "socks5h://127.0.0.1:10808")
        self.assertNotIn("s3cr3t", updater._sanitize_text_for_log("proxy=" + norm_auth))

        for bad in ("ftp://127.0.0.1:1080", "127.0.0.1", "http://127.0.0.1:99999", "http://127.0.0.1:1080/path"):
            with self.assertRaises(ValueError):
                updater.normalize_net_proxy_url(bad)

        # Persist credentialed proxy safely using an isolated test credential target.
        test_target = "WhimboxUpdater:UnitTestProxy:" + uuid.uuid4().hex
        updater.NET_PROXY_CREDENTIAL_TARGET = test_target
        try:
            saved = updater.save_download_config({
                "download_mode": "auto",
                "download_concurrency": 4,
                "net_proxy_mode": "manual",
                "net_proxy_url": norm_auth,
            }, replace_proxy_auth=True)
            self.assertEqual(saved["net_proxy_url"], "socks5h://127.0.0.1:10808")
            raw_settings = Path(updater.USER_SETTINGS_FILE).read_text(encoding="utf-8")
            self.assertNotIn("s3cr3t", raw_settings)
            self.assertNotIn("alice", raw_settings)
            self.assertIn("socks5h://127.0.0.1:10808", raw_settings)

            updater.apply_download_config(updater.load_download_config())
            self.assertEqual(updater.active_net_proxy_url(), norm_auth)

            # Updating an unrelated preference (concurrency) must NOT wipe stored proxy credentials.
            updater.save_download_config({
                "download_mode": "auto",
                "download_concurrency": 8,
                "net_proxy_mode": "manual",
                "net_proxy_url": "socks5h://127.0.0.1:10808",
            }, replace_proxy_auth=False)
            self.assertEqual(updater.active_net_proxy_url(), norm_auth)

            # Switching to a different proxy host clears the old credential cleanly.
            updater.save_download_config({
                "download_mode": "auto",
                "download_concurrency": 8,
                "net_proxy_mode": "manual",
                "net_proxy_url": "http://127.0.0.1:10809",
            }, replace_proxy_auth=False)
            updater.apply_download_config(updater.load_download_config())
            self.assertEqual(updater.active_net_proxy_url(), "http://127.0.0.1:10809")
        finally:
            if os.name == "nt":
                updater.delete_v7_secret(test_target)

    def test_real_local_http_proxy_and_bypass_modes(self):
        wheel_src = self.root / "proxy-http.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=131072)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = updater.VERIFY_SAMPLE_WHL_URL
        updater.MULTIPART_MIN_BYTES = 32 * 1024
        updater._DOWNLOAD_CONCURRENCY = 4

        with self._start_range_server(wheel_bytes, mode="normal") as (origin_url, _), \
                self._start_http_forward_proxy() as (proxy_port, proxy_state):
            # 1. Manual HTTP proxy routes 1-byte probe + 4 concurrent Range segments through proxy.
            dest = self.data / "downloads" / "via-http-proxy.whl"
            stats = {}
            ch = updater.DownloadChannel("origin", "direct", "直连测试", prefix=origin_url + "/")
            updater.apply_download_config({
                "download_mode": "direct",
                "download_concurrency": 4,
                "net_proxy_mode": "manual",
                "net_proxy_url": f"http://127.0.0.1:{proxy_port}",
            })
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver = updater.download_asset(official_url, str(dest), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats)
            self.assertEqual(ver, "3.3.6")
            self.assertEqual(dest.read_bytes(), wheel_bytes)
            self.assertEqual(stats["parts"], 4)
            self.assertGreaterEqual(len(proxy_state["requests"]), 5)

            # 2. net_proxy_mode='none' bypasses poisoned HTTP_PROXY/HTTPS_PROXY and strips them from env_for_pip().
            dest_none = self.data / "downloads" / "no-proxy.whl"
            updater.apply_download_config({
                "download_mode": "direct",
                "download_concurrency": 4,
                "net_proxy_mode": "none",
                "net_proxy_url": "",
            })
            with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1"}):
                pip_env = updater.env_for_pip()
                self.assertNotIn("HTTP_PROXY", pip_env)
                self.assertNotIn("HTTPS_PROXY", pip_env)
                self.assertNotIn("ALL_PROXY", pip_env)
                self.assertEqual(pip_env.get("NO_PROXY"), "*")
                with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                    ver2 = updater.download_asset(official_url, str(dest_none), len(wheel_bytes), wheel_sha, is_whl=True)
            self.assertEqual(ver2, "3.3.6")
            self.assertEqual(dest_none.read_bytes(), wheel_bytes)

            # 3. System proxy smart linkage: domestic public mirrors auto-bypass system proxy while direct uses it.
            updater.apply_download_config({"download_mode": "auto", "net_proxy_mode": "system", "net_proxy_url": ""})
            self.assertTrue(updater._should_bypass_proxy_for_channel(updater.DownloadChannel("p", "public", "P", prefix="https://gh-proxy.org/")))
            self.assertFalse(updater._should_bypass_proxy_for_channel(updater.DownloadChannel("d", "direct", "D", prefix="")))
            self.assertFalse(updater._should_bypass_proxy_for_channel(updater.DownloadChannel("c", "custom_prefix", "C", prefix="https://cf.example/")))

    def test_real_local_socks5_proxy_no_auth_and_userpass_auth(self):
        wheel_src = self.root / "proxy-socks5.whl"
        wheel_bytes = self._build_large_wheel(wheel_src, version="3.3.6", payload_size=131072)
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        official_url = updater.VERIFY_SAMPLE_WHL_URL
        updater.MULTIPART_MIN_BYTES = 32 * 1024
        updater._DOWNLOAD_CONCURRENCY = 4

        with self._start_range_server(wheel_bytes, mode="normal") as (origin_url, _), \
                self._start_socks5_proxy(require_auth=None) as (socks_port, socks_state), \
                self._start_socks5_proxy(require_auth=("u_test", "p_secret")) as (auth_port, auth_state):
            ch = updater.DownloadChannel("origin", "direct", "直连测试", prefix=origin_url + "/")

            # 1. SOCKS5 without authentication (RFC 1928) + 4-part concurrent Range download.
            dest1 = self.data / "downloads" / "via-socks5.whl"
            stats1 = {}
            updater.apply_download_config({
                "download_mode": "direct",
                "download_concurrency": 4,
                "net_proxy_mode": "manual",
                "net_proxy_url": f"socks5://127.0.0.1:{socks_port}",
            })
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver1 = updater.download_asset(official_url, str(dest1), len(wheel_bytes), wheel_sha, is_whl=True, stats_out=stats1)
            self.assertEqual(ver1, "3.3.6")
            self.assertEqual(dest1.read_bytes(), wheel_bytes)
            self.assertEqual(stats1["parts"], 4)
            self.assertGreaterEqual(len(socks_state["connects"]), 5)

            # 2. SOCKS5H with RFC 1929 username/password authentication.
            dest2 = self.data / "downloads" / "via-socks5-auth.whl"
            updater.apply_download_config({
                "download_mode": "direct",
                "download_concurrency": 2,
                "net_proxy_mode": "manual",
                "net_proxy_url": f"socks5h://u_test:p_secret@127.0.0.1:{auth_port}",
            })
            with mock.patch.object(updater, "build_download_channels", return_value=[ch]):
                ver2 = updater.download_asset(official_url, str(dest2), len(wheel_bytes), wheel_sha, is_whl=True)
            self.assertEqual(ver2, "3.3.6")
            self.assertEqual(dest2.read_bytes(), wheel_bytes)
            self.assertTrue(len(auth_state["auths"]) >= 3)
            self.assertTrue(all(a == ("u_test", "p_secret") for a in auth_state["auths"]))

            # 3. Wrong SOCKS5 password is rejected cleanly.
            updater.apply_download_config({
                "download_mode": "direct",
                "download_concurrency": 1,
                "net_proxy_mode": "manual",
                "net_proxy_url": f"socks5://u_test:wrong@127.0.0.1:{auth_port}",
            })
            req = updater.urllib.request.Request(origin_url + "/test")
            with self.assertRaises(OSError):
                updater._urlopen(req, timeout=5)

    def test_net_proxy_cli_env_and_gui_inline_controls(self):
        # 1. CLI > ENV > settings.json precedence for --net-proxy / WHIMBOX_NET_PROXY.
        with mock.patch.dict(os.environ, {"WHIMBOX_NET_PROXY": "127.0.0.1:10809"}):
            args_env = updater._parser().parse_args(["--cli"])
            updater._configure_download_from_args(args_env)
            self.assertEqual(updater._NET_PROXY_MODE, updater.NET_PROXY_MODE_MANUAL)
            self.assertEqual(updater._NET_PROXY_URL, "http://127.0.0.1:10809")

            args_cli = updater._parser().parse_args(["--cli", "--net-proxy", "none"])
            updater._configure_download_from_args(args_cli)
            self.assertEqual(updater._NET_PROXY_MODE, updater.NET_PROXY_MODE_NONE)
            self.assertEqual(updater._NET_PROXY_URL, "")

            args_socks = updater._parser().parse_args(["--net-proxy", "socks5://127.0.0.1:10808"])
            self.assertFalse(updater._should_open_gui(args_socks))
            updater._configure_download_from_args(args_socks)
            self.assertEqual(updater._NET_PROXY_MODE, updater.NET_PROXY_MODE_MANUAL)
            self.assertEqual(updater._NET_PROXY_URL, "socks5://127.0.0.1:10808")

        if os.name != "nt" and not os.environ.get("DISPLAY"):
            return
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        test_target = "WhimboxUpdater:UnitTestGuiProxy:" + uuid.uuid4().hex
        updater.NET_PROXY_CREDENTIAL_TARGET = test_target
        updater.reset_download_runtime_state()
        AppClass = updater._build_gui_classes(tk, ttk, filedialog, messagebox)
        app = AppClass(initial_args=updater._parser().parse_args(["--smoke-test-gui"]), smoke_test=True)
        try:
            app.root.update_idletasks()
            # System proxy mode hides inline manual proxy entry.
            self.assertFalse(app.net_proxy_manual_wrap.winfo_ismapped())

            # Switching to manual expands inline entry without any popup.
            app.net_proxy_mode_var.set(updater.NET_PROXY_MODE_LABELS[updater.NET_PROXY_MODE_MANUAL])
            app._on_net_proxy_mode_change()
            app.root.update_idletasks()
            self.assertEqual(app.net_proxy_manual_wrap.winfo_manager(), "pack")
            self.assertEqual(len([w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]), 0)

            # Credentialed proxy is sanitized in entry, settings.json, and worker CLI flags.
            app.net_proxy_var.set("socks5://bob:topsecret@127.0.0.1:10808")
            self.assertTrue(app._apply_inline_net_proxy(show_feedback=False))
            self.assertEqual(app.download_cfg["net_proxy_url"], "socks5://127.0.0.1:10808")
            self.assertEqual(app.net_proxy_var.get(), "socks5://127.0.0.1:10808")
            flags = app._build_worker_cli_flags(["--check"])
            joined = " ".join(flags)
            self.assertIn("--net-proxy socks5://127.0.0.1:10808", joined)
            self.assertNotIn("topsecret", joined)

            # Main window fits requested height (or safely clamps to 90% of screen on small 768p displays like CI VMs).
            app.root.update_idletasks()
            max_fit_h = max(320, int(app.root.winfo_screenheight() * 0.90))
            self.assertGreaterEqual(app.root.winfo_height(), min(app.root.winfo_reqheight(), max_fit_h) - 4)
            # Action button bar must stay inside the visible window height (never clipped off-screen).
            btn_bottom = (app.btn_primary.winfo_rooty() - app.root.winfo_rooty()) + app.btn_primary.winfo_height()
            self.assertLessEqual(btn_bottom, app.root.winfo_height())
        finally:
            app._closing = True
            app.root.destroy()
            if os.name == "nt":
                updater.delete_v7_secret(test_target)

    def test_scheduled_task_and_uac_per_app_data_dir_inherits_root_settings(self):
        # Simulate %LOCALAPPDATA%\WhimboxUpdater\settings.json with <root>\<12-hex-id> passed as --data-dir.
        fake_root = self.root / "FakeUpdaterRoot"
        fake_root.mkdir(parents=True, exist_ok=True)
        root_settings = fake_root / "settings.json"
        updater.atomic_write_json(str(root_settings), {
            "last_app_dir": str(self.app),
            "download_mode": "custom",
            "download_concurrency": 8,
            "custom_type": "prefix",
            "custom_endpoint": "https://cf.example.com/proxy?url={url}",
            "net_proxy_mode": "none",
            "net_proxy_url": "",
        })
        per_app_data = fake_root / "08a4c7b70b77"
        per_app_data.mkdir(parents=True, exist_ok=True)

        with mock.patch.object(updater, "_default_user_updater_root", return_value=str(fake_root)):
            updater.configure_paths(app_dir=str(self.app), data_dir=str(per_app_data))
            self.assertEqual(Path(updater.USER_SETTINGS_FILE), root_settings)
            cfg = updater.load_download_config()
            self.assertEqual(cfg["download_mode"], "custom")
            self.assertEqual(cfg["download_concurrency"], 8)
            self.assertEqual(cfg["net_proxy_mode"], "none")
            self.assertEqual(cfg["custom_endpoint"], "https://cf.example.com/proxy?url={url}")

        # Verify template exclusion in get_proxies() for --proxy / WHIMBOX_PROXIES too.
        with mock.patch.dict(os.environ, {"WHIMBOX_PROXIES": "https://cf.example.com/?url={url}"}):
            self.assertEqual(updater.get_proxies(), [""])
        updater._CUSTOM_PROXIES = ["https://cf.example.com/?url={url}"]
        self.assertEqual(updater.get_proxies(), [""])


if __name__ == "__main__":
    unittest.main()
