"""Tests for the site's text font: NVIDIA Sans, served from the site's own static files."""

import hashlib
import re
import struct

from tests.test_web import REPO_ROOT, _SiteCase

STATIC = REPO_ROOT / "web" / "static"
STYLES = (STATIC / "style.css").read_text(encoding="utf-8")
FACES = re.findall(r"@font-face\s*\{([^}]*)\}", STYLES)
SOURCE = re.compile(r'url\("(fonts/(NVIDIASans-\w+\.ttf)\?v=[\w.]+)"\) format\("truetype"\)')

# The four files, byte for byte as copied from an NVIDIA-managed installation.
DIGESTS = {
    "NVIDIASans-Regular.ttf": "c2e260ec3962c9d486e01c9c2e59b736fa3b78efb6e6db5764ddfa3c4e15464e",
    "NVIDIASans-Italic.ttf": "324ff52b843df060c6cc827bd486a2821aeaf72dec33768b46aef97464e39268",
    "NVIDIASans-Bold.ttf": "aa73cde03bcedf69ec9a9e4f1fbabd75abcc00f94f01a8e6f3d74334c66b5358",
    "NVIDIASans-BoldItalic.ttf": "2e5c50e0c304ff97e0b218758276386080c6e6de9c224bb66c4d44efee6e062e",
}


def _declared(face: str, name: str) -> str:
    return re.search(rf"(?:^|;|\s){name}:\s*([^;]+);", face).group(1).strip()


def _source(face: str) -> tuple[str, str]:
    """A face's address as the stylesheet gives it, and the name of the file it points at."""
    source = SOURCE.fullmatch(_declared(face, "src"))
    assert source, f"a browser may not load this face: {_declared(face, 'src')}"
    return source.group(1), source.group(2)


def _weight_and_style(font: bytes) -> tuple[str, str]:
    """What a TrueType file says it is, from its OS/2 table."""
    for index in range(struct.unpack(">H", font[4:6])[0]):
        tag, _, offset, _ = struct.unpack(">4sIII", font[12 + 16 * index : 28 + 16 * index])
        if tag == b"OS/2":
            weight = struct.unpack(">H", font[offset + 4 : offset + 6])[0]
            selection = struct.unpack(">H", font[offset + 62 : offset + 64])[0]
            return str(weight), "italic" if selection & 1 else "normal"
    raise AssertionError("the file has no OS/2 table")


def test_stylesheet_declares_the_four_faces_the_text_uses():
    faces = {(_declared(face, "font-style"), _declared(face, "font-weight")) for face in FACES}
    # Regular and bold, upright and italic. The site's 600 weight is drawn with bold.
    assert faces == {("normal", "400"), ("italic", "400"), ("normal", "700"), ("italic", "700")}
    assert len(FACES) == 4
    for face in FACES:
        assert _declared(face, "font-family") == '"NVIDIA Sans"'
        assert _declared(face, "font-display") == "swap", "text shows while a font loads"


def test_each_face_points_at_the_file_of_that_weight_and_style():
    for face in FACES:
        _, name = _source(face)
        declared = (_declared(face, "font-weight"), _declared(face, "font-style"))
        assert declared == _weight_and_style((STATIC / "fonts" / name).read_bytes()), name


def test_shipped_files_are_the_declared_ones_unchanged():
    names = sorted(_source(face)[1] for face in FACES)
    assert names == sorted(DIGESTS), "every declared file is one of the four"
    assert names == sorted(path.name for path in (STATIC / "fonts").glob("*.ttf")), (
        "no font ships unused"
    )
    for name in names:
        digest = hashlib.sha256((STATIC / "fonts" / name).read_bytes()).hexdigest()
        assert digest == DIGESTS[name], f"{name} is not the file that was copied in"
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
    def test_site_serves_each_font_whole_and_lets_browsers_keep_it(self):
        for face in FACES:
            address, name = _source(face)
            response = self.fetch(f"/static/{address}")
            assert response.code == 200, name
            assert hashlib.sha256(response.body).hexdigest() == DIGESTS[name], name
            # Without a lifetime the browser asks again on later pages, and the text is
            # drawn in the system's font first each time.
            assert "max-age=" in response.headers.get("Cache-Control", ""), name

    def test_pages_may_load_fonts_from_the_site_and_nowhere_else(self):
        policy = self.fetch("/learn/sample").headers["Content-Security-Policy"]
        assert "default-src 'self'" in policy and "font-src" not in policy
