"""Regression tests for the Qt multimedia fallback video canvas."""

from __future__ import annotations

from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QVideoFrame, QVideoSink

from player.surface import VideoSurface


def test_surface_paints_frames_from_video_sink(qapp):
    """A frame delivered by QVideoSink must reach the canvas.

    The original implementation asked QVideoFrameFormat for ``size()`` (it
    exposes ``frameSize()``), which raised silently and left the stage black
    while audio played.  This test guards against that regression.
    """
    image = QImage(96, 54, QImage.Format.Format_RGB32)
    image.fill(QColor("#123456"))

    surface = VideoSurface()
    surface.resize(320, 180)
    sink = QVideoSink()
    surface._sink = sink
    sink.videoFrameChanged.connect(surface._on_frame)

    assert surface.has_frame() is False
    frame = QVideoFrame(image)
    assert frame.isValid()
    sink.setVideoFrame(frame)

    assert surface.has_frame() is True
    assert surface._frame.width() == 96
    assert surface._frame.height() == 54
    assert surface._frame_size.width() == 96
    assert surface._frame_size.height() == 54
    surface.deleteLater()
