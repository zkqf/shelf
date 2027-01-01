import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from games import is_local

SCRIPT = Path(__file__).with_name("shelf.py")


class ShelfTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.game = self.home / "code" / "my-game"
        for name in ("my-game/index.html", "School/essay/draft.txt", "School/quiz/README.md", "School/notes.txt"):
            path = self.home / "code" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("hi", encoding="utf-8")

    def run_shelf(self, *args, event=None, **extra):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_REMOTE"}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), APPDATA=str(self.home / "Roaming"),
                   LOCALAPPDATA=str(self.home / "Local"), SystemDrive=str(self.home / "drive"), **extra)
        done = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], input=json.dumps(event, ensure_ascii=False) if event else "",
                              env=env, capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def hook(self, name, cwd=None, **extra):
        return self.run_shelf("hook", event={"hook_event_name": name, "cwd": str(cwd or self.game)}, **extra)

    def cards(self):
        return json.loads(self.run_shelf("list"))["projects"]

    def test_starting_a_session_adds_the_project_quietly(self):
        self.assertEqual(self.hook("SessionStart"), "")
        self.assertEqual(self.cards()[str(self.game)]["title"], "My game")
        self.assertIn("My game", (self.home / "Shelf/shelf.html").read_text(encoding="utf-8"))

    def test_starting_a_session_redraws_an_old_page(self):
        self.hook("SessionStart")
        page = self.home / "Shelf/shelf.html"
        new = page.read_text(encoding="utf-8")
        page.write_text("old version", encoding="utf-8")
        self.hook("SessionStart", self.home)
        self.assertEqual(page.read_text(encoding="utf-8"), new)

    def test_asks_once_then_stays_quiet(self):
        self.assertIn("older projects", self.hook("Stop"))
        self.assertEqual(self.hook("Stop"), "")

    def test_skips_places_that_are_not_projects(self):
        (self.home / "notes.txt").write_text("hi", encoding="utf-8")
        for name in ("Downloads", "OneDrive/Desktop"):
            (self.home / name).mkdir(parents=True)
            (self.home / name / "a.pdf").write_text("hi", encoding="utf-8")
        for cwd in (self.home, self.home / "Downloads", self.home / "OneDrive/Desktop", self.home / "code"):
            self.assertEqual(self.hook("Stop", cwd), "")
        self.assertEqual(self.cards(), {})

    def test_hidden_projects_and_cloud_sessions_are_left_alone(self):
        self.assertEqual(self.hook("Stop", CLAUDE_CODE_REMOTE="true"), "")
        self.assertEqual(self.cards(), {})
        self.run_shelf("save", self.game, "--status", "hidden")
        self.assertEqual(self.hook("Stop"), "")
        self.assertNotIn("My game", (self.home / "Shelf/shelf.html").read_text(encoding="utf-8"))

    def test_saving_one_thing_keeps_the_rest(self):
        self.run_shelf("save", self.game, "--about", "</script><script>alert(1)</script>", "--next", "Add sound")
        self.run_shelf("save", self.game, "--status", "almost")
        self.assertEqual(self.cards()[str(self.game)]["next"], "Add sound")
        self.assertNotIn("<script>alert", (self.home / "Shelf/shelf.html").read_text(encoding="utf-8"))

    def test_names_with_special_characters_work_on_a_windows_console(self):
        project = self.home / "café-🎮"
        project.mkdir()
        (project / "main.py").write_text("hi", encoding="utf-8")
        self.assertIn("out of date", self.hook("Stop", project, PYTHONIOENCODING="cp1252"))
        self.run_shelf("save", project, "--title", "Café 🎮", PYTHONIOENCODING="cp1252")
        self.assertEqual(self.cards()[str(project)]["title"], "Café 🎮")

    def put(self, path, text="", encoding="utf-8"):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding)
        return path

    def test_games_show_up_by_themselves(self):
        for name in ("Drift", "Drift_Backup", "Drift_WithTown"):
            self.put(f"Documents/Unreal Projects/{name}/Drift.uproject", '{"Description": "Go sideways."}')
        self.put("Documents/Unreal Projects/Cabin_Backup/Cabin.uproject", "{}")
        other = self.put("Elsewhere é/Kart/Kart.uproject", "{}")
        self.put("Local/UnrealEngine/5.9/Saved/Config/WindowsEditor/EditorSettings.ini",
                 f'RecentlyOpenedProjectFiles=(ProjectName="{other.as_posix()}",LastOpenTime=2026)\n', "utf-16")
        self.put("unity/Maze/ProjectSettings/ProjectVersion.txt")
        self.put("Roaming/UnityHub/projects-v1.json", json.dumps({"data": {str(self.home / "unity/Maze"): {}, "/gone": {}}}))
        self.put("godot/Pong/project.godot")
        self.put("Roaming/Godot/projects.cfg", f"[{(self.home / 'godot/Pong').as_posix()}]\n\nfavorite=false\n")
        self.put("OneDrive/Documents/Obby Tower.rbxl")
        self.hook("SessionStart", self.home)
        cards = self.cards()
        self.assertEqual({c["title"] for c in cards.values()}, {"Drift", "Cabin Backup", "Kart", "Maze", "Pong", "Obby Tower"})
        self.assertEqual({c["type"] for c in cards.values()}, {"game"})
        self.assertIn("Go sideways.", [c["about"] for c in cards.values()])
        self.assertIn("Obby Tower", (self.home / "Shelf/shelf.html").read_text(encoding="utf-8"))

    def test_backups_are_skipped_and_the_pick_never_changes(self):
        self.put("Documents/Unreal Projects/Drift/Drift.uproject", "{}")
        self.put("drive/UnrealProjects/Drift_Backup/Drift.uproject", "{}")
        for name in ("Kart_Backup", "Kart_Backup_2", "Kart_Backup_3"):
            os.utime(self.put(f"drive/UnrealProjects/{name}/Kart.uproject", "{}"), (1, 1))
        for _ in range(6):
            self.run_shelf("games")
        self.assertEqual(sorted(c["title"] for c in self.cards().values()), ["Drift", "Kart Backup 3"])

    def test_network_folders_are_never_touched(self):
        self.assertFalse(is_local("//server/share/Game"))
        self.assertFalse(is_local("\\\\server\\share\\Game"))
        self.assertTrue(is_local("C:/Games/Kart"))

    def test_odd_game_descriptions_are_made_safe(self):
        self.put("Documents/Unreal Projects/A/A.uproject", json.dumps({"Description": ["x"]}))
        self.put("Documents/Unreal Projects/B/B.uproject", json.dumps({"Description": "b" * 5000}))
        self.run_shelf("games")
        self.assertTrue(all(isinstance(c["about"], str) and len(c["about"]) <= 200 for c in self.cards().values()))

    def test_looking_for_games_again_keeps_your_words(self):
        game = self.put("Documents/Unreal Projects/Drift/Drift.uproject", "{}").parent
        self.run_shelf("games")
        self.run_shelf("save", game, "--title", "My Drift Game", "--status", "hidden")
        self.assertIn("No new games", self.run_shelf("games"))
        card = self.cards()[str(game)]
        self.assertEqual((card["title"], card["status"]), ("My Drift Game", "hidden"))

    def test_find_looks_inside_grouping_folders(self):
        names = {Path(p["path"]).name for p in json.loads(self.run_shelf("find", self.home / "code"))}
        self.assertEqual(names, {"my-game", "essay", "quiz"})

    def test_sessions_saving_at_once_lose_nothing(self):
        folders = [self.home / f"p{n}" for n in range(8)]
        for folder in folders:
            folder.mkdir()
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda f: self.run_shelf("save", f, "--next", "x"), folders))
        self.assertEqual(len(self.cards()), 8)


if __name__ == "__main__":
    unittest.main()
