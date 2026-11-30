"""运行配置：输入输出、规则集、任务与模型/工具路径。"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# ASR 同音/近音归一表：识别结果 -> 规范写法
DEFAULT_LEXICON: dict[str, str] = {
    "篮队": "蓝队",
    "懒队": "蓝队",
    "兰队": "蓝队",
    "男队": "蓝队",
    "宏队": "红队",
    "洪队": "红队",
}

# 文件名关键字 -> 队伍：文件名含 blue 只剪蓝队，含 red 只剪红队
DEFAULT_TEAM_BY_NAME: dict[str, str] = {
    "blue": "蓝队",
    "red": "红队",
}


@dataclass
class Rule:
    """一个关键词及其截取参数：每个词各自的前置、收尾、去重窗口。"""

    phrase: str
    pre: float = 15.0
    post: float = 0.3
    dedup: float = 10.0

    def describe(self) -> dict:
        return asdict(self)


@dataclass
class RuleSet:
    """一次剪辑任务的全部判定规则。"""

    rules: list[Rule] = field(default_factory=lambda: [Rule("进球了")])
    near: list[str] = field(default_factory=list)
    lexicon: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LEXICON))
    team_by_name: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_TEAM_BY_NAME))

    @classmethod
    def from_phrases(cls, phrases: list[str], pre: float = 15.0, post: float = 0.3,
                     dedup: float = 10.0) -> "RuleSet":
        """一组关键词共用同一套时间参数（CLI / 旧调用方式的入口）。"""
        return cls(rules=[Rule(phrase=p, pre=pre, post=post, dedup=dedup) for p in phrases])

    @property
    def phrases(self) -> list[str]:
        return [rule.phrase for rule in self.rules]

    def describe(self) -> dict:
        return {
            "rules": [rule.describe() for rule in self.rules],
            "near": self.near,
            "lexicon": self.lexicon,
            "team_by_name": self.team_by_name,
        }


@dataclass
class Task:
    """一个待处理任务：源目录 + 输出目录 + 该批关键词规则。"""

    source: Path
    output: Path
    rules: RuleSet = field(default_factory=RuleSet)
    name: str = ""

    def label(self) -> str:
        return self.name or Path(self.source).name or str(self.source)

    def describe(self) -> dict:
        return {
            "name": self.label(),
            "source": str(self.source),
            "output": str(self.output),
            "rules": self.rules.describe(),
        }


DEFAULT_MODEL_DIR = (Path.home() / ".cache" / "models"
                     / "faster-whisper-large-v3-turbo-ct2")


def _default_model() -> str:
    """优先 ASR_MODEL 环境变量，其次本地缓存的模型目录，最后才用在线模型名。"""
    env = os.environ.get("ASR_MODEL")
    if env:
        return env
    candidates = []
    if getattr(sys, "frozen", False):  # 打包后允许把模型放在 exe 同级的 models 下
        candidates.append(Path(sys.executable).parent / "models"
                          / "faster-whisper-large-v3-turbo-ct2")
    candidates.append(DEFAULT_MODEL_DIR)
    for candidate in candidates:
        if candidate.is_dir():
            return str(candidate)
    return "large-v3-turbo"


@dataclass
class Settings:
    """一次运行的全局设置；多任务时作为模板，逐任务替换目录与规则。"""

    input_dir: Path
    output_dir: Path
    work_dir: Path
    rules: RuleSet = field(default_factory=RuleSet)
    model: str = field(default_factory=_default_model)
    device: str = field(default_factory=lambda: os.environ.get("ASR_DEVICE", "cuda"))
    compute_type: str = field(default_factory=lambda: os.environ.get("ASR_COMPUTE_TYPE", "float16"))
    language: str = "zh"
    ffmpeg: str = ""
    ffprobe: str = ""
    crf: int = 18
    preset: str = "fast"
    dry_run: bool = False
    fresh: bool = False
    per_task_cache: bool = True
    db_path: Path | None = None

    def resolve_tools(self) -> None:
        """定位 ffmpeg / ffprobe，优先显式配置，其次 FFMPEG_DIR，最后 PATH。"""
        if not self.ffmpeg:
            self.ffmpeg = _find_tool("ffmpeg")
        if not self.ffprobe:
            self.ffprobe = _find_tool("ffprobe")

    @property
    def model_tag(self) -> str:
        """模型短标识，用于缓存文件名。"""
        name = Path(self.model).name or self.model
        return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)[:40]


def _find_tool(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    candidates: list[Path] = []
    ff_dir = os.environ.get("FFMPEG_DIR", "")
    if ff_dir:
        candidates.append(Path(ff_dir) / exe)
    if getattr(sys, "frozen", False):  # 打包后优先用 exe 同级的 ffmpeg
        base = Path(sys.executable).parent
        candidates += [base / exe, base / "bin" / exe]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(
        f"未找到 {name}，请安装 ffmpeg 或用 --ffmpeg/--ffprobe 指定路径，也可设置 FFMPEG_DIR"
    )
