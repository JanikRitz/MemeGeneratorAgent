from __future__ import annotations

import argparse
import functools
import hashlib
import io
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

FONT_COMMIT = "d50d12f162efc7bde4ce60f64b03949c56c9f317"
FONT_URL = f"https://raw.githubusercontent.com/google/fonts/{FONT_COMMIT}/ofl/"
EMOJI_COMMIT = "8998f5dd683424a73e2314a8c1f1e359c19e8742"  # Noto Emoji v2.051
EMOJI_URL = f"https://raw.githubusercontent.com/googlefonts/noto-emoji/{EMOJI_COMMIT}/"

WEIGHTS = {
    "thin": 100, "extralight": 200, "light": 300, "regular": 400, "medium": 500,
    "semibold": 600, "bold": 700, "extrabold": 800, "black": 900,
}


@dataclass(frozen=True)
class FontFamily:
    name: str
    use: str
    files: dict[str, tuple[str, str]]  # style -> (path in google/fonts, sha256)
    weight: int = 400
    variable: bool = False

    def file_for(self, bold: bool, italic: bool) -> tuple[str, str]:
        wanted = ("bolditalic", "italic", "bold") if bold and italic else ("bold",) if bold else ("italic",) if italic else ()
        for style in (*wanted, "regular"):
            if style in self.files:
                return self.files[style]
        raise KeyError(self.name)


def _family(name: str, use: str, weight: int = 400, variable: bool = False, **files: tuple[str, str]) -> FontFamily:
    return FontFamily(name, use, files, weight, variable)


FONTS = {family.name: family for family in (
    _family("anton", "Classic top/bottom meme text, close to Impact",
            regular=("anton/Anton-Regular.ttf", "a4ba3a92350ebb031da0cb47630ac49eb265082ca1bc0450442f4a83ab947cab")),
    _family("bebasneue", "Tall all-caps titles",
            regular=("bebasneue/BebasNeue-Regular.ttf", "08e4623805102d819f58601e46e345648846075e363b2ceb23313c2d1c83ec73")),
    _family("oswald", "Condensed headlines with real lowercase", variable=True,
            regular=("oswald/Oswald[wght].ttf", "5b38c246e255a12f5712d640d56bcced0472466fc68983d2d0410ec0457c2817")),
    _family("archivoblack", "Heavy, wide statement text",
            regular=("archivoblack/ArchivoBlack-Regular.ttf", "dd9a89a019b4849f66ab75455fe7bdf931311042cbb0f0f97acc061539703180")),
    _family("montserrat", "Modern captions and panels", variable=True,
            regular=("montserrat/Montserrat[wght].ttf", "0f7b311b2f3279e4eef9b2f968bcdbab6e28f4daeb1f049f4f278a902bcd82f7"),
            italic=("montserrat/Montserrat-Italic[wght].ttf", "51607f316bc020e59f03cbf51543eecffbea501c0b31d73e5b82927c5cca442c")),
    _family("poppins", "Rounded, friendly captions", weight=500,
            regular=("poppins/Poppins-Medium.ttf", "90373e7d838d32468438fc3e152dca0bdb12edcab99ea639f158790b1ba1fd05"),
            bold=("poppins/Poppins-Bold.ttf", "983676516167748b74de6f4771fb384c664fd913acb8b471122ecacf5da5ea6c"),
            italic=("poppins/Poppins-MediumItalic.ttf", "765addf6c7c11ec3c54325cacd68cabd05df8e4b6455302d812a9b9bafd1c614"),
            bolditalic=("poppins/Poppins-BoldItalic.ttf", "3572ac8116a0ac7317d342262b29937bcbaf94d8f03f90df6fe666fa7e2fb43a")),
    _family("roboto", "Neutral text, Android and WhatsApp look", variable=True,
            regular=("roboto/Roboto[wdth,wght].ttf", "d7598e12c5dbef095ff8272cfc55da0250bd07fbdecbac8a530b9b277872a134"),
            italic=("roboto/Roboto-Italic[wdth,wght].ttf", "9725a847af6b460ffca162ae66d20dad48b01876137947180b42d7dcd7887182")),
    _family("inter", "Subtitles and iPhone-like interface text", variable=True,
            regular=("inter/Inter[opsz,wght].ttf", "29160a80ff49ddcab2c97711247e08b1fab27a484a329ce8b813d820dc559031"),
            italic=("inter/Inter-Italic[opsz,wght].ttf", "acd98e64795781b2058f07b18475e0ecee2a0fe2b42a49e2f9e37d0d6bf66ce6")),
    _family("nunitosans", "Soft text, close to the Snapchat chat font", variable=True,
            regular=("nunitosans/NunitoSans[YTLC,opsz,wdth,wght].ttf", "f934d7142fb4784bf828da485b7dcbd90c0c80d514e9d49a5da0ed3a1ae2491d"),
            italic=("nunitosans/NunitoSans-Italic[YTLC,opsz,wdth,wght].ttf", "d9d5db18f3c11221a4fbb553cbc709391c1179964c7eaa4466ef43c78aa4492f")),
    _family("tiktoksans", "TikTok captions", variable=True,
            regular=("tiktoksans/TikTokSans[opsz,slnt,wdth,wght].ttf", "0e7f0a3e924c9a86478fc6fc2946de2e4ab8fc704ed72ee40434ade94bb9b0c6")),
    _family("arimo", "Arial/Helvetica replacement: Snapchat bars, long story panels", variable=True,
            regular=("arimo/Arimo[wght].ttf", "e43898b143ec826ac8cb4034816458a7047fbe0836558de2a1f8c6223ae3e0ca"),
            italic=("arimo/Arimo-Italic[wght].ttf", "a80fc54fd0233c1dfe298577c4d00f5ae81d5bb83510975e473c47e699b7f4ed")),
    _family("comicneue", "Cleaner Comic Sans",
            regular=("comicneue/ComicNeue-Regular.ttf", "a0ee5a37c8b27c4db0700137d928598b1e23b0089e1546a8961909176b779360"),
            bold=("comicneue/ComicNeue-Bold.ttf", "3e7e5fccfd7e0788f317b43312151c1bd5cf058c9697a8d83eac3939050bd61e"),
            italic=("comicneue/ComicNeue-Italic.ttf", "e06bfd1552f5c9464c5665733ffd69239b0593885dbb9e059688a5900f78cf98"),
            bolditalic=("comicneue/ComicNeue-BoldItalic.ttf", "5c312c2a2fa64eee82f3b87fcfab8f3b12a5e59b043124401d322eb323cfbf16")),
    _family("bangers", "Comic-book shouting",
            regular=("bangers/Bangers-Regular.ttf", "4160a7311de9342674cce9160cde9fcbb30f48190397d86ff1b70b455af65824")),
    _family("caveat", "Handwritten notes", variable=True,
            regular=("caveat/Caveat[wght].ttf", "0bdb6b660482d31531b3945849fba5916b3ef8695da7024a9e6b9ee3c4157988")),
)}

_BMP_EMOJI = (
    "\u231A\u231B\u23E9-\u23EC\u23F0\u23F3\u25FD\u25FE\u2600\u2601\u2614\u2615\u261D\u2639\u263A\u2648-\u2653"
    "\u2665\u267F\u2693\u26A1\u26AA\u26AB\u26BD\u26BE\u26C4\u26C5\u26CE\u26D4\u26EA\u26F2\u26F3\u26F5\u26FA\u26FD"
    "\u2705\u270A-\u270C\u2728\u274C\u274E\u2753-\u2755\u2757\u2763\u2764\u2795-\u2797\u27B0\u27BF\u2B1B\u2B1C\u2B50\u2B55"
)
_BASE = (
    f"(?:[\U0001F004\U0001F0CF\U0001F18E\U0001F191-\U0001F19A\U0001F300-\U0001F64F\U0001F680-\U0001F6FF"
    f"\U0001F7E0-\U0001F7EB\U0001F900-\U0001F9FF\U0001FA70-\U0001FAFF{_BMP_EMOJI}]"
    "|[\u00A9\u00AE\u203C-\u3299](?=\uFE0F))"
)
_UNIT = f"{_BASE}\uFE0F?[\U0001F3FB-\U0001F3FF]?[\U000E0020-\U000E007F]*"
_JOINED = f"(?:{_UNIT}|[\u2640\u2642\u2695\u2696\u2708\u2764]\uFE0F?)"
EMOJI = re.compile(f"[\U0001F1E6-\U0001F1FF]{{2}}|[0-9#*]\uFE0F?\u20E3|{_UNIT}(?:\u200D{_JOINED})*")


def asset_dir() -> Path:
    override = os.environ.get("MEME_FONT_DIR")
    return Path(override) if override else Path(__file__).resolve().parents[2] / ".meme-fonts"


def match_family(name: str) -> tuple[FontFamily, int] | None:
    """Match 'Montserrat', 'bebas neue' or 'Montserrat-ExtraBold' to a catalog family and weight."""
    key = re.sub(r"[\s_-]+", "", name.lower())
    if key in FONTS:
        return FONTS[key], FONTS[key].weight
    for label in sorted(WEIGHTS, key=len, reverse=True):
        family = FONTS.get(key.removesuffix(label)) if key.endswith(label) else None
        if family and (family.variable or WEIGHTS[label] == family.weight):
            return family, WEIGHTS[label]
    return None


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def _store(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".download-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def font_file(family: FontFamily, bold: bool = False, italic: bool = False) -> Path:
    remote, digest = family.file_for(bold, italic)
    path = asset_dir() / Path(remote).name
    if path.is_file():
        return path
    try:
        content = _download(FONT_URL + urllib.parse.quote(remote))
    except OSError as exc:
        raise RuntimeError(f"Could not download font {family.name!r}; the first use needs internet access: {exc}") from exc
    if hashlib.sha256(content).hexdigest() != digest:
        raise RuntimeError(f"Downloaded font {family.name!r} failed its checksum")
    _store(path, content)
    return path


def _emoji_remote(cluster: str) -> str:
    points = [ord(character) for character in cluster if character != "\uFE0F"]
    if all(0x1F1E6 <= point <= 0x1F1FF for point in points):
        return "third_party/region-flags/png/" + "".join(chr(point - 0x1F1E6 + ord("A")) for point in points) + ".png"
    return "png/128/emoji_u" + "_".join(f"{point:04x}" for point in points) + ".png"


@functools.lru_cache(maxsize=256)
def emoji_image(cluster: str) -> Image.Image | None:
    """Return the emoji artwork, or None when the emoji set does not include it."""
    remote = _emoji_remote(cluster)
    path = asset_dir() / "emoji" / Path(remote).name
    if not path.is_file():
        try:
            content = _download(EMOJI_URL + remote)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise RuntimeError(f"Could not download emoji {cluster!r}: {exc}") from exc
        except OSError as exc:
            raise RuntimeError(f"Could not download emoji {cluster!r}; the first use needs internet access: {exc}") from exc
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
        _store(path, content)
    with Image.open(path) as image:
        return image.convert("RGBA")


def render_sheet(output: Path) -> None:
    from RichTextRenderer import RichTextRenderer

    row, width = 150, 1500
    sheet = Image.new("RGB", (width, row * len(FONTS)), "white")
    for index, family in enumerate(FONTS.values()):
        color = "#ffffff" if index % 2 == 0 else "#eef1f5"
        options = dict(horizontal_align="left", stroke_width=0, shadow_enabled=False, background_fill=color, text_color="#111111")
        label = RichTextRenderer(family=FONTS["inter"])
        sample = RichTextRenderer(family=family, weight=family.weight)
        left, _ = label.fit_canvas([{"text": f"{family.name}\n", "size": 30, "bold": True}, {"text": family.use, "size": 20}], 480, row, **options)
        right, _ = sample.fit_canvas([{**token, "size": 46} for token in sample.parse_tokens("When it works **first try** *again* 😂")], width - 480, row, **options)
        sheet.paste(left.convert("RGB"), (0, index * row))
        sheet.paste(right.convert("RGB"), (480, index * row))
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output)


def main() -> None:
    parser = argparse.ArgumentParser(description="List or preview the downloadable caption fonts (all SIL Open Font License).")
    parser.add_argument("--sheet", type=Path, help="Render a PNG showing every font")
    args = parser.parse_args()
    if args.sheet:
        render_sheet(args.sheet)
        print(args.sheet)
        return
    for family in FONTS.values():
        bold = "bold" if family.variable or "bold" in family.files else "-"
        italic = "italic" if "italic" in family.files or family.name == "tiktoksans" else "-"
        print(f"{family.name:<14}{bold:<6}{italic:<8}{family.use}")


if __name__ == "__main__":
    main()
