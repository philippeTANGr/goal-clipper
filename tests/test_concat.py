"""视频拼接：参数一致性判断与滤镜图构造。"""

from __future__ import annotations

from goal_clipper.core.media.concat import (MediaInfo, build_filter, can_stream_copy)


def _info(width=1920, height=1080, fps=30.0, audio=True, vcodec="h264",
          acodec="aac", duration=10.0) -> MediaInfo:
    return MediaInfo(duration=duration, width=width, height=height, fps=fps,
                     has_audio=audio, vcodec=vcodec, acodec=acodec)


def test_stream_copy_when_params_match():
    assert can_stream_copy([_info(), _info(duration=5.0)])


def test_stream_copy_rejects_different_size_or_codec():
    assert not can_stream_copy([_info(), _info(width=1280, height=720)])
    assert not can_stream_copy([_info(), _info(vcodec="hevc")])
    assert not can_stream_copy([_info(), _info(acodec="mp3")])


def test_stream_copy_rejects_different_fps():
    assert not can_stream_copy([_info(fps=30.0), _info(fps=25.0)])
    assert can_stream_copy([_info(fps=29.97), _info(fps=29.97)])


def test_build_filter_unifies_canvas_and_fills_silence():
    graph, width, height, fps = build_filter([
        _info(width=1920, height=1080, fps=30.0),
        _info(width=1280, height=720, fps=25.0, audio=False, duration=4.0),
    ])
    assert (width, height) == (1920, 1080)
    assert fps == 30.0
    assert graph.count("scale=1920:1080") == 2
    assert "anullsrc" in graph
    assert "concat=n=2:v=1:a=1[v][a]" in graph


def test_build_filter_uses_even_canvas():
    _, width, height, _ = build_filter([_info(width=1281, height=721)])
    assert (width, height) == (1280, 720)
