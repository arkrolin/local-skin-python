"""On-demand previews from local inventory atlases and character portraits."""

import logging
import re
import struct
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile

from PIL import Image

from .assets import GameData


def _texture(raw: bytes, level: int = 0):
    if raw[:4] != b"KTEX":
        raise ValueError("Unknown texture header")
    (flags,) = struct.unpack_from("<I", raw, 4)
    count = (flags >> 13) & 31
    if (flags >> 4) & 31 != 2 or not count:
        raise ValueError("Unsupported texture format")
    offset = 8 + 10 * count
    for i in range(min(level, count - 1) + 1):
        width, height, _, length = struct.unpack_from("<HHHI", raw, 8 + 10 * i)
        if i == min(level, count - 1):
            break
        offset += length
    if not (0 < width <= 4096 and 0 < height <= 4096 and offset + length <= len(raw)):
        raise ValueError("Invalid texture size")
    return Image.frombytes("RGBA", (width, height), raw[offset : offset + length], "bcn", (3, "DXT5"))


class Previews:
    def __init__(self, game: Path):
        self.game = game
        self.cells = {}
        self.atlas = lru_cache(maxsize=2)(self._atlas)
        self.get = lru_cache(maxsize=96)(self._get)
        with GameData(game) as source:
            for suffix in ("", *range(1, 16)):
                try:
                    raw = source.read("images.zip", f"images/inventoryimages{suffix}.xml")
                    atlas = ET.fromstring(raw)
                    name = Path(atlas.find("Texture").attrib["filename"]).name
                    for element in atlas.iter("Element"):
                        key = element.attrib["name"].removesuffix(".tex")
                        self.cells[key] = name, tuple(
                            float(element.attrib[x]) for x in ("u1", "v1", "u2", "v2")
                        )
                except (OSError, ValueError, AttributeError, KeyError, ET.ParseError, BadZipFile):
                    continue

    def _atlas(self, name):
        with GameData(self.game) as source:
            return _texture(source.read("images.zip", "images/" + name))

    def _get(self, key, kind):
        if not re.fullmatch(r"\w+", key):
            return None
        try:
            if key in self.cells:
                name, (u1, v1, u2, v2) = self.cells[key]
                image = self.atlas(name)
                w, h = image.size
                image = image.crop((round(w * u1), round(h * v1), round(w * u2), round(h * v2)))
            elif kind == "base":
                path = self.game / "data/bigportraits" / (key + ".tex")
                if not path.is_file():
                    return None
                image = _texture(path.read_bytes(), level=2)
            else:
                return None
            image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            image = image.crop(image.getbbox())
            image.thumbnail((72, 86), Image.Resampling.LANCZOS)
            return image
        except (OSError, ValueError, struct.error, BadZipFile):
            logging.debug("预览不可用 %s", key, exc_info=True)
            return None
