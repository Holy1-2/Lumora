"""Shared helpers: kinds, formatting, sorting and fuzzy matching."""

from __future__ import annotations

from app.utils import (
    clean_title,
    format_duration,
    format_duration_compact,
    format_size,
    fuzzy_score,
    kind_for_path,
    natural_key,
    natural_sort,
    path_key,
    safe_filename,
    supported_extension,
)


def test_kind_and_support():
    assert kind_for_path("movie.MKV") == "video"
    assert kind_for_path("song.flac") == "audio"
    assert kind_for_path("photo.jpeg") == "image"
    assert kind_for_path("paper.pdf") == "document"
    assert kind_for_path("archive.zip") is None
    assert supported_extension("notes.md") is True
    assert supported_extension("setup.exe") is False


def test_duration_formatting():
    assert format_duration(0) == "0:00"
    assert format_duration(65) == "1:05"
    assert format_duration(3725) == "1:02:05"
    assert format_duration(0, zero_as_dash=True) == "--:--"
    assert format_duration(None, zero_as_dash=True) == "--:--"
    assert format_duration_compact(59) == "59s"
    assert format_duration_compact(90) == "1m"
    assert format_duration_compact(3 * 3600 + 5 * 60) == "3h 05m"


def test_format_size_uses_units():
    assert format_size(0)
    assert "KB" in format_size(2048) or "kB" in format_size(2048)
    assert "MB" in format_size(5 * 1024 * 1024)


def test_natural_sorting():
    values = ["Episode 10.mkv", "Episode 2.mkv", "Episode 1.mkv"]
    assert natural_sort(values) == ["Episode 1.mkv", "Episode 2.mkv", "Episode 10.mkv"]
    assert natural_key("Track 9") == ["track ", 9, ""]


def test_clean_title():
    assert clean_title("My_Movie.File.mkv") == "My Movie File"
    assert clean_title("") == "Untitled"


def test_fuzzy_score_ranks_prefix_higher():
    assert fuzzy_score("amb", "Ambient Tone") > fuzzy_score("amb", "The Ambient Remix")
    assert fuzzy_score("zzz", "Ambient") == -1
    assert fuzzy_score("", "anything") == 1


def test_safe_filename_and_path_key():
    assert safe_filename("a:b/c?.txt") == "a b c .txt".replace("  ", " ").strip()
    assert safe_filename("   ") == "file"
    assert path_key("C:/Temp/File.MKV") == path_key("c:/temp/file.mkv")
