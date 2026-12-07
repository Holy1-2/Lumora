"""Episode parsing and auto-next ordering."""

from __future__ import annotations

from pathlib import Path

from services.auto_next import (
    AutoNextService,
    episode_display_name,
    find_next_episode,
    parse_episode,
)


def test_parse_standard_naming():
    info = parse_episode("Severance.S02E03.WEB-DL.mkv")
    assert info is not None
    assert (info.season, info.episode) == (2, 3)
    assert info.prefix == "severance"
    assert info.label == "S02 E03"


def test_parse_alternate_naming():
    cross = parse_episode("The Bear - 1x04 - Dogs.mkv")
    assert cross is not None and (cross.season, cross.episode) == (1, 4)

    word = parse_episode("Season 3 Episode 7.mp4")
    assert word is not None and (word.season, word.episode) == (3, 7)

    episode = parse_episode("Episode 05.mkv")
    assert episode is not None and episode.season is None and episode.episode == 5

    part = parse_episode("Lecture Part 2.mp4")
    assert part is not None and part.episode == 2


def test_non_episode_returns_none():
    assert parse_episode("Blade Runner 2049.mkv") is None
    assert parse_episode("holiday.mp4") is None


def test_find_next_episode_in_order(tmp_path):
    (tmp_path / "Show.S01E01.mkv").write_bytes(b"x")
    (tmp_path / "Show.S01E02.mkv").write_bytes(b"x")
    (tmp_path / "Show.S01E03.mkv").write_bytes(b"x")

    current = str(tmp_path / "Show.S01E01.mkv")
    assert Path(find_next_episode(current)).name == "Show.S01E02.mkv"
    current = str(tmp_path / "Show.S01E02.mkv")
    assert Path(find_next_episode(current)).name == "Show.S01E03.mkv"
    current = str(tmp_path / "Show.S01E03.mkv")
    assert find_next_episode(current) is None


def test_find_next_episode_respects_season(tmp_path):
    (tmp_path / "Show.S01E01.mkv").write_bytes(b"x")
    (tmp_path / "Show.S01E02.mkv").write_bytes(b"x")
    (tmp_path / "Show.S02E01.mkv").write_bytes(b"x")

    current = str(tmp_path / "Show.S01E02.mkv")
    assert find_next_episode(current) is None


def test_find_next_without_markers_uses_natural_sort(tmp_path):
    for name in ("Clip 1.mp4", "Clip 2.mp4", "Clip 10.mp4"):
        (tmp_path / name).write_bytes(b"x")
    current = str(tmp_path / "Clip 2.mp4")
    assert Path(find_next_episode(current)).name == "Clip 10.mp4"


def test_auto_next_service_queue_takes_priority(tmp_path):
    service = AutoNextService(enabled=True, delay=3)
    queue = ["a.mkv", "b.mkv", "c.mkv"]
    assert service.find_next("a.mkv", queue=queue, index=0) == "b.mkv"
    assert service.find_next("c.mkv", queue=queue, index=2) is None
    assert service.delay == 3


def test_episode_display_name():
    assert episode_display_name("Severance.S02E03.mkv").startswith("S02 E03 ·")
