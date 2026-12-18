"""Daily backups of Otto's life: state.json, memory.db and character.md.

Once per real day (and when he starts) a dated copy goes to data/backups/, and to a
second folder if there is one: OTTO_BACKUP_DIR, or else OneDrive when it is signed in
(it syncs the copy to the cloud). The newest KEEP copies are kept.

    OTTO_BACKUP_DIR=D:\\otto-backups   a second folder of your choice
    OTTO_BACKUP_DIR=off                only data/backups/

If data/backup-repo/ is a git clone (of a PRIVATE repository: visitors' names and words
are in there), today's files are also committed and pushed to it. The clone's own git
config holds the key to use. A failed push is tried again every hour.

Restore: stop Otto, copy the three files of one day back into data/, start Otto.
"""
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
from dataclasses import asdict

KEEP = 7
DAY_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def destinations(data: str) -> list[str]:
    dests = [os.path.join(data, "backups")]
    extra = os.environ.get("OTTO_BACKUP_DIR", "").strip()
    if extra.lower() in ("off", "none", "0"):
        return dests
    if not extra and not os.environ.get("OTTO_DATA"):     # test runs never touch OneDrive
        onedrive = _onedrive()
        if onedrive:
            extra = os.path.join(onedrive, "Otto backups")
    if extra:
        dests.append(extra)
    return dests


def _onedrive() -> str | None:
    """The OneDrive folder, only if an account is signed in.

    Windows makes the folder even when nobody is; a copy there would never reach the cloud.
    """
    try:
        import winreg
        for account in ("Personal", "Business1"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    rf"Software\Microsoft\OneDrive\Accounts\{account}") as k:
                    folder = winreg.QueryValueEx(k, "UserFolder")[0]
            except OSError:
                continue
            if folder and os.path.isdir(folder):
                return folder
    except ImportError:
        pass                              # not Windows
    return None


def today() -> str:
    return datetime.date.today().isoformat()


def due(data: str) -> bool:
    return not os.path.isdir(os.path.join(data, "backups", today())) or _push_due(data)


def _push_due(data: str) -> bool:
    git_dir = os.path.join(data, "backup-repo", ".git")
    if not os.path.isdir(git_dir):
        return False
    try:
        with open(os.path.join(git_dir, "otto-pushed"), encoding="utf-8") as f:
            return f.read().strip() != today()
    except OSError:
        return True


def _git(repo: str, *args: str, ok: tuple = (0,)) -> int:
    exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    r = subprocess.run([exe, "-C", repo, *args], capture_output=True, text=True, timeout=120,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode not in ok:
        raise OSError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.returncode


def _push(data: str, src: str) -> str:
    repo = os.path.join(data, "backup-repo")
    _copy_files(src, repo)
    _git(repo, "add", "--", *os.listdir(src))
    if _git(repo, "diff", "--cached", "--quiet", ok=(0, 1)):
        _git(repo, "commit", "-q", "-m", f"Otto on {today()}")
    _git(repo, "push", "-q", "origin", "HEAD:main")
    with open(os.path.join(repo, ".git", "otto-pushed"), "w", encoding="utf-8") as f:
        f.write(today())
    return "GitHub"


def snapshot(world, character_path: str) -> dict[str, bytes]:
    """Main thread: take the small files from memory, not from disk.

    On Windows, a backup reading state.json while Otto replaces it would make his save fail.
    """
    files = {"state.json": json.dumps(asdict(world), indent=1).encode("utf-8")}
    if os.path.exists(character_path):
        with open(character_path, "rb") as f:
            files["character.md"] = f.read()
    return files


def write(data: str, files: dict[str, bytes], mem) -> list[str]:
    """Worker thread: write today's copy. Returns what was written (and what failed).

    The database is copied once, under the memory lock, into data/backups on this disk,
    which is quick; the other folders (OneDrive) get a plain copy of that finished folder,
    so a slow cloud folder never holds the lock that Otto's main loop needs.
    Raises if the local copy fails.
    """
    name = today()
    local_dir = destinations(data)[0]
    local = _write_dir(local_dir, name, lambda tmp: _fill(tmp, files, mem))
    done = [local]
    for dest in destinations(data)[1:]:
        try:
            done.append(_write_dir(dest, name, lambda tmp: _copy_files(local, tmp)))
        except (OSError, sqlite3.Error) as e:
            done.append(f"FAILED {dest}: {e}")
    if _push_due(data):
        try:
            done.append(_push(data, local))
        except (OSError, subprocess.SubprocessError) as e:
            done.append(f"FAILED GitHub: {e}")
    return done


def _fill(tmp: str, files: dict[str, bytes], mem) -> None:
    for fname, blob in files.items():
        with open(os.path.join(tmp, fname), "wb") as f:
            f.write(blob)
    out = sqlite3.connect(os.path.join(tmp, "memory.db"))
    try:
        with mem.lock:                # a consistent copy, even while Otto is writing
            mem.db.backup(out)
    finally:
        out.close()


def _copy_files(src: str, tmp: str) -> None:
    for fname in os.listdir(src):
        shutil.copy2(os.path.join(src, fname), os.path.join(tmp, fname))


def _write_dir(dest: str, name: str, fill) -> str:
    """Fill dest/name.partial, then swap it in as dest/name, so a half copy never counts."""
    final, tmp = os.path.join(dest, name), os.path.join(dest, name + ".partial")
    try:
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        fill(tmp)
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    prune(dest)
    return final


def prune(dest: str, keep: int = KEEP) -> None:
    days = sorted(d for d in os.listdir(dest) if DAY_DIR.match(d))
    for old in days[:-keep]:
        shutil.rmtree(os.path.join(dest, old), ignore_errors=True)
