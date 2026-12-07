# Lumora

> A quieter way to watch, listen and read.

Lumora is a premium, OLED-black media application for Windows. It brings video,
music, photos and documents into one calm, cinematic interface built with
Python and PySide6 (Qt 6). No account, no telemetry, no browser engine — just
your local files, rendered beautifully.

```
┌──────────────────────────────────────────────────────────────┐
│  Lumora                                                       │
│  ┌──────────┐  ┌───────────────────────────────────────────┐ │
│  │ Home     │  │  Continue watching                        │ │
│  │ Videos   │  │  ▣ ▣ ▣ ▣   Recently added                 │ │
│  │ Music    │  │  ▣ ▣ ▣ ▣                                  │ │
│  │ Images   │  │                                           │ │
│  │ Documents│  │                                           │ │
│  └──────────┘  └───────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

---

## Highlights

- **One library, four media kinds** — video, audio, images and documents share a
  single SQLite catalogue with folders, favorites, playlists, collections,
  recently played, recently added and imported views.
- **Real playback, not a mock-up** — libmpv via `python-mpv` for colour-accurate
  video, 10-band EQ, shaders, subtitles and frame-accurate seeking, with a Qt
  Multimedia fallback so the app always plays *something*.
- **Smart resume & auto-next** — remembers where you stopped and recognises
  `SxxExx`, `1x02`, `Episode 5` and `Part 2` naming to queue the next episode.
- **A dedicated reader** — PDF (PyMuPDF), TXT/Markdown, DOCX (python-docx),
  XLSX/CSV (openpyxl) and images, with zoom, fit modes and page navigation.
- **Command palette** — `Ctrl+K` to jump to any page, media item or action.
- **Layout profiles** — Cinema, Mini-Player, Library and Reading, plus custom
  profiles you can save and re-apply.
- **Cinematic thumbnail cards** — videos and images render as full-bleed
  posters with a dark gradient overlay, duration badges and hover affordances.
- **Frameless shell** — custom titlebar, native Windows resize edges, a
  collapsible sidebar and three library view modes (grid / list / compact).
- **Corruption-safe configuration** — validated, atomically written JSON with a
  timestamped backup whenever a corrupt file is recovered.
- **Explorer integration** — register Lumora as a Windows handler, then open
  any supported file straight from Explorer or the Open with menu.

---

## Requirements

| Requirement | Notes |
| --- | --- |
| **Windows 10/11** | Primary target. The Qt shell also runs on Linux/macOS. |
| **Python 3.11+** | Tested on 3.14.x. |
| **libmpv** *(recommended)* | Native DLL for the premium playback path. See below. |
| **imageio-ffmpeg** | Bundled ffmpeg used to render video thumbnails. Installed by `requirements.txt`. |
| ~250 MB disk | Mostly Qt and the Python dependencies. |

---

## Quick start

```bat
cd C:\Developer\Gigs\Desktop\Lumora

python -m venv .venv
.venv\Scripts\activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

REM Optional but recommended: fetch libmpv into vendor\mpv
python scripts\install_mpv.py

python main.py
```

You can also launch with `python -m app`.

If you skip `install_mpv.py`, Lumora still runs and plays media through Qt
Multimedia; only MPV-specific extras (10-band EQ, shaders, precise hwdec
control) are unavailable.

---

## Why libmpv, and what `install_mpv.py` does

`python-mpv` is only a **binding package**. It does not contain the native
library. On Windows the binding looks for `libmpv-2.dll` (or `mpv-2.dll`) when
you `import mpv`; without it you get:

```
OSError: Cannot find mpv-1.dll, mpv-2.dll or libmpv-2.dll in your system %PATH%
```

Lumora imports `mpv` lazily and searches for the DLL in this order:

1. `vendor\mpv\` in the project (or next to the packaged `.exe`)
2. the `LUMORA_MPV_DIR` environment variable
3. an `mpv` executable found on `PATH`
4. common install locations (`%LOCALAPPDATA%\Programs\mpv`, `C:\Program Files\mpv`, Scoop, WinGet)

`scripts\install_mpv.py` downloads the latest **libmpv dev** archive from the
maintained [shinchiro/mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake)
project and copies the DLL into `vendor\mpv\`:

```bat
python -m pip install py7zr
python scripts\install_mpv.py            REM latest build for this CPU
python scripts\install_mpv.py --force    REM re-download / update
python scripts\install_mpv.py --arch x86_64
```

> Prefer a manual install? Download an `mpv-dev-*.7z` build, extract it, and
> place `libmpv-2.dll` in `vendor\mpv\`. If you already have a full MPV install,
> set `LUMORA_MPV_DIR` to its folder instead.

Qt Multimedia remains the fallback engine, and if neither engine is available
Lumora shows setup guidance instead of pretending to play.

---

## Keyboard shortcuts

All bindings are editable in **Settings → Shortcuts**.

| Action | Default |
| --- | --- |
| Play / pause | `Space` |
| Seek forward / back | `Right` / `Left` |
| Frame step | `Shift+Right` / `Shift+Left` |
| Volume up / down | `Up` / `Down` |
| Mute | `M` |
| Fullscreen | `F` |
| Settings drawer | `Tab` |
| Command palette | `Ctrl+K` |
| Focus search | `Ctrl+F` |
| Open file | `Ctrl+O` |
| Add folder | `Ctrl+Shift+O` |
| Next / previous media | `Ctrl+Right` / `Ctrl+Left` |
| Mini-player | `Ctrl+Shift+P` |
| Screenshot | `S` |
| Cycle subtitles / audio | `V` / `A` |
| Loop / shuffle | `L` / `H` |
| Speed up / down | `]` / `[` |
| Favorite | `Ctrl+D` |
| Back | `Alt+Left` |

---

## Project layout

```
Lumora/
├── main.py                 # entry point (python main.py)
├── app/                    # bootstrap, config, database, theme, icons, paths
│   ├── application.py      # logging, single-instance socket, file hand-off
│   ├── associations.py     # Windows Default Apps / Open with registration
│   ├── config_manager.py   # validated, atomic JSON config + profiles
│   ├── database.py         # SQLite library (media, history, playlists…)
│   ├── theme.py            # OLED-black QSS theme + presets
│   └── icons.py            # inline Lucide-style SVG icon set
├── library/                # folder scanner, metadata, thumbnails, manager
├── player/                 # libmpv/Qt engines, video & audio pages, mini player
├── viewers/                # image viewer and document reader
├── services/               # auto-next, resume, playback history
├── ui/                     # shell, sidebar, topbar, pages, cards, palette
│   └── pages/              # home, library, playlists, settings
├── assets/                 # lumora.svg brand mark, app icon, shaders
├── scripts/                # install_mpv.py, build.py, make_icon.py,
│                           # register_file_associations.py
├── tests/                  # pytest suite
└── vendor/mpv/             # libmpv-2.dll lives here (git-ignored)
```

---

## Where data lives

| Mode | Config | Library database | Cache / logs |
| --- | --- | --- | --- |
| Run from source | `config.json` | `data\library.db` | `data\cache`, `data\logs` |
| Packaged build | `%LOCALAPPDATA%\Lumora\config.json` | `%LOCALAPPDATA%\Lumora\library.db` | `%LOCALAPPDATA%\Lumora\…` |

Override any location with the `LUMORA_DATA_DIR`, `LUMORA_CONFIG` and
`LUMORA_DB` environment variables. Corrupt configs are copied to
`config.corrupt-YYYYMMDD-HHMMSS.json` before defaults are restored.

---

## Testing

The test suite runs headless (Qt's `offscreen` platform) and covers config
validation/recovery, the SQLite layer, episode parsing, subtitle parsing and
discovery, the scanner, shared helpers and an end-to-end UI smoke test.

```bat
python -m pip install pytest
python -m pytest
```

---

## Build a Windows `.exe`

Lumora uses PyInstaller. The default **one-folder** build starts faster and is
the most reliable option because Qt and ffmpeg stay as plain files beside the
executable. A single-file build is available too, but it unpacks to a temporary
folder on every launch.

```bat
REM 1. Install the runtime + packaging tools
python -m pip install -r requirements.txt
python -m pip install pyinstaller

REM 2. Optional: bundle libmpv for the premium playback engine
python scripts\install_mpv.py

REM 3. Build
python scripts\build.py            REM dist\Lumora\Lumora.exe + supporting files
REM or
python scripts\build.py --onefile  REM dist\Lumora.exe
python scripts\build.py --clean    REM delete old build/dist first
```

What the build includes:

- `assets\` (the SVG/ICO brand mark, shaders, icons)
- `vendor\mpv\` DLLs, so libmpv works without a system install
- `imageio-ffmpeg`, which renders video thumbnails even when `ffmpeg` is not on
  `PATH`
- the app icon embedded in `Lumora.exe`

The finished app is `dist\Lumora\Lumora.exe` (one-folder) or `dist\Lumora.exe`
(single file). Copy the whole `dist\Lumora` folder to distribute the one-folder
build; do not move the `.exe` out on its own.

Regenerate the icon after editing `assets\lumora.svg`:

```bat
python scripts\make_icon.py
```

---

## Make Lumora the default app

Windows 10/11 does not let an app silently make itself the default handler — the
user must confirm it. Lumora registers all of its supported types and then opens
the correct Settings page for you.

**From the app:** **Settings → Windows integration → Set as default app…**
This registers Lumora for video, audio, image and document extensions, then
opens **Default Apps** focused on Lumora. Choose Lumora and confirm the types
you want.

**From a terminal:**

```bat
REM Register the packaged build (or Python + main.py when no build exists)
python scripts\register_file_associations.py

REM Point the association at a specific executable
python scripts\register_file_associations.py --exe dist\Lumora\Lumora.exe

REM Register only, without opening Settings
python scripts\register_file_associations.py --no-open-settings

REM Remove Lumora's association keys again
python scripts\register_file_associations.py --uninstall
```

The script writes only per-user keys under `HKEY_CURRENT_USER`, so no
administrator rights are needed. It adds Lumora to the Explorer **Open with**
menu and to **Settings → Apps → Default apps**; Windows still owns the final
`UserChoice` confirmation.

Once confirmed, double-clicking a supported file launches Lumora. If Lumora is
already open, the file is handed to the existing window instead of opening a
second copy. You can also select several files in Explorer, choose **Open with →
Lumora**, and they become the playback queue.

Supported extensions are defined once in `app/constants.py`
(`VIDEO_EXTS`, `AUDIO_EXTS`, `IMAGE_EXTS`, `DOCUMENT_EXTS`); the registration
script and Settings page both read that list.

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Video plays audio but stays black | Update to the current build (the Qt fallback now paints QVideoSink frames). If it persists, install libmpv (`scripts\install_mpv.py`) or try a different codec. |
| No video thumbnails | `imageio-ffmpeg` is installed by `requirements.txt`; reinstall it or put `ffmpeg.exe` on `PATH`. |
| `mpv` import error in logs | The DLL is missing; the Qt fallback is active. Run the installer. |
| A file won't play | Check the codec; MPV handles far more formats than Qt Multimedia. |
| App won't start twice | Lumora is single-instance. Close the other window or set `LUMORA_ALLOW_MULTI=1`. |
| Window is off-screen | Delete `config.json` or reset the window section in Settings. |
| Config is corrupt | It is backed up and rebuilt automatically; the backup is beside the config. |
| EPUB/legacy files | Catalogued but not previewed; the reader tells you instead of showing garbage. |

---

## Known limits

- DRM-protected media is not supported.
- Video duration for scanned files is resolved by the playback engine (or an
  optional `ffprobe`), not guessed during the scan.
- EPUB and legacy `.doc`/`.xls` files are catalogued but not fully rendered.
- The Qt Multimedia fallback has no 10-band EQ or shader pipeline; those need
  libmpv.

---

*Lumora is a local-first desktop app. Your files never leave your machine.*
