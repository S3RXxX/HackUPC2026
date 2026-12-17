# 🐛 Code Smell Meme Generator (HackUPC 2026)

Paste some Python code and get a meme about its worst code smell:

1. **Analyze**: an LLM checks the code against our rule database (`data/rules.csv`, built from Ruff rules, anti-pattern lists and the "bad project" dataset) and reports the most critical issue.
2. **Retrieve**: the issue is matched against 64 annotated meme templates (`data/memes.json`) by semantic similarity plus your humor tags.
3. **Caption**: the LLM picks the best template from the shortlist and writes one or two caption parts in your humor style.
4. **Render**: the caption is drawn on the image **where it fits best** (see below).

## Run it

### In the browser (GitHub Pages)

`index.html` runs the same Streamlit app fully in the browser with [stlite](https://github.com/whitphx/stlite) (Pyodide), so there is no server. Enter your own Anthropic or OpenAI API key in the sidebar. It stays in that browser tab and is sent only to the provider's API.

To publish it: **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)`**.
The site will be at `https://<user>.github.io/HackUPC2026/`. To show it on your personal `<user>.github.io` site, link to that URL or embed it in an `<iframe>`.

### Locally (GUI)

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...   # and/or OPENAI_API_KEY=...
streamlit run app.py
```

### Locally (command line)

```bash
python make_meme.py examples/snippets/calculate_total.py --tags sarcastic,criticism -o meme.png
python make_meme.py my_code.py --provider openai --model gpt-5-mini --debug-map
```

## Models

You choose the provider and model in the sidebar (or with `--provider` / `--model`, or the `MEME_LLM_PROVIDER` / `MEME_LLM_MODEL` env vars):

| Provider | Default | Other options |
|---|---|---|
| Anthropic | `claude-opus-5-5` | `claude-sonnet-5-5`, `claude-haiku-5-5` (cheapest), or any model id |
| OpenAI | `gpt-5-mini` | `gpt-5`, `gpt-4.1-mini`, or any model id |

Both providers use structured JSON output, so the answers are always parseable. Claude runs with `effort: low` because the task is short. On Opus/Sonnet the server-side refusal fallback (`fallbacks: "default"`) is turned on, so a declined request is retried on a fallback model automatically.

## How the text placement works (`memegen/layout.py`)

Text is easiest to read, and hides the least of the joke, where the picture is calm.

1. **Busyness map**: on a ~160 px copy of the image, the code combines edge strength (colour gradients) with the local brightness standard deviation, then blurs and normalises the result to 0–1.
2. **Box search**: the code tries thousands of candidate rectangles (6 widths × 6 heights × every position). With an integral image, each one costs O(1) to score. A box's score combines:
   - mean busyness inside the box (lower is better),
   - the font size the caption could reach there, estimated from box area, longest word and height (bigger is better, up to a comfortable size; boxes that would give unreadable text are skipped),
   - position: with 2 parts, the first prefers the top and the second the bottom; a single caption may go at either,
   - a small penalty for very large or off-centre boxes.
   Boxes already used by earlier captions are blocked.
3. **Fitting**: binary search for the largest font size whose word-wrapped text fits the box, then the lines are balanced so there is no lonely last word.
4. **Drawing**: Impact-style font (Anton, OFL) in white with a black outline, inverted on very bright areas. A translucent backdrop is added only if even the best spot is busy.

Turn on **Show placement analysis** in the GUI (or `--debug-map` in the CLI) to see the heatmap and the chosen boxes.

## Project layout

```
app.py                  Streamlit GUI (local + browser)
make_meme.py            Command-line version
index.html, .nojekyll   GitHub Pages entry (stlite)
memegen/
  llm.py                Anthropic / OpenAI providers
  pipeline.py           analysis → retrieval → caption → render
  layout.py             best-fit text placement and drawing
data/
  memes/                original meme templates
  memes_web/            downscaled copies for the browser (tools/build_web_assets.py)
  memes.json            template annotations (intent / tone / structure / description)
  rules.csv             merged rule database used in the prompt
  rules_sources/        source rule lists (Ruff, anti-patterns, bad-project)
  allowed.json          allowed annotation tags
examples/
  snippets/             small smelly snippets (shown in the GUI's Examples tab)
  datasets/             larger test datasets
research/
  detection/            static smell detectors explored during the hackathon
  extraction/           scripts/notebook that built the rule CSVs
fonts/                  Anton font + licence
tools/                  helper scripts
```

After adding memes to `data/memes/` and `data/memes.json`, run `python tools/build_web_assets.py` so the web version gets them too.
