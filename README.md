# Abridge

Turn an old Android phone (like a **Motorola Moto G8 Power Lite** on Android 9/10) into a crisp, low-latency **integrated USB Virtual Webcam** for Windows and Linux.

Pairs directly with **Mtag**, OBS Studio, Discord, Zoom, and any other webcam app.

## Architecture (Native Hardware H.264)

1. **Abridge Cam Android App (`android/`, compiled to `dist/abridge-cam.apk`)**:
   - Uses Android **Camera2 API** (continuous video autofocus, auto-exposure, auto white balance) piped directly into the phone's hardware **`MediaCodec` H.264 encoder** (zero CPU pixel copies, 6–10 Mbps @ 30 FPS).
   - Runs as a Foreground Service so streaming continues even if you dim or turn off the phone screen.
   - Streams raw Annex-B H.264 over USB via `adb forward tcp:9000 tcp:9000`.
2. **Abridge PC Bridge (`abridge/`)**:
   - Automatically installs/launches **Abridge Cam** on your USB-connected phone and forwards port `9000`.
   - Decodes H.264 in <2 ms per frame with **PyAV** (`libavcodec`) and outputs directly to **OBS Virtual Camera** (Windows) or **`v4l2loopback`** (Linux).
   - Supports `--headless` mode to run silently like a native integrated webcam driver.

## Quick Start (Windows)

```powershell
cd C:\P1\Abridge

# 1. (One-time) Install ADB if not already installed
.\.venv\Scripts\python.exe main.py --install-adb

# 2. (One-time) Install the native Abridge Cam APK onto your USB-connected phone
.\.venv\Scripts\python.exe main.py --install-app

# 3. Start Abridge (auto-launches Abridge Cam on phone & feeds OBS Virtual Camera)
.\.venv\Scripts\python.exe main.py
```

Run headless (integrated webcam feel — no preview window):

```powershell
.\.venv\Scripts\python.exe main.py --headless
```

Run in 1080p:

```powershell
.\.venv\Scripts\python.exe main.py --1080p
```

## Preview Window Controls (Remote Phone Controls)

| Key | Action |
| --- | --- |
| `C` | Switch Front / Rear camera on the phone |
| `H` | Toggle 720p / 1080p on the phone |
| `T` | Toggle rear Torch (flash light) |
| `R` | Rotate video 90° clockwise |
| `M` | Toggle horizontal mirror |
| `A` | Re-run ADB USB bridge & launch Abridge Cam |
| `Q` / `Esc` | Quit |

## Linux Support

Load `v4l2loopback` before running Abridge:

```bash
sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="Abridge Webcam" exclusive_caps=1
python main.py --headless
```
