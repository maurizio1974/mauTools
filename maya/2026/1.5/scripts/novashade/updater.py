"""Online updater for StormShade (GitHub Releases / JSON manifest auto-update)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from typing import Any, Callable

from . import theme
from .qt_compat import QtCore, QtGui, QtWidgets, shiboken

# ---------------------------------------------------------------------------
# Update source configuration (edit these or override via update_config.json)
# ---------------------------------------------------------------------------
GITHUB_REPO: str = "StormvnCGi/StormShade"  # e.g. "Stormvn/StormShade"
MANIFEST_URL: str = ""  # e.g. "https://raw.githubusercontent.com/Stormvn/StormShade/main/version.json"

REQUEST_TIMEOUT_SEC: float = 12.0
AUTO_CHECK_INTERVAL_SEC: float = 24.0 * 3600.0

_OPTIONAL_ROOT_FILES = (
    "README.md",
    "INSTALL_GUIDE.md",
    "install_to_maya.py",
    "version.json",
)


@dataclass
class UpdateInfo:
    current_version: str
    latest_version: str
    has_update: bool
    changelog: str = ""
    download_url: str = ""
    sha256: str = ""
    release_url: str = ""
    source: str = "unconfigured"


def get_install_root() -> str:
    """Return the StormShade root directory containing the novashade package."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_update_config(install_root: str | None = None) -> dict[str, str]:
    """Resolve update source settings from defaults, update_config.json, and env vars."""
    root = install_root or get_install_root()
    cfg = {
        "github_repo": GITHUB_REPO.strip(),
        "manifest_url": MANIFEST_URL.strip(),
    }

    cfg_path = os.path.join(root, "update_config.json")
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for key in ("github_repo", "manifest_url"):
                    val = str(data.get(key) or "").strip()
                    if val:
                        cfg[key] = val
        except Exception:
            pass

    env_map = {
        "manifest_url": "STORMSHADE_MANIFEST_URL",
        "github_repo": "STORMSHADE_GITHUB_REPO",
    }
    for key, env_name in env_map.items():
        val = os.environ.get(env_name, "").strip()
        if val:
            cfg[key] = val

    return cfg


def is_update_source_configured(install_root: str | None = None) -> bool:
    cfg = get_update_config(install_root)
    return bool(cfg["manifest_url"] or cfg["github_repo"])


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse version string like 'v1.02' or '1.02.1' into a tuple of integers."""
    cleaned = str(version_str or "").strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    if not nums:
        return (0,)
    return tuple(int(n) for n in nums)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if latest version is strictly newer than current version."""
    a = parse_version(latest)
    b = parse_version(current)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def _is_allowed_url(url: str) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme == "https" and bool(parsed.netloc):
        return True
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return True
    return False


def can_write_install_dir(root: str | None = None) -> tuple[bool, str]:
    """Verify write permissions in the install root and novashade package directory."""
    target_root = root or get_install_root()
    pkg_dir = os.path.join(target_root, "novashade")
    probe_dirs = [target_root]
    if os.path.isdir(pkg_dir):
        probe_dirs.append(pkg_dir)

    for d in probe_dirs:
        if not os.path.isdir(d):
            return False, f"Directory does not exist: {d}"
        probe_file = os.path.join(d, f".stormshade_write_test_{os.getpid()}")
        try:
            with open(probe_file, "w", encoding="utf-8") as fh:
                fh.write("ok")
        except Exception as exc:
            return False, f"No write permission in '{d}': {exc}"
        finally:
            try:
                if os.path.exists(probe_file):
                    os.remove(probe_file)
            except Exception:
                pass
    return True, ""


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = REQUEST_TIMEOUT_SEC) -> dict[str, Any]:
    if not _is_allowed_url(url):
        raise ValueError(f"Unsupported or unsafe update URL: {url}")
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Update response JSON must be an object.")
    return data


def check_for_updates(
    current_version: str,
    manifest_url: str = "",
    github_repo: str = "",
    timeout: float = REQUEST_TIMEOUT_SEC,
) -> UpdateInfo:
    """Query configured JSON manifest or GitHub Releases API for the latest StormShade release."""
    cfg = get_update_config()
    eff_manifest = manifest_url.strip() or cfg["manifest_url"]
    eff_repo = github_repo.strip() or cfg["github_repo"]

    ua_headers = {"User-Agent": f"StormShade/{current_version}"}

    if eff_manifest:
        data = _http_get_json(eff_manifest, headers=ua_headers, timeout=timeout)
        latest = str(data.get("version") or data.get("tag_name") or current_version).strip().lstrip("vV")
        changelog = str(data.get("changelog") or data.get("notes") or "").strip()
        dl_url = str(data.get("download_url") or "").strip()
        sha256 = str(data.get("sha256") or "").strip().lower()
        rel_url = str(data.get("release_url") or "").strip()
        return UpdateInfo(
            current_version=current_version,
            latest_version=latest,
            has_update=is_newer_version(latest, current_version),
            changelog=changelog,
            download_url=dl_url,
            sha256=sha256,
            release_url=rel_url,
            source="manifest",
        )

    if eff_repo:
        api_url = f"https://api.github.com/repos/{eff_repo.strip('/')}/releases/latest"
        gh_headers = {
            **ua_headers,
            "Accept": "application/vnd.github+json",
        }
        data = _http_get_json(api_url, headers=gh_headers, timeout=timeout)
        latest = str(data.get("tag_name") or data.get("name") or current_version).strip().lstrip("vV")
        changelog = str(data.get("body") or "").strip()
        rel_url = str(data.get("html_url") or "").strip()

        dl_url = ""
        sha256 = ""
        assets = data.get("assets") or []
        if isinstance(assets, list):
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name") or "").lower()
                burl = str(asset.get("browser_download_url") or "").strip()
                if name.endswith(".zip") and burl:
                    dl_url = burl
                    digest = str(asset.get("digest") or "").strip().lower()
                    if digest.startswith("sha256:"):
                        sha256 = digest.split(":", 1)[1].strip()
                    elif len(digest) == 64:
                        sha256 = digest
                    break
        if not dl_url:
            dl_url = str(data.get("zipball_url") or "").strip()

        return UpdateInfo(
            current_version=current_version,
            latest_version=latest,
            has_update=is_newer_version(latest, current_version),
            changelog=changelog,
            download_url=dl_url,
            sha256=sha256,
            release_url=rel_url,
            source="github",
        )

    return UpdateInfo(
        current_version=current_version,
        latest_version=current_version,
        has_update=False,
        changelog="",
        download_url="",
        sha256="",
        release_url="",
        source="unconfigured",
    )


def _locate_extracted_payload(extract_dir: str) -> tuple[str, str | None]:
    """Locate (new_pkg_dir, new_root_dir_or_None) inside an extracted update archive."""
    direct_pkg = os.path.join(extract_dir, "novashade")
    if os.path.isfile(os.path.join(direct_pkg, "__init__.py")):
        return direct_pkg, extract_dir

    if (
        os.path.isfile(os.path.join(extract_dir, "__init__.py"))
        and os.path.isfile(os.path.join(extract_dir, "main_window.py"))
    ):
        return extract_dir, None

    entries = [
        os.path.join(extract_dir, name)
        for name in os.listdir(extract_dir)
        if os.path.isdir(os.path.join(extract_dir, name)) and not name.startswith("__MACOSX")
    ]
    if len(entries) == 1:
        sub = entries[0]
        sub_pkg = os.path.join(sub, "novashade")
        if os.path.isfile(os.path.join(sub_pkg, "__init__.py")):
            return sub_pkg, sub
        if (
            os.path.isfile(os.path.join(sub, "__init__.py"))
            and os.path.isfile(os.path.join(sub, "main_window.py"))
        ):
            return sub, None

    raise ValueError("Update archive does not contain a valid 'novashade' package directory.")


def _safe_extract_zip(zip_path: str, extract_dir: str) -> None:
    """Extract zip safely after rejecting Zip Slip path-traversal or absolute entries."""
    base_real = os.path.realpath(extract_dir)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            name = member.filename
            if not name:
                continue
            norm = name.replace("\\", "/")
            if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
                raise ValueError(f"Unsafe absolute path in archive: {name}")
            parts = [p for p in norm.split("/") if p not in ("", ".")]
            if ".." in parts:
                raise ValueError(f"Unsafe path traversal in archive: {name}")
            target = os.path.realpath(os.path.join(base_real, *parts))
            if target != base_real and not target.startswith(base_real + os.sep):
                raise ValueError(f"Archive member escapes extraction folder: {name}")

        for member in zf.infolist():
            name = member.filename
            if not name:
                continue
            norm = name.replace("\\", "/")
            parts = [p for p in norm.split("/") if p not in ("", ".")]
            target = os.path.join(base_real, *parts)
            if member.is_dir():
                os.makedirs(target, exist_ok=True)
            else:
                parent = os.path.dirname(target)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with zf.open(member, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def _remove_pycache_dirs(pkg_dir: str) -> None:
    for root_dir, dirs, _ in os.walk(pkg_dir):
        if "__pycache__" in dirs:
            cache_path = os.path.join(root_dir, "__pycache__")
            shutil.rmtree(cache_path, ignore_errors=True)
            dirs.remove("__pycache__")


def download_and_install_update(
    info: UpdateInfo,
    install_root: str | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    timeout: float = 45.0,
) -> tuple[bool, str]:
    """Download, verify SHA-256, validate zip, backup current install, and install update with rollback."""
    def _report(pct: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(pct, msg)

    if not _is_allowed_url(info.download_url):
        return False, "Invalid or unsafe download URL. Please check the GitHub Releases page."

    root = os.path.abspath(install_root or get_install_root())
    writable, write_err = can_write_install_dir(root)
    if not writable:
        return False, write_err

    target_pkg = os.path.join(root, "novashade")
    tmp_dir = tempfile.mkdtemp(prefix="stormshade_update_")
    zip_path = os.path.join(tmp_dir, "update.zip")
    extract_dir = os.path.join(tmp_dir, "extracted")
    backup_pkg = os.path.join(tmp_dir, "backup_novashade")

    try:
        _report(5, f"Downloading StormShade v{info.latest_version}...")
        req = urllib.request.Request(
            info.download_url,
            headers={"User-Agent": f"StormShade/{info.current_version}"},
        )
        hasher = hashlib.sha256()
        downloaded = 0
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(zip_path, "wb") as fh:
            total_hdr = resp.headers.get("Content-Length")
            total_bytes = int(total_hdr) if (total_hdr and total_hdr.isdigit()) else 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
                if total_bytes > 0:
                    pct = 5 + int(min(60, (downloaded * 60) / total_bytes))
                    _report(pct, f"Downloading... ({downloaded // 1024} / {total_bytes // 1024} KB)")
                else:
                    _report(35, f"Downloading... ({downloaded // 1024} KB)")

        if info.sha256:
            _report(68, "Verifying SHA-256 checksum...")
            actual_sha = hasher.hexdigest().lower()
            expected_sha = info.sha256.strip().lower()
            if actual_sha != expected_sha:
                return (
                    False,
                    f"SHA-256 checksum mismatch!\nExpected: {expected_sha}\nActual:   {actual_sha}",
                )

        _report(75, "Extracting and validating archive...")
        os.makedirs(extract_dir, exist_ok=True)
        _safe_extract_zip(zip_path, extract_dir)
        new_pkg_dir, new_root_dir = _locate_extracted_payload(extract_dir)

        _report(84, "Creating rollback backup...")
        has_backup = os.path.isdir(target_pkg)
        if has_backup:
            shutil.copytree(
                target_pkg,
                backup_pkg,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

        _report(92, "Installing updated files...")
        try:
            if os.path.isdir(target_pkg):
                _remove_pycache_dirs(target_pkg)
            shutil.copytree(
                new_pkg_dir,
                target_pkg,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            if new_root_dir is not None:
                for fname in _OPTIONAL_ROOT_FILES:
                    src_f = os.path.join(new_root_dir, fname)
                    if os.path.isfile(src_f):
                        shutil.copy2(src_f, os.path.join(root, fname))
        except Exception as install_exc:
            if has_backup and os.path.isdir(backup_pkg):
                try:
                    shutil.rmtree(target_pkg, ignore_errors=True)
                    shutil.copytree(backup_pkg, target_pkg, dirs_exist_ok=True)
                except Exception:
                    pass
            return False, f"Failed while installing files (rolled back): {install_exc}"

        _report(100, f"Updated to StormShade v{info.latest_version}!")
        return True, f"Updated StormShade to v{info.latest_version}"

    except urllib.error.HTTPError as exc:
        return False, f"Download failed (HTTP {exc.code}): {exc.reason}"
    except urllib.error.URLError as exc:
        return False, f"Network error while downloading update: {exc.reason}"
    except zipfile.BadZipFile:
        return False, "Downloaded file is not a valid ZIP archive."
    except Exception as exc:
        return False, str(exc)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class CheckUpdateWorker(QtCore.QThread):
    """Background worker querying the latest StormShade release info."""

    checked = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, current_version: str, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._current_version = current_version

    def run(self) -> None:
        try:
            info = check_for_updates(self._current_version)
            self.checked.emit(info)
        except urllib.error.HTTPError as exc:
            self.failed.emit(f"HTTP {exc.code}: {exc.reason}")
        except urllib.error.URLError as exc:
            self.failed.emit(f"Network error: {exc.reason}")
        except Exception as exc:
            self.failed.emit(str(exc))


class InstallUpdateWorker(QtCore.QThread):
    """Background worker downloading and installing an update archive."""

    progress = QtCore.Signal(int, str)
    finished_install = QtCore.Signal(bool, str)

    def __init__(self, info: UpdateInfo, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._info = info

    def run(self) -> None:
        ok, msg = download_and_install_update(
            self._info,
            progress_cb=lambda pct, text: self.progress.emit(pct, text),
        )
        self.finished_install.emit(ok, msg)


class UpdateDialog(QtWidgets.QDialog):
    """StormShade online update dialog."""

    def __init__(
        self,
        current_version: str,
        history: Any = None,
        initial_info: UpdateInfo | None = None,
        on_updated: Callable[[], None] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("StormShade Updates")
        self.setMinimumWidth(470)
        self.setStyleSheet(theme.APP_QSS)

        self._current_version = current_version
        self._history = history
        self._info: UpdateInfo | None = initial_info
        self._on_updated = on_updated
        self._check_worker: CheckUpdateWorker | None = None
        self._install_worker: InstallUpdateWorker | None = None

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 12)
        root.setSpacing(10)

        self._lbl_title = QtWidgets.QLabel(f"StormShade  —  Installed Version {current_version}")
        self._lbl_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #FFFFFF;")
        root.addWidget(self._lbl_title)

        self._lbl_status = QtWidgets.QLabel("Checking for updates...")
        self._lbl_status.setWordWrap(True)
        self._lbl_status.setStyleSheet("color: #E0E0E0; font-size: 12.5px;")
        root.addWidget(self._lbl_status)

        self._progress = QtWidgets.QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setFixedHeight(14)
        root.addWidget(self._progress)

        lbl_notes = QtWidgets.QLabel("Release Notes:")
        lbl_notes.setStyleSheet("color: #CFCFCF; font-weight: 600; font-size: 12px;")
        root.addWidget(lbl_notes)

        self._txt_changelog = QtWidgets.QPlainTextEdit()
        self._txt_changelog.setReadOnly(True)
        self._txt_changelog.setMinimumHeight(145)
        self._txt_changelog.setStyleSheet(
            "QPlainTextEdit { background-color: #2E2E2E; color: #EAEAEA; border: 1px solid #606060; "
            "border-radius: 4px; padding: 6px; font-size: 12px; }"
        )
        root.addWidget(self._txt_changelog, 1)

        self._chk_auto = QtWidgets.QCheckBox("Check automatically on startup (once per day)")
        auto_enabled = True
        if self._history is not None and hasattr(self._history, "get_ui_pref"):
            auto_enabled = bool(self._history.get_ui_pref("auto_check_updates", True))
        self._chk_auto.setChecked(auto_enabled)
        self._chk_auto.toggled.connect(self._on_auto_toggled)
        root.addWidget(self._chk_auto)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(8)

        self._btn_check = QtWidgets.QPushButton("Check Again")
        self._btn_check.clicked.connect(self.start_check)
        btn_row.addWidget(self._btn_check)

        btn_row.addStretch(1)

        self._btn_update = QtWidgets.QPushButton("Update Now")
        self._btn_update.setEnabled(False)
        self._btn_update.setStyleSheet(
            "QPushButton { background-color: #2A78B8; color: #FFFFFF; border: 1px solid #4EA3E8; "
            "border-radius: 4px; padding: 5px 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: #3688CC; }"
            "QPushButton:disabled { background-color: #464646; color: #8A8A8A; border-color: #555555; }"
        )
        self._btn_update.clicked.connect(self._start_install)
        btn_row.addWidget(self._btn_update)

        self._btn_close = QtWidgets.QPushButton("Close")
        self._btn_close.clicked.connect(self.close)
        btn_row.addWidget(self._btn_close)

        root.addLayout(btn_row)

        if initial_info is not None:
            self._apply_info(initial_info)
        else:
            self.start_check()

    def _on_auto_toggled(self, checked: bool) -> None:
        if self._history is not None and hasattr(self._history, "set_ui_pref"):
            self._history.set_ui_pref("auto_check_updates", bool(checked))

    def _set_busy(self, busy: bool, indeterminate: bool = True) -> None:
        self._btn_check.setEnabled(not busy)
        self._btn_update.setEnabled(
            (not busy) and bool(self._info and self._info.has_update and _is_allowed_url(self._info.download_url))
        )
        if busy:
            self._progress.setVisible(True)
            if indeterminate:
                self._progress.setRange(0, 0)
            else:
                self._progress.setRange(0, 100)
        else:
            self._progress.setVisible(False)

    def start_check(self) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        if self._install_worker is not None and self._install_worker.isRunning():
            return
        self._lbl_status.setText("Checking for updates...")
        self._lbl_status.setStyleSheet("color: #E0E0E0; font-size: 12.5px;")
        self._set_busy(True, indeterminate=True)

        worker = CheckUpdateWorker(self._current_version, self)
        worker.checked.connect(self._on_checked)
        worker.failed.connect(self._on_check_failed)
        worker.finished.connect(worker.deleteLater)
        self._check_worker = worker
        worker.start()

    def _on_checked(self, info: UpdateInfo) -> None:
        self._check_worker = None
        self._apply_info(info)

    def _on_check_failed(self, err: str) -> None:
        self._check_worker = None
        self._set_busy(False)
        self._lbl_status.setText(f"Could not check for updates: {err}")
        self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_RED}; font-size: 12.5px;")
        self._txt_changelog.setPlainText(
            "Unable to reach the GitHub Releases update server.\n"
            "Please check your internet connection and try 'Check Again'."
        )

    def _apply_info(self, info: UpdateInfo) -> None:
        self._info = info
        self._set_busy(False)

        if info.source == "unconfigured":
            self._lbl_status.setText("Online update source is not configured yet.")
            self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_AMBER}; font-size: 12.5px;")
            self._txt_changelog.setPlainText(
                "To enable 1-click online updates:\n"
                "1) Set GITHUB_REPO = 'YourName/StormShade' or MANIFEST_URL in novashade/updater.py\n"
                "   (or create update_config.json next to install_to_maya.py).\n"
                "2) Publish a GitHub Release with StormShade.zip or host version.json."
            )
            self._btn_update.setEnabled(False)
            return

        notes = info.changelog or "No release notes provided."
        self._txt_changelog.setPlainText(notes)

        if info.has_update:
            if _is_allowed_url(info.download_url):
                self._lbl_status.setText(
                    f"New version available: v{info.latest_version} (current: v{info.current_version}). "
                    "Click 'Update Now' to install and hot-reload."
                )
                self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_GREEN}; font-weight: 600; font-size: 12.5px;")
                self._btn_update.setEnabled(True)
            else:
                self._lbl_status.setText(
                    f"New version available: v{info.latest_version} (current: v{info.current_version}), "
                    "but no downloadable ZIP asset was found on GitHub Releases."
                )
                self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_BLUE}; font-weight: 600; font-size: 12.5px;")
                self._btn_update.setEnabled(False)
        else:
            self._lbl_status.setText(f"You are on the latest version (v{info.current_version}).")
            self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_GREEN}; font-size: 12.5px;")
            self._btn_update.setEnabled(False)

    def _start_install(self) -> None:
        if self._info is None or not self._info.has_update or not _is_allowed_url(self._info.download_url):
            return
        if self._install_worker is not None and self._install_worker.isRunning():
            return

        self._set_busy(True, indeterminate=False)
        self._progress.setValue(0)
        self._lbl_status.setText(f"Preparing update to v{self._info.latest_version}...")
        self._lbl_status.setStyleSheet("color: #E0E0E0; font-size: 12.5px;")

        worker = InstallUpdateWorker(self._info, self)
        worker.progress.connect(self._on_install_progress)
        worker.finished_install.connect(self._on_install_finished)
        worker.finished.connect(worker.deleteLater)
        self._install_worker = worker
        worker.start()

    def _on_install_progress(self, pct: int, msg: str) -> None:
        self._progress.setValue(max(0, min(100, int(pct))))
        self._lbl_status.setText(msg)

    def _on_install_finished(self, ok: bool, msg: str) -> None:
        self._install_worker = None
        self._set_busy(False)
        if not ok:
            self._lbl_status.setText(f"Update failed: {msg}")
            self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_RED}; font-size: 12.5px;")
            return

        self._lbl_status.setText(f"{msg} — Reloading StormShade...")
        self._lbl_status.setStyleSheet(f"color: {theme.ACCENT_GREEN}; font-weight: 600; font-size: 12.5px;")
        self._btn_update.setEnabled(False)
        cb = self._on_updated
        self.close()
        if cb is not None:
            QtCore.QTimer.singleShot(0, cb)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        for w in (self._check_worker, self._install_worker):
            if w is not None and shiboken.isValid(w) and w.isRunning():
                try:
                    w.blockSignals(True)
                    w.quit()
                    w.wait(2000)
                except Exception:
                    pass
        self._check_worker = None
        self._install_worker = None
        super().closeEvent(event)
