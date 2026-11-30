"""录制时间：文件名时间戳、时间换算、缓冲与画面时间码解析。"""

from pathlib import Path

from goal_clipper.core.timecode import (_from_filename, _parse_time,
                                        resolve_start_time, shift_time)


def test_filename_timestamp():
    start = _from_filename(Path("CAM_20261030195707_0001_D.mp4"))
    assert start is not None
    assert start.text == "2026-10-30 19:57:07"
    assert start.source == "filename"


def test_filename_without_timestamp():
    assert _from_filename(Path("1106 -2-blue.mp4")) is None
    assert _from_filename(Path("1106-1.mp4")) is None


def test_shift_time_across_midnight():
    assert shift_time("2026-11-06 23:59:58", 5) == "2026-11-07 00:00:03"
    assert shift_time("23:59:58", 5) == "00:00:03"
    assert shift_time("", 5) == ""


def test_parse_osd_text():
    assert _parse_time("2026-11-06 19:30:12") == "2026-11-06 19:30:12"
    assert _parse_time("2026/11/06 19:30") == "2026-11-06 19:30:00"
    assert _parse_time("19:30:12") == "19:30:12"
    assert _parse_time("没有时间码") == ""


def test_filename_result_is_cached(tmp_path):
    cache = tmp_path / ".goal_clipper"
    video = tmp_path / "CAM_20261030195707.mp4"
    video.write_bytes(b"x")

    first = resolve_start_time(video, "ffmpeg", "ffprobe", cache)
    assert first is not None and first.source == "filename"
    (cache / "timecode.json").exists()

    again = resolve_start_time(video, "ffmpeg", "ffprobe", cache)
    assert again is not None and again.text == first.text


def test_negative_result_short_circuits(tmp_path, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr("goal_clipper.core.timecode._from_metadata",
                        lambda *a: calls.append(1))
    monkeypatch.setattr("goal_clipper.core.timecode._from_osd",
                        lambda *a: calls.append(1))
    video = tmp_path / "1106-1.mp4"
    video.write_bytes(b"x")
    cache = tmp_path / "cache"

    assert resolve_start_time(video, "ffmpeg", "ffprobe", cache) is None
    assert resolve_start_time(video, "ffmpeg", "ffprobe", cache) is None
    assert len(calls) == 2  # 第二次直接命中“无时间码”缓存，不再扫描
