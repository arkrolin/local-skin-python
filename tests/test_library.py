import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from test_generator import SCRIPTS, archive
from skins_generator import MOD_NAME, PREFIX
from skins_generator.generator import generate, apply_selection
from skins_generator.library import Preferences, installed_ids, scan


class LibraryFixture:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.game = self.base / "饥荒"
        self.mod = self.game / "mods" / MOD_NAME
        self.data = self.game / "data"
        bundles = self.data / "databundles"
        bundles.mkdir(parents=True)
        (self.game / "version.txt").write_text("768736\n")
        with zipfile.ZipFile(bundles / "scripts.zip", "w") as z:
            for name, text in SCRIPTS.items():
                z.writestr("scripts/" + name, text)
        folder = self.data / "anim/dynamic"
        folder.mkdir(parents=True)
        for name in ("npc_coral", "test_base", "test_old", "shared", "body_wilson_coat"):
            (folder / f"{name}.zip").write_bytes(archive(name))
            (folder / f"{name}.dyn").write_bytes(b"binary")
        self.settings = self.base / "profile.json"


class LibraryTests(LibraryFixture, unittest.TestCase):
    def test_inventory_and_search(self):
        lib = scan(self.game)
        self.assertEqual(lib.version, "768736")
        self.assertEqual(len(lib.entries), 4)
        self.assertEqual(lib.entries["npc_coral"].name, "红珊瑚")
        self.assertEqual(lib.match("珊瑚"), ["npc_coral"])
        self.assertEqual(lib.match("CORAL"), ["npc_coral"])
        self.assertEqual(lib.match("test", "base"), ["test_base"])
        self.assertEqual(lib.match("", "body"), ["body_wilson_coat"])
        self.assertEqual(lib.match("", "selected"), [])
        self.assertEqual(len(lib.resources({"test_base"})), 2)
        self.assertEqual(lib.installed, set())

    def test_state_keeps_selection_and_flags_only_changed_catalog_entries(self):
        store = Preferences(self.settings)
        first = scan(self.game)
        self.assertEqual(first.added, set())
        first.selected.update({"test_base", "npc_coral"})
        store.save(self.game, first)
        store = Preferences(self.settings)
        self.assertEqual(store.last_game, self.game)
        lib = scan(self.game, store.profile(self.game))
        self.assertEqual(lib.selected, {"test_base", "npc_coral"})
        self.assertEqual(lib.added, set())
        profile = store.profile(self.game)
        profile["known"].remove("test_item")
        profile["known"].append("old_item")
        profile["selected"].append("old_item")
        refreshed = scan(self.game, profile)
        self.assertEqual(refreshed.added, {"test_item"})
        self.assertEqual(refreshed.removed, {"old_item"})
        self.assertEqual(refreshed.selected, {"test_base", "npc_coral"})
        self.assertEqual(refreshed.match("", "new"), ["test_item"])
        self.assertFalse(store.profile(self.base / "other"))

    def test_empty_and_stale_selection_never_generate_all(self):
        for ids in [set(), {"missing"}, {"npc_coral", "missing"}]:
            with self.assertRaises(ValueError):
                generate(self.game, selected_ids=ids)
        self.assertFalse(self.mod.exists())

    def test_update_replaces_only_requested_selection_and_pulls_latest_files(self):
        generate(self.game, selected_ids={"test_item", "npc_coral", "body_wilson_coat"})
        self.assertEqual(installed_ids(self.mod), {"test_item", "npc_coral", "body_wilson_coat"})
        self.assertEqual(scan(self.game).installed, installed_ids(self.mod))
        (self.data / "anim/dynamic/shared.dyn").write_bytes(b"new data")
        result = generate(self.game, selected_ids={"test_item"})
        self.assertEqual((result.prefabs, result.clothing, result.copied_files), (1, 0, 5))
        self.assertEqual(installed_ids(self.mod), {"test_item"})
        self.assertEqual(installed_ids(result.backup), {"test_item", "npc_coral", "body_wilson_coat"})
        self.assertEqual((self.mod / f"anim/dynamic/{PREFIX}shared.dyn").read_bytes(), b"new data")
        self.assertTrue((self.mod / f"anim/dynamic/{PREFIX}npc_coral.dyn").exists())
        self.assertNotIn(
            PREFIX + "npc_coral",
            (self.mod / "scripts/prefabs/kleiskinprefabs.lua").read_text(encoding="utf-8"),
        )

    def test_apply_changes_only_the_two_lists(self):
        generate(self.game)

        def files():
            return {
                p.relative_to(self.mod).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.mod.rglob("*")
                if p.is_file()
            }

        before = files()
        with patch("skins_generator.generator.copy_resources", side_effect=AssertionError), patch(
            "skins_generator.generator.write_archives", side_effect=AssertionError
        ):
            apply_selection(self.game, {"test_base", "body_wilson_coat"})
        after = files()
        self.assertEqual(after.keys(), before.keys())
        self.assertEqual(
            {k for k in after if before[k] != after[k]},
            {"scripts/prefabs/kleiskinprefabs.lua", "scripts/clothing_curios.lua"},
        )
        self.assertEqual(installed_ids(self.mod), {"test_base", "body_wilson_coat"})
        self.assertEqual(scan(self.game).selected, {"test_base", "body_wilson_coat"})
        apply_selection(self.game, {"npc_coral"})
        self.assertEqual(installed_ids(self.mod), {"npc_coral"})

    def test_missing_assets_do_not_overwrite_lists(self):
        generate(self.game, selected_ids={"npc_coral"})
        (self.mod / f"anim/dynamic/{PREFIX}shared.dyn").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "更新模组"):
            apply_selection(self.game, {"test_item"})
        self.assertEqual(installed_ids(self.mod), {"npc_coral"})

    def test_second_script_failure_rolls_back_first(self):
        generate(self.game, selected_ids={"npc_coral"})
        replace = Path.replace

        def fail_clothing(path, target):
            if target.name == "clothing_curios.lua":
                raise PermissionError("busy")
            return replace(path, target)

        with patch.object(Path, "replace", fail_clothing), self.assertRaises(PermissionError):
            apply_selection(self.game, {"test_item", "body_wilson_coat"})
        self.assertEqual(installed_ids(self.mod), {"npc_coral"})

    def test_import_export_and_unmatched_items(self):
        lib = scan(self.game)
        path = self.base / "名单.txt"
        path.write_text("红珊瑚\n#comment\nbody_wilson_coat\nmissing\n", encoding="utf-8-sig")
        matched, missing = lib.import_ids(path)
        self.assertEqual(matched, {"npc_coral", "body_wilson_coat"})
        self.assertEqual(missing, {"missing"})
        lib.selected.update(matched)
        lib.export_ids(path)
        self.assertEqual(lib.import_ids(path), (matched, set()))

    def test_unavailable_translation_still_lists_ids(self):
        scripts = self.data / "scripts/languages"
        scripts.mkdir(parents=True)
        (scripts / "chinese_s.po").write_text("")
        self.assertEqual(scan(self.game).entries["npc_coral"].name, "npc_coral")
