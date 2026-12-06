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
    """Return (ffmpeg, ffprobe).  Order: user setting, next to EXE, PATH."""
    cands = []
    if preferred:
        cands.append(preferred)
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cands.append(os.path.join(base, "StreamingIdiot", "SI Upscale HDR", "ffmpeg", "bin", "ffmpeg.exe"))
    cands += [
        os.path.join(app_dir(), "ffmpeg.exe"),
        os.path.join(app_dir(), "bin", "ffmpeg.exe"),
        shutil.which("ffmpeg"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
    ]
    for c in cands:
        if c and os.path.isfile(c):
            probe = os.path.join(os.path.dirname(c), "ffprobe.exe")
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
                       "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,"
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
ENCODERS = ["NVENC HEVC", "NVENC AV1", "x265 CPU"]
FPS_OPTS = ["Source", "30", "60"]
FRAMING = ["Fit", "Pad 16:9", "Crop fill"]


@dataclass
class Settings:
    resolution: str = "4K UHD"
    framing: str = "Pad 16:9"
    scaler: str = "Lanczos"
    encoder: str = "NVENC HEVC"
    fps: str = "Source"
    hdr: bool = True
    quality: int = 16            # CQ (NVENC) / CRF (x265)
    nv_preset: int = 7           # p1..p7
    x265_preset: str = "slow"
    sharpen: float = 0.30        # CAS 0..1
    denoise: float = 2.0         # 0..10
    audio_copy: bool = False
    audio_kbps: int = 384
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
        fps="Source", hdr=True, quality=16, nv_preset=7, sharpen=0.30, denoise=2.0, audio_copy=False),
    "YouTube HDR10 4K  |  GPU EWA scaler": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="GPU EWA", encoder="NVENC HEVC",
        fps="Source", hdr=True, quality=16, nv_preset=7, sharpen=0.20, denoise=2.0, audio_copy=False),
    "YouTube HDR10 4K  |  Fast": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", hdr=True, quality=20, nv_preset=4, sharpen=0.25, denoise=0.0, audio_copy=False),
    "YouTube HDR10 4K  |  AV1": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC AV1",
        fps="Source", hdr=True, quality=24, nv_preset=7, sharpen=0.30, denoise=2.0, audio_copy=False),
    "Old / noisy footage rescue": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", hdr=True, quality=17, nv_preset=7, sharpen=0.55, denoise=6.0, audio_copy=False),
    "Archive HDR10  |  x265 CPU": dict(
        resolution="4K UHD", framing="Fit", scaler="Spline", encoder="x265 CPU",
        fps="Source", hdr=True, quality=16, sharpen=0.25, denoise=1.0, audio_copy=True),
    "4K SDR upscale only": dict(
        resolution="4K UHD", framing="Pad 16:9", scaler="Lanczos", encoder="NVENC HEVC",
        fps="Source", hdr=False, quality=18, nv_preset=7, sharpen=0.30, denoise=1.0, audio_copy=False),
}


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


def build_filter(info: MediaInfo, s: Settings, lut_file: str | None) -> str:
    vf = []
    if s.fps != "Source":
        vf.append(f"fps={s.fps}")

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

    if mode == "pad":
        vf.append(f"pad={fw}:{fh}:(ow-iw)/2:(oh-ih)/2:color=black")
    elif mode == "crop":
        vf.append(f"crop={fw}:{fh}")

    out_m = "bt2020" if s.hdr else "bt709"
    vf.append(f"scale=out_color_matrix={out_m}:out_range=tv:flags=lanczos+accurate_rnd+full_chroma_int")
    vf.append("format=yuv420p10le")
    return ",".join(vf)


def build_command(ffmpeg: str, info: MediaInfo, s: Settings, dst: str,
                  lut_file: str | None) -> list[str]:
    hdr = s.hdr and bool(lut_file)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y" if not s.skip_existing else "-n"]
    if s.scaler == "GPU EWA":
        cmd += ["-init_hw_device", "vulkan"]
    cmd += ["-i", info.path, "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn",
            "-map_metadata", "0", "-vf", build_filter(info, s, lut_file if hdr else None)]

    out_fps = info.fps if s.fps == "Source" else float(s.fps)
    gop = max(1, int(round((out_fps or 30) / 2)))  # YouTube: closed GOP, half the frame rate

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
        if s.audio_copy and info.acodec in ("aac", "mp3", "ac3", "eac3", "alac", "opus", "flac"):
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
    vf = [f"scale={width}:-2:flags=lanczos+accurate_rnd:in_color_matrix={m}", "format=gbrp16le"]
    if s.sharpen > 0.01:
        vf.append(f"cas=strength={s.sharpen:.2f}")
    if lut_file:
        vf += [f"lut3d=file={lut_file}:interp=tetrahedral",
               "setparams=color_trc=smpte2084:color_primaries=bt2020:colorspace=gbr:range=pc",
               "zscale=t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709",
               "tonemap=tonemap=mobius:param=0.6:desat=0:peak=6", "zscale=t=bt709"]
    vf.append("format=rgb24")
    return [ffmpeg, "-hide_banner", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", info.path,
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
