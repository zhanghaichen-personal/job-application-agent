"""单独开一个进程来选文件。页面进程里直接弹窗口会失败。"""

from __future__ import annotations

import sys


def main() -> int:
    probe = len(sys.argv) > 1 and sys.argv[1] == "--probe"
    title = "选择文件" if probe or len(sys.argv) < 2 else sys.argv[1]
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        return 1
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        if probe:
            chosen = "ok"
        else:
            chosen = filedialog.askopenfilename(
                title=title,
                filetypes=[("Markdown", "*.md"), ("所有文件", "*.*")],
            )
    finally:
        try:
            root.destroy()
        except Exception:
            pass
    sys.stdout.buffer.write((chosen or "").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
