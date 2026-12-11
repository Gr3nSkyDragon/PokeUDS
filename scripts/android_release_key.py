"""Make the Android app's release signing key, once, and the two values the release workflow takes as secrets.

    python scripts/android_release_key.py

Writes %APPDATA%\\PokeUDS-release (~/.config/PokeUDS-release elsewhere): android-release.jks, its password, and
android-release.jks.base64. On GitHub, Settings, Secrets and variables, Actions: ANDROID_RELEASE_KEYSTORE is the
.base64 file's text and ANDROID_RELEASE_PASSWORD the password file's (or with gh: --gh sets both). Keep the key and
back it up: an APK signed with another key does not install over one signed with this one, so a lost key means every
player uninstalls (and loses the app's data) to update. Needs keytool (any JDK). After pokeldn's script.
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

HOME = (Path(os.environ.get("APPDATA", Path.home())) if sys.platform == "win32" else Path.home() / ".config") \
    / "PokeUDS-release"
KEY = HOME / "android-release.jks"
PASSWORD = HOME / "android-release.password"
ENCODED = HOME / "android-release.jks.base64"


def keytool() -> str:
    found = shutil.which("keytool")
    if found:
        return found
    if os.environ.get("JAVA_HOME"):
        return str(Path(os.environ["JAVA_HOME"]) / "bin" / "keytool")
    raise SystemExit("keytool not found: install a JDK or set JAVA_HOME")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gh", metavar="OWNER/REPO", help="also store both secrets on that repository with gh")
    args = parser.parse_args()
    if not KEY.exists():
        HOME.mkdir(parents=True, exist_ok=True)
        word = secrets.token_hex(24)
        subprocess.run([keytool(), "-genkeypair", "-keystore", str(KEY), "-storetype", "PKCS12",
                        "-alias", "pokeuds", "-keyalg", "RSA", "-keysize", "4096", "-validity", "36500",
                        "-storepass", word, "-keypass", word, "-dname", "CN=PokeUDS"], check=True)
        PASSWORD.write_text(word)
        if sys.platform != "win32":
            KEY.chmod(0o600)
            PASSWORD.chmod(0o600)
        print(f"Made the release key {KEY}. Back it up: it cannot be made again.")
    ENCODED.write_text(base64.b64encode(KEY.read_bytes()).decode())
    if args.gh:
        subprocess.run(["gh", "secret", "set", "ANDROID_RELEASE_KEYSTORE", "-R", args.gh],
                       input=ENCODED.read_bytes(), check=True)
        subprocess.run(["gh", "secret", "set", "ANDROID_RELEASE_PASSWORD", "-R", args.gh],
                       input=PASSWORD.read_bytes(), check=True)
        print(f"Stored as {args.gh}'s ANDROID_RELEASE_KEYSTORE and ANDROID_RELEASE_PASSWORD secrets.")
    else:
        print(f"ANDROID_RELEASE_KEYSTORE: the text of {ENCODED}")
        print(f"ANDROID_RELEASE_PASSWORD: the text of {PASSWORD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
