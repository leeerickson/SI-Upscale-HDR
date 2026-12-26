# SI Upscale HDR — by Streaming Idiot

Batch-upscale a folder of SDR video to 4K and convert it to HDR10 for YouTube, with a choice of LUT looks.
`dist\SI Upscale HDR.exe` is a single file you can copy anywhere.

**Mac:** download `SI-Upscale-HDR-<version>-mac-Apple-Silicon.dmg` (M1 and newer) or `...-mac-Intel.dmg` from Releases,
open it and drag the app to Applications. FFmpeg is inside the app. On a Mac the encoders are **Apple HEVC**
(the Mac's hardware HEVC Main10 encoder, with HDR10 colour flags) and **x265 CPU**; NVENC and AV1 are Windows/NVIDIA only.

## Needs
- FFmpeg 9.x recommended (with ffprobe). The Updates window installs FFmpeg 9.1 for you. Found automatically from PATH or next to the EXE, or point to it with **FFmpeg…**.
- NVIDIA GPU for NVENC HEVC/AV1 (x265 CPU works without one). **GPU EWA** needs Vulkan (any recent NVIDIA/AMD driver).

## Use
1. **Choose your SDR folder** (or drop a folder/files on the window). Already-HDR files are detected and unticked.
2. **Where to save**: defaults to `<source>\SI_4K_HDR`.
3. **Pick your HDR look**: one of the 6 bundled LUTs, or **+ Add LUT** for your own SDR→PQ `.cube`.
   You can also drop extra `.cube` files into a `luts` folder next to the EXE.
4. Pick a preset, or fine-tune the **VIDEO** and **AUDIO** sections, and press **START QUEUE**.

## Pipeline (per file)
`colour tag (BT.709/601) → hqdn3d denoise → frame rate / motion blur → scale to target in 16-bit RGB (Lanczos / Spline / libplacebo EWA)
→ CAS sharpen → 3D LUT (tetrahedral) → pad/crop → BT.2020nc 4:2:0 10-bit → NVENC/x265 → HDR10 VUI flags`

NVENC: p7, multipass fullres, 32-frame lookahead, spatial and temporal AQ, CQ VBR, closed GOP at half the frame rate.
x265 also writes mastering-display and MaxCLL/MaxFALL SEI.

## Motion
Frame-rate changes and motion blur run at source resolution, after denoise and before the upscale.
- **Frame rate → 60 (or 30):** NTSC sources go to 59.94 / 29.97 so the new rate is an exact multiple.
  **Interpolate** picks how new frames are made:
  - *Motion*: motion-compensated interpolation (`minterpolate` MCI with overlapped-block compensation,
    bidirectional search, variable-size blocks and scene-cut detection). Smoothest, but CPU-heavy:
    roughly 0.4× realtime for SD sources and 0.07× for 1080p.
  - *Blend*: cross-fades neighbouring frames. Fast, but fast motion can look doubled.
  - *Repeat*: repeats frames.
- **Motion blur dial:** a synthetic shutter. Each output frame is built from 4 sub-frames along the motion,
  blended with a shutter centred on the frame (`tmix`). 100% = 360° shutter. With *Motion* the sub-frames are
  motion-compensated; with *Blend* they're cross-fades (much faster, can ghost).
- The **Preview** renders the motion too: the after-image shows the blurred frame, or a newly created
  in-between frame when the frame rate goes up.

## Audio
Audio is processed in this order: noise reduction → surround upmix → loudness.
- **Noise:** afftdn noise reduction, Light / Medium / Strong (8 / 14 / 22 dB) with noise tracking.
- **Surround:** *5.1* uses FFmpeg's spatial `surround` upmixer. *5.1 Hall* is the SurroundHall chain: dynaudnorm,
  upmix, compressed and lifted fronts, dialogue-enhanced centre, doubled LFE, and delayed, low-passed, widened rears.
  Both output AAC 5.1 at 512 kb/s or more. Sources that are already multichannel aren't upmixed again.
- **Loudness:** *Normalize* is a two-pass peak normalise: pass 1 finds the loudest sample, pass 2 applies one fixed
  gain so it peaks at -1 dBFS (dynamics untouched). The LUFS targets use two-pass EBU R128 `loudnorm`: pass 1
  measures, pass 2 applies a linear gain with true-peak limiting. Targets: -14 LUFS (YouTube), -16 (web / podcast),
  -23 (broadcast).

### Surround view
The **Surround** tab (or **See it ›** in the AUDIO section) shows what each mode does to the selected file's audio.
It analyses a 20-second excerpt with your current noise and loudness settings, then shows:
- a top-down room with the 5.1 speakers lit by their level, replayed over time (click the room to pause),
- per-channel meters with now / average / peak levels,
- a channel-by-time heat map (click it to jump),
- centre, surround and LFE levels relative to the front pair, plus loudness before and after.

Switch between **Original**, **Stereo**, **5.1** and **5.1 Hall** to compare them. Results are cached per file and settings.

## Updates
The **Updates** button (and a check at startup, which you can turn off) looks at:
- **This app:** GitHub Releases of `leeerickson/SI-Upscale-HDR`. Publish a release tagged like `v1.2` with
  `SI Upscale HDR.exe` attached (optionally `checksums.sha256`). The app downloads it, verifies it, and restarts into it.
- **FFmpeg:** the FFmpeg-Builds project (Stable = newest numbered release, Nightly = master). It installs into
  `%LOCALAPPDATA%\StreamingIdiot\SI Upscale HDR\ffmpeg` after a SHA-256 check and switches the app to it.
  Other FFmpeg copies are left alone.

You can choose **Skip this version**; the button turns lime with a count when something new is available.

## Credits
`luts/SDR-to_HDR.cube` ("NBCU Broadcast") is the SDR BT.709 → PQ BT.2100 conversion LUT, © 2023 NBCUniversal, LLC.
It was designed by Chris Seeger (NBCU Advanced Technology) with Michael Drazin and built with Cromorama and Nick Shaw.
It's included unaltered, with its header intact as NBCUniversal asks. The other LUTs are Streaming Idiot originals.

## Rebuild
`build.bat` (needs `pip install pyside6 pyinstaller pillow`).

The Mac app is built by the `mac` job in `.github/workflows/build.yml` (Apple Silicon and Intel), with Martin Riedl's
static macOS FFmpeg inside. `tools/encode_smoke.py` runs the app's real encode commands against that FFmpeg first.
With the `MAC_CERT_P12_BASE64`, `MAC_CERT_PASSWORD`, `APPLE_ID`, `APPLE_APP_PASSWORD` and `APPLE_TEAM_ID` secrets
(the same ones StreamScope uses) the app and disk image are signed with the Developer ID certificate and notarized;
without them they're ad-hoc signed and macOS asks once before opening (right-click > Open).
