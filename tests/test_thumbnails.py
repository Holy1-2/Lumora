"""Thumbnail generation tests (cover extraction, disk cache, failure signal)."""

from __future__ import annotations

from PIL import Image

from library.thumbnails import ThumbnailSignals, ThumbnailTask


def test_image_thumbnail_writes_real_cover(qapp, tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (800, 600), (220, 90, 40)).save(source, "JPEG")
    output = tmp_path / "cache" / "photo.jpg"

    signals = ThumbnailSignals()
    ready: list[tuple[int, str, object]] = []
    failed: list[tuple[int, str]] = []
    signals.ready.connect(lambda media_id, path, image: ready.append((media_id, path, image)))
    signals.failed.connect(lambda media_id, path: failed.append((media_id, path)))

    media = {
        "id": 0,
        "path": str(source),
        "kind": "image",
        "title": "photo",
        "name": "photo.jpg",
    }
    ThumbnailTask(database=None, media=media, output=output, signals=signals).run()

    assert failed == []
    assert output.exists() and output.stat().st_size > 0
    assert len(ready) == 1
    assert (ready[0][2].width(), ready[0][2].height()) == (640, 360)

    # A real cover must carry the source colours; the dark placeholder would not.
    with Image.open(output) as generated:
        assert generated.convert("RGB").getpixel((320, 180)) == (220, 90, 40)
