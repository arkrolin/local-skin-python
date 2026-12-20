"""Generate into a temporary directory before touching a previous installation."""

import logging
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import MOD_NAME, PREFIX
from .assets import GameData, copy_resources, write_archives
from .catalog import load_catalog
from .render import LOAD_LISTS, RESOURCE, render

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Result:
    output: Path
    prefabs: int
    clothing: int
    archives: int
    backup: Path | None
    copied_files: int = 0


def _check_output(dest: Path) -> None:
    if dest.resolve().is_relative_to(RESOURCE.resolve()):
        raise FileExistsError(f"输出目录不能位于生成器的资源目录内 {dest}")
    if dest.is_symlink() or getattr(dest, "is_junction", lambda: False)():
        raise FileExistsError(f"输出目录不能是链接 {dest}")
    if not dest.exists():
        return
    if not dest.is_dir():
        raise FileExistsError(f"输出位置已存在文件 {dest}")
    if any(dest.iterdir()) and not all((dest / name).is_file() for name in (
        "skinloader/skinloader.lua", "localskinmain.lua", "scripts/prefabs/kleiskinprefabs.lua"
    )):
        raise FileExistsError(f"输出目录有其他内容，请指定空目录 {dest}")


def _rename_directory(source: Path, dest: Path) -> None:
    # Windows can briefly hold files open after a large batch of writes.
    for attempt in range(26):
        try:
            source.rename(dest)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 25:
                raise
            if attempt in (0, 10, 20):
                logger.warning("Windows 暂时无法重命名目录 %s，正在重试", source)
            time.sleep(min(0.1 * 2**attempt, 2.0))


def _publish(staging: Path, dest: Path) -> Path | None:
    _check_output(dest)
    backup = None
    if dest.exists():
        if any(dest.iterdir()):
            root = dest.parent.parent if dest.parent.name.lower() == "mods" else dest.parent
            backups = root / "skins_generator_backups"
            backups.mkdir(exist_ok=True)
            backup = backups / (dest.name + datetime.now().strftime("-%Y%m%d-%H%M%S-%f"))
            _rename_directory(dest, backup)
            logger.info("旧版本已备份到 %s", backup)
        else:
            dest.rmdir()
    try:
        _rename_directory(staging, dest)
    except OSError:
        if backup is not None:
            _rename_directory(backup, dest)
        raise
    return backup


def _active(prefabs: dict, clothing: dict, selected_ids: set[str] | None):
    """Limit the two registration lists without limiting the installed assets."""
    if selected_ids is None:
        return prefabs, clothing
    if not selected_ids:
        raise ValueError("请至少勾选一款皮肤")
    unknown = selected_ids - prefabs.keys() - clothing.keys()
    if unknown:
        raise ValueError(f"皮肤库已变化，请刷新后重新选择。找不到 {min(unknown)}")

    def select(items):
        active = {}
        for key in sorted(selected_ids & items.keys()):
            attrs = items[key].copy()
            if "granted_items" in attrs:
                attrs["granted_items"] = [k for k in attrs["granted_items"] if k in selected_ids]
            active[key] = attrs
        return active

    return select(prefabs), select(clothing)


def apply_selection(game: Path, selected_ids: set[str]) -> Result:
    """Only replace the two Lua lists. Keep the complete animation library in place."""
    game = game.resolve()
    dest = game / "mods" / MOD_NAME
    _check_output(dest)
    main = dest / "modmain.lua"
    if not main.is_file() or f'"{PREFIX}"' not in main.read_text(encoding="utf-8"):
        raise FileNotFoundError("请先安装或更新模组，确保资源前缀与当前版本一致")
    with GameData(game) as source:
        active = _active(*load_catalog(source.script), selected_ids)
    for table in active:
        for attrs in table.values():
            for asset in attrs["assets"]:
                path = dest / asset["path"] / (asset["name"] + asset["ext"])
                if not path.is_file():
                    raise FileNotFoundError(f"缺少 {path.name}，请先更新模组")

    with tempfile.TemporaryDirectory(prefix=".selection-", dir=dest.parent) as temp:
        staging = Path(temp)
        render(staging, *active, lists_only=True)
        # Save both originals before replacing either script.
        for rel in LOAD_LISTS.values():
            shutil.copy2(dest / rel, staging / (rel + ".old"))
        changed = []
        try:
            for rel in LOAD_LISTS.values():
                (staging / rel).replace(dest / rel)
                changed.append(rel)
        except OSError:
            for rel in reversed(changed):
                (staging / (rel + ".old")).replace(dest / rel)
            raise
    return Result(dest, len(active[0]), len(active[1]), 0, None)


def generate(game: Path | None, output: Path | None = None, *,
             filter_file: Path | None = None, from_tmp: Path | None = None,
             selected_ids: set[str] | None = None) -> Result:
    """A game root creates a complete mod. A flattened tmp directory renders a preview."""
    if selected_ids is not None and filter_file is not None:
        raise ValueError("请使用界面勾选或命令行筛选文件中的一种")
    if (game is None) == (from_tmp is None):
        raise ValueError("请指定游戏根目录或离线 tmp 目录，两者只能选一个")
    if game is not None:
        game = Path(game).resolve()
        if not (game / "data").is_dir():
            raise FileNotFoundError(f"找不到 {game / 'data'}，请选择游戏根目录")
        if output is None:
            output = game / "mods" / MOD_NAME
    if output is None:
        raise ValueError("离线预览需要 --output 指定独立目录")
    dest = Path(output).absolute()
    _check_output(dest)
    if from_tmp is not None and dest.exists() and any(dest.iterdir()):
        raise FileExistsError("离线预览只能写入空目录")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".skins-", dir=dest.parent) as temp:
        staging = Path(temp) / "mod"
        shutil.copytree(RESOURCE / "source", staging)
        archives = 0
        copied_files = 0
        if from_tmp is not None:
            def read_cached(name):
                return (Path(from_tmp) / Path(name).name).read_text(encoding="utf-8-sig")

            prefabs, clothing = load_catalog(read_cached, filter_file)
            active = _active(prefabs, clothing, selected_ids)
            render(staging, *active)
        else:
            with GameData(game) as source:
                prefabs, clothing = load_catalog(source.script, filter_file)
                active = _active(prefabs, clothing, selected_ids)
                render(staging, *active)
                copied_files = copy_resources(source, staging, prefabs, clothing)
                archives = write_archives(source, staging, prefabs, clothing)
            version = game / "version.txt"
            if version.is_file():
                (staging / "game_version.txt").write_text(
                    version.read_text(encoding="utf-8-sig").strip(), encoding="utf-8")

        backup = _publish(staging, dest)
    return Result(dest, len(active[0]), len(active[1]), archives, backup, copied_files)
