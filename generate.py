"""Double-click to manage skins, or run python generate.py --help for the CLI."""

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from skins_generator import VERSION
from skins_generator.generator import generate


def choose_game() -> Path | None:
    import tkinter as tk
    from tkinter.filedialog import askdirectory

    root = tk.Tk()
    root.withdraw()
    try:
        folder = askdirectory(parent=root, title="选择 Don't Starve Together 根目录（包含 data）", mustexist=True)
    finally:
        root.destroy()
    return Path(folder) if folder else None


def configure_logging() -> Path:
    path = Path.cwd() / "skins_generator.log"
    try:
        log = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        path = Path(tempfile.gettempdir()) / "skins_generator.log"
        log = logging.FileHandler(path, encoding="utf-8")
    log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[log, logging.StreamHandler()])
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="从饥荒联机版目录生成 Local Collection Skins")
    parser.add_argument("game", nargs="?", type=Path, help="游戏根目录。无参数时打开皮肤管理器")
    parser.add_argument("--gui", action="store_true", help="打开皮肤管理器，可同时指定游戏目录")
    parser.add_argument("-o", "--output", type=Path, help="目标模组目录，默认写入游戏的 mods/Local Collection Skins")
    parser.add_argument("--filter", type=Path, help="可选 UTF-8 名单，每行一个皮肤 ID 或中文名")
    parser.add_argument("--from-tmp", type=Path, help="仅用已有 tmp 数据预览脚本，必须指定空的输出目录")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if args.gui and (args.from_tmp or args.filter or args.output):
        parser.error("--gui 只能与游戏目录一起使用")
    if args.from_tmp is not None and (args.game is not None or args.output is None):
        parser.error("--from-tmp 必须配合 --output 使用，且不能同时指定游戏目录")

    path = configure_logging()
    try:
        if args.gui or len(sys.argv) == 1:
            from skins_generator.ui import launch
            return launch(args.game)
        if args.game is None and args.from_tmp is None:
            args.game = choose_game()
            if args.game is None:
                logging.info("已取消。")
                return 0
        logging.info("生成器 %s，输入目录 %s", VERSION, args.game or args.from_tmp)
        result = generate(args.game, args.output, filter_file=args.filter, from_tmp=args.from_tmp)
        if args.from_tmp:
            logging.info("已生成离线预览，未打包动画或复制游戏资源，不能直接安装。")
        logging.info("完成。皮肤 %d，服装 %d，动画包 %d，复制资源 %d。",
                     result.prefabs, result.clothing, result.archives, result.copied_files)
        logging.info("输出目录 %s", result.output)
        return 0
    except Exception as exc:
        logging.exception("生成失败，%s", exc)
        logging.error("日志保存在 %s", path)
        if args.gui or len(sys.argv) == 1:
            from tkinter import messagebox
            messagebox.showerror("无法启动皮肤管理器", f"{exc}\n日志保存在 {path}")
        return 1


if __name__ == "__main__":
    # Windows may default to GBK when a caller captures a frozen EXE's output.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
