import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from skins_generator.assets import rewrite_archive
from skins_generator.catalog import distinct_definitions, parse_prefabs
from skins_generator.generator import generate

try:
    from lupa.lua51 import LuaRuntime
except ImportError:
    LuaRuntime = None

PREFIX = "akrlin_"
PREFABS = "scripts/prefabs/kleiskinprefabs.lua"
CLOTHING = "scripts/clothing_curios.lua"
SCRIPTS = {
    "prefabskins.lua": """PREFAB_SKINS = {
    npc =
    {
        "npc_coral",
        "npc_coral_p",
    },
    test =
    {
        "test_base",
        "test_item",
    },
    test_beard =
    {
        "test_beard",
    },
}
""",
    "skins_defs_data.lua": "\n".join(
        f'TheInventory:AddRestrictedBuildFromLua( "{name}", "{name}", false )'
        for name in (
            "npc_coral",
            "npc_coral_p",
            "test_base",
            "test_item",
            "body_wilson_coat",
            "test_beard",
        )
    ),
    "prefabs/skinprefabs.lua": """
table.insert(prefs, CreatePrefabSkin("npc_coral",
{
    base_prefab = "npc",
    type = "base",
    is_npc_base = true,
    init_fn = function(inst) npc_init_fn(inst, "npc_coral") end,
}))
table.insert(prefs, CreatePrefabSkin("test_base",
{
    base_prefab = "test",
    type = "base",
    skins = { ghost_skin = "ghost_test_build", normal_skin = "test_base", old_skin = "test_old", },
    torso_tuck_builds = { "test_base", },
}))
table.insert(prefs, CreatePrefabSkin("test_item",
{
    base_prefab = "test",
    type = "item",
    build_name_override = "shared",
    granted_items = { "npc_coral", },
    init_fn = function(inst) test_init_fn(inst, "shared", "test_build") end,
}))
table.insert(prefs, CreatePrefabSkin("test_beard",
{
    base_prefab = "test",
    type = "item",
}))
""",
    "clothing.lua": """CLOTHING =
{
    body_wilson_coat =
    {
        type = "body",
        symbol_overrides = { "arm", "torso", },
    },
}
CLOTHING_SFX = {
    footstep_layered = "not_a_skin",
}
""",
    "languages/chinese_s.po": """msgctxt "STRINGS.SKIN_NAMES.npc_coral"
msgid "Coral"
msgstr "红珊瑚"
""",
}


def archive(name):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "build.bin",
            b"BILD"
            + bytes(12)
            + struct.pack("<I", len(name))
            + name.encode()
            + b"\x00\xfftail",
        )
        z.writestr("extra.txt", b"keep me")
    return stream.getvalue()


class CatalogTests(unittest.TestCase):
    def test_deduplicate_variants_and_preserve_unrelated_names(self):
        text = "\n".join(
            f'TheInventory:AddRestrictedBuildFromLua("{key}", "{build}", false)'
            for key, build in [
                ("red", "red"),
                ("red", "red_alt"),
                ("red_p", "red_p"),
                ("red", "red_other"),
                ("gold", "gold"),
            ]
        )
        self.assertEqual(
            distinct_definitions(text), {"red": ["red", "red_other"], "gold": ["gold"]}
        )

    def test_only_fields_inside_prefabs_are_parsed(self):
        text = SCRIPTS["prefabs/skinprefabs.lua"] + '\n    type = "other",\n'
        items = parse_prefabs(text)
        self.assertEqual(items["test_beard"]["type"], '"item"')
        self.assertNotIn("skins", items["npc_coral"])

    def test_bad_field_is_diagnosed(self):
        with self.assertRaisesRegex(ValueError, "test_base.*skins"):
            parse_prefabs(
                SCRIPTS["prefabs/skinprefabs.lua"].replace(
                    "skins = { ghost_skin", "skins = bad -- { ghost_skin"
                )
            )

    def test_multiline_skins_and_missing_table(self):
        text = SCRIPTS["prefabs/skinprefabs.lua"].replace(
            "is_npc_base = true,", "skins = nil,"
        )
        text = text.replace(
            "skins = { ghost_skin", "skins =\n    {\n        ghost_skin"
        )
        text = text.replace(
            'old_skin = "test_old", },', 'old_skin = "test_old",\n    },'
        )
        items = parse_prefabs(text)
        self.assertNotIn("skins", items["npc_coral"])
        self.assertEqual(items["test_base"]["skins"]["old_skin"], "test_old")

    def test_binary_update(self):
        result = rewrite_archive(archive("example"), "abc_")
        with zipfile.ZipFile(io.BytesIO(result)) as z:
            self.assertEqual(z.read("extra.txt"), b"keep me")
            self.assertEqual(
                z.read("build.bin"),
                b"BILD" + bytes(12) + b"\x0b\0\0\0abc_example\0\xfftail",
            )

    def test_reject_invalid_build(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("build.bin", b"BILD" + bytes(12) + b"\xff" * 4)
        with self.assertRaisesRegex(ValueError, "build.bin"):
            rewrite_archive(stream.getvalue(), "abc_")


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "游戏 目录"
        self.out = Path(temp.name) / "output"
        data = self.game / "data"
        bundles = data / "databundles"
        bundles.mkdir(parents=True)
        with zipfile.ZipFile(bundles / "scripts.zip", "w") as z:
            for name, text in SCRIPTS.items():
                z.writestr("scripts/" + name, text)
        with zipfile.ZipFile(bundles / "anim_dynamic.zip", "w") as z:
            self.builds = (
                "npc_coral",
                "test_base",
                "test_old",
                "shared",
                "body_wilson_coat",
            )
            for name in self.builds:
                z.writestr(f"anim/dynamic/{name}.zip", archive(name))
            z.writestr("anim/dynamic/test_old.dyn", b"bundled")
            z.writestr("anim/dynamic/shared.dyn", b"loose file takes precedence")
        self.loose = data / "anim/dynamic/shared.zip"
        self.loose.parent.mkdir(parents=True)
        self.loose.write_bytes(archive("loose"))
        for name in self.builds:
            if name != "test_old":
                (self.loose.parent / f"{name}.dyn").write_bytes(
                    name.encode() + b"\r\n\x00\x1a\xff\n"
                )

    def read(self, path):
        return (self.out / path).read_text(encoding="utf-8")

    def test_full_mod(self):
        result = generate(self.game, self.out)
        self.assertEqual((result.prefabs, result.clothing, result.archives), (3, 1, 5))
        lua = self.read(PREFABS)
        self.assertIn("is_npc_base = true", lua)
        self.assertEqual(lua.count("skins = {"), 1)
        self.assertNotIn("test_beard", lua)
        self.assertIn(f'normal_skin = "{PREFIX}test_base"', lua)
        self.assertIn('ghost_skin = "ghost_test_build"', lua)
        self.assertIn(f'old_skin = "{PREFIX}test_old"', lua)
        self.assertIn(f'torso_tuck_builds = {{ "{PREFIX}test_base"', lua)
        self.assertIn(f'npc_init_fn(inst, "{PREFIX}npc_coral")', lua)
        self.assertIn(f'test_init_fn(inst, "{PREFIX}shared", "test_build")', lua)
        self.assertRegex(lua, "granted_items = .*" + PREFIX + "npc_coral")
        self.assertIn(f"anim/dynamic/{PREFIX}npc_coral.zip", lua)
        self.assertIn('affinity = "wilson"', self.read(CLOTHING))
        self.assertNotIn("not_a_skin", self.read(CLOTHING))
        self.assertIn(f"anim/dynamic/{PREFIX}shared.dyn", lua)
        self.assertEqual(result.copied_files, len(self.builds))
        for name in self.builds:
            source = self.loose.parent / f"{name}.dyn"
            expected = b"bundled" if name == "test_old" else source.read_bytes()
            target = self.out / f"anim/dynamic/{PREFIX}{name}.dyn"
            self.assertEqual(target.read_bytes(), expected)
        self.assertFalse((self.out / "install.txt").exists())
        self.assertFalse((self.out / "clean.bat").exists())
        for name in [
            "scripts/register_skin.lua",
            "modmain.lua",
            "modinfo.lua",
            "skinloader/skinloader.lua",
        ]:
            self.assertTrue(self.read(name))
        with zipfile.ZipFile(self.out / f"anim/dynamic/{PREFIX}shared.zip") as z:
            self.assertIn((PREFIX + "loose").encode(), z.read("build.bin"))
        self.assertEqual(self.loose.read_bytes()[:2], b"PK")
        self.assertFalse((self.game / "mods").exists())

    def test_chinese_and_id_filters(self):
        entries = self.game / "filter.txt"
        entries.write_text("红珊瑚\nbody_wilson_coat\n", encoding="utf-8-sig")
        result = generate(self.game, self.out, filter_file=entries)
        self.assertEqual((result.prefabs, result.clothing, result.archives), (1, 1, 2))
        self.assertNotIn("test_base", self.read(PREFABS))
        self.assertEqual(
            {p.name for p in (self.out / "anim/dynamic").glob("*.dyn")},
            {f"{PREFIX}npc_coral.dyn", f"{PREFIX}body_wilson_coat.dyn"},
        )

    def test_copy_texture_once_for_shared_build(self):
        from skins_generator.assets import GameData, copy_resources

        source = self.game / "data/images/item.tex"
        source.parent.mkdir()
        source.write_bytes(b"\xff\x00texture\n")
        asset = dict(path="images/", originName="item", name=PREFIX + "item", ext=".tex")
        records = {"test": {"assets": [asset]}}
        with GameData(self.game) as game:
            self.assertEqual(copy_resources(game, self.out, records, records), 1)
        self.assertEqual(
            (self.out / f"images/{PREFIX}item.tex").read_bytes(), source.read_bytes()
        )

    def test_missing_dyn_preserves_previous_output(self):
        generate(self.game, self.out)
        prior = self.out / f"anim/dynamic/{PREFIX}npc_coral.dyn"
        data = prior.read_bytes()
        (self.loose.parent / "npc_coral.dyn").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "npc_coral.dyn"):
            generate(self.game, self.out)
        self.assertEqual(prior.read_bytes(), data)
        self.assertFalse((self.out.parent / "skins_generator_backups").exists())

    def test_error_does_not_replace_previous_mod(self):
        generate(self.game, self.out)
        old = self.read(PREFABS)
        self.loose.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "shared.zip"):
            generate(self.game, self.out)
        self.assertEqual(old, self.read(PREFABS))

    def test_init_has_no_file_operations(self):
        generate(self.game, self.out)
        script = self.read("scripts/init.lua")
        for old in ("GLOBAL.io", "io.open", "install.txt", "transfer_set",
                    "transferInternal", "processIfNecessary", "string:split"):
            self.assertFalse(old in script, old)
        self.assertIn("function abigail_flower_init_fn", script)

    @unittest.skipUnless(LuaRuntime, "Install lupa for the Lua 5.1 runtime test")
    def test_init_runs_without_io(self):
        generate(self.game, self.out)
        lua = LuaRuntime()
        lua.execute("io = nil; os = nil; GLOBAL = {setfenv = setfenv}")
        lua.execute(self.read("scripts/init.lua"))
        self.assertTrue(lua.eval('type(GLOBAL.abigail_flower_init_fn) == "function"'))

    def test_unrelated_directory_is_preserved(self):
        self.out.mkdir()
        (self.out / "keep.txt").write_text("important")
        with self.assertRaises(FileExistsError):
            generate(self.game, self.out)
        self.assertEqual(self.read("keep.txt"), "important")

    def test_second_run_makes_backup(self):
        first = generate(self.game)
        self.assertEqual(first.output, self.game / "mods/Local Collection Skins")
        (first.output / "install.txt").write_text("3")
        second = generate(self.game)
        self.assertEqual((second.backup / "install.txt").read_text(), "3")
        self.assertFalse((second.output / "install.txt").exists())
        self.assertTrue((second.output / f"anim/dynamic/{PREFIX}shared.dyn").exists())

    def test_publish_retries_a_temporary_windows_lock(self):
        rename = Path.rename
        attempts = []

        def busy_once(source, target):
            attempts.append(source)
            if len(attempts) == 1:
                error = PermissionError("temporary lock")
                error.winerror = 5
                raise error
            return rename(source, target)

        with patch.object(Path, "rename", busy_once), self.assertLogs(
            "skins_generator.generator", level="WARNING"
        ):
            generate(self.game, self.out)
        self.assertEqual(len(attempts), 2)
        self.assertTrue((self.out / f"anim/dynamic/{PREFIX}shared.dyn").is_file())

    def test_publish_restores_old_mod_if_directory_stays_locked(self):
        generate(self.game, self.out)
        marker = self.out / "old-mod.txt"
        marker.write_text("original")
        rename = Path.rename

        def locked(source, target):
            if source.name == "mod" and target == self.out:
                error = PermissionError("locked")
                error.winerror = 5
                raise error
            return rename(source, target)

        with patch.object(Path, "rename", locked), patch("time.sleep"), self.assertLogs(
            "skins_generator.generator", level="WARNING"
        ):
            with self.assertRaisesRegex(PermissionError, "locked"):
                generate(self.game, self.out)
        self.assertEqual(marker.read_text(), "original")

    def test_offline_render(self):
        tmp = self.game / "tmp"
        tmp.mkdir()
        for name, text in SCRIPTS.items():
            (tmp / Path(name).name).write_text(text, encoding="utf-8")
        result = generate(None, self.out, from_tmp=tmp)
        self.assertEqual((result.prefabs, result.clothing, result.archives), (3, 1, 0))
        self.assertEqual(result.copied_files, 0)
        self.assertFalse((self.out / "anim/dynamic").exists())
        self.assertNotIn("io.open", self.read("scripts/init.lua"))
        self.assertIn("npc_coral", self.read(PREFABS))

    def test_command_line_from_a_different_directory(self):
        script = Path(__file__).resolve().parents[1] / "generate.py"
        command = [
            sys.executable,
            "-B",
            str(script),
            str(self.game),
            "-o",
            str(self.out),
        ]
        env = dict(os.environ, PYTHONIOENCODING="gbk")
        result = subprocess.run(command, cwd=self.game, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("输出目录".encode("utf-8"), result.stderr)
        self.assertIn("npc_coral", self.read(PREFABS))
        log = (self.game / "skins_generator.log").read_text(encoding="utf-8")
        self.assertIn("npc_coral", log)
        self.assertIn(str(self.out), log)

    def test_filter_with_no_matches(self):
        entries = self.game / "empty-filter.txt"
        entries.write_text("does_not_exist", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "没有匹配"):
            generate(self.game, self.out, filter_file=entries)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
