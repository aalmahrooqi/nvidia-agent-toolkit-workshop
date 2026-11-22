"""Tests for the site's text font: NVIDIA Sans, served from the site's own static files."""

import re
from pathlib import PurePosixPath

from tests.test_web import REPO_ROOT, _SiteCase

STATIC = REPO_ROOT / "web" / "static"
STYLES = (STATIC / "style.css").read_text(encoding="utf-8")
FACES = re.findall(r"@font-face\s*\{([^}]*)\}", STYLES)
TRUETYPE = b"\x00\x01\x00\x00"


def _declared(face: str, name: str) -> str:
    return re.search(rf"{name}:\s*([^;]+);", face).group(1).strip()


def test_stylesheet_declares_the_four_faces_the_text_uses():
    faces = {(_declared(face, "font-style"), _declared(face, "font-weight")) for face in FACES}
    # Regular and bold, upright and italic. The site's 600 weight is drawn with bold.
    assert faces == {("normal", "400"), ("italic", "400"), ("normal", "700"), ("italic", "700")}
    assert len(FACES) == 4
    for face in FACES:
        assert _declared(face, "font-family") == '"NVIDIA Sans"'
        assert _declared(face, "font-display") == "swap", "text shows while a font loads"


def test_every_declared_file_ships_with_the_site_and_is_a_font():
    files = re.findall(r'url\("([^"]+)"\)', "".join(FACES))
    assert len(files) == len(set(files)) == 4
    for name in files:
        assert (STATIC / name).read_bytes()[:4] == TRUETYPE, f"{name} is not a TrueType font"
    shipped = sorted(path.name for path in (STATIC / "fonts").glob("*.ttf"))
    assert shipped == sorted(PurePosixPath(name).name for name in files), "no font ships unused"
    notice = (STATIC / "fonts" / "NOTICE.txt").read_text(encoding="utf-8")
    assert "NVIDIA Corporation" in notice and "Apache-2.0" in notice


def test_text_uses_the_font_and_code_does_not():
    body = re.search(r"\nbody\s*\{([^}]*)\}", STYLES).group(1)
    assert re.search(r'font:\s*16px/1\.6 "NVIDIA Sans", system-ui', body), (
        "the system's font stays as the fallback while the files load"
    )
    code_fonts = re.findall(r"font:[^;]*monospace;", STYLES)
    assert code_fonts and all("NVIDIA Sans" not in rule for rule in code_fonts)


class TestFontsAreServed(_SiteCase):
    def test_site_serves_the_font_files_and_its_pages_may_load_them(self):
        for name in re.findall(r'url\("([^"]+)"\)', "".join(FACES)):
            response = self.fetch(f"/static/{name}")
            assert response.code == 200, name
            assert response.body[:4] == TRUETYPE, name
        policy = self.fetch("/learn/sample").headers["Content-Security-Policy"]
        # Fonts fall under default-src: the site's own files and nothing else.
        assert "default-src 'self'" in policy and "font-src" not in policy
