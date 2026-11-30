"""打包入口：默认启动图形界面；带 --asr-worker 时切换成识别子进程。"""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--asr-worker":
        from goal_clipper.core.asr.worker import main as worker_main
        return worker_main(sys.argv[2:])
    from goal_clipper.app.main import main as gui_main
    gui_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
