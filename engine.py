"""
SI Upscale HDR - processing engine.

Everything that talks to FFmpeg lives here: finding the binaries, probing
files, analysing .cube LUTs and building the encode command.  The pipeline is
an evolution of "19_SDR to HDR for YouTube_NVIDIA_Encode V3.bat" and
"27_HQ_SDR to HDR for YouTube_NVIDIA_Encode V4.bat":

    decode -> (fps) -> tag colour -> denoise -> scale to target in 16-bit RGB
           -> sharpen (CAS) -> 3D LUT (tetrahedral) -> pad/crop
           -> RGB->YUV 4:2:0 10-bit with the right matrix -> encode
           -> hevc_metadata / av1_metadata VUI flags (HDR10 for YouTube)
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, asdict

VIDEO_EXTS = {
    ".mp4", ".mov", ".mkv", ".avi", ".m4v", ".mts", ".m2ts", ".ts", ".mxf",
    ".webm", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".dv", ".vob",
}

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
IS_MAC = sys.platform == "darwin"
EXE = ".exe" if sys.platform == "win32" else ""


# --------------------------------------------------------------------------
# Paths / binaries
# --------------------------------------------------------------------------
def app_dir() -> str:
    """Folder the EXE (or script) lives in."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def bundle_dir() -> str:
    """Folder bundled data files are unpacked into (PyInstaller _MEIPASS)."""
    return getattr(sys, "_MEIPASS", app_dir())


def find_ffmpeg(preferred: str | None = None) -> tuple[str | None, str | None]:
    """Return (ffmpeg, ffprobe).  Order: user setting, managed copy (Windows), inside the Mac app,
    next to EXE, PATH."""
    cands = []
    if preferred:
        cands.append(preferred)
    if IS_MAC:
        # the Mac app carries its own FFmpeg (SI Upscale HDR.app/Contents/Frameworks or Resources)
        contents = os.path.dirname(os.path.dirname(sys.executable))
        cands += [os.path.join(bundle_dir(), "ffmpeg"), os.path.join(contents, "Resources", "ffmpeg")]
        cands += ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]   # PATH is minimal for apps started from Finder
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        cands.append(os.path.join(base, "StreamingIdiot", "SI Upscale HDR", "ffmpeg", "bin", "ffmpeg.exe"))
    cands += [
        os.path.join(app_dir(), "ffmpeg" + EXE),
        os.path.join(app_dir(), "bin", "ffmpeg" + EXE),
        shutil.which("ffmpeg"),
    ]
    if not IS_MAC:
        cands.append(r"C:\ffmpeg\bin\ffmpeg.exe")
    for c in cands:
        if c and os.path.isfile(c):
            probe = os.path.join(os.path.dirname(c), "ffprobe" + EXE)
            if not os.path.isfile(probe):
                probe = shutil.which("ffprobe")
            return c, probe
    return None, None


def run_quiet(args: list[str], timeout: float = 30, cwd: str | None = None):
    return subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, cwd=cwd,
        creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace",
    )


@dataclass
class Capabilities:
    version: str = "unknown"
    nvenc_hevc: bool = False
    nvenc_av1: bool = False
    vt_hevc: bool = False        # Apple VideoToolbox HEVC Main10 (Mac hardware encoder)
    x265: bool = False
    libplacebo: bool = False
    gpu_name: str = ""


def detect_capabilities(ffmpeg: str) -> Capabilities:
    cap = Capabilities()
    try:
        out = run_quiet([ffmpeg, "-hide_banner", "-version"]).stdout
        m = re.search(r"ffmpeg version (\S+)", out)
        if m:
            cap.version = m.group(1)
        enc = run_quiet([ffmpeg, "-hide_banner", "-encoders"]).stdout
        cap.x265 = "libx265" in enc

        def works(extra_in, vf, codec):
            args = [ffmpeg, "-hide_banner", "-v", "error", *extra_in,
                    "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=0.2:r=25"]
            if vf:
                args += ["-vf", vf]
            args += ["-c:v", codec, "-f", "null", "-"]
            try:
                return run_quiet(args, timeout=40).returncode == 0
            except Exception:
                return False

        if "hevc_nvenc" in enc:
            cap.nvenc_hevc = works([], "format=p010le", "hevc_nvenc")
        if "av1_nvenc" in enc:
            cap.nvenc_av1 = works([], "format=p010le", "av1_nvenc")
        if "hevc_videotoolbox" in enc:
            cap.vt_hevc = works([], "format=p010le", "hevc_videotoolbox")
        cap.libplacebo = works(
            ["-init_hw_device", "vulkan"],
            "libplacebo=w=1920:h=1080:upscaler=ewa_lanczossharp:format=gbrp16le",
            "rawvideo")
    except Exception:
        pass
    try:
        smi = run_quiet(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], 5)
        if smi.returncode == 0:
            cap.gpu_name = smi.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return cap


# --------------------------------------------------------------------------
# Probing
# --------------------------------------------------------------------------
@dataclass
class MediaInfo:
    path: str
    width: int = 0
    height: int = 0
    fps: float = 0.0
    duration: float = 0.0
    vcodec: str = ""
    pix_fmt: str = ""
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    color_range: str = ""
    has_audio: bool = False
    acodec: str = ""
    channels: int = 0
    error: str = ""

    @property
    def is_hdr(self) -> bool:
        return self.color_transfer in ("smpte2084", "arib-std-b67")

    @property
    def res_label(self) -> str:
        return f"{self.width}x{self.height}" if self.width else "?"


def _rate(s: str) -> float:
    try:
        if "/" in s:
            a, b = s.split("/")
            return float(a) / float(b) if float(b) else 0.0
        return float(s)
    except Exception:
        return 0.0


def probe(ffprobe: str, path: str) -> MediaInfo:
    info = MediaInfo(path=path)
    try:
        r = run_quiet([ffprobe, "-v", "error", "-show_entries",
                       "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,channels,"
                       "pix_fmt,color_space,color_transfer,color_primaries,color_range:format=duration",
                       "-of", "json", path], timeout=30)
        data = json.loads(r.stdout or "{}")
        for s in data.get("streams", []):
            if s.get("codec_type") == "video" and not info.width:
                info.width = int(s.get("width") or 0)
                info.height = int(s.get("height") or 0)
                info.fps = _rate(s.get("avg_frame_rate", "0")) or _rate(s.get("r_frame_rate", "0"))
                info.vcodec = s.get("codec_name", "")
                info.pix_fmt = s.get("pix_fmt", "")
                info.color_space = s.get("color_space", "")
                info.color_transfer = s.get("color_transfer", "")
                info.color_primaries = s.get("color_primaries", "")
                info.color_range = s.get("color_range", "")
            elif s.get("codec_type") == "audio" and not info.has_audio:
                info.has_audio = True
                info.acodec = s.get("codec_name", "")
                info.channels = int(s.get("channels") or 0)
        info.duration = float(data.get("format", {}).get("duration") or 0)
        if not info.width:
            info.error = "No video stream"
    except Exception as e:  # noqa: BLE001
        info.error = str(e)
    return info


def scan_folder(folder: str, recursive: bool, exclude_dir: str | None = None) -> list[str]:
    found = []
    excl = os.path.normcase(os.path.abspath(exclude_dir)) if exclude_dir else None
    if recursive:
        for root, dirs, files in os.walk(folder):
            if excl:
                dirs[:] = [d for d in dirs
                           if os.path.normcase(os.path.abspath(os.path.join(root, d))) != excl]
            for f in files:
                if os.path.splitext(f)[1].lower() in VIDEO_EXTS:
                    found.append(os.path.join(root, f))
    else:
        for f in os.listdir(folder):
            p = os.path.join(folder, f)
            if os.path.isfile(p) and os.path.splitext(f)[1].lower() in VIDEO_EXTS:
                found.append(p)
    # Never re-feed our own outputs
    found = [f for f in found if "_HDR10_" not in os.path.basename(f)
             and "_SI4K" not in os.path.basename(f)]
    return sorted(found, key=lambda s: s.lower())


# --------------------------------------------------------------------------
# LUTs
# --------------------------------------------------------------------------
FRIENDLY_LUTS = {
    "sdr_to_hdr10.cube": ("Advanced", "Balanced all-rounder. The V3 batch default."),
    "sdr_to_hdr10_arri_look.cube": ("ARRI Look", "Soft film roll-off, warm skin, gentle highlights."),
    "sdr_to_hdr10_blockbuster.cube": ("Blockbuster", "Punchy contrast and bright speculars."),
    "sdr_to_hdr10_refined_natural.cube": ("Refined Natural", "True-to-source colour, restrained highlights."),
    "sdr_to_hdr10_ultra_clean.cube": ("Ultra Clean", "Neutral, crisp, low saturation boost."),
    "sdr-to_hdr.cube": ("NBCU Broadcast", "Broadcast reference 709 -> PQ (scene-referred, 203-nit white)."),
}


@dataclass
class LutInfo:
    path: str
    name: str
    blurb: str = ""
    size: int = 0
    title: str = ""
    curve: list = field(default_factory=list)  # [(input 0..1, out nits)]
    error: str = ""

    @property
    def peak_nits(self) -> float:
        return self.curve[-1][1] if self.curve else 0.0

    def nits_at(self, x: float) -> float:
        if not self.curve:
            return 0.0
        n = len(self.curve) - 1
        f = max(0.0, min(1.0, x)) * n
        i = min(int(f), n - 1)
        t = f - i
        return self.curve[i][1] * (1 - t) + self.curve[i + 1][1] * t


def pq_to_nits(e: float) -> float:
    """SMPTE ST 2084 EOTF."""
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    e = max(0.0, min(1.0, e))
    p = e ** (1 / m2)
    return 10000.0 * (max(p - c1, 0.0) / (c2 - c3 * p)) ** (1 / m1)


def nits_to_pq(n: float) -> float:
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    y = max(0.0, n) / 10000.0
    yp = y ** m1
    return ((c1 + c2 * yp) / (1 + c3 * yp)) ** m2


_LUT_CACHE: dict[str, LutInfo] = {}


def load_lut(path: str) -> LutInfo:
    key = os.path.normcase(os.path.abspath(path))
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    cached = _LUT_CACHE.get(key)
    if cached and getattr(cached, "_mtime", None) == mtime:
        return cached
    base = os.path.basename(path).lower()
    name, blurb = FRIENDLY_LUTS.get(base, (os.path.splitext(os.path.basename(path))[0], "Custom LUT"))
    info = LutInfo(path=path, name=name, blurb=blurb)
    try:
        rows = []
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s[0] == "#":
                    continue
                c = s[0]
                if c.isdigit() or c in "-.":
                    parts = s.split()
                    if len(parts) >= 3:
                        rows.append(parts)
                    continue
                up = s.upper()
                if up.startswith("LUT_3D_SIZE"):
                    info.size = int(s.split()[1])
                elif up.startswith("TITLE"):
                    info.title = s[5:].strip().strip('"')
                elif up.startswith("LUT_1D_SIZE"):
                    info.error = "1D LUTs are not supported"
        n = info.size
        if not info.error:
            if not n or len(rows) < n ** 3:
                info.error = "Not a valid 3D .cube"
            else:
                for i in range(n):
                    r = rows[i + i * n + i * n * n]
                    g = float(r[1])  # neutral axis -> use green (closest to luma)
                    lum = 0.2627 * float(r[0]) + 0.6780 * g + 0.0593 * float(r[2])
                    info.curve.append((i / (n - 1), pq_to_nits(lum)))
    except Exception as e:  # noqa: BLE001
        info.error = str(e)
    info._mtime = mtime  # type: ignore[attr-defined]
    _LUT_CACHE[key] = info
    return info


def find_luts(extra_paths: list[str]) -> list[LutInfo]:
    dirs = [os.path.join(bundle_dir(), "luts"), os.path.join(app_dir(), "luts")]
    seen, out = set(), []
    order = [k for k in FRIENDLY_LUTS]
    files = []
    for d in dirs:
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().endswith(".cube"):
                    files.append(os.path.join(d, f))
    files.sort(key=lambda p: (order.index(os.path.basename(p).lower())
                              if os.path.basename(p).lower() in order else 99,
                              os.path.basename(p).lower()))
    files += [p for p in extra_paths if os.path.isfile(p)]
    for p in files:
        k = os.path.basename(p).lower() if os.path.dirname(p) in dirs else os.path.normcase(p)
        if k in seen:
            continue
        seen.add(k)
        out.append(load_lut(p))
    return out


# --------------------------------------------------------------------------
# Job settings & command builder
# --------------------------------------------------------------------------
RESOLUTIONS = {"4K UHD": (3840, 2160), "1440p": (2560, 1440), "1080p": (1920, 1080), "Source": (0, 0)}
SCALERS = ["Lanczos", "Spline", "GPU EWA"]
ENCODERS = ["Apple HEVC", "x265 CPU"] if IS_MAC else ["NVENC HEVC", "NVENC AV1", "x265 CPU"]
DEFAULT_ENCODER = ENCODERS[0]
FPS_OPTS = ["Source", "30", "60"]
INTERP = ["Motion", "Blend", "Repeat"]            # how new frames are made when the frame rate goes up
FRAMING = ["Fit", "Pad 16:9", "Crop fill"]
LOUDNESS = ["Off", "Normalize", "-14", "-16", "-23"]   # peak normalise, or LUFS targets (YouTube / web / EBU R128)
NORMALIZE_PEAK = -1.0                            # dBFS the loudest sample is moved to by "Normalize"
AUDIO_DENOISE = ["Off", "Light", "Medium", "Strong"]
SURROUND = ["Stereo", "5.1", "5.1 Hall"]
_AFFTDN_NR = {"Light": 8, "Medium": 14, "Strong": 22}

# From "10_SurroundHall.bat" (Lee Erickson): normalise, upmix, compress + lift the fronts,
# enhance dialogue in the centre, double the LFE, and push the rears back with a delay,
# a 3 kHz low-pass and two wideners.
HALL_CHAIN = (
    # dynaudnorm window shortened from the default 31 x 500 ms (15.5 s of look-ahead, which stalls
    # the muxer and progress) to 15 x 250 ms - same smoothing character, ~4 s latency.
    "dynaudnorm=f=250:g=15[norm];[norm]surround=5.1[s_mix];"
    "[s_mix]channelsplit=channel_layout=5.1[FL][FR][FC][LFE][BL][BR];"
    "[FL]compand=attacks=0:points=-80/-80|-45/-45|-27/-21|-15/-15|0/-12|20/-12[FL_comp];"
    "[FR]compand=attacks=0:points=-80/-80|-45/-45|-27/-21|-15/-15|0/-12|20/-12[FR_comp];"
    "[FL_comp]volume=1.5[FL_final];[FR_comp]volume=1.5[FR_final];"
    "[FC]dialoguenhance=original=0.1[FC_temp];[FC_temp]volume=1.2[FC_enhanced];"
    "[LFE]volume=2.0[LFE_boosted];"
    "[BL]volume=4.0,adelay=30S[BL_d];[BR]volume=4.0,adelay=30S[BR_d];"
    "[BL_d][BR_d]join=inputs=2[bs_stereo];"
    "[bs_stereo]lowpass=f=3000,extrastereo=m=3,stereowiden=delay=30:crossfeed=0.8:feedback=0.3[bs_wide];"
    "[bs_wide]channelsplit=channel_layout=stereo[BL_final][BR_final];"
    "[FL_final][FR_final][FC_enhanced][LFE_boosted][BL_final][BR_final]"
    "join=inputs=6:channel_layout=5.1:map=0.0-FL|1.0-FR|2.0-FC|3.0-LFE|4.0-BL|5.0-BR"
)


@dataclass
class Settings:
    resolution: str = "4K UHD"
    framing: str = "Pad 16:9"
    scaler: str = "Lanczos"
    encoder: str = DEFAULT_ENCODER
    fps: str = "Source"
    interp: str = "Motion"       # Motion / Blend / Repeat (frame-rate increase and motion-blur sub-frames)
    motion_blur: float = 0.0     # 0..1 synthetic shutter (0 = off, 1 = 360 degree shutter)
    hdr: bool = True
    quality: int = 16            # CQ (NVENC) / CRF (x265)
    nv_preset: int = 7           # p1..p7
    x265_preset: str = "slow"
    sharpen: float = 0.30        # CAS 0..1
    denoise: float = 2.0         # 0..10
    audio_copy: bool = False
    audio_kbps: int = 384
    audio_norm: str = "Off"        # Off / Normalize (peak -1 dBFS) / -14 / -16 / -23 LUFS
    audio_denoise: str = "Off"     # Off / Light / Medium / Strong
    surround: str = "Stereo"       # Stereo / 5.1 / 5.1 Hall
    max_cll: int = 1000
    max_fall: int = 400
    skip_existing: bool = True
    suffix_tag: bool = True

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict):
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                try:
                    setattr(s, k, type(getattr(s, k))(v))
                except Exception:
                    pass
        return s


PRESETS: dict[str, dict] = {
    "YouTube HDR10 4K  |  Max quality": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=True, quality=16, nv_preset=7,
        sharpen=0.30, denoise=2.0, audio_copy=False, audio_norm="Normalize"),
    "YouTube HDR10 4K  |  60 fps smooth motion": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="60", interp="Motion", motion_blur=0.0, hdr=True, quality=16, nv_preset=7,
        sharpen=0.30, denoise=2.0, audio_copy=False, audio_norm="Normalize"),
    "YouTube HDR10 4K  |  Film motion blur": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", interp="Motion", motion_blur=0.5, hdr=True, quality=16, nv_preset=7,
        sharpen=0.25, denoise=2.0, audio_copy=False, audio_norm="Normalize"),
    "YouTube HDR10 4K  |  GPU EWA scaler": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="GPU EWA", encoder="NVENC HEVC",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=True, quality=16, nv_preset=7,
        sharpen=0.20, denoise=2.0, audio_copy=False, audio_norm="Normalize"),
    "YouTube HDR10 4K  |  Fast": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", interp="Blend", motion_blur=0.0, hdr=True, quality=20, nv_preset=4,
        sharpen=0.25, denoise=0.0, audio_copy=False, audio_norm="Normalize"),
    "YouTube HDR10 4K  |  AV1": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC AV1",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=True, quality=24, nv_preset=7,
        sharpen=0.30, denoise=2.0, audio_copy=False, audio_norm="Normalize"),
    "Old / noisy footage rescue": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=True, quality=17, nv_preset=7,
        sharpen=0.55, denoise=6.0, audio_copy=False, audio_norm="Normalize"),
    "Archive HDR10  |  x265 CPU": dict(
        resolution="4K UHD", framing="Fit", scaler="Spline", encoder="x265 CPU",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=True, quality=16,
        sharpen=0.25, denoise=1.0, audio_copy=True, audio_norm="Off"),
    "4K SDR upscale only": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", interp="Motion", motion_blur=0.0, hdr=False, quality=18, nv_preset=7,
        sharpen=0.30, denoise=1.0, audio_copy=False, audio_norm="Normalize"),
}


if IS_MAC:
    # No NVIDIA on a Mac: the presets use Apple's hardware HEVC encoder instead (AV1 has no Mac encoder here).
    PRESETS.pop("YouTube HDR10 4K  |  AV1", None)
    for _p in PRESETS.values():
        if _p.get("encoder", "").startswith("NVENC"):
            _p["encoder"] = "Apple HEVC"


def vt_quality(cq: int) -> int:
    """Map the NVENC/x265-style quality number (lower = better, ~14..30) to VideoToolbox -q:v (1..100, higher = better)."""
    return max(1, min(100, int(round(105 - 2.5 * cq))))


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


def plan_geometry(info: MediaInfo, s: Settings):
    """Return (scaled_w, scaled_h, final_w, final_h, mode)."""
    sw, sh = info.width, info.height
    tw, th = RESOLUTIONS.get(s.resolution, (0, 0))
    if not tw:
        return _even(sw), _even(sh), _even(sw), _even(sh), "none"
    if s.framing == "Crop fill":
        f = max(tw / sw, th / sh)
        return _even(sw * f), _even(sh * f), tw, th, "crop"
    f = min(tw / sw, th / sh)
    w, h = _even(sw * f), _even(sh * f)
    if s.framing == "Pad 16:9" and (w != tw or h != th):
        return w, h, tw, th, "pad"
    return w, h, w, h, "fit"


def output_name(src: str, s: Settings, lut: LutInfo | None) -> str:
    stem = os.path.splitext(os.path.basename(src))[0]
    res = {"4K UHD": "4K", "1440p": "1440p", "1080p": "1080p", "Source": "SRC"}[s.resolution]
    if s.hdr and lut:
        tag = re.sub(r"[^A-Za-z0-9]+", "", lut.name)
        return f"{stem}_{res}_HDR10_{tag}.mp4"
    return f"{stem}_{res}_SI4K_SDR.mp4"


# Motion-compensated interpolation, tuned for quality: overlapped-block motion compensation,
# bidirectional motion search, variable-size blocks, and scene-cut detection so cuts are never morphed.
MCI = "mi_mode=mci:mc_mode=aobmc:me_mode=bidir:me=epzs:vsbmc=1:scd=fdiff:scd_threshold=10"
BLUR_OVERSAMPLE = 4          # sub-frames rendered per output frame for motion blur


def out_fps(info: MediaInfo, s: Settings) -> float:
    src = info.fps or 30.0
    if s.fps == "Source":
        return src
    f = float(s.fps)
    # NTSC sources (23.976 / 29.97 / 59.94) go to 29.97 / 59.94: an exact multiple, no judder
    if abs(src * 1001 / 1000 - round(src * 1001 / 1000)) < 0.01 and abs(src - round(src)) > 0.01:
        return f * 1000 / 1001
    return f


def _fr(v: float) -> str:
    """Frame rate as FFmpeg text, exact for NTSC rates (29.97 -> 30000/1001)."""
    if abs(v - round(v)) < 0.002:
        return str(int(round(v)))
    n = round(v * 1001 / 1000)
    if abs(v - n * 1000 / 1001) < 0.002:
        return f"{n * 1000}/1001"
    return f"{v:.6g}"


def blur_weights(amount: float, k: int = BLUR_OVERSAMPLE) -> list[float]:
    """tmix weights for a shutter centred on each output frame.  `amount` 0..1 maps to an
    exposure of 1..k sub-frames; the outer pair carry the fractional part."""
    e = 1.0 + max(0.0, min(1.0, amount)) * (k - 1)
    inner = int(e) if int(e) % 2 == 1 else int(e) - 1      # odd number of full-weight frames
    edge = round((e - inner) / 2, 3)
    w = [1.0] * inner
    return ([edge] + w + [edge]) if edge > 0.001 else w


def motion_applies(info: MediaInfo, s: Settings) -> tuple[bool, bool]:
    """(blur, interpolate): does motion blur apply, and is the frame rate going up?"""
    src = info.fps or 30.0
    blur = s.motion_blur > 0.01
    up = out_fps(info, s) > src * 1.01 and s.interp != "Repeat"
    return blur, up


def motion_chain(info: MediaInfo, s: Settings) -> list[str]:
    """Frame-rate conversion and motion blur, run at source resolution (before upscaling)."""
    src = info.fps or 30.0
    out = out_fps(info, s)
    blur, up = motion_applies(info, s)
    if blur:
        k = BLUR_OVERSAMPLE
        sub = out * k
        w = blur_weights(s.motion_blur, k)
        if s.interp == "Motion":
            make = f"minterpolate=fps={_fr(sub)}:{MCI}"
        else:   # Blend / Repeat: cheaper sub-frames from frame blending
            make = f"framerate=fps={_fr(sub)}"
        return [make, f"tmix=frames={len(w)}:weights={' '.join(f'{x:g}' for x in w)}", f"fps={_fr(out)}"]
    if s.fps == "Source":
        return []
    if up:
        if s.interp == "Motion":
            return [f"minterpolate=fps={_fr(out)}:{MCI}"]
        return [f"framerate=fps={_fr(out)}"]
    return [f"fps={_fr(out)}"]


def build_filter(info: MediaInfo, s: Settings, lut_file: str | None) -> str:
    vf = []

    # Tag the source colour so nothing guesses BT.601 for HD material.
    hd = info.height >= 720 or info.width >= 1280
    src_matrix = info.color_space if info.color_space in ("bt709", "bt470bg", "smpte170m", "bt2020nc") \
        else ("bt709" if hd else "smpte170m")
    src_range = "pc" if info.color_range in ("pc", "jpeg") else "tv"
    prim = info.color_primaries if info.color_primaries in ("bt709", "bt470bg", "smpte170m") \
        else ("bt709" if hd else "smpte170m")
    vf.append(f"setparams=colorspace={src_matrix}:color_primaries={prim}:"
              f"color_trc=bt709:range={src_range}")

    if s.denoise > 0.05:
        sp = round(s.denoise * 0.4, 2)
        tp = round(s.denoise * 1.2, 2)
        vf.append(f"hqdn3d={sp}:{sp * 0.75:.2f}:{tp}:{tp * 0.75:.2f}")

    vf += motion_chain(info, s)       # after denoise: cleaner motion vectors, and cheaper than at 4K

    w, h, fw, fh, mode = plan_geometry(info, s)
    swm = {"bt709": "bt709", "bt470bg": "bt601", "smpte170m": "bt601", "bt2020nc": "bt2020"}[src_matrix]
    if s.scaler == "GPU EWA":
        vf.append(f"libplacebo=w={w}:h={h}:upscaler=ewa_lanczossharp:downscaler=ewa_lanczos:"
                  f"format=gbrp16le:dithering=none")
    else:
        flags = {"Lanczos": "lanczos", "Spline": "spline"}.get(s.scaler, "lanczos")
        vf.append(f"scale={w}:{h}:flags={flags}+accurate_rnd+full_chroma_int+full_chroma_inp:"
                  f"in_color_matrix={swm}:in_range={src_range}")
        vf.append("format=gbrp16le")

    if s.sharpen > 0.01:
        vf.append(f"cas=strength={s.sharpen:.2f}")

    if s.hdr and lut_file:
        vf.append(f"lut3d=file={lut_file}:interp=tetrahedral")
        # FFmpeg 9 takes colour tags from the frames: mark the LUT output as BT.2020 / PQ RGB.
        vf.append("setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=gbr:range=pc")

    if mode == "pad":
        vf.append(f"pad={fw}:{fh}:(ow-iw)/2:(oh-ih)/2:color=black")
    elif mode == "crop":
        vf.append(f"crop={fw}:{fh}")

    out_m = "bt2020" if s.hdr else "bt709"
    vf.append(f"scale=out_color_matrix={out_m}:out_range=tv:flags=lanczos+accurate_rnd+full_chroma_int")
    vf.append("format=yuv420p10le")
    return ",".join(vf)


def audio_processing(s: Settings) -> bool:
    return s.audio_norm != "Off" or s.audio_denoise != "Off" or s.surround != "Stereo"


def upmix_applies(info: MediaInfo, s: Settings) -> bool:
    return s.surround != "Stereo" and info.channels <= 2


def audio_prechain(info: MediaInfo, s: Settings) -> list[str]:
    """Everything before loudness normalisation: denoise, then upmix."""
    af = []
    if s.audio_denoise in _AFFTDN_NR:
        af.append(f"afftdn=nr={_AFFTDN_NR[s.audio_denoise]}:nf=-50:tn=1")
    if upmix_applies(info, s):
        af.append("aformat=channel_layouts=stereo")
        af.append("surround=chl_out=5.1" if s.surround == "5.1" else HALL_CHAIN)
    return af


def _loudnorm_base(s: Settings) -> str:
    tp = "-1.0" if s.audio_norm == "-14" else "-1.5"
    lra = "11" if s.audio_norm != "-23" else "15"
    return f"loudnorm=I={s.audio_norm}:TP={tp}:LRA={lra}"


def audio_filter(info: MediaInfo, s: Settings, measured: dict | None = None) -> str | None:
    af = audio_prechain(info, s)
    if s.audio_norm == "Normalize":
        # peak normalise: one fixed gain, dynamics untouched.  Without a measurement (single pass)
        # fall back to a gentle limiter at the same ceiling.
        if measured and "peak" in measured:
            gain = round(NORMALIZE_PEAK - float(measured["peak"]), 2)
            if abs(gain) >= 0.05:
                af.append(f"volume={gain}dB")
        else:
            af.append(f"alimiter=limit={10 ** (NORMALIZE_PEAK / 20):.4f}:level=disabled")
        af.append("aresample=48000")
    elif s.audio_norm != "Off":
        ln = _loudnorm_base(s)
        if measured:
            ln += (f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
                   f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
                   f":offset={measured['target_offset']}:linear=true")
        af += [ln, "aresample=48000"]
    return ",".join(af) if af else None


def _measure_tail(s: Settings) -> str:
    return "volumedetect" if s.audio_norm == "Normalize" else _loudnorm_base(s) + ":print_format=json"


def loudness_measure_command(ffmpeg: str, info: MediaInfo, s: Settings,
                             span: tuple[float, float] | None = None) -> list[str]:
    """Pass 1: analyse the processed audio (loudnorm JSON, or volumedetect peak for Normalize)."""
    af = audio_prechain(info, s) + [_measure_tail(s)]
    cut = ["-ss", f"{span[0]:.2f}", "-t", f"{span[1]:.2f}"] if span else []
    return [ffmpeg, "-hide_banner", "-nostdin", *cut, "-i", info.path, "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-af", ",".join(af), "-progress", "pipe:1", "-nostats", "-f", "null", "-"]


def parse_measure(s: Settings, stderr_text: str) -> dict | None:
    """Pass-1 result for the current loudness mode, or None if nothing usable was measured."""
    if s.audio_norm == "Normalize":
        m = re.findall(r"max_volume:\s*(-?[\d.]+|-inf) dB", stderr_text)
        if not m or m[-1] == "-inf" or float(m[-1]) < -70:
            return None
        return {"peak": float(m[-1])}
    return parse_loudnorm(stderr_text)


def parse_loudnorm(stderr_text: str) -> dict | None:
    i = stderr_text.rfind("{")
    j = stderr_text.rfind("}")
    if i < 0 or j < i:
        return None
    try:
        d = json.loads(stderr_text[i:j + 1])
    except ValueError:
        return None
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(k in d for k in keys):
        return None
    try:
        if float(d["input_i"]) < -70:   # silence: loudnorm can't do anything useful
            return None
    except ValueError:
        return None
    return {k: d[k] for k in keys}


def build_command(ffmpeg: str, info: MediaInfo, s: Settings, dst: str,
                  lut_file: str | None, measured: dict | None = None) -> list[str]:
    hdr = s.hdr and bool(lut_file)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y" if not s.skip_existing else "-n"]
    if s.scaler == "GPU EWA":
        cmd += ["-init_hw_device", "vulkan"]
    process_audio = info.has_audio and audio_processing(s)
    cmd += ["-i", info.path, "-map", "0:v:0", "-map", "0:a:0?" if process_audio else "0:a?", "-sn", "-dn",
            "-map_metadata", "0", "-vf", build_filter(info, s, lut_file if hdr else None)]

    gop = max(1, int(round(out_fps(info, s) / 2)))  # YouTube: closed GOP, half the frame rate

    if s.encoder == "NVENC HEVC":
        cmd += ["-c:v", "hevc_nvenc", "-preset", f"p{s.nv_preset}", "-tune", "hq",
                "-profile:v", "main10", "-tier", "high", "-rc", "vbr", "-cq", str(s.quality),
                "-b:v", "0", "-maxrate", "120M", "-bufsize", "240M",
                "-bf", "4", "-b_ref_mode", "middle", "-rc-lookahead", "32",
                "-spatial-aq", "1", "-temporal-aq", "1", "-aq-strength", "8",
                "-multipass", "fullres", "-g", str(gop), "-forced-idr", "1",
                "-pix_fmt", "p010le"]
        if hdr:
            cmd += ["-bsf:v", "hevc_metadata=colour_primaries=9:transfer_characteristics=16:"
                              "matrix_coefficients=9:video_full_range_flag=0"]
        else:
            cmd += ["-bsf:v", "hevc_metadata=colour_primaries=1:transfer_characteristics=1:"
                              "matrix_coefficients=1:video_full_range_flag=0"]
        cmd += ["-tag:v", "hvc1"]
    elif s.encoder == "Apple HEVC":
        import platform
        if platform.machine() == "arm64":   # constant quality (-q:v) needs Apple Silicon
            rate = ["-q:v", str(vt_quality(s.quality))]
        else:                                # Intel Macs: average bitrate, scaled from the quality number
            rate = ["-b:v", f"{max(8, int(round(60 * 0.88 ** (s.quality - 14))))}M"]
        cmd += ["-c:v", "hevc_videotoolbox", "-profile:v", "main10", *rate,
                "-allow_sw", "0", "-g", str(gop), "-pix_fmt", "p010le"]
        if hdr:
            cmd += ["-bsf:v", "hevc_metadata=colour_primaries=9:transfer_characteristics=16:"
                              "matrix_coefficients=9:video_full_range_flag=0"]
        else:
            cmd += ["-bsf:v", "hevc_metadata=colour_primaries=1:transfer_characteristics=1:"
                              "matrix_coefficients=1:video_full_range_flag=0"]
        cmd += ["-tag:v", "hvc1"]
    elif s.encoder == "NVENC AV1":
        cmd += ["-c:v", "av1_nvenc", "-preset", f"p{s.nv_preset}", "-tune", "hq",
                "-rc", "vbr", "-cq", str(s.quality), "-b:v", "0",
                "-rc-lookahead", "32", "-spatial-aq", "1", "-temporal-aq", "1",
                "-multipass", "fullres", "-g", str(gop), "-pix_fmt", "p010le"]
        if hdr:
            cmd += ["-bsf:v", "av1_metadata=color_primaries=9:transfer_characteristics=16:"
                              "matrix_coefficients=9:color_range=tv"]
        else:
            cmd += ["-bsf:v", "av1_metadata=color_primaries=1:transfer_characteristics=1:"
                              "matrix_coefficients=1:color_range=tv"]
    else:
        params = [f"keyint={gop * 2}", f"min-keyint={gop}", "repeat-headers=1", "aq-mode=3"]
        if hdr:
            params += ["hdr10=1", "hdr10-opt=1", "colorprim=bt2020", "transfer=smpte2084",
                       "colormatrix=bt2020nc", "range=limited",
                       "master-display=G(13250,34500)B(7500,3000)R(34000,16000)"
                       "WP(15635,16450)L(10000000,1)",
                       f"max-cll={s.max_cll},{s.max_fall}"]
        else:
            params += ["colorprim=bt709", "transfer=bt709", "colormatrix=bt709", "range=limited"]
        cmd += ["-c:v", "libx265", "-preset", s.x265_preset, "-crf", str(s.quality),
                "-profile:v", "main10", "-pix_fmt", "yuv420p10le",
                "-x265-params", ":".join(params), "-tag:v", "hvc1"]

    if hdr:
        cmd += ["-color_primaries", "bt2020", "-color_trc", "smpte2084",
                "-colorspace", "bt2020nc", "-color_range", "tv"]
    else:
        cmd += ["-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709", "-color_range", "tv"]

    if info.has_audio:
        af = audio_filter(info, s, measured) if process_audio else None
        if af:
            five_one = upmix_applies(info, s) or info.channels >= 6
            kbps = max(s.audio_kbps, 512) if five_one else s.audio_kbps
            cmd += ["-af", af, "-c:a", "aac", "-b:a", f"{kbps}k", "-ar", "48000"]
        elif s.audio_copy and info.acodec in ("aac", "mp3", "ac3", "eac3", "alac", "opus", "flac"):
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", f"{s.audio_kbps}k", "-ar", "48000"]
    cmd += ["-movflags", "+faststart+write_colr", "-max_muxing_queue_size", "4096",
            "-progress", "pipe:1", "-nostats", "-stats_period", "0.5", dst]
    return cmd


def preview_command(ffmpeg: str, info: MediaInfo, s: Settings, lut_file: str | None,
                    out_png: str, t: float, width: int = 960) -> list[str]:
    """Grab one frame.  With a LUT: apply it, then tone-map PQ back to SDR so
    the after-image is viewable on a normal monitor."""
    hd = info.height >= 720 or info.width >= 1280
    m = "bt709" if hd else "bt601"
    blur, up = motion_applies(info, s)
    cut = ["-ss", f"{t:.2f}"]
    if blur or up:
        # Motion needs neighbouring frames: decode a short window, scale it down first (fast),
        # run the same motion chain as the encode, then pick the frame at `t`.  For a frame-rate
        # increase without blur, pick a newly created in-between frame so the result is visible.
        pre = min(0.4, t)
        src, out = info.fps or 30.0, out_fps(info, s)
        if blur:
            pick = round(pre * out) / out
        else:
            pick = (int(pre * src) + 0.5) / src
            pick = round(pick * out) / out
        cut = ["-ss", f"{t - pre:.3f}", "-t", f"{pre + 0.6:.2f}"]
        vf = [f"scale={width}:-2:flags=lanczos"] + motion_chain(info, s) + [
            f"trim=start={max(0.0, pick - 0.3 / out):.4f}",
            f"scale=flags=lanczos+accurate_rnd:in_color_matrix={m}", "format=gbrp16le"]
    else:
        vf = [f"scale={width}:-2:flags=lanczos+accurate_rnd:in_color_matrix={m}", "format=gbrp16le"]
    if s.sharpen > 0.01:
        vf.append(f"cas=strength={s.sharpen:.2f}")
    if lut_file:
        vf += [f"lut3d=file={lut_file}:interp=tetrahedral",
               "setparams=color_trc=smpte2084:color_primaries=bt2020:colorspace=gbr:range=pc",
               "zscale=t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709",
               "tonemap=tonemap=mobius:param=0.6:desat=0:peak=6", "zscale=t=bt709"]
    vf.append("format=rgb24")
    return [ffmpeg, "-hide_banner", "-v", "error", "-y", *cut, "-i", info.path,
            "-frames:v", "1", "-vf", ",".join(vf), out_png]


def fmt_time(sec: float) -> str:
    if sec is None or sec < 0 or math.isinf(sec) or math.isnan(sec):
        return "--:--"
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(b: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024:
            return f"{b:.0f} {unit}" if unit in ("B", "KB") else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.2f} TB"


# --------------------------------------------------------------------------
# Audio analysis for the Surround view
# --------------------------------------------------------------------------
ANALYSIS_MODES = ["Original", "Stereo", "5.1", "5.1 Hall"]
LAYOUT_51 = ["L", "R", "C", "LFE", "Ls", "Rs"]
ANALYSIS_STEP = 0.25   # seconds per level reading


def analysis_labels(info: MediaInfo, mode: str) -> list[str]:
    if mode in ("5.1", "5.1 Hall") and info.channels <= 2:
        return list(LAYOUT_51)
    n = info.channels or 2
    if n == 1:
        return ["M"]
    if n == 2:
        return ["L", "R"]
    if n == 6:
        return list(LAYOUT_51)
    if n == 8:
        return LAYOUT_51 + ["Lb", "Rb"]
    return [f"Ch{i + 1}" for i in range(n)]


def analysis_excerpt(info: MediaInfo, length: float = 20.0) -> tuple[float, float]:
    d = info.duration or length
    if d <= length:
        return 0.0, d
    return max(0.0, min(d * 0.3, d - length)), length


def analysis_settings(s: Settings, mode: str) -> Settings:
    return Settings.from_dict({**s.to_dict(), "surround": mode})


def analysis_command(ffmpeg: str, info: MediaInfo, s: Settings, mode: str, out_txt: str,
                     measured: dict | None = None) -> list[str]:
    """Run the excerpt through one mode's audio chain and log per-channel RMS/peak every 250 ms,
    then EBU R128 loudness.  'Original' is the untouched source; the others include the
    current noise reduction and loudness settings."""
    start, dur = analysis_excerpt(info)
    if mode == "Original":
        chain = None
    else:
        chain = audio_filter(info, analysis_settings(s, mode), measured)
    n = int(48000 * ANALYSIS_STEP)
    tail = (f"aresample=48000,asetnsamples=n={n}:p=0,"
            f"astats=metadata=1:reset=1:measure_perchannel=RMS_level+Peak_level:measure_overall=none,"
            f"ametadata=mode=print:file={out_txt},ebur128=peak=true")
    af = (chain + "," if chain else "") + tail
    return [ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
            "-i", info.path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", af, "-f", "null", "-"]


def parse_levels(path: str) -> dict:
    """ametadata print file -> {'rms': [[dB per channel] per step], 'peak': [...]}"""
    rms, peak, cur_r, cur_p = [], [], {}, {}

    def flush():
        if cur_r:
            n = max(cur_r)
            rms.append([cur_r.get(i, -120.0) for i in range(1, n + 1)])
            peak.append([cur_p.get(i, -120.0) for i in range(1, n + 1)])

    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("frame:"):
                flush()
                cur_r, cur_p = {}, {}
            elif line.startswith("lavfi.astats."):
                key, _, val = line.strip().partition("=")
                parts = key.split(".")
                try:
                    ch = int(parts[2])
                    v = float(val)
                except (ValueError, IndexError):
                    continue
                if v != v or v < -120:          # nan / -inf (silence)
                    v = -120.0
                (cur_r if parts[3] == "RMS_level" else cur_p)[ch] = v
    flush()
    return {"rms": rms, "peak": peak}


def parse_ebur128(stderr_text: str) -> dict:
    out = {}
    m = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", stderr_text)
    if m:
        out["I"] = float(m[-1]) if m[-1] != "-inf" else -70.0
    m = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", stderr_text)
    if m:
        out["TP"] = float(m[-1]) if m[-1] != "-inf" else -70.0
    m = re.findall(r"LRA:\s+([\d.]+) LU", stderr_text)
    if m:
        out["LRA"] = float(m[-1])
    return out
