"""双击启动的入口。批处理文件只调用这个英文文件名，避免 Windows 读错中文。"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path


def main() -> int:
    target = Path(__file__).resolve().parent / "程序" / "launch.py"
    if not target.is_file():
        print("找不到程序文件：", target)
        print("请确认「程序」文件夹还在，并且里面有 launch.py。")
        return 1
    try:
        runpy.run_path(str(target), run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None or code == 0:
            return 0
        if isinstance(code, int):
            return code
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
