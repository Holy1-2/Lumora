"""Application version and shared constants."""

from __future__ import annotations

APP_NAME = "Lumora"
APP_VERSION = "1.0.0"
APP_TAGLINE = "A quieter way to watch, listen and read."

VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".webm", ".flv",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".3gp", ".ogv", ".vob",
}

AUDIO_EXTS = {
    ".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".opus", ".wma",
    ".aiff", ".aif", ".alac", ".ape", ".mka", ".dsf", ".mid", ".midi",
}

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff",
    ".ico", ".jfif", ".avif",
}

DOCUMENT_EXTS = {
    ".pdf", ".txt", ".md", ".markdown", ".docx", ".doc", ".xlsx", ".xls",
    ".csv", ".epub", ".rtf", ".log",
}

ALL_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS | DOCUMENT_EXTS

KIND_LABELS = {
    "video": "Video",
    "audio": "Audio",
    "image": "Image",
    "document": "Document",
}

KIND_PLURAL = {
    "video": "Videos",
    "audio": "Music",
    "image": "Images",
    "document": "Documents",
}

EQ_FREQUENCIES = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
EQ_FREQUENCY_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]

EQ_PRESETS: dict[str, list[float]] = {
    "Flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Bass Boost": [7, 6, 5, 3, 1, 0, 0, 0, 0, 0],
    "Bass & Treble": [6, 5, 3, 1, 0, 0, 1, 2, 4, 5],
    "Classical": [4, 3, 2, 1, -1, -1, 0, 2, 3, 4],
    "Vocal": [-2, -1, 0, 2, 4, 4, 3, 1, 0, -1],
    "Rock": [5, 4, 2, -1, -2, 0, 2, 4, 5, 5],
    "Jazz": [3, 2, 1, 2, -1, -1, 0, 1, 2, 3],
    "Electronic": [5, 4, 1, 0, -2, 1, 2, 4, 5, 4],
    "Podcast": [-3, -2, 0, 2, 4, 4, 3, 1, 0, -2],
    "Night": [-4, -3, -1, 1, 2, 2, 1, 0, -1, -3],
}

VIDEO_ASPECTS = ["Default", "16:9", "4:3", "21:9", "1:1", "9:16", "2.39:1"]
VIDEO_EFFECTS = ["None", "Sharpen", "Cinema", "Monochrome"]
COLOR_PRESETS = {
    "Neutral": {"brightness": 0, "contrast": 0, "saturation": 0, "gamma": 0},
    "Cinema": {"brightness": -2, "contrast": 8, "saturation": 6, "gamma": -2},
    "Vivid": {"brightness": 2, "contrast": 10, "saturation": 16, "gamma": 0},
    "Soft": {"brightness": 3, "contrast": -8, "saturation": -6, "gamma": 4},
    "Monochrome": {"brightness": 0, "contrast": 6, "saturation": -100, "gamma": 0},
}
SORT_OPTIONS = [
    ("date_added", "Date added"),
    ("name", "Name"),
    ("date_played", "Last played"),
    ("duration", "Duration"),
    ("size", "File size"),
    ("kind", "Media type"),
]
VIEW_MODES = [("grid", "Grid"), ("list", "List"), ("compact", "Compact")]
THEME_PRESETS = ["onyx", "graphite", "midnight"]
SUBTITLE_ENCODINGS = ["UTF-8", "UTF-16", "Windows-1252", "ISO-8859-1", "CP1251", "Shift_JIS", "GB18030"]

# Defaults live here so config validation and UI share one source of truth.
DEFAULT_SHORTCUTS = {
    "play_pause": "Space",
    "seek_forward": "Right",
    "seek_back": "Left",
    "frame_forward": "Shift+Right",
    "frame_back": "Shift+Left",
    "volume_up": "Up",
    "volume_down": "Down",
    "mute": "M",
    "fullscreen": "F",
    "settings_drawer": "Tab",
    "command_palette": "Ctrl+K",
    "next_media": "Ctrl+Right",
    "prev_media": "Ctrl+Left",
    "mini_player": "Ctrl+Shift+P",
    "screenshot": "S",
    "cycle_subtitles": "V",
    "cycle_audio": "A",
    "loop": "L",
    "shuffle": "H",
    "speed_up": "]",
    "speed_down": "[",
    "open_file": "Ctrl+O",
    "open_folder": "Ctrl+Shift+O",
    "favorite": "Ctrl+D",
    "focus_search": "Ctrl+F",
    "back": "Alt+Left",
    "next_page": "PageDown",
    "prev_page": "PageUp",
    "escape": "Escape",
}

SHORTCUT_LABELS = {
    "play_pause": "Play / pause",
    "seek_forward": "Skip forward",
    "seek_back": "Skip backward",
    "frame_forward": "Next frame",
    "frame_back": "Previous frame",
    "volume_up": "Volume up",
    "volume_down": "Volume down",
    "mute": "Mute",
    "fullscreen": "Toggle fullscreen",
    "settings_drawer": "Player settings drawer",
    "command_palette": "Command palette",
    "next_media": "Next in queue",
    "prev_media": "Previous in queue",
    "mini_player": "Mini player",
    "screenshot": "Capture screenshot",
    "cycle_subtitles": "Cycle subtitle tracks",
    "cycle_audio": "Cycle audio tracks",
    "loop": "Cycle loop mode",
    "shuffle": "Toggle shuffle",
    "speed_up": "Increase speed",
    "speed_down": "Decrease speed",
    "open_file": "Open file",
    "open_folder": "Add folder",
    "favorite": "Toggle favorite",
    "focus_search": "Focus search",
    "back": "Go back",
    "next_page": "Next page",
    "prev_page": "Previous page",
    "escape": "Escape / close overlay",
}

SHORTCUT_HINTS = [
    ("Space", "Play / pause"),
    ("← / →", "Seek 5 seconds"),
    ("Shift + ← / →", "Frame step"),
    ("F", "Fullscreen"),
    ("Tab", "Player settings"),
    ("Ctrl + K", "Command palette"),
    ("Esc", "Exit fullscreen"),
]
