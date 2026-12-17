"""Command-line version of the meme generator (the GUI is app.py).

Examples:
    python make_meme.py examples/snippets/calculate_total.py
    python make_meme.py my_code.py --tags sarcastic,criticism --provider openai --model gpt-5-mini -o meme.png
"""

import argparse
import os
import sys

from memegen.layout import heatmap_overlay
from memegen.llm import LLMConfig, LLMError
from memegen.pipeline import MemeIndex, load_memes, load_rules, meme_pipeline


def main():
    parser = argparse.ArgumentParser(description="Turn the worst smell in a code file into a meme.")
    parser.add_argument("codefile", help="Source file to analyze")
    parser.add_argument("--tags", default="sarcastic, criticism", help="Comma-separated humor style tags")
    parser.add_argument("--provider", choices=["anthropic", "openai"],
                        default=os.environ.get("MEME_LLM_PROVIDER", "anthropic"))
    parser.add_argument("--model", help="Model id (default: claude-opus-5-5 / gpt-5-mini)")
    parser.add_argument("-o", "--output", default="meme.png", help="Where to save the meme")
    parser.add_argument("--debug-map", action="store_true", help="Also save the text-placement heatmap")
    parser.add_argument("--show", action="store_true", help="Open the result in an image viewer")
    args = parser.parse_args()

    model = args.model or ("claude-opus-5-5" if args.provider == "anthropic" else "gpt-5-mini")
    cfg = LLMConfig(provider=args.provider, model=model)

    with open(args.codefile, encoding="utf-8") as f:
        code = f.read()

    memes = load_memes()
    try:
        result = meme_pipeline(cfg, code, args.tags.split(","), MemeIndex(memes), load_rules(),
                               progress=lambda m: print(m, file=sys.stderr))
    except LLMError as e:
        sys.exit(f"Error: {e}")

    result["image"].save(args.output)
    if args.debug_map:
        root, ext = os.path.splitext(args.output)
        heatmap_overlay(result["image"], result["busyness"], result["placements"]).save(f"{root}_map{ext}")

    a = result["analysis"]
    print(f"\n=== ISSUE ===\n{a['issue']}\n{a['explanation']}\nFix: {a['fix']}")
    print(f"\n=== MEME ===\n{result['selected_meme']}")
    print("\n=== CAPTION ===\n" + "\n".join(result["texts"]))
    print(f"\nSaved to {args.output}")
    if args.show:
        result["image"].show()


if __name__ == "__main__":
    main()
