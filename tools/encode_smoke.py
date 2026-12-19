"""End-to-end encode check for the build machines (used by CI on macOS).

    python tools/encode_smoke.py <ffmpeg> <ffprobe> <out dir>

Makes a short test clip, then runs the app's real command builder (engine.build_command) for
SDR->HDR10 with the bundled LUT and for SDR upscale only, with every encoder this FFmpeg can use,
and checks each result is 10-bit HEVC at 1080p with the right colour flags.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import engine as E  # noqa: E402

ff, fp, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
src = os.path.join(out, "src.mp4")
subprocess.run([ff, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2",
                "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", src], check=True)

cap = E.detect_capabilities(ff)
print("capabilities:", cap)
info = E.probe(fp, src)
assert not info.error, info.error
lut = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "luts", "SDR_to_HDR10.cube")
usable = {"x265 CPU": cap.x265, "Apple HEVC": cap.vt_hevc, "NVENC HEVC": cap.nvenc_hevc}
encoders = [e for e in E.ENCODERS if usable.get(e)]
print("encoders to test:", encoders)
assert encoders, "no usable encoder"
failed = 0
for enc in encoders:
    for hdr in (True, False):
        s = E.Settings(resolution="1080p", encoder=enc, hdr=hdr, quality=20, x265_preset="ultrafast",
                       skip_existing=False)
        dst = os.path.join(out, f"{enc.replace(' ', '_')}-{'hdr' if hdr else 'sdr'}.mp4")
        cmd = E.build_command(ff, info, s, dst, lut if hdr else None)
        r = subprocess.run(cmd, capture_output=True, text=True)
        got = E.probe(fp, dst) if r.returncode == 0 else None
        want_trc = "smpte2084" if hdr else "bt709"
        ok = (got is not None and not got.error and got.vcodec == "hevc" and got.height == 1080
              and "10" in (got.pix_fmt or "") and got.color_transfer == want_trc)
        print(f"{'PASS' if ok else 'FAIL'}  {enc:<11} {'HDR10' if hdr else 'SDR  '}  "
              f"{got.vcodec if got else '-'} {got.width if got else ''}x{got.height if got else ''} "
              f"{got.pix_fmt if got else ''} {got.color_transfer if got else ''}")
        if not ok:
            failed += 1
            print(" ".join(cmd))
            print(r.stderr[-3000:])
sys.exit(1 if failed else 0)
