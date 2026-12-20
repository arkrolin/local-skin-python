"""Read loose files or DST bundles and rewrite only the build name in each ZIP."""

import io
import logging
import shutil
import struct
from contextlib import ExitStack
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from . import PREFIX

logger = logging.getLogger(__name__)


class GameData:
    def __init__(self, game: Path):
        self.data = game / "data"
        self.stack = ExitStack()
        self.bundles = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def read(self, bundle: str, name: str) -> bytes:
        loose = self.data / name
        if loose.is_file():
            return loose.read_bytes()
        path = self.data / "databundles" / bundle
        try:
            if bundle not in self.bundles:
                self.bundles[bundle] = self.stack.enter_context(ZipFile(path))
            return self.bundles[bundle].read(name)
        except KeyError as exc:
            raise FileNotFoundError(f"{path} 缺少 {name}") from exc
        except BadZipFile as exc:
            raise ValueError(f"无法读取 {path} 中的 {name}，请检查压缩包") from exc

    def script(self, name: str) -> str:
        return self.read("scripts.zip", "scripts/" + name).decode("utf-8-sig")


def _rewrite_build(data: bytes, prefix: bytes) -> bytes:
    # BILD has a 16-byte header followed by a little-endian length, then the name.
    if len(data) < 20 or data[:4] != b"BILD":
        raise ValueError("build.bin 文件头不正确")
    length, = struct.unpack_from("<I", data, 16)
    if length == 0 or length > len(data) - 20:
        raise ValueError(f"build.bin 构建名长度无效 {length}")
    return data[:16] + struct.pack("<I", length + len(prefix)) + prefix + data[20:]


def rewrite_archive(raw: bytes, prefix: str) -> bytes:
    output = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(output, "w") as target:
        if source.namelist().count("build.bin") != 1:
            raise ValueError("动画包应包含一个 build.bin")
        target.comment = source.comment
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == "build.bin":
                data = _rewrite_build(data, prefix.encode("utf-8"))
            target.writestr(entry, data)
    return output.getvalue()


def write_archives(game: GameData, dest: Path, prefabs: dict, clothing: dict) -> int:
    names = {asset["originName"] for table in (prefabs, clothing) for attrs in table.values()
             for asset in attrs["assets"] if asset["ext"] == ".zip"}
    folder = dest / "anim/dynamic"
    folder.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(sorted(names), 1):
        source = f"anim/dynamic/{name}.zip"
        try:
            raw = game.read("anim_dynamic.zip", source)
            converted = rewrite_archive(raw, PREFIX)
        except (ValueError, BadZipFile) as exc:
            raise ValueError(f"处理 {source} 失败，{exc}") from exc
        (folder / f"{PREFIX}{name}.zip").write_bytes(converted)
        if i % 250 == 0 or i == len(names):
            logger.info("动画包 %d / %d", i, len(names))
    return len(names)


def copy_resources(game: GameData, dest: Path, prefabs: dict, clothing: dict) -> int:
    """Copy the exact files referenced by the selected Lua assets, once per target."""
    transfers = {}
    for table in (prefabs, clothing):
        for attrs in table.values():
            for asset in attrs["assets"]:
                ext = asset["ext"]
                if ext not in (".dyn", ".tex"):
                    continue
                folder = Path(asset["path"])
                source = folder / (asset["originName"] + ext)
                target = folder / (asset["name"] + ext)
                if any(p.anchor or ".." in p.parts for p in (source, target)):
                    raise ValueError(f"资源路径必须在数据目录内 {source} → {target}")
                if target in transfers and transfers[target] != source:
                    raise ValueError(f"多个不同的源文件指向 {target}")
                transfers[target] = source

    for i, (target, source) in enumerate(transfers.items(), 1):
        original = game.data / source
        output = dest / target
        output.parent.mkdir(parents=True, exist_ok=True)
        if original.is_file():
            shutil.copyfile(original, output)
        else:
            # DST stores e.g. anim/dynamic/... in databundles/anim_dynamic.zip.
            bundle = source.parent.as_posix().replace("/", "_") + ".zip"
            try:
                data = game.read(bundle, source.as_posix())
            except FileNotFoundError as exc:
                raise FileNotFoundError(f"找不到资源 {original}，资源包 {bundle} 中也未找到") from exc
            output.write_bytes(data)
        if i % 250 == 0 or i == len(transfers):
            logger.info("复制资源 %d / %d", i, len(transfers))
    return len(transfers)
