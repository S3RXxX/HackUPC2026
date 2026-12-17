"""Build the downscaled meme images used by the in-browser (GitHub Pages) version.

The originals in data/memes/ are up to 6000 px and ~94 MB in total, too heavy to
download in a browser. This writes data/memes_web/<name>.jpg (max 1400 px).

Run again after adding memes:  python tools/build_web_assets.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from memegen.pipeline import DATA_DIR, load_meme_image, load_memes  # noqa: E402

MAX_SIDE = 1400
OUT_DIR = os.path.join(DATA_DIR, "memes_web")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    memes = load_memes()
    for name in memes:
        img = load_meme_image(name)
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        img.save(os.path.join(OUT_DIR, name + ".jpg"), quality=85, optimize=True, progressive=True)
    print(f"Wrote {len(memes)} images to {OUT_DIR}")


if __name__ == "__main__":
    main()
