"""Streamlit GUI for the code-smell meme generator.

Run locally:      streamlit run app.py
In the browser:   index.html runs this same file with stlite (Pyodide), e.g. on GitHub Pages.
"""

import io
import json
import os

import streamlit as st

from memegen import layout
from memegen.llm import DEFAULT_PROVIDER, IN_BROWSER, PROVIDERS, LLMConfig, LLMError
from memegen.pipeline import (HUMOR_TAGS, ROOT, MemeIndex, load_meme_image, load_memes, load_rules,
                              meme_pipeline)

st.set_page_config(page_title="Code Smell Memes", page_icon="🐛", layout="wide")


# ------------------------------------------------------------------ cached resources

@st.cache_resource
def get_data():
    memes = load_memes()
    return memes, load_rules(), MemeIndex(memes)


@st.cache_data
def get_template(name: str, base_url: str | None):
    return load_meme_image(name, base_url)


def web_base_url() -> str | None:
    if not IN_BROWSER:
        return None
    with open(os.path.join(ROOT, "web_config.json"), encoding="utf-8") as f:
        return json.load(f)["base_url"]


EXAMPLES_DIR = os.path.join(ROOT, "examples", "snippets")


def example_files() -> dict:
    if not os.path.isdir(EXAMPLES_DIR):
        return {}
    return {f: os.path.join(EXAMPLES_DIR, f) for f in sorted(os.listdir(EXAMPLES_DIR)) if f.endswith(".py")}


memes, rules, index = get_data()
base_url = web_base_url()
state = st.session_state

# ------------------------------------------------------------------ sidebar: settings

with st.sidebar:
    st.header("⚙️ Model")
    provider_label = st.selectbox("Provider", list(PROVIDERS), index=list(PROVIDERS).index(DEFAULT_PROVIDER))
    provider = PROVIDERS[provider_label]
    model = st.selectbox("Model", provider["models"] + ["Custom…"])
    if model == "Custom…":
        model = st.text_input("Model id", placeholder="e.g. claude-sonnet-5-5")

    has_env_key = bool(os.environ.get(provider["env"])) and not IN_BROWSER
    api_key = st.text_input(
        "API key",
        type="password",
        placeholder=f"using ${provider['env']}" if has_env_key else "sk-…",
        help=("Only kept in this browser tab and sent straight to the provider's API."
              if IN_BROWSER else f"Leave empty to use ${provider['env']} / your SDK login."),
    )

    st.header("😂 Humor")
    tags = st.multiselect("Style", HUMOR_TAGS, default=["sarcastic", "criticism"])

    st.header("🖋️ Text")
    uppercase = st.toggle("UPPERCASE captions", value=True)
    backdrop = st.radio("Backdrop behind text", ["auto", "always", "never"], horizontal=True,
                        help="'auto' adds a translucent box only when the best spot is still busy.")
    show_map = st.toggle("Show placement analysis", value=False,
                         help="Red = busy areas the algorithm avoids; green = chosen text boxes.")

# ------------------------------------------------------------------ main: input

st.title("🐛 Code Smell Meme Generator")
st.caption("Paste some code. An LLM finds its worst smell, picks a fitting meme and writes the caption; "
           "the caption is drawn where it fits best on the image.")

tab_paste, tab_upload, tab_example = st.tabs(["Paste code", "Upload file", "Examples"])
with tab_paste:
    pasted = st.text_area("Code", height=260, label_visibility="collapsed",
                          placeholder="def add(item, items=[]):\n    items.append(item)\n    return items")
with tab_upload:
    uploaded = st.file_uploader("Source file", type=None)
with tab_example:
    examples = example_files()
    example = st.selectbox("Example", ["—"] + list(examples))
    if example != "—":
        with open(examples[example], encoding="utf-8") as f:
            example_code = f.read()
        st.code(example_code, language="python")
    else:
        example_code = ""

code = pasted.strip() or (uploaded.getvalue().decode("utf-8", "replace") if uploaded else "") or example_code

if st.button("✨ Generate meme", type="primary", disabled=not code or not model):
    if IN_BROWSER and not api_key:
        st.error("Enter an API key in the sidebar first.")
    else:
        cfg = LLMConfig(provider=provider["key"], model=model, api_key=api_key or None)
        status = st.status("Working…", expanded=False)
        try:
            result = meme_pipeline(cfg, code, tags, index, rules, base_url=base_url,
                                   progress=lambda m: status.update(label=m))
        except LLMError as e:
            status.update(label="Failed", state="error")
            st.error(str(e))
        except Exception as e:  # network errors, bad files…
            status.update(label="Failed", state="error")
            st.exception(e)
        else:
            status.update(label="Done", state="complete")
            state.result = result
            state.meme_name = result["selected_meme"]
            state.texts = "\n---\n".join(result["texts"])

# ------------------------------------------------------------------ main: result

if "result" in state:
    result = state.result
    left, right = st.columns([3, 2], gap="large")

    with right:
        a = result["analysis"]
        st.subheader("🔍 Issue")
        st.markdown(f"**{a.get('issue', '')}**")
        st.write(a.get("explanation", ""))
        st.markdown(f"**Fix:** {a.get('fix', '')}")
        if result.get("why"):
            st.caption(f"Why this meme: {result['why']}")

        st.subheader("✏️ Edit")
        names = list(memes)
        meme_name = st.selectbox("Template", names, key="meme_name")
        texts_raw = st.text_area("Caption (separate parts with a line containing ---)", key="texts", height=140)
        with st.expander("Other candidates from the search"):
            for c in result["candidates"]:
                st.write(f"`{c['name']}` — similarity {c['score']:.2f}, matching tags {c['tag_score']}")

    with left:
        texts = [t.strip() for t in texts_raw.split("\n---\n")] if texts_raw else []
        template = get_template(meme_name, base_url)
        meme, placements, busy = layout.render_meme(template, texts, uppercase=uppercase, backdrop=backdrop)
        st.image(meme, width="stretch")

        buf = io.BytesIO()
        meme.save(buf, format="PNG")
        st.download_button("⬇️ Download PNG", buf.getvalue(), file_name="code-smell-meme.png", mime="image/png")

        if show_map:
            st.image(layout.heatmap_overlay(meme, busy, placements), width="stretch",
                     caption="Placement analysis: red areas are busy, green boxes are where the text went.")
