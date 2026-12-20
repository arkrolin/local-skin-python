"""Read-only catalog browsing and per-installation selection preferences."""

import json
import logging
import os
import re
import string
from dataclasses import dataclass
from pathlib import Path

from . import MOD_NAME, PREFIX
from .assets import GameData
from .catalog import load_catalog
from .render import LOAD_LISTS

KINDS = {"base": "角色", "item": "物品", "body": "上衣", "hand": "手部", "legs": "裤装", "feet": "鞋履"}
RARITY = {
    "Elegant": "典雅",
    "Distinguished": "卓越",
    "Spiffy": "时髦",
    "Classy": "精致",
    "Loyal": "忠诚",
    "Event": "活动",
    "Timeless": "永恒",
    "Complimentary": "赠品",
    "ProofOfPurchase": "购买奖励",
    "Resurrected": "复刻",
}


def find_game() -> Path | None:
    """Look in Steam's configured library folders, plus common Windows locations."""
    folders = [Path(os.getenv("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam"]
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                folders.insert(0, Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        except OSError:
            pass
        for root in tuple(folders):
            try:
                vdf = (root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8")
            except OSError:
                continue
            folders.extend(
                Path(path.replace("\\\\", "\\")) for path in re.findall(r'"path"\s+"([^"]+)"', vdf)
            )
        folders.extend(Path(f"{d}:/SteamLibrary") for d in string.ascii_uppercase[2:8])
    for root in folders:
        game = root / "steamapps/common/Don't Starve Together"
        if (game / "data").is_dir():
            return game
    return None


def installed_ids(mod: Path) -> set[str]:
    """Read existing registrations without executing the user's Lua scripts."""
    result = set()
    for template, relative in LOAD_LISTS.items():
        file = mod / relative
        if not file.is_file():
            continue
        pattern = (
            r'CreatePrefabSkin\(\s*"' + re.escape(PREFIX) + r'(\w+)"'
            if template == "skinprefabs.tpl"
            else r"^\s*" + re.escape(PREFIX) + r"(\w+)\s*="
        )
        result.update(re.findall(pattern, file.read_text(encoding="utf-8-sig"), re.M))
    return result


class Preferences:
    def __init__(self, path: Path | None = None):
        if path is None:
            home = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
            path = home / "SkinsGenerator" / "selection.json"
        self.path = path
        self.data = {}
        if path.is_file():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and isinstance(saved.get("profiles"), dict):
                    self.data = saved
            except (ValueError, OSError):
                logging.warning("无法读取勾选记录，将读取模组当前的加载清单")

    @property
    def last_game(self) -> Path | None:
        name = self.data.get("last_game")
        return Path(name) if isinstance(name, str) and name else None

    def profile(self, game: Path) -> dict:
        return self.data.get("profiles", {}).get(os.path.normcase(str(game.resolve())), {}).copy()

    def save(self, game: Path, library) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        name = str(game.resolve())
        self.data["last_game"] = name
        self.data.setdefault("profiles", {})[os.path.normcase(name)] = library.snapshot()
        temp = self.path.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    kind: str
    group: str
    rarity: str
    builds: tuple[str, ...]
    search: str


@dataclass
class Library:
    entries: dict[str, Entry]
    version: str
    installed_version: str
    installed: set[str]
    selected: set[str]
    added: set[str]
    removed: set[str]
    installed_mod: bool

    def snapshot(self):
        return {
            "known": sorted(self.entries),
            "selected": sorted(self.selected),
            "version": self.version,
            "added": sorted(self.added),
        }

    def match(self, query="", category="all", group="") -> list[str]:
        terms = query.casefold().split()
        scope = {"selected": self.selected, "installed": self.installed, "new": self.added}.get(
            category
        )
        return [
            key
            for key, entry in self.entries.items()
            if (scope is None or key in scope)
            and (category not in KINDS or category == entry.kind)
            and (not group or group == entry.group)
            and all(term in entry.search for term in terms)
        ]

    def resources(self, keys) -> set[str]:
        return {build for key in keys for build in self.entries[key].builds}

    def import_ids(self, path: Path) -> tuple[set[str], set[str]]:
        wanted = {
            s.strip().removeprefix(PREFIX)
            for s in path.read_text(encoding="utf-8-sig").splitlines()
            if s.strip() and not s.lstrip().startswith("#")
        }
        ids = {k for k, e in self.entries.items() if k in wanted or e.name in wanted}
        return ids, wanted - ids - {self.entries[k].name for k in ids}

    def export_ids(self, path: Path):
        path.write_text("".join(key + "\n" for key in sorted(self.selected)), encoding="utf-8")


def _translations(source):
    try:
        po = source.script("languages/chinese_s.po")
    except FileNotFoundError:
        return {}, {}
    names, skins = {}, {}
    for table, key, label in re.findall(
        r'^msgctxt "STRINGS\.(SKIN_NAMES|NAMES|CHARACTER_NAMES)\.(\w+)"\s*'
        r'msgid [^\n]*\nmsgstr ("[^\n]*")',
        po,
        re.M,
    ):
        try:
            value = json.loads(label)
        except ValueError:
            continue
        if not value:
            continue
        if table == "SKIN_NAMES":
            skins[key] = value
        elif table == "NAMES":
            names[key.lower()] = value
        else:
            names.setdefault(key.lower(), value)
    return names, skins


def _version(path):
    return path.read_text(encoding="utf-8-sig").strip() if path.is_file() else ""


def scan(game: Path, profile: dict | None = None) -> Library:
    game = game.resolve()
    with GameData(game) as source:
        prefabs, clothing = load_catalog(source.script)
        names, labels = _translations(source)
    entries = {}
    for key, attrs in (prefabs | clothing).items():
        kind = attrs["type"].strip('"')
        base = attrs.get("base_prefab", attrs.get("affinity", "")).strip('"')
        group = names.get(base, base) or KINDS[kind]
        name = labels.get(key, key)
        rarity = attrs.get("rarity", "").strip('"').removeprefix("Heirloom")
        builds = tuple(a["originName"] for a in attrs["assets"] if a["ext"] == ".dyn")
        search = " ".join((key, name, group, base, KINDS[kind], attrs.get("skin_tags", "")))
        entries[key] = Entry(
            key, name, kind, group, RARITY.get(rarity, rarity), builds, search.casefold()
        )
    # Keep namesakes next to their character or item family. Show characters first.
    order = {kind: i for i, kind in enumerate(KINDS)}
    entries = dict(
        sorted(
            entries.items(),
            key=lambda x: (
                order[x[1].kind],
                not x[0].startswith("wilson_"),
                x[0].startswith("hermitcrab_"),
                x[0],
            ),
        )
    )
    mod = game / "mods" / MOD_NAME
    installed = installed_ids(mod)
    profile = profile or {}
    known = set(profile.get("known", entries))
    selected = set(profile.get("selected", installed)) & entries.keys()
    version = _version(game / "version.txt")
    added = entries.keys() - known
    # Reopening the same version should not clear the "new" category.
    if version == profile.get("version"):
        added.update(entries.keys() & set(profile.get("added", [])))
    return Library(
        entries,
        version,
        _version(mod / "game_version.txt"),
        installed,
        selected,
        added,
        known - entries.keys(),
        (mod / "modmain.lua").is_file(),
    )
