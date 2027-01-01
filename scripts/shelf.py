"""Shelf: keeps one page that shows every project you work on."""
import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from games import find_games

HOME = Path.home().resolve()
SHELF = HOME / "Shelf"
TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "shelf.html"
MARKERS = {".git", "package.json", "pyproject.toml", "requirements.txt", "cargo.toml", "go.mod",
           "index.html", "readme.md", "readme.txt", "readme", "skill.md", "project.godot", "projectsettings"}
MARKER_TYPES = {".uproject", ".rbxl", ".rbxlx"}
SKIP = {"node_modules", "venv", "env", "__pycache__", "dist", "build", "target", "library",
        "intermediate", "deriveddatacache", "binaries", "saved", "temp", "logs"}
NOT_PROJECTS = {base / name for base in (HOME, HOME / "OneDrive") for name in ("", "Desktop", "Documents", "Downloads", "Shelf")}
TYPES = ("game", "website", "tool", "school", "art", "other")
STATUSES = ("active", "almost", "sleeping", "finished", "hidden")
ASK_EVERY = 30 * 60
LOOK_FOR_GAMES_EVERY = 60 * 60


def children(folder):
    try:
        return sorted(folder.iterdir(), key=lambda p: p.name.lower())
    except OSError as error:
        print(f"Could not read {folder}: {error}", file=sys.stderr)
        return []


def is_visible_folder(path):
    return path.is_dir() and not path.is_symlink() and not path.name.startswith(".") and path.name.lower() not in SKIP


def find_projects(folder, depth=3):
    """Return (has_marker, projects). Folders that only group projects are looked inside."""
    items = children(folder)
    if any(p.name.lower() in MARKERS or p.suffix.lower() in MARKER_TYPES for p in items):
        return True, [folder]
    found, marked = [], False
    # shortcut: looks 3 folders deep, raise depth if people nest projects further
    if depth:
        for sub in items:
            if is_visible_folder(sub):
                sub_marked, sub_found = find_projects(sub, depth - 1)
                marked = marked or sub_marked
                found += sub_found
    has_files = any(p.is_file() and not p.name.startswith(".") for p in items)
    if has_files and not marked:
        return False, [folder]
    return marked, found


def project_for(cwd):
    """The project a session is in, or None for places like the home folder."""
    cwd = Path(cwd).resolve()
    folder = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists() and p not in HOME.parents and p != HOME), cwd)
    if folder == HOME or folder in HOME.parents or folder in NOT_PROJECTS or not folder.is_dir():
        return None
    return folder if find_projects(folder)[1] == [folder] else None


def last_touched(project):
    # shortcut: file dates, which a fresh download resets; read git history if that matters
    if project.is_file():
        return int(project.stat().st_mtime)
    newest = 0
    for folder, subs, files in os.walk(project):
        subs[:] = [s for s in subs if not s.startswith(".") and s.lower() not in SKIP]
        for name in files:
            if name.startswith("."):
                continue
            try:
                newest = max(newest, os.lstat(os.path.join(folder, name)).st_mtime)
            except OSError:
                pass
    return int(newest or project.stat().st_mtime)


def readme_start(project):
    for item in children(project):
        if item.name.lower().startswith("readme") and item.is_file() and not item.is_symlink():
            with item.open(encoding="utf-8", errors="replace") as file:
                return file.read(400)
    return ""


def load():
    path = SHELF / "shelf.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"asked_older": False, "projects": {}}


def write(name, text):
    temporary = SHELF / f"{name}.tmp"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, SHELF / name)


@contextmanager
def open_shelf():
    """Load the shelf, then save it and rebuild the page. Locked, since several sessions can run at once."""
    SHELF.mkdir(exist_ok=True)
    lock = SHELF / "lock"
    for _ in range(100):
        try:
            lock.mkdir()
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.rmdir()
            except FileNotFoundError:
                pass
            time.sleep(0.05)
    else:
        sys.exit("The shelf is busy. Try again in a moment.")
    try:
        data = load()
        yield data
        cards = [{"path": path, **card} for path, card in data["projects"].items()
                 if card["status"] != "hidden" and Path(path).exists()]
        page = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(cards).replace("<", "\\u003c"))
        write("shelf.json", json.dumps(data, indent=1))
        write("shelf.html", page)
    finally:
        lock.rmdir()


def card_for(data, project):
    title = (project.stem if project.is_file() else project.name).replace("-", " ").replace("_", " ").strip()
    return data["projects"].setdefault(str(project), {
        "title": title[:1].upper() + title[1:], "about": "", "type": "other", "status": "active", "next": "",
        "touched": last_touched(project), "updated": 0, "asked": 0})


def add_games():
    """Put every game the engines know about on the shelf. Cards people already have keep their words."""
    # Dates are read before the shelf is locked, because big games take a while.
    games = [(path, about, last_touched(path)) for path, about in find_games().items()]
    added = []
    with open_shelf() as data:
        data["looked_for_games"] = int(time.time())
        for path, about, touched in games:
            new = str(path) not in data["projects"]
            card = card_for(data, path)
            card["touched"] = touched
            if new:
                card.update(about=about, type="game")
                added.append(card["title"])
    return added


def hook():
    event = json.load(sys.stdin.buffer)
    # Cloud sessions run on a temporary computer, so a shelf there would be lost.
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true" or event.get("stop_hook_active"):
        return
    if event["hook_event_name"] == "SessionStart":
        if time.time() - load().get("looked_for_games", 0) > LOOK_FOR_GAMES_EVERY:
            add_games()
        elif (SHELF / "shelf.json").exists():
            with open_shelf():  # redraws the page, so an update to Shelf shows up right away
                pass
    project = project_for(event["cwd"])
    if not project:
        return
    card = load()["projects"].get(str(project))
    stopping = event["hook_event_name"] == "Stop"
    if card and (card["status"] == "hidden" or stopping and time.time() - max(card["asked"], card["updated"]) < ASK_EVERY):
        return
    with open_shelf() as data:
        card = card_for(data, project)
        card["touched"] = last_touched(project)
        if not stopping or card["updated"] and card["touched"] <= card["updated"]:
            return
        card["asked"] = int(time.time())
        message = (f"Shelf: the card for {json.dumps(str(project))} is out of date. Use the shelf:shelf skill to save what it is, its status "
                   "and the next step, then stop without repeating your last answer.")
        if not data["asked_older"]:
            data["asked_older"] = True
            message += (f" This is their first card, so also tell them in two short sentences that their page is at "
                        f"{SHELF / 'shelf.html'}, and ask if they want you to find their older projects too.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": message}}))


def save(args):
    project = args.folder.expanduser().resolve()
    if not project.exists():
        sys.exit(f"{project} does not exist.")
    with open_shelf() as data:
        card = card_for(data, project)
        card.update({key: getattr(args, key) for key in ("title", "about", "type", "status", "next")
                     if getattr(args, key) is not None})
        card["touched"], card["updated"] = last_touched(project), int(time.time())
    print(f"Saved {card['title']}. The page is {SHELF / 'shelf.html'}")


def find(folder):
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"{folder} is not a folder.")
    known = load()["projects"]
    return [{"path": str(p), "on_shelf": str(p) in known,
             "days_since_touched": max(0, int((time.time() - last_touched(p)) // 86400)),
             "files": [c.name for c in children(p) if not c.name.startswith(".")][:15],
             "readme": readme_start(p)}
            for sub in children(folder) if is_visible_folder(sub) for p in find_projects(sub)[1]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("hook", help="run by Claude Code, not by you")
    commands.add_parser("list", help="print every card")
    commands.add_parser("games", help="add games from Unreal, Unity, Godot and Roblox Studio")
    commands.add_parser("find", help="list projects in a folder").add_argument("folder", type=Path)
    saver = commands.add_parser("save", help="add or change a card")
    saver.add_argument("folder", type=Path)
    for name in ("title", "about", "next"):
        saver.add_argument(f"--{name}")
    saver.add_argument("--type", choices=TYPES)
    saver.add_argument("--status", choices=STATUSES)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # Windows can't print every character by default
    if args.command == "hook":
        hook()
    elif args.command == "games":
        added = add_games()
        print(f"Added {len(added)} games: {', '.join(added)}" if added else "No new games found.")
    elif args.command == "save":
        save(args)
    elif args.command == "find":
        print(json.dumps(find(args.folder), indent=1))
    else:
        print(json.dumps({"page": str(SHELF / "shelf.html"), **load()}, indent=1))


if __name__ == "__main__":
    main()
