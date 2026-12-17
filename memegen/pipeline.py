"""Code -> issue -> meme template -> caption -> rendered meme."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from collections import Counter
from urllib.parse import quote

import numpy as np
from PIL import Image

from .layout import render_meme
from .llm import IN_BROWSER, LLMConfig, complete_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
MEMES_DIR = os.path.join(DATA_DIR, "memes")
WEB_MEMES_DIR = "data/memes_web"  # downscaled JPEG copies served on GitHub Pages

HUMOR_TAGS = [
    "sarcastic", "ironic", "playful", "wholesome", "absurd", "dark", "aggressive", "serious",
    "educational", "criticism", "self_own", "expectation_vs_reality", "realization", "confusion",
]


# ------------------------------------------------------------------ data

def load_rules(path: str = os.path.join(DATA_DIR, "rules.csv")) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return [row["Malpractice"].strip() for row in csv.DictReader(f) if row.get("Malpractice", "").strip()]


def load_memes(path: str = os.path.join(DATA_DIR, "memes.json")) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def meme_tags(meme: dict) -> set[str]:
    return {t.lower() for key in ("intent", "tone", "structure") for t in meme.get(key, [])}


def meme_text(meme: dict) -> str:
    return " ".join([meme.get("description", "")] + [" ".join(meme.get(k, [])) for k in ("intent", "tone", "structure")])


def load_meme_image(name: str, base_url: str | None = None) -> Image.Image:
    """Local: read memes/<name>. Browser: download memes_web/<name>.jpg from the site."""
    if IN_BROWSER:
        import requests

        url = f"{base_url.rstrip('/')}/{WEB_MEMES_DIR}/{quote(name)}.jpg"
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content)).convert("RGB")
    img = Image.open(os.path.join(MEMES_DIR, name))
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    return img.convert("RGB")


# ------------------------------------------------------------------ retrieval

_WORD = re.compile(r"[a-z]+")


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower().replace("_", " ")) if len(w) > 2]


class MemeIndex:
    """Semantic search over the meme descriptions.

    Uses sentence-transformers when it is installed (local runs), otherwise a
    TF-IDF index that also works in the browser.
    """

    def __init__(self, memes: dict, use_embeddings: bool | None = None):
        self.memes = memes
        self.names = list(memes)
        docs = [meme_text(memes[n]) for n in self.names]
        self.model = None
        if use_embeddings is None:
            use_embeddings = not IN_BROWSER and os.environ.get("MEME_EMBEDDINGS", "1") != "0"
        if use_embeddings:
            try:
                from sentence_transformers import SentenceTransformer

                self.model = SentenceTransformer("all-MiniLM-L6-v2")
                self.matrix = np.asarray(self.model.encode(docs, normalize_embeddings=True))
            except Exception:
                self.model = None
        if self.model is None:
            toks = [_tokens(d) for d in docs]
            df = Counter(t for ts in toks for t in set(ts))
            self.vocab = {t: i for i, t in enumerate(sorted(df))}
            self.idf = np.array([math.log((1 + len(docs)) / (1 + df[t])) + 1 for t in sorted(df)])
            self.matrix = np.stack([self._tfidf(ts) for ts in toks])

    def _tfidf(self, toks: list[str]) -> np.ndarray:
        v = np.zeros(len(self.vocab))
        for t, c in Counter(toks).items():
            if t in self.vocab:
                v[self.vocab[t]] = c
        v *= self.idf
        n = np.linalg.norm(v)
        return v / n if n else v

    def encode(self, text: str) -> np.ndarray:
        if self.model is not None:
            return np.asarray(self.model.encode([text], normalize_embeddings=True))[0]
        return self._tfidf(_tokens(text))

    def search(self, query: str, user_tags: list[str], k: int = 6) -> list[dict]:
        sims = self.matrix @ self.encode(query)
        wanted = {t.strip().lower() for t in user_tags if t.strip()}
        results = []
        for i, name in enumerate(self.names):
            overlap = len(wanted & meme_tags(self.memes[name]))
            results.append({"name": name, "score": float(sims[i]), "tag_score": overlap,
                            "rank": float(sims[i]) + 0.25 * overlap, "meme": self.memes[name]})
        results.sort(key=lambda r: r["rank"], reverse=True)
        return results[:k]


# ------------------------------------------------------------------ LLM steps

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "issue": {"type": "string", "description": "Short name of the most critical problem"},
        "explanation": {"type": "string", "description": "One or two sentences: what is wrong and why it matters"},
        "fix": {"type": "string", "description": "One sentence on how to fix it"},
    },
    "required": ["issue", "explanation", "fix"],
    "additionalProperties": False,
}


def analyze_code(cfg: LLMConfig, code: str, rules: list[str]) -> dict:
    rules_text = "\n".join(f"- {r}" for r in rules)
    prompt = f"""Review the code below against the rule database and report only the single most critical issue.
Keep every field short and concrete; refer to the actual names in the code.

<rules>
{rules_text}
</rules>

<code>
{code}
</code>"""
    return complete_json(cfg, "You are a precise static code analysis engine.", prompt, ANALYSIS_SCHEMA)


def caption_schema(names: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "meme": {"type": "string", "enum": names},
            "texts": {
                "type": "array",
                "items": {"type": "string"},
                "description": "1 or 2 caption parts, in reading order (top text first)",
            },
            "why": {"type": "string", "description": "One sentence: how the meme relates to the issue"},
        },
        "required": ["meme", "texts", "why"],
        "additionalProperties": False,
    }


def write_caption(cfg: LLMConfig, analysis: dict, candidates: list[dict], user_tags: list[str]) -> dict:
    catalog = "\n".join(
        f'- "{c["name"]}": {c["meme"].get("description", "")} '
        f'(intent: {", ".join(c["meme"].get("intent", []))}; tone: {", ".join(c["meme"].get("tone", []))}; '
        f'structure: {", ".join(c["meme"].get("structure", []))})'
        for c in candidates
    )
    prompt = f"""Make a programming meme about this code issue.

Issue: {analysis.get("issue")}
Explanation: {analysis.get("explanation")}

The reader wants this humor style: {", ".join(user_tags) or "any"}.

Pick the template that fits the joke best from this list:
{catalog}

Then write the text that will be drawn on the image. Use 1 part for a single
reaction image, or 2 parts (setup, punchline) when the template has two
moments/panels. Each part must be short (at most ~10 words) and the joke must
make clear which coding mistake it is about."""
    result = complete_json(cfg, "You write short, funny meme captions for developers, matching the requested humor style.",
                           prompt, caption_schema([c["name"] for c in candidates]))
    texts = [t.strip() for t in result.get("texts", []) if t and t.strip()][:3]
    result["texts"] = texts or [analysis.get("issue", "")]
    if result.get("meme") not in {c["name"] for c in candidates}:
        result["meme"] = candidates[0]["name"]
    return result


# ------------------------------------------------------------------ full pipeline

def meme_pipeline(cfg: LLMConfig, code: str, user_tags: list[str], index: MemeIndex, rules: list[str],
                  base_url: str | None = None, k: int = 6, progress=lambda msg: None) -> dict:
    progress("Analyzing the code…")
    analysis = analyze_code(cfg, code, rules)

    progress("Searching meme templates…")
    candidates = index.search(f'{analysis.get("issue", "")}. {analysis.get("explanation", "")}', user_tags, k=k)

    progress("Writing the caption…")
    caption = write_caption(cfg, analysis, candidates, user_tags)

    progress("Placing the text on the image…")
    image = load_meme_image(caption["meme"], base_url)
    meme, placements, busy = render_meme(image, caption["texts"])

    return {
        "analysis": analysis,
        "candidates": candidates,
        "selected_meme": caption["meme"],
        "texts": caption["texts"],
        "why": caption.get("why", ""),
        "template": image,
        "image": meme,
        "placements": placements,
        "busyness": busy,
    }
