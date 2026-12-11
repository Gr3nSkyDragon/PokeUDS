"""gui/web, laid over Flet's web client on phones: the CJK fonts it asks for, and the loading screen's mark."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def test_every_cjk_font_piece_flet_asks_for_is_bundled():
    pytest.importorskip("flet_web")
    import web_fonts

    assert web_fonts.wanted(), "no CJK pieces found in flet_web's main.dart.js"
    assert web_fonts.problems() == [], "run: python scripts/web_fonts.py"


def test_the_loading_screen_shows_the_pokeuds_mark():
    assert (ROOT / "gui" / "web" / "icons" / "loading-animation.png").stat().st_size > 1000
    assert 'assets_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")' in \
        (ROOT / "gui" / "main.py").read_text(encoding="utf-8")


def test_the_desktop_app_leaves_the_web_fonts_out():
    text = (ROOT / "scripts" / "build_exe.py").read_text(encoding="utf-8")
    assert '"gui/web"' not in text
