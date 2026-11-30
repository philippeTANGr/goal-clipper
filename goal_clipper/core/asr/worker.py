"""ASR 独立子进程入口。

模型加载与解码都发生在该进程内，父进程不再需要等它把当前句子跑完：
直接 terminate 即可无条件中断。进度以 JSON 行写入 --events 指定的文件
（打包成无控制台的 exe 后 stdout 不可用），最终片段写入 --out，
避免大量数据走管道。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wav", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--compute-type", default="float16")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--out", required=True)
    parser.add_argument("--events", default="", help="JSON 行事件文件，留空则写 stdout")
    args = parser.parse_args(argv)

    events_path = Path(args.events) if args.events else None

    def emit(payload: dict) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        if events_path is not None:
            with open(events_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
        else:
            print(line, flush=True)

    try:
        from faster_whisper import WhisperModel

        from goal_clipper.core.asr.engine import iter_pass, read_wav

        audio = read_wav(Path(args.wav))
        total = max(1e-6, len(audio) / 16000.0)

        try:
            model = WhisperModel(args.model, device=args.device,
                                 compute_type=args.compute_type)
        except Exception as exc:
            if args.device == "cpu":
                raise RuntimeError(
                    f"模型加载失败（{args.model}）：请把本地模型目录传给 --model，"
                    f"或设置 ASR_MODEL 环境变量。{exc}") from exc
            if sys.stderr is not None:
                print(f"回退 CPU int8: {exc}", file=sys.stderr, flush=True)
            try:
                model = WhisperModel(args.model, device="cpu", compute_type="int8")
            except Exception as cpu_exc:
                raise RuntimeError(
                    f"模型加载失败（{args.model}）：请把本地模型目录传给 --model，"
                    f"或设置 ASR_MODEL 环境变量。{cpu_exc}") from cpu_exc

        emit({"type": "ready"})
        merged: dict[tuple, dict] = {}
        for pass_index, vad in enumerate((True, False)):
            for seg in iter_pass(model, audio, vad, args.language):
                key = (round(seg["s"], 1), round(seg["e"], 1), seg["text"])
                merged.setdefault(key, seg)
                reach = min(1.0, max(0.0, float(seg["e"]) / total))
                emit({"type": "progress", "value": (pass_index + reach) / 2})

        segments = sorted(merged.values(), key=lambda s: s["s"])
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(segments, fh, ensure_ascii=False)
        emit({"type": "done", "count": len(segments)})
        return 0
    except Exception as exc:
        emit({"type": "error", "msg": str(exc)[:500]})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
