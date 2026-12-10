"""双击启动时使用。负责检查 Python、安装组件并打开本地页面。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
APP = Path(__file__).resolve().parent / "app.py"
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
REQUIREMENTS = ROOT / "requirements.txt"


def main() -> int:
    os.environ["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    os.environ.setdefault("PYTHONUTF8", "1")
    if sys.version_info < (3, 10):
        print("需要 Python 3.10 或更高版本。")
        print("当前版本是：", sys.version)
        print("请到 https://www.python.org/downloads/ 安装，并勾选 Add python.exe to PATH。")
        return 1
    if sys.platform != "win32":
        print("这个启动器是给 Windows 用的。")
        return 1
    try:
        if Path(sys.executable).resolve() != VENV_PYTHON.resolve():
            prepare_environment()
            return subprocess.call([str(VENV_PYTHON), str(Path(__file__).resolve())])
    except subprocess.CalledProcessError:
        print("组件安装失败。请检查网络后，重新双击启动文件。")
        print("如果是网络超时，也可以在这个文件夹打开终端后执行：")
        print(r".venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple")
        return 1
    except OSError as exc:
        print("启动失败：", exc)
        return 1

    print("正在打开「经历库更新」。")
    print("请不要关闭这个黑色窗口。关掉它，浏览器里的页面也会停。")
    print("如果浏览器没有自动打开，请看下面的 Local URL，把它复制到浏览器。")
    print()
    return subprocess.call(
        [sys.executable, "-m", "streamlit", "run", str(APP)],
        cwd=str(ROOT),
    )


def prepare_environment() -> None:
    if not VENV_PYTHON.exists():
        print("第一次运行，正在准备本机运行环境……")
        subprocess.check_call([sys.executable, "-m", "venv", str(ROOT / ".venv")])
    probe = subprocess.run(
        [str(VENV_PYTHON), "-c", "import streamlit, httpx"],
        capture_output=True,
    )
    if probe.returncode != 0:
        print("正在安装组件，第一次可能要几分钟，请不要关闭窗口……")
        subprocess.check_call(
            [str(VENV_PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS)]
        )


if __name__ == "__main__":
    sys.exit(main())
