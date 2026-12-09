"""Copies the app's code and data (tracked and untracked, not ignored) into staged/, which build.gradle hands to
Chaquopy. Private inputs refuse to be staged."""
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEST = HERE / "staged"
PACKAGES = ("pokeuds", "gui", "docs", "profiles")
PRIVATE = (".keys", ".pk1", ".pk2", ".pk3", ".pk4", ".pk5", ".pk6", ".pk7", ".pk8", ".wmbcap", ".sav")
LEFT_OUT = ("pokeuds/app/data/pkhex/",)          # the desktop's helper: the phone's is a native library (build_native.py)


def stage(dest: Path = DEST) -> int:
    """Copies the app's tracked and untracked code and data (PACKAGES) into ``dest``, refusing private files. The iOS
    build (examples/ios/build.py) stages the same files into its bundle."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                             "--", *PACKAGES], check=True, capture_output=True).stdout.decode()
    count = 0
    for name in listed.split("\0"):
        if not name or name.startswith(LEFT_OUT) or "__pycache__" in name:
            continue
        relative = Path(name)
        if not (ROOT / relative).is_file():          # deleted in the working tree
            continue
        if relative.name == "aes_keys.txt" or relative.suffix.lower() in PRIVATE:
            raise ValueError("Private input cannot be staged: " + name)
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
        count += 1
    return count


if __name__ == "__main__":
    print(f"Staged {stage()} files of the app's code and data: {DEST}")
