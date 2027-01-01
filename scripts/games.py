"""Finds games by reading the project lists that game engines keep, plus the folders they save to."""
import json
import os
import re
from pathlib import Path

HOME = Path.home().resolve()
# Windows, Mac and Linux places where apps keep their settings
SETTINGS = [Path(p) for p in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA"),
                              HOME / "Library/Application Support", HOME / ".config", HOME / ".local/share") if p]
DOCUMENTS = [HOME / "Documents", HOME / "OneDrive/Documents"]
DESKTOPS = [HOME / "Desktop", HOME / "OneDrive/Desktop"]
DRIVE = Path(os.environ.get("SystemDrive", "") + "/")


def read(path):
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    # Unreal writes UTF-16 when a path has special characters in it
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")


def is_local(path):
    """False for network folders. Just looking at one can send a Windows login to that server."""
    return not str(path).replace("\\", "/").startswith("//")


def matching(folder, *patterns):
    try:
        return [p for pattern in patterns for p in sorted(folder.glob(pattern)) if p.is_file()]
    except OSError:
        return []


def is_backup(project):
    return "backup" in project.parent.name.lower()


def main_copy(projects):
    """Of several copies of one game, pick the original, then anything not called a backup, then the newest."""
    return max(projects, key=lambda p: (p.parent.name.lower() == p.stem.lower(), not is_backup(p),
                                        p.stat().st_mtime, str(p)))


def unreal():
    folders = {d / "Unreal Projects" for d in DOCUMENTS} | {DRIVE / "Unreal Projects", DRIVE / "UnrealProjects"}
    files = set()
    for base in SETTINGS:
        for settings in matching(base, "UnrealEngine/*/Saved/Config/*Editor/EditorSettings.ini",
                                 "Epic/UnrealEngine/*/Saved/Config/*Editor/EditorSettings.ini",
                                 "EpicGamesLauncher/Saved/Config/*/GameUserSettings.ini"):
            for line in read(settings).splitlines():
                if line.startswith("CreatedProjectPaths="):
                    folders.add(Path(line.split("=", 1)[1].strip().strip('"')))
                elif "RecentlyOpenedProjectFiles=" in line:
                    files.update(Path(p) for p in re.findall(r'((?:[A-Za-z]:)?[\\/][^"=,\r\n]*?\.uproject)', line))
    for folder in folders:
        if folder.is_absolute() and is_local(folder):
            files.update(matching(folder, "*/*.uproject"))
    copies = {}
    for file in {f.resolve() for f in files if is_local(f) and f.is_file()}:
        copies.setdefault((file.parent.parent, file.stem.lower()), []).append(file)
    originals = {file.stem.lower() for group in copies.values() for file in group if not is_backup(file)}
    for group in copies.values():
        file = main_copy(group)
        if is_backup(file) and file.stem.lower() in originals:
            continue  # the real one is in another folder
        try:
            about = json.loads(read(file)).get("Description")
        except (ValueError, AttributeError):
            about = ""
        yield file.parent, about[:200] if about and isinstance(about, str) else "A game made in Unreal Engine."


def unity():
    for base in SETTINGS:
        for name in ("UnityHub", "unityhub"):
            try:
                projects = json.loads(read(base / name / "projects-v1.json"))["data"]
            except (ValueError, KeyError, TypeError):
                continue
            for path in projects:
                if is_local(path) and (Path(path) / "ProjectSettings").is_dir():
                    yield Path(path).resolve(), "A game made in Unity."


def godot():
    for base in SETTINGS:
        for name in ("Godot", "godot"):
            for path in re.findall(r"^\[(.+)\]\s*$", read(base / name / "projects.cfg"), re.M):
                if is_local(path) and (Path(path) / "project.godot").is_file():
                    yield Path(path).resolve(), "A game made in Godot."


def roblox():
    # Roblox games saved only online aren't on the computer, so they can't be found here.
    for folder in DOCUMENTS + DESKTOPS + [d / name for d in DOCUMENTS for name in ("Roblox", "Roblox Studio")]:
        for file in matching(folder, "*.rbxl", "*.rbxlx"):
            yield file.resolve(), "A game made in Roblox Studio."


def find_games():
    """Every game found, as {path: description}."""
    return {path: about for engine in (unreal, unity, godot, roblox) for path, about in engine()}
