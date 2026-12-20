# 进球视频剪辑 GoalClipper

按现场喊话（如「蓝队进球了」「红队进球了」）自动定位进球时刻，向前后截取并批量导出成片的 Windows 桌面工具。

识别基于 [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（CTranslate2 加速），剪辑基于 ffmpeg，界面使用 tkinter，可打包为单文件目录形式的安装包或便携版。

## 功能特性

- **喊话定位**：语音转写带词级时间戳，命中关键词即记录时间点，两条 VAD/非 VAD 结果合并，减少漏识别
- **逐关键词参数**：每个关键词独立配置前置秒数、收尾秒数、去重窗口
- **多任务排队**：不同源目录 / 输出目录 / 关键词组合，按顺序依次执行
- **同音归一**：内置 `篮队 → 蓝队`、`洪队 → 红队` 等映射，减少识别错字导致的漏剪
- **拼音容错**：字符精确匹配失败时，按无声调拼音音节序列再匹配一次，`岚队进求了` 也能命中 `蓝队进球了`
- **文件名过滤**：文件名含 `blue` 只剪蓝队、含 `red` 只剪红队，适合双机位素材
- **画面时间码**：可选 OCR 识别画面中的时间标记，成片名使用真实时间；未安装 OCR 时自动跳过
- **片段核验**：导出后检测尾部音频响度，过滤掉几乎无声的无效片段
- **即时取消**：识别在独立子进程中运行，点取消直接结束进程，不用等当前句子解码完
- **缓存复用**：同一视频再次运行复用音频与转写结果，换关键词无需重新识别
- **成片命名**：`关键词_实际时间.mp4`，如 `蓝队进球了_2026-11-27_20-10-46.mp4`；无时间码时回退 `蓝队进球了_06m57s.mp4`
- **视频拼接**：独立功能，把多个视频按顺序合成一个；参数一致时直接复制流（无损、秒级完成），不一致时自动统一分辨率、帧率与音频后重编码

## 工作原理

```mermaid
flowchart LR
    A[扫描源目录视频] --> B[ffmpeg 抽取 16kHz 音频]
    B --> C[ASR 子进程转写 + 词级时间戳]
    C --> D[关键词匹配 / 同音归一 / 去重]
    D --> E[计算裁剪区间]
    E --> F[ffmpeg 裁剪导出]
    F --> G[响度核验]
    G --> H[成片 + CSV 清单]
```

## 系统与硬件要求

| 项目 | 要求 |
| --- | --- |
| 系统 | Windows 10 / 11 64 位（不支持 32 位、macOS、Linux） |
| CPU | 4 核及以上（无 NVIDIA 显卡时走 CPU 推理） |
| 内存 | 最低 8 GB，推荐 16 GB，4K 长视频建议 32 GB |
| 显卡 | 非必需。NVIDIA 显存 ≥ 4 GB 可启用 fp16 加速，无需单独安装 CUDA Toolkit |
| 磁盘 | 程序 + 模型约 2.2 GB；缓存约 2 MB/分钟音频 |
| 参考速度 | RTX 3060 级别：6 分钟视频约 30–40 秒；纯 CPU 约为显卡的 1/3–1/5 |

## 使用方式

### 一、安装包（推荐，已内置模型）

安装包为 `Setup-GoalClipper-*-full.exe`，内置识别模型与 ffmpeg，离线可装，无需 Python 环境。

1. 双击安装，默认目录 `%LOCALAPPDATA%\Programs\GoalClipper`，免管理员权限
2. 桌面 / 开始菜单启动「进球视频剪辑」
3. 首次运行若遇 SmartScreen 提示，点「更多信息」→「仍要运行」
4. 卸载：开始菜单「卸载 进球视频剪辑」，会保留 `%APPDATA%\goal-clipper` 配置与缓存

### 二、便携版（zip）

解压整个 `GoalClipper` 文件夹到任意目录，双击 `GoalClipper.exe`。不要只拷贝单个 exe，它依赖同目录的 `_internal` 与 `bin`。

模型查找顺序：`exe同级\models\faster-whisper-large-v3-turbo-ct2` → `%USERPROFILE%\.cache\models\faster-whisper-large-v3-turbo-ct2` → 在线模型名。

### 三、源码运行

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e .

# 可选：画面时间码识别
.\.venv\Scripts\pip install rapidocr_onnxruntime opencv-python

# 启动图形界面
.\.venv\Scripts\python -m goal_clipper.app.main
```

需要本机可用的 `ffmpeg` / `ffprobe`（加入 PATH，或设置 `FFMPEG_DIR` 指向所在目录）。

## 界面流程

1. 任务卡片填写源目录、输出目录、关键词规则（关键词 + 前置 + 收尾 + 去重）
2. 「+ 新建任务」可添加多个任务，按顺序执行
3. 「开始处理」，底部显示总进度，可随时「取消」
4. 结果表格显示喊话时间、实际时间、队伍、裁剪区间、时长、状态；双击「已导出」行预览片段
5. 「导出清单」生成 UTF-8 CSV，Excel 可直接打开
6. 「视频拼接」打开独立窗口：添加视频或整个文件夹（含子文件夹），用上移/下移调整顺序，指定输出文件后开始；拼接中可随时取消，不会留下半成品

参数默认值：前置 10 秒、收尾 0.5 秒、去重 5 秒。

配置自动保存到 `%APPDATA%\goal-clipper\ui_state.json`，也可「保存配置 / 载入配置」为独立 JSON。

## 命令行用法

```powershell
# 只扫描命中时间点
goal-clipper scan --input "D:\footage\input" --phrases 蓝队进球了 红队进球了

# 单任务出片（所有关键词共用一套时间参数）
goal-clipper run --input "D:\footage\input" --output "D:\footage\output" `
  --phrases 蓝队进球了 --pre 10 --post 0.5 --dedup 5

# 多任务，逐关键词参数，并导出命中清单
goal-clipper run --tasks tasks.json --csv hits.csv

# 视频拼接：按参数顺序合成一个，参数一致时自动无损复制
goal-clipper concat --inputs "D:\a.mp4" "D:\b.mp4" "D:\c.mp4" --output "D:\merged.mp4"

# 强制重编码拼接（不同分辨率/帧率，或想统一编码参数）
goal-clipper concat --inputs "D:\a.mp4" "D:\b.mp4" --output "D:\merged.mp4" --mode encode
```

`tasks.json`：

```json
{
  "tasks": [
    {
      "name": "1106 蓝队",
      "source": "D:\\footage\\1106\\input",
      "output": "D:\\footage\\1106\\output",
      "rules": [
        { "phrase": "蓝队进球了", "pre": 12, "post": 0.3, "dedup": 5 },
        { "phrase": "红队进球了", "pre": 8, "post": 0.2, "dedup": 6 }
      ]
    }
  ]
}
```

常用参数：`--model`（模型名或本地目录）、`--device cuda|cpu`、`--compute-type float16|int8`、`--work`（统一缓存目录）、`--fresh`（忽略缓存重新识别）、`--crf`/`--preset`（x264 质量）。

## 输出与缓存

- 成片：输出目录下 `关键词_实际时间.mp4`
- 缓存：各源目录下的隐藏目录 `.goal_clipper`（16 kHz 音频、转写 JSON、SQLite）；删除即可强制重新识别
- ffmpeg 编码默认 `libx264 -crf 18 -preset fast`，音频直接拷贝

## 从源码打包

项目附带打包脚本（Windows）：

```powershell
# 1. 生成多尺寸图标
python packaging\make_icon.py

# 2. PyInstaller 打包（onedir + windowed）
python -m PyInstaller --noconfirm --clean --windowed --name GoalClipper `
  --icon assets\app.ico --add-data "assets/app.ico;assets" `
  --collect-data faster_whisper --collect-data rapidocr_onnxruntime `
  --collect-submodules pypinyin `
  --collect-binaries ctranslate2 --collect-data ctranslate2 `
  --hidden-import onnxruntime --hidden-import cv2 `
  --exclude-module matplotlib --exclude-module pandas `
  --exclude-module PyQt5 --exclude-module PySide6 launcher.py

# 3. 复制 ffmpeg 及其依赖 DLL 到 dist\GoalClipper\bin
python packaging\collect_ffmpeg.py "<ffmpeg 所在目录>" "dist\GoalClipper\bin"

# 4. 可选：放入本地模型
#    dist\GoalClipper\models\faster-whisper-large-v3-turbo-ct2\

# 5. 编译安装包（Inno Setup）
ISCC.exe packaging\GoalClipper.iss
```

同一份 exe 通过 `--asr-worker` 参数复用为 ASR 子进程，无需额外可执行文件。

## 项目结构

```
goal_clipper/
  app/            图形界面
  core/asr/       转写引擎、子进程 worker、同音归一
  core/media/     音频抽取、探测、裁剪、响度核验、视频拼接
  core/orchestrator/  流水线、调度、缓存、取消控制
  core/rules/     关键词匹配、去重、队伍过滤
  store/          SQLite 数据模型
packaging/        图标、ffmpeg 收集、Inno Setup 脚本、安装说明
tests/            规则、导出、配置与端到端测试
```

## 测试

```powershell
python -m pytest -q
```

## 已知限制

- 仅支持 Windows
- 依赖现场喊话清晰度；观众噪声大或说法与关键词不一致时可能漏检，建议先用 `scan` 复核
- 程序未做代码签名，首次运行会有 SmartScreen 提示
- 无 NVIDIA 显卡时自动回退 CPU int8，功能完整但速度较慢
