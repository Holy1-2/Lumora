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
- **Frameless shell** — custom titlebar, native Windows resize edges, a
  collapsible sidebar and three library view modes (grid / list / compact).
- **Corruption-safe configuration** — validated, atomically written JSON with a
  timestamped backup whenever a corrupt file is recovered.

---

## Requirements

| Requirement | Notes |
| --- | --- |
| **Windows 10/11** | Primary target. The Qt shell also runs on Linux/macOS. |
| **Python 3.11+** | Tested on 3.14.x. |
| **libmpv** *(recommended)* | Native DLL for the premium playback path. See below. |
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
│   ├── application.py      # logging, single-instance lock, lifecycle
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
├── assets/                 # shaders, app icon
├── scripts/                # install_mpv.py, build.py, make_icon.py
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

## Packaging

Generate the app icon (already committed) and build a distributable:

```bat
python -m pip install pyinstaller
python scripts\build.py            REM one-folder build in dist\Lumora
python scripts\build.py --onefile  REM single dist\Lumora.exe
python scripts\build.py --clean    REM remove previous output first
```

The build bundles `assets\` and any DLLs in `vendor\mpv\`, so playback works
without a separate MPV install.

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Video is black / no audio | Install libmpv (`scripts\install_mpv.py`) or check **Settings → Playback**. |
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
