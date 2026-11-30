"""ASR 引擎（进程内实现）。

双遍转写（带 VAD / 不带 VAD）取并集：带 VAD 会截断喊叫导致漏检，
不带 VAD 的一遍负责补回。默认运行路径是 remote.RemoteTranscriber——
它在独立子进程里复用本模块的解码逻辑，父进程可以随时终止。

本文件同时提供 read_wav / iter_pass，供子进程直接调用。
"""

from __future__ import annotations

import json
import wave
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

import numpy as np

from ...errors import OperationCanceled
from ...log import get


class AsrEngine(Protocol):
    """流水线依赖的最小识别接口，便于替换为桩或远程实现。"""

    def transcribe(self, wav_path: Path,
                   on_progress: Callable[[float], None] | None = None,
                   should_cancel: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        ...


class Transcriber:
    def __init__(self, model: str, device: str = "cuda", compute_type: str = "float16",
                 language: str = "zh"):
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = None

    def _load(self):
        if self._model is not None:
            return self._model
        from faster_whisper import WhisperModel

        try:
            self._model = WhisperModel(self.model_name, device=self.device,
                                       compute_type=self.compute_type)
        except Exception as exc:  # GPU 不可用时退到 CPU，保证骨架在任意机器可跑
            if self.device == "cpu":
                raise
            get().warning("ASR 使用 %s/%s 失败，回退 CPU int8：%s",
                          self.device, self.compute_type, exc)
            self.device, self.compute_type = "cpu", "int8"
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, wav_path: Path,
                   on_progress: Callable[[float], None] | None = None,
                   should_cancel: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        """双遍转写后返回按起点排序的片段列表。"""
        audio = read_wav(wav_path)
        total = max(1e-6, len(audio) / 16000.0)
        merged: dict[tuple, dict] = {}
        for pass_index, vad in enumerate((True, False)):
            for seg in iter_pass(self._load(), audio, vad, self.language):
                if should_cancel and should_cancel():
                    raise OperationCanceled()
                key = (round(seg["s"], 1), round(seg["e"], 1), seg["text"])
                merged.setdefault(key, seg)
                if on_progress:
                    reach = min(1.0, max(0.0, float(seg["e"]) / total))
                    on_progress((pass_index + reach) / 2)
        return sorted(merged.values(), key=lambda s: s["s"])


def iter_pass(model, audio: np.ndarray, vad: bool, language: str) -> Iterator[dict[str, Any]]:
    """跑一遍转写，逐段产出带词级时间戳的片段。"""
    segments, _info = model.transcribe(
        audio,
        language=language,
        task="transcribe",
        beam_size=5,
        vad_filter=vad,
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    for seg in segments:
        text = (seg.text or "").strip()
        if not text:
            continue
        words = [
            {"w": (w.word or "").strip(), "s": round(w.start, 3), "e": round(w.end, 3)}
            for w in (seg.words or [])
            if (w.word or "").strip()
        ]
        yield {"s": round(seg.start, 3), "e": round(seg.end, 3), "text": text, "words": words}


def read_wav(path: Path) -> np.ndarray:
    """用标准库解码，绕开 PyAV 在部分环境下损坏的问题。"""
    with wave.open(str(path), "rb") as wf:
        if wf.getnchannels() != 1:
            raise RuntimeError(f"期望单声道 wav: {path}")
        frames = wf.readframes(wf.getnframes())
        width = wf.getsampwidth()
    if width != 2:
        raise RuntimeError(f"期望 16bit wav: {path}")
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def load_transcript(path: Path) -> list[dict[str, Any]] | None:
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_transcript(path: Path, segments: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(segments, fh, ensure_ascii=False)
