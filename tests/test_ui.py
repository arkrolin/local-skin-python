import time
import tkinter as tk
import unittest
from unittest.mock import patch

import generate
from skins_generator import PREFIX
from skins_generator.library import Preferences, installed_ids
from skins_generator.ui import Manager
from test_generator import SCRIPTS, archive
from test_library import LibraryFixture


class LaunchTests(unittest.TestCase):
    def test_double_click_opens_manager_without_generating(self):
        with patch("sys.argv", ["generate.py"]), patch("generate.configure_logging"), patch(
            "generate.choose_game", return_value=None
        ), patch("skins_generator.ui.launch", return_value=0) as start:
            self.assertEqual(generate.main(), 0)
        start.assert_called_once_with(None)


class ManagerTests(LibraryFixture, unittest.TestCase):
    def setUp(self):
        # The manager only sees a temporary test installation.
        super().setUp()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = Manager(self.root, Preferences(self.settings))
        self.app.load(self.game)
        self.wait_ready()

    def wait_ready(self):
        end = time.monotonic() + 10
        while self.app.busy and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.app.busy)
        self.assertIsNotNone(self.app.library)

    def test_search_batch_and_refresh(self):
        app = self.app
        app.query.set("红珊瑚")
        self.assertEqual(app.visible, ["npc_coral"])
        app.batch(True)
        app.query.set("")
        app.category("body")
        app.batch(True)
        self.assertEqual(app.library.selected, {"npc_coral", "body_wilson_coat"})
        app.batch(False)
        app.load(self.game)
        self.wait_ready()
        self.assertEqual(app.library.selected, {"npc_coral"})
        self.assertEqual(Preferences(self.settings).profile(self.game)["selected"], ["npc_coral"])
        self.assertFalse(self.mod.exists())

    def update_game(self):
        (self.game / "version.txt").write_text("768737\n")
        scripts = self.data / "scripts"
        scripts.mkdir()
        (scripts / "skins_defs_data.lua").write_text(
            SCRIPTS["skins_defs_data.lua"]
            + '\nTheInventory:AddRestrictedBuildFromLua( "body_wilson_new", "body_wilson_new", false )'
        )
        (scripts / "clothing.lua").write_text(
            SCRIPTS["clothing.lua"].replace(
                "    body_wilson_coat =",
                '    body_wilson_new =\n    {\n        type = "body",\n    },\n    body_wilson_coat =',
            )
        )
        assets = self.data / "anim/dynamic"
        (assets / "body_wilson_new.dyn").write_bytes(b"new")
        (assets / "body_wilson_new.zip").write_bytes(archive("body_wilson_new"))
        (assets / "npc_coral.dyn").write_bytes(b"changed")

    @patch("tkinter.messagebox.askyesno", return_value=True)
    def test_local_update_refreshes_even_when_manager_is_already_open(self, confirm):
        app = self.app
        app.batch(True)
        before = set(app.library.selected)
        app.commit(update=True)
        self.wait_ready()
        self.update_game()
        app.commit(update=True)
        self.wait_ready()
        self.assertEqual(app.library.installed_version, "768737")
        self.assertEqual(app.library.version, "768737")
        self.assertEqual(app.library.selected, before)
        self.assertEqual(installed_ids(self.mod), before)
        self.assertEqual((self.mod / f"anim/dynamic/{PREFIX}body_wilson_new.dyn").read_bytes(), b"new")
        self.assertEqual((self.mod / f"anim/dynamic/{PREFIX}npc_coral.dyn").read_bytes(), b"changed")
        self.assertEqual(app.library.match(category="new"), ["body_wilson_new"])
        app.refresh()
        self.wait_ready()
        self.assertEqual(app.library.added, {"body_wilson_new"})
        app.toggle("body_wilson_new")
        app.commit(update=False)
        self.wait_ready()
        self.assertEqual(installed_ids(self.mod), before | {"body_wilson_new"})

    @patch("tkinter.messagebox.askyesno", return_value=True)
    def test_install_and_apply(self, confirm):
        app = self.app
        app.toggle("test_base")
        app.commit(update=True)
        self.wait_ready()
        self.assertEqual(installed_ids(self.mod), {"test_base"})
        self.assertEqual(len(list((self.mod / "anim/dynamic").glob("*.dyn"))), 5)
        app.toggle("body_wilson_coat")
        app.toggle("test_base")
        app.commit(update=False)
        self.wait_ready()
        self.assertEqual(installed_ids(self.mod), {"body_wilson_coat"})
        self.assertEqual(app.library.installed, {"body_wilson_coat"})
        self.assertEqual(len(list((self.mod / "anim/dynamic").glob("*.dyn"))), 5)
        self.assertTrue(confirm.called)
