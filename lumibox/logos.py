"""Use the supplied artwork in source checkouts and app-only updates."""
from base64 import b64encode
from pathlib import Path
from textwrap import wrap

FILES = {"lampa": "lampa.png", "hdrezka": "hdrezka.jpg", "tmdb": "tmdb.svg"}


def image_data(name):
    try:
        from logo_assets import IMAGES
    except ModuleNotFoundError as exc:
        if exc.name != "logo_assets":
            raise
        return (Path(__file__).resolve().parents[1] / "assets" / FILES[name]).read_bytes()
    return IMAGES[name]


def packed_module():
    # Keep the archive's application payload readable by older updaters.
    lines = ["from base64 import b64decode", "", "IMAGES = {"]
    for name in FILES:
        image = b64encode(image_data(name)).decode("ascii")
        lines.append(f'    "{name}": b64decode(')
        lines.extend(f'        "{part}"' for part in wrap(image, 96))
        lines.append("    ),")
    return ("\n".join([*lines, "}", ""])).encode("ascii")
