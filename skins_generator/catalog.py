"""Read the generated DST tables as data, without executing any Lua."""

import json
import logging
import re
from pathlib import Path

from . import PREFIX

logger = logging.getLogger(__name__)
VARIANT = re.compile(r"_?(?:[pd]|alt)$|_(?:alt|p|d)(?=_[a-z])")
INSERTIONS = ("p", "_p", "d", "_d", "alt", "_alt", "_alt_")
CHARACTER = re.compile(
    r"wathgrithr|wes|wanda|wortox|wendy|wormwood|woodie|willow|wolfgang|"
    r"waxwell|wilson|webber|winona|wonkey|wurt|wickerbottom|wx78|warly|walter"
)
# Keep table boundaries explicit: skinprefabs.lua also defines helper functions.
PREFAB = re.compile(
    r'^\s*table\.insert\(\s*prefs,\s*CreatePrefabSkin\(\s*"(\w+)",\s*\{(.*?)^\s*\}\)\)',
    re.M | re.S,
)
CLOTHING = re.compile(r"^\s+(\w+)\s*=\s*\{(.*?)^\s*\},", re.M | re.S)
PAIR = re.compile(r'(\w+)\s*=\s*"(\w+)"')
RAW_KEYS = {
    "base_prefab", "skin_tags", "init_fn", "fx_prefab", "prefabs", "build_name_override",
    "share_bigportrait_name", "bigportrait_anim", "feet_cuff_size", "skins", "granted_items",
}


def _variant_of(short: str, long: str) -> bool:
    return any(
        len(short) + len(op) == len(long)
        and any(short[:i] + op + short[i:] == long for i in range(len(short) + 1))
        for op in INSERTIONS
    )


def distinct_definitions(text: str) -> dict[str, list[str]]:
    """Match the C++ generator's two passes over skin IDs and build names."""
    definitions = {}
    for key, build in re.findall(
        r'^TheInventory:AddRestrictedBuildFromLua\(\s*"(\w+)",\s*"(\w+)"', text, re.M
    ):
        definitions.setdefault(key, []).append(build)
    initial = len(definitions)
    for key in sorted(definitions):
        plain = VARIANT.sub("", key, count=1)
        if plain != key and plain in definitions:
            del definitions[key]
            continue
        builds = list(dict.fromkeys(definitions[key]))
        ordered = sorted(builds, key=len)
        for i, short in enumerate(ordered):
            for long in ordered[i + 1:]:
                if _variant_of(short, long):
                    if long in builds:
                        builds.remove(long)
                    break
        definitions[key] = builds
    logger.info("皮肤定义 %d → %d", initial, len(definitions))
    return definitions


def _table(text: str, name: str) -> str:
    match = re.search(rf"^{name}\s*=\s*\{{(.*?)^\}}", text, re.S | re.M)
    if not match:
        raise ValueError(f"找不到 Lua 表 {name}")
    return match[1]


def prefab_groups(text: str, definitions: dict) -> dict[str, list[str]]:
    groups = {}
    for name, body in re.findall(r"(\w+)\s*=\s*\{([^}]*)\}", _table(text, "PREFAB_SKINS")):
        if "beard" in name:
            continue
        ids = [key for key in re.findall(r'"(\w+)"', body) if key in definitions]
        if ids:
            groups[name] = ids
    return groups


def _fields(key: str, body: str) -> dict:
    # Both tables contain only identifiers and may span several lines.
    body = re.sub(r"(?m)^[ \t]*(?:skins|granted_items)\s*=\s*\{[^{}]*\}",
                  lambda match: " ".join(match[0].splitlines()), body)
    attrs = {}
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("--"):
            continue
        field = re.fullmatch(r"(\w+)\s*=\s*(.+?),?", line)
        if not field:
            raise ValueError(f"{key} 无法解析属性 {line[:100]}")
        name, value = field.groups()
        if name == "skins":
            if value == "nil":
                continue
            if not (value.startswith("{") and value.endswith("}")):
                raise ValueError(f"{key} 的 skins 需要键值表，实际为 {value[:80]}")
            pairs = value[1:-1]
            if PAIR.sub("", pairs).replace(",", "").strip():
                raise ValueError(f"{key} 的 skins 包含未识别的属性 {value[:80]}")
            attrs[name] = dict(PAIR.findall(pairs))
        elif name == "granted_items":
            attrs[name] = re.findall(r'"(\w+)"', value)
        else:
            # Lua literals and functions are intentionally left as source text.
            attrs[name] = value
    if "type" not in attrs:
        raise ValueError(f"{key} 缺少 type")
    return attrs


def parse_prefabs(text: str) -> dict:
    result = {key: _fields(key, body) for key, body in PREFAB.findall(text)}
    if not result or len(result) != len(re.findall(r"^\s*table\.insert\(\s*prefs,", text, re.M)):
        raise ValueError("skinprefabs.lua 的记录数量异常，请检查 CreatePrefabSkin 格式")
    return result


def parse_clothing(text: str) -> dict:
    body = _table(text, "CLOTHING")
    return {key: _fields(key, data) for key, data in CLOTHING.findall(body)}


def read_filter(path: Path, read_script) -> set[str]:
    wanted = {s.strip() for s in path.read_text(encoding="utf-8-sig").splitlines()
              if s.strip() and not s.lstrip().startswith("#")}
    if not wanted:
        raise ValueError(f"筛选文件为空 {path}")
    if any(not name.isascii() for name in wanted):
        po = read_script("languages/chinese_s.po")
        for key, label in re.findall(
            r'^msgctxt "STRINGS\.(?:SKIN_NAMES|NAMES|CHARACTER_NAMES)\.(\w+)"\s*'
            r'msgid [^\n]*\nmsgstr ("[^\n]*")', po, re.M
        ):
            if json.loads(label) in wanted:
                wanted.add(key)
    return wanted


def _assets(builds: list[str]) -> list[dict]:
    result = []
    for build in dict.fromkeys(builds):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", build):
            raise ValueError(f"无效的动画构建名 {build!r}")
        for kind, ext in (("DYNAMIC_ANIM", ".zip"), ("PKGREF", ".dyn")):
            result.append(dict(type=kind, ext=ext, path="anim/dynamic/",
                               originName=build, name=PREFIX + build))
    return result


def _prepare(key: str, attrs: dict) -> None:
    kind = attrs["type"].strip('"')
    base = attrs.get("base_prefab", '""').strip('"')
    original = attrs.get("build_name_override", key).strip('"')
    attrs["build_name_override"] = PREFIX + original
    attrs["release_group"] = "groupid"
    builds = [original]

    if kind == "base":
        attrs["share_bigportrait_name"] = json.dumps(key)
        # NPCs without skins use init_fn and the original build. Don't create a null entry.
        if "skins" in attrs:
            builds = []
            for slot, build in attrs["skins"].items():
                if build not in (f"ghost_{base}", f"ghost_{base}_build"):
                    attrs["skins"][slot] = PREFIX + build
                    builds.append(build)
        else:
            logger.info("%s 未声明 skins，使用构建 %s", key, original)

    if kind in ("base", "item"):
        if "init_fn" in attrs:
            attrs["init_fn"] = re.sub(
                r'(\binst\s*,\s*")(\w+)"', rf'\g<1>{PREFIX}\2"', attrs["init_fn"], count=1
            )
        # Some Lua properties (e.g. torso_tuck_builds) refer to the same build.
        names = {base, key, re.sub(r"_?(builder|item)$", "", key)} - {""}

        def rename(match):
            name = match[1]
            return f'"{PREFIX}{name}"' if any(n in name for n in names) else match[0]

        for field in attrs.keys() - RAW_KEYS:
            attrs[field] = re.sub(r'"([^"/]*)"', rename, attrs[field])
    elif kind in ("body", "hand", "legs", "feet"):
        if matches := CHARACTER.findall(key):
            attrs["affinity"] = json.dumps(matches[-1])
    else:
        raise ValueError(f"{key} 暂不支持 type={kind}")
    attrs["assets"] = _assets(builds)


def load_catalog(read_script, filter_file: Path | None = None) -> tuple[dict, dict]:
    definitions = distinct_definitions(read_script("skins_defs_data.lua"))
    groups = prefab_groups(read_script("prefabskins.lua"), definitions)
    prefab_builds = {name for ids in groups.values() for key in ids for name in definitions[key]}
    all_builds = {name for builds in definitions.values() for name in builds}
    allowed = read_filter(filter_file, read_script) if filter_file else None

    def select(records, builds, label):
        keys = records.keys() & builds
        if allowed is not None:
            keys &= allowed
        output = {}
        for key in sorted(keys):
            _prepare(key, records[key])
            output[key] = records[key]
        logger.info("%s %d → %d", label, len(records), len(output))
        return output

    prefabs = select(parse_prefabs(read_script("prefabs/skinprefabs.lua")), prefab_builds, "皮肤预制体")
    clothing = select(parse_clothing(read_script("clothing.lua")), all_builds, "服装")
    if not prefabs and not clothing:
        raise ValueError("没有匹配的数据，请检查筛选名单和游戏文件")
    return prefabs, clothing
