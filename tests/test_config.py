"""Configuration: defaults, validation, persistence and recovery."""

from __future__ import annotations

import json

from app.config_manager import DEFAULT_CONFIG, ConfigManager


def test_defaults_match_schema(config):
    assert config.get("theme.accent") == "#00D6A3"
    assert config.get("playback.volume") == 80
    assert config.get("window.view_mode") == "grid"
    assert isinstance(config.get("shortcuts"), dict)


def test_set_and_persist(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    assert manager.set("playback.volume", 64)
    manager.flush()

    reloaded = ConfigManager(path)
    assert reloaded.get("playback.volume") == 64
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["playback"]["volume"] == 64


def test_numeric_clamping(config):
    config.set("playback.volume", 999)
    assert config.get("playback.volume") == 130
    config.set("playback.volume", -50)
    assert config.get("playback.volume") == 0
    config.set("theme.corner_radius", 100)
    assert config.get("theme.corner_radius") == 24


def test_invalid_choice_and_colour_are_rejected(config):
    config.set("theme.preset", "not-a-theme")
    assert config.get("theme.preset") == "onyx"
    config.set("theme.accent", "teal")
    assert config.get("theme.accent") == "#00D6A3"
    config.set("window.view_mode", "carousel")
    assert config.get("window.view_mode") == "grid"


def test_corrupt_file_is_backed_up_and_recovered(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ this is not json", encoding="utf-8")

    manager = ConfigManager(path)
    assert manager.recovered is True
    assert manager.get("theme.preset") == "onyx"

    backups = list(tmp_path.glob("config.corrupt-*.json"))
    assert backups, "the corrupt file should be preserved"
    # The new file must be valid JSON again.
    json.loads(path.read_text(encoding="utf-8"))


def test_custom_profile_round_trip(config, tmp_path):
    path = tmp_path / "profiles.json"
    manager = ConfigManager(path)
    manager.set("playback.volume", 42)
    assert manager.save_custom_profile("My Night")
    manager.flush()

    reloaded = ConfigManager(path)
    assert "My Night" in reloaded.all_profile_names()
    settings = reloaded.profile_settings("My Night")
    assert settings["playback"]["volume"] == 42


def test_apply_builtin_profile(config):
    actions = config.apply_profile("Cinema Mode")
    assert actions["fullscreen"] is True
    assert config.get("playback.auto_hide_ms") == 1100
    assert config.get("layout.active_profile") == "Cinema Mode"


def test_reset_section(config):
    config.set("playback.volume", 5)
    config.reset_section("playback")
    assert config.get("playback.volume") == DEFAULT_CONFIG["playback"]["volume"]


def test_update_and_deep_merge(config):
    config.set_nested({"playback": {"volume": 33}})
    assert config.get("playback.volume") == 33
    config.update({"playback.volume": 77, "theme.density": "compact"})
    assert config.get("playback.volume") == 77
    assert config.get("theme.density") == "compact"
