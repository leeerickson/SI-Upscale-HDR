"""
SI Upscale HDR - update checks and installers.

* App updates come from GitHub Releases of APP_REPO.  A release is expected
  to carry the Windows .exe as an asset (tag like v1.2.0).  An optional
  "<exe name>.sha256" or "checksums.sha256" asset is used to verify it.
* FFmpeg updates come from the FFmpeg-Builds project's rolling "latest"
  release (static win64 GPL builds with NVENC, libplacebo, zimg, x265),
  verified against its checksums.sha256, and installed into the app's own
  folder under %LOCALAPPDATA% - never over a system / other app's FFmpeg.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

APP_REPO = "leeerickson/SI-Upscale-HDR"
FFMPEG_REPO = "FFmpeg-Builds/FFmpeg-Builds"
USER_AGENT = "SI-Upscale-HDR-Updater"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "StreamingIdiot", "SI Upscale HDR")
    os.makedirs(d, exist_ok=True)
    return d


def managed_ffmpeg_dir() -> str:
    return os.path.join(data_dir(), "ffmpeg")


def managed_ffmpeg() -> str | None:
    p = os.path.join(managed_ffmpeg_dir(), "bin", "ffmpeg.exe")
    return p if os.path.isfile(p) else None


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def _req(url: str, accept: str = "application/vnd.github+json"):
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})


def http_json(url: str, timeout: float = 15):
    with urllib.request.urlopen(_req(url), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def http_text(url: str, timeout: float = 15) -> str:
    with urllib.request.urlopen(_req(url, "*/*"), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


class Cancelled(Exception):
    pass


def download(url: str, dest: str, progress=None, cancelled=lambda: False, expected_size: int = 0) -> str:
    """Stream url -> dest (via dest.part).  progress(done, total)."""
    part = dest + ".part"
    try:
        return _download(url, dest, part, progress, cancelled, expected_size)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def _download(url, dest, part, progress, cancelled, expected_size):
    with urllib.request.urlopen(_req(url, "application/octet-stream"), timeout=30) as r:
        total = int(r.headers.get("Content-Length") or expected_size or 0)
        done = 0
        with open(part, "wb") as fh:
            while True:
                if cancelled():
                    raise Cancelled()
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if total and done != total:
        raise IOError(f"Download incomplete ({done} of {total} bytes)")
    os.replace(part, dest)
    return dest


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def expected_sha(checksums_text: str, filename: str) -> str | None:
    lines = [l.strip() for l in checksums_text.splitlines() if l.strip()]
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0])                 and parts[1].strip().lstrip("*") == filename:
            return parts[0].lower()
    if len(lines) == 1 and re.fullmatch(r"[0-9a-fA-F]{64}", lines[0].split()[0]) and len(lines[0].split()) == 1:
        return lines[0].lower()  # single-hash .sha256 file
    return None


# --------------------------------------------------------------------------
# Versions
# --------------------------------------------------------------------------
def parse_semver(s: str) -> tuple:
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", s or "")
    return tuple(int(x or 0) for x in m.groups()) if m else (0, 0, 0)


def _iso(s: str) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(s[:10], "%Y-%m-%d")
    except Exception:
        return None


def ffmpeg_build_info(version: str) -> dict:
    """Pull a release number and build date out of an ffmpeg -version string.
    Handles 'N-114438-g...-20240326', 'n9.1-12-g...-20261201', '7.1.1-full_build-www.gyan.dev',
    '2024-03-25-git-...-full_build'."""
    info = {"release": None, "date": None, "nightly": False}
    v = version or ""
    m = re.match(r"^n?(\d+)\.(\d+)", v)
    if m:
        info["release"] = (int(m.group(1)), int(m.group(2)))
    if v.startswith("N-") or "-git-" in v:
        info["nightly"] = True
    m = re.search(r"(20\d{2})(\d{2})(\d{2})(?!\d)", v)
    if m:
        try:
            info["date"] = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = re.match(r"^(20\d{2})-(\d{2})-(\d{2})", v)
    if m and not info["date"]:
        info["date"] = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return info


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------
def check_app(current_version: str, repo: str = APP_REPO) -> dict:
    out = {"kind": "app", "current": current_version, "newer": False, "error": "", "latest": "",
           "notes": "", "html_url": f"https://github.com/{repo}/releases", "asset_url": "", "asset_name": "",
           "size": 0, "sha_url": "", "published": ""}
    try:
        rel = http_json(f"https://api.github.com/repos/{repo}/releases/latest")
    except urllib.error.HTTPError as e:
        out["error"] = "No releases published yet." if e.code == 404 else f"GitHub said HTTP {e.code}"
        return out
    except Exception as e:  # noqa: BLE001
        out["error"] = f"Couldn't reach GitHub ({e.__class__.__name__})"
        return out
    out["latest"] = rel.get("tag_name", "")
    out["notes"] = rel.get("body") or ""
    out["html_url"] = rel.get("html_url") or out["html_url"]
    out["published"] = (rel.get("published_at") or "")[:10]
    assets = rel.get("assets", [])
    if sys.platform == "darwin":   # the Mac app: the disk image for this Mac's chip
        import platform
        arch = "apple-silicon" if platform.machine() == "arm64" else "intel"
        exe = next((a for a in assets if a["name"].lower().endswith(f"-mac-{arch}.dmg")), None)
    else:
        exe = next((a for a in assets if a["name"].lower().endswith(".exe")), None)
    if exe:
        out["asset_url"] = exe["browser_download_url"]
        out["asset_name"] = exe["name"]
        out["size"] = exe.get("size", 0)
        sha = (next((a for a in assets if a["name"].lower() == exe["name"].lower() + ".sha256"), None)
               or next((a for a in assets if a["name"].lower() == "checksums.sha256"), None))
        if sha:
            out["sha_url"] = sha["browser_download_url"]
    out["newer"] = parse_semver(out["latest"]) > parse_semver(current_version)
    return out


def check_ffmpeg(installed_version: str, channel: str = "Stable") -> dict:
    """channel: 'Stable' (newest nX.Y release build) or 'Nightly' (master)."""
    out = {"kind": "ffmpeg", "current": installed_version or "not installed", "channel": channel,
           "newer": False, "error": "", "latest": "", "published": "", "asset_url": "", "asset_name": "",
           "size": 0, "sha_url": "", "html_url": f"https://github.com/{FFMPEG_REPO}/releases/latest", "reason": ""}
    if sys.platform == "darwin":
        out["error"] = "FFmpeg is built into the Mac app and updates with it."
        return out
    try:
        rel = http_json(f"https://api.github.com/repos/{FFMPEG_REPO}/releases/latest")
    except Exception as e:  # noqa: BLE001
        out["error"] = f"Couldn't reach GitHub ({e.__class__.__name__})"
        return out
    assets = rel.get("assets", [])
    pub = _iso(rel.get("published_at", ""))
    out["published"] = pub.strftime("%Y-%m-%d") if pub else ""
    sha = next((a for a in assets if a["name"] == "checksums.sha256"), None)
    out["sha_url"] = sha["browser_download_url"] if sha else ""
    if channel == "Nightly":
        a = next((a for a in assets if a["name"] == "ffmpeg-master-latest-win64-gpl.zip"), None)
        rel_ver = None
        out["latest"] = f"Nightly (master) built {out['published']}"
    else:
        best, rel_ver = None, None
        for a in assets:
            m = re.fullmatch(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-[\d.]+\.zip", a["name"])
            if m and (rel_ver is None or (int(m.group(1)), int(m.group(2))) > rel_ver):
                best, rel_ver = a, (int(m.group(1)), int(m.group(2)))
        a = best
        out["latest"] = f"FFmpeg {rel_ver[0]}.{rel_ver[1]} (built {out['published']})" if rel_ver else ""
    if not a:
        out["error"] = "No Windows build found in the latest release."
        return out
    out["asset_url"], out["asset_name"], out["size"] = a["browser_download_url"], a["name"], a.get("size", 0)

    inst = ffmpeg_build_info(installed_version)
    if not installed_version:
        out["newer"], out["reason"] = True, "FFmpeg isn't installed."
    elif channel == "Stable" and rel_ver:
        if inst["release"] is None:
            out["newer"] = True
            out["reason"] = (f"Your build is a {'nightly' if inst['nightly'] else 'custom'} build"
                             + (f" from {inst['date']:%Y-%m-%d}" if inst["date"] else "")
                             + f"; FFmpeg {rel_ver[0]}.{rel_ver[1]} is the newest stable release.")
        elif inst["release"] < rel_ver:
            out["newer"] = True
            out["reason"] = f"FFmpeg {rel_ver[0]}.{rel_ver[1]} replaces your {inst['release'][0]}.{inst['release'][1]}."
        elif inst["date"] and pub and (pub - inst["date"]).days > 30:
            out["newer"] = True
            out["reason"] = f"Same version, but a newer build with fixes ({out['published']})."
    else:
        if not inst["date"] or (pub and (pub - inst["date"]).days > 7):
            out["newer"] = True
            out["reason"] = (f"Your build is from {inst['date']:%Y-%m-%d}." if inst["date"]
                             else "Your build date is unknown.")
    return out


# --------------------------------------------------------------------------
# Installers
# --------------------------------------------------------------------------
def verify(path: str, sha_url: str, filename: str) -> str:
    """Return '' if verified (or no checksum published), else an error."""
    if not sha_url:
        return ""
    want = expected_sha(http_text(sha_url), filename)
    if not want:
        return f"The published checksums don't list {filename} - not installing it."
    got = sha256_file(path)
    return "" if got == want else "Checksum mismatch - the download was corrupted or tampered with."


def install_ffmpeg_zip(zip_path: str, target_dir: str | None = None) -> str:
    """Extract ffmpeg/ffprobe/ffplay from a build zip into target_dir/bin.
    Swaps folders atomically-ish so a failed extract never breaks the old install."""
    target_dir = target_dir or managed_ffmpeg_dir()
    parent = os.path.dirname(target_dir)
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix="ffmpeg_new_", dir=parent)
    os.makedirs(os.path.join(staging, "bin"))
    wanted = {"ffmpeg.exe", "ffprobe.exe", "ffplay.exe"}
    found = set()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            name = m.filename.replace("\\", "/")
            base = name.rsplit("/", 1)[-1].lower()
            if base in wanted and "/bin/" in "/" + name:
                with z.open(m) as src, open(os.path.join(staging, "bin", base), "wb") as dst:
                    shutil.copyfileobj(src, dst)
                found.add(base)
            elif base in ("license.txt", "license") and name.count("/") <= 1:
                with z.open(m) as src, open(os.path.join(staging, "LICENSE.txt"), "wb") as dst:
                    shutil.copyfileobj(src, dst)
    if not {"ffmpeg.exe", "ffprobe.exe"} <= found:
        shutil.rmtree(staging, ignore_errors=True)
        raise IOError("The archive doesn't contain ffmpeg.exe and ffprobe.exe.")
    exe = os.path.join(staging, "bin", "ffmpeg.exe")
    try:
        r = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True,
                           timeout=20, creationflags=CREATE_NO_WINDOW)
        ok = r.returncode == 0 and "ffmpeg version" in r.stdout
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        shutil.rmtree(staging, ignore_errors=True)
        raise IOError("The new ffmpeg.exe didn't run.")
    old = target_dir + ".old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(target_dir):
        os.replace(target_dir, old)
    os.replace(staging, target_dir)
    shutil.rmtree(old, ignore_errors=True)
    return os.path.join(target_dir, "bin", "ffmpeg.exe")


def can_self_update() -> bool:
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return False
    d = os.path.dirname(sys.executable)
    try:
        probe = os.path.join(d, ".si_write_test")
        with open(probe, "w") as fh:
            fh.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def stage_app_update(new_exe: str) -> None:
    """Write and start a tiny helper that waits for this process to exit,
    swaps the EXE (keeping a .bak), and relaunches.  Caller must then quit."""
    cur = sys.executable
    pid = os.getpid()
    bat = os.path.join(tempfile.gettempdir(), f"si_upscale_update_{pid}.cmd")
    with open(bat, "w", encoding="utf-8") as fh:
        fh.write(f"""@echo off
setlocal
set /a tries=0
:wait
tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul
if not errorlevel 1 (
  set /a tries+=1
  if %tries% gtr 60 goto fail
  timeout /t 1 /nobreak >nul
  goto wait
)
copy /y "{cur}" "{cur}.bak" >nul
move /y "{new_exe}" "{cur}" >nul || goto fail
start "" "{cur}"
del "{cur}.bak" >nul 2>&1
(goto) 2>nul & del "%~f0"
:fail
start "" "{cur}"
""")
    subprocess.Popen(["cmd.exe", "/c", bat], creationflags=CREATE_NO_WINDOW | 0x00000008,  # DETACHED_PROCESS
                     close_fds=True)
