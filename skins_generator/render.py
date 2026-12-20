"""Use the original Inja templates in Jinja with two syntax adaptations."""

import json
import re
from pathlib import Path

from jinja2 import Environment, StrictUndefined

from . import MOD_NAME, PREFIX, VERSION

RESOURCE = Path(__file__).resolve().parent.parent / "resource"
LOAD_LISTS = {
    "skinprefabs.tpl": "scripts/prefabs/kleiskinprefabs.lua",
    "clothing.tpl": "scripts/clothing_curios.lua",
}
OUTPUTS = {
    **LOAD_LISTS,
    "register_inv.tpl": "scripts/register_skin.lua",
    "modinfo.tpl": "modinfo.lua",
    "modmain.tpl": "modmain.lua",
    "init.tpl": "scripts/init.lua",
}


def _asset(asset: dict) -> str:
    path = asset["path"] + asset["name"] + asset["ext"]
    return f'Asset("{asset["type"]}", "{path}")'


def _jinja_template(text: str) -> str:
    # Inja iterates object key/value pairs directly. Jinja needs dictsort.
    text = re.sub(r"({%\s*)else\s+if\b", r"\1elif", text)
    return re.sub(r"({%\s*for\s+\w+\s*,\s*\w+\s+in\s+\w+)(\s*%})",
                  r"\1|dictsort(true)\2", text)


def render(dest: Path, prefabs: dict, clothing: dict, *, lists_only: bool = False) -> None:
    env = Environment(undefined=StrictUndefined, trim_blocks=True, keep_trailing_newline=True)
    env.globals.update(size=len, dump=json.dumps, asset2str=_asset)
    for name, output in (LOAD_LISTS if lists_only else OUTPUTS).items():
        text = (RESOURCE / name).read_text(encoding="utf-8-sig")
        template = env.from_string(_jinja_template(text))
        result = template.render(skin_prefabs=prefabs, clothing=clothing,
                                 prefix=PREFIX, modname=MOD_NAME, version=VERSION)
        path = dest / output
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result, encoding="utf-8", newline="\n")
