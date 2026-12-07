"""Subtitle parsing, discovery and cue lookup."""

from __future__ import annotations


from player.subtitle_manager import (
    SubtitleManager,
    discover_subtitles,
    parse_subtitles,
)

SRT = """1
00:00:01,000 --> 00:00:03,000
Hello there

2
00:00:04,000 --> 00:00:06,500
<i>Second</i> line
with wrap
"""

VTT = """WEBVTT

00:00:00.500 --> 00:00:02.000
First cue

00:00:02.000 --> 00:00:04.000
Second cue
"""

ASS = """[Script Info]
Title: Demo

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\i1}Styled{\\i0} text
Dialogue: 0,0:00:03.00,0:00:05.00,Default,,0,0,0,,Line one\\NLine two
"""


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_srt(tmp_path):
    cues = parse_subtitles(str(_write(tmp_path, "demo.srt", SRT)))
    assert len(cues) == 2
    assert cues[0].start == 1.0 and cues[0].end == 3.0
    assert cues[0].text == "Hello there"
    assert cues[1].text == "Second line\nwith wrap"


def test_parse_vtt(tmp_path):
    cues = parse_subtitles(str(_write(tmp_path, "demo.vtt", VTT)))
    assert len(cues) == 2
    assert cues[0].start == 0.5
    assert cues[1].text == "Second cue"


def test_parse_ass_strips_tags(tmp_path):
    cues = parse_subtitles(str(_write(tmp_path, "demo.ass", ASS)))
    assert len(cues) == 2
    assert cues[0].text == "Styled text"
    assert cues[1].text == "Line one\nLine two"


def test_discover_adjacent_and_sidecar(tmp_path):
    media = tmp_path / "Movie.mkv"
    media.write_bytes(b"x")
    _write(tmp_path, "Movie.en.srt", SRT)
    _write(tmp_path, "Movie.es.srt", SRT)
    subs = tmp_path / "Subs"
    subs.mkdir()
    _write(subs, "Movie.de.srt", SRT)

    found = discover_subtitles(str(media))
    languages = {item.language for item in found}
    assert {"English", "Spanish", "German"} <= languages
    # SRT files sort before nothing else and the sidecar folder is labelled.
    assert all(item.path.endswith(".srt") for item in found)
    assert any("Subs" in item.label for item in found)


def test_manager_auto_load_and_cue_lookup(tmp_path):
    media = tmp_path / "Movie.mkv"
    media.write_bytes(b"x")
    _write(tmp_path, "Movie.en.srt", SRT)

    manager = SubtitleManager()
    assert manager.auto_load(str(media), preferred_language="English") is True
    assert len(manager.cues) == 2

    assert manager.text_at(2.0) == "Hello there"
    assert manager.text_at(5.0) == "Second line\nwith wrap"
    # Seek backwards to reuse the binary-search path.
    assert manager.text_at(2.0) == "Hello there"
    assert manager.text_at(0.0) == ""

    manager.visible = False
    assert manager.text_at(2.0) == ""
    manager.visible = True

    manager.offset(1.0)
    assert manager.text_at(2.5) == "Hello there"


def test_manager_clear(tmp_path):
    media = tmp_path / "Movie.mkv"
    media.write_bytes(b"x")
    manager = SubtitleManager()
    manager.auto_load(str(media))
    assert manager.cues == []
    manager.clear()
    assert manager.files == []
