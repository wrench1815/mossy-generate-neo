"""Brief box under the txt2img positive prompt. Sends a system prompt and brief to Ollama and stores favorites."""

import base64
import io
import json
import re
import sqlite3
import traceback
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import gradio as gr
from gradio.context import Context, get_render_context, set_render_context
from PIL import Image as PILImage

from modules import scripts
from modules.ui_components import ToolButton

EXTENSION_DIR = Path(__file__).resolve().parents[1]
DB_PATH = EXTENSION_DIR / "data" / "favorites.sqlite"
PLACE_PATH = EXTENSION_DIR / "data" / "place.json"
PRESETS_PATH = EXTENSION_DIR / "presets.json"
OLLAMA = "http://127.0.0.1:11434"
CONTEXT = 4096
REFRESH_ICON = "\U0001f504"
DELETE_ICON = "\U0001f5d1\ufe0f"
PAGE_SIZE = 20


def log(message):
    if _log_enabled:
        print(f"[mossy-generate-neo] {message}", flush=True)


def log_exc(message):
    log(message)
    if _log_enabled:
        traceback.print_exc()


def set_log(enabled):
    global _log_enabled
    _log_enabled = bool(enabled)


_log_enabled = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS favorites_fts USING fts5(
    title,
    prompt,
    content='favorites',
    content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS favorites_ai AFTER INSERT ON favorites BEGIN
    INSERT INTO favorites_fts(rowid, title, prompt)
    VALUES (new.rowid, new.title, new.prompt);
END;
CREATE TRIGGER IF NOT EXISTS favorites_ad AFTER DELETE ON favorites BEGIN
    INSERT INTO favorites_fts(favorites_fts, rowid, title, prompt)
    VALUES ('delete', old.rowid, old.title, old.prompt);
END;
CREATE TABLE IF NOT EXISTS system_prompts (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL
);
"""


def connect(path=None):
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def database(path=None):
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fts_match(text):
    # FTS5 prefix is a trailing star: "tea"* matches teapot, not a mid-word hit.
    words = re.findall(r"\w+", text or "", flags=re.UNICODE)
    return " ".join('"' + word.replace('"', '""') + '"*' for word in words)


def allocate_id(conn, moment, table="favorites"):
    if table not in ("favorites", "system_prompts"):
        raise ValueError(table)
    base = moment.strftime("%Y%m%d-%H%M%S")
    row_id = base
    suffix = 2
    while conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone():
        row_id = f"{base}-{suffix}"
        suffix += 1
    return row_id


def insert_favorite(title, prompt, path=None, moment=None):
    with database(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        favorite_id = allocate_id(conn, moment or datetime.now())
        conn.execute(
            "INSERT INTO favorites (id, title, prompt) VALUES (?, ?, ?)",
            (favorite_id, title, prompt),
        )
        return favorite_id


def delete_favorite_row(favorite_id, path=None):
    with database(path) as conn:
        conn.execute("DELETE FROM favorites WHERE id = ?", (str(favorite_id),))


def search_favorites(query, path=None, page=0):
    page = max(0, int(page))
    offset = page * PAGE_SIZE
    with database(path) as conn:
        if not (query or "").strip():
            return conn.execute(
                "SELECT id, title, prompt FROM favorites ORDER BY id DESC LIMIT ? OFFSET ?",
                (PAGE_SIZE, offset),
            ).fetchall()
        match = fts_match(query)
        if not match:
            return []
        return conn.execute(
            """
            SELECT favorites.id, favorites.title, favorites.prompt
            FROM favorites_fts
            JOIN favorites ON favorites.rowid = favorites_fts.rowid
            WHERE favorites_fts MATCH ?
            ORDER BY favorites.id DESC
            LIMIT ? OFFSET ?
            """,
            (match, PAGE_SIZE, offset),
        ).fetchall()


def favorite_count(query, path=None):
    with database(path) as conn:
        if not (query or "").strip():
            return conn.execute("SELECT COUNT(*) FROM favorites").fetchone()[0]
        match = fts_match(query)
        if not match:
            return 0
        return conn.execute(
            "SELECT COUNT(*) FROM favorites_fts WHERE favorites_fts MATCH ?",
            (match,),
        ).fetchone()[0]


def page_span(total, page):
    if total <= 0:
        return 0, 0
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    return min(max(0, int(page)), pages - 1), pages


def favorite_prompt(favorite_id, path=None):
    if favorite_id is None or favorite_id == "":
        return None
    with database(path) as conn:
        row = conn.execute(
            "SELECT prompt FROM favorites WHERE id = ?",
            (str(favorite_id),),
        ).fetchone()
    return None if row is None else row[0]


def favorite_rows(query, path=None, page=0):
    rows = []
    for favorite_id, title, prompt in search_favorites(query, path, page):
        line = (prompt or "").strip().split("\n", 1)[0]
        rows.append((favorite_id, f"{title}\n{line}" if line else title))
    return rows


def empty_note(query, total):
    if total:
        return ""
    if (query or "").strip():
        return "No matches"
    return "No favorites"


def slot_values(query, page=0, path=None):
    total = favorite_count(query, path)
    page, pages = page_span(total, page)
    shown = favorite_rows(query, path, page) if total else []
    ids = [favorite_id for favorite_id, _label in shown]
    row_updates = []
    card_updates = []
    for index in range(PAGE_SIZE):
        if index < len(shown):
            row_updates.append(gr.update(visible=True))
            card_updates.append(gr.update(value=shown[index][1]))
        else:
            row_updates.append(gr.update(visible=False))
            card_updates.append(gr.update(value=""))
    note = empty_note(query, total)
    return (
        ids,
        page,
        gr.update(value="" if total == 0 else f"{page + 1} / {pages}", visible=total > 0),
        gr.update(interactive=page > 0),
        gr.update(interactive=pages > 0 and page < pages - 1),
        gr.update(value=note, visible=total == 0),
        *row_updates,
        *card_updates,
    )


def skipped_list():
    return (gr.skip(),) * (6 + PAGE_SIZE * 2)


def read_place(path=None):
    path = Path(path or PLACE_PATH)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_place(data, path=None):
    path = Path(path or PLACE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def read_below(path=None):
    return bool(read_place(path).get("below"))


def write_below(below, path=None):
    data = read_place(path)
    data["below"] = bool(below)
    write_place(data, path)
    log(f"below={bool(below)}")


def read_prompt_id(path=None):
    value = read_place(path).get("prompt")
    return value if isinstance(value, str) and value else None


def write_prompt_id(prompt_id, path=None):
    data = read_place(path)
    if prompt_id:
        data["prompt"] = prompt_id
    else:
        data.pop("prompt", None)
    write_place(data, path)
    log(f"prompt={prompt_id}")


def preset_prompts(path=None):
    path = Path(path or PRESETS_PATH)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Preset file must be a list")
    prompts = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Preset file must be a list of objects")
        prompt_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        body = item.get("body")
        if not prompt_id or not title or not isinstance(body, str) or not body.strip():
            raise ValueError("Preset id, title, and body must be nonempty")
        prompts.append((prompt_id, title, body))
    return prompts


def load_default_prompts(path=None, presets_path=None):
    with database(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for prompt_id, title, body in preset_prompts(presets_path):
            conn.execute(
                """
                INSERT INTO system_prompts (id, title, body) VALUES (?, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (prompt_id, title, body),
            )


def list_system_prompts(path=None):
    with database(path) as conn:
        return conn.execute(
            "SELECT id, title, body FROM system_prompts ORDER BY title COLLATE NOCASE, id"
        ).fetchall()


def system_prompt_row(prompt_id, path=None):
    if not prompt_id:
        return None
    with database(path) as conn:
        return conn.execute(
            "SELECT title, body FROM system_prompts WHERE id = ?",
            (str(prompt_id),),
        ).fetchone()


def save_system_prompt(prompt_id, title, body, path=None, moment=None):
    title = (title or "").strip()
    if not title:
        raise ValueError("System prompt title is empty")
    if not (body or "").strip():
        raise ValueError("System prompt is empty")
    with database(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if prompt_id and conn.execute(
            "SELECT 1 FROM system_prompts WHERE id = ?",
            (str(prompt_id),),
        ).fetchone():
            conn.execute(
                "UPDATE system_prompts SET title = ?, body = ? WHERE id = ?",
                (title, body, str(prompt_id)),
            )
            return str(prompt_id)
        new_id = allocate_id(conn, moment or datetime.now(), "system_prompts")
        conn.execute(
            "INSERT INTO system_prompts (id, title, body) VALUES (?, ?, ?)",
            (new_id, title, body),
        )
        return new_id


def delete_system_prompt(prompt_id, path=None):
    with database(path) as conn:
        conn.execute("DELETE FROM system_prompts WHERE id = ?", (str(prompt_id),))


def choose_prompt_id(saved_id, ids):
    ids = list(ids)
    if saved_id in ids:
        return saved_id
    return ids[0] if ids else None


def active_prompt(path=None, place=None):
    rows = list_system_prompts(path)
    chosen = choose_prompt_id(read_prompt_id(place), [row[0] for row in rows])
    for prompt_id, title, body in rows:
        if prompt_id == chosen:
            return prompt_id, title, body
    return None, "", ""


def system_prompt_count(path=None):
    with database(path) as conn:
        return conn.execute("SELECT COUNT(*) FROM system_prompts").fetchone()[0]


def system_prompt_rows(page=0, path=None):
    page = max(0, int(page))
    offset = page * PAGE_SIZE
    with database(path) as conn:
        found = conn.execute(
            """
            SELECT id, title FROM system_prompts
            ORDER BY title COLLATE NOCASE, id
            LIMIT ? OFFSET ?
            """,
            (PAGE_SIZE, offset),
        ).fetchall()
    rows = [(prompt_id, title) for prompt_id, title in found]
    return rows


def prompt_page_of(prompt_id, path=None):
    ids = [row[0] for row in list_system_prompts(path)]
    if prompt_id not in ids:
        return 0
    return ids.index(prompt_id) // PAGE_SIZE


def prompt_card_update(label, selected):
    classes = ["mossy-card", "mossy-card-on"] if selected else ["mossy-card"]
    return gr.update(value=label, elem_classes=classes)


def prompt_slot_values(page=0, path=None, selected=None):
    total = system_prompt_count(path)
    page, pages = page_span(total, page)
    shown = system_prompt_rows(page, path) if total else []
    ids = [prompt_id for prompt_id, _label in shown]
    row_updates = []
    card_updates = []
    for index in range(PAGE_SIZE):
        if index < len(shown):
            row_updates.append(gr.update(visible=True))
            card_updates.append(prompt_card_update(shown[index][1], shown[index][0] == selected))
        else:
            row_updates.append(gr.update(visible=False))
            card_updates.append(prompt_card_update("", False))
    note = "" if total else "No system prompts"
    return (
        ids,
        page,
        gr.update(value="" if total == 0 else f"{page + 1} / {pages}", visible=total > 0),
        gr.update(interactive=page > 0),
        gr.update(interactive=pages > 0 and page < pages - 1),
        gr.update(value=note, visible=total == 0),
        *row_updates,
        *card_updates,
    )


def context_size(value):
    try:
        size = int(value)
    except (TypeError, ValueError):
        size = 0
    if size < 1:
        raise ValueError("Context length must be a whole number")
    return size


def ollama_base(url):
    text = (url or "").strip().rstrip("/")
    return text or OLLAMA


def fetch_model_names(url=None):
    request = urllib.request.Request(ollama_base(url) + "/api/tags", method="GET")
    with urllib.request.urlopen(request, timeout=2) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return [item["name"] for item in payload.get("models", []) if item.get("name")]


def model_state(url=None):
    base = ollama_base(url)
    try:
        names = fetch_model_names(base)
    except Exception as error:
        log_exc(f"models failed: {base}: {error}")
        return [], None, False, "Ollama is not running"
    log(f"models: {len(names)} from {base}")
    return names, (names[0] if names else None), True, ""


def error_update(text):
    text = text or ""
    return gr.update(value=text, visible=bool(text))


def load_models(url):
    names, value, interactive, error = model_state(url)
    return gr.update(choices=names, value=value, interactive=interactive), error_update(error)


def strip_think(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<think>.*", "", text, flags=re.DOTALL | re.IGNORECASE).strip()


def reply_text(text):
    text = strip_think(text).strip()
    if not text:
        raise RuntimeError("Ollama returned an empty message")
    return text


def ready_image(use_image, image):
    if use_image and isinstance(image, PILImage.Image):
        return image
    return None


def image_b64(image):
    if not isinstance(image, PILImage.Image):
        return None
    image = image.convert("RGB")
    image.thumbnail((1024, 1024))  # shortcut: long side 1024 JPEG, raise if vision detail is too soft
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def user_message(brief, image):
    message = {"role": "user", "content": brief or ""}
    encoded = image_b64(image)
    if encoded:
        message["images"] = [encoded]
    return message


def chat_messages(system, brief, image):
    return [
        {"role": "system", "content": system},
        user_message(brief, image),
    ]


def ollama_chat(model, system, brief, image, temperature, context, keep_alive, url):
    base = ollama_base(url)
    payload = {
        "model": model,
        "think": False,
        "stream": False,
        "messages": chat_messages(system, brief, image),
        "options": {
            "temperature": float(temperature),
            "num_ctx": context,
            "num_predict": 2048,
        },
    }
    if not keep_alive:
        payload["keep_alive"] = 0
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base + "/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(detail or str(error)) from error
    except urllib.error.URLError as error:
        raise RuntimeError("Ollama is not running") from error
    if body.get("error"):
        raise RuntimeError(str(body["error"]))
    content = (body.get("message") or {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Ollama returned an empty message")
    return content


def write_prompt(brief, model, keep_alive, temperature, context, url, use_image, image, system, system_title):
    image = ready_image(use_image, image)
    if not (system or "").strip():
        log("write skipped: system prompt is empty")
        return gr.skip(), gr.skip(), error_update("System prompt is empty")
    if not model:
        log("write skipped: no model selected")
        return gr.skip(), gr.skip(), error_update("No model selected")
    try:
        context = context_size(context)
    except ValueError as error:
        log(f"write skipped: {error}")
        return gr.skip(), gr.skip(), error_update(str(error))
    base = ollama_base(url)
    log(
        f"write url={base} model={model} temperature={temperature} context={context} "
        f"keep_alive={bool(keep_alive)} system={system_title!r} image={image is not None} brief={brief!r}"
    )
    try:
        raw = ollama_chat(model, system, brief, image, temperature, context, keep_alive, base)
        log("model output:\n" + raw)
        prompt = reply_text(raw)
    except Exception as error:
        log_exc(f"write failed: {error}")
        return gr.skip(), gr.skip(), error_update(str(error))
    log("write ok")
    return prompt, "", error_update("")


def restore_system_prompt():
    chosen, title, body = active_prompt()
    page = prompt_page_of(chosen) if chosen else 0
    return (*prompt_slot_values(page, selected=chosen), title, body, chosen)


def select_system_prompt(prompt_id):
    if not prompt_id:
        return gr.skip(), gr.skip(), None, gr.skip()
    row = system_prompt_row(prompt_id)
    if row is None:
        log(f"system prompt missing: {prompt_id}")
        chosen, title, body = active_prompt()
        if chosen:
            write_prompt_id(chosen)
        return title, body, chosen, error_update("System prompt is missing")
    write_prompt_id(prompt_id)
    log(f"system prompt {prompt_id}")
    return row[0], row[1], prompt_id, error_update("")


def new_system_prompt(page):
    log("system prompt new")
    return (*prompt_slot_values(page, selected=None), "", "", None)


def save_system_prompt_ui(prompt_id, title, body):
    try:
        saved = save_system_prompt(prompt_id, title, body)
    except Exception as error:
        log_exc(f"system prompt save failed: {error}")
        return (error_update(str(error)), *skipped_list(), gr.skip(), gr.skip(), gr.skip())
    write_prompt_id(saved)
    row = system_prompt_row(saved)
    log(f"system prompt saved {saved} title={row[0]!r}")
    return (
        error_update(f"Saved {saved}"),
        *prompt_slot_values(prompt_page_of(saved), selected=saved),
        row[0],
        row[1],
        saved,
    )


def delete_selected_prompt(prompt_id, page):
    if not prompt_id:
        log("system prompt delete skipped: none selected")
        return (error_update("No system prompt selected"), *skipped_list(), gr.skip(), gr.skip(), gr.skip())
    try:
        delete_system_prompt(prompt_id)
    except Exception as error:
        log_exc(f"system prompt delete failed: {error}")
        return (error_update(str(error)), *skipped_list(), gr.skip(), gr.skip(), gr.skip())
    log(f"system prompt deleted {prompt_id}")
    if read_prompt_id() == prompt_id:
        write_prompt_id(None)
    chosen, title, body = active_prompt()
    if chosen:
        write_prompt_id(chosen)
    return (error_update("Deleted"), *prompt_slot_values(page, selected=chosen), title, body, chosen)


def use_prompt_at(index, id_list, page):
    prompt_id = id_list[index] if id_list and index < len(id_list) else None
    if not prompt_id:
        log(f"system prompt missing: slot {index}")
        return (gr.skip(), *skipped_list(), gr.skip(), gr.skip(), gr.skip())
    title, body, chosen, error = select_system_prompt(prompt_id)
    return (error, *prompt_slot_values(page, selected=chosen), title, body, chosen)


def load_defaults_ui():
    try:
        load_default_prompts()
    except Exception as error:
        log_exc(f"system prompt load failed: {error}")
        return (error_update(str(error)), *skipped_list(), gr.skip(), gr.skip(), gr.skip())
    chosen, title, body = active_prompt()
    if chosen:
        write_prompt_id(chosen)
    log(f"default prompts loaded selected={chosen}")
    page = prompt_page_of(chosen) if chosen else 0
    return (error_update(""), *prompt_slot_values(page, selected=chosen), title, body, chosen)


def save_favorite(title, prompt, search):
    if not (prompt or "").strip():
        log("save skipped: positive prompt is empty")
        return (error_update("Positive prompt is empty"), *skipped_list())
    title = (title or "").strip() or (prompt or "").strip()[:60]
    try:
        favorite_id = insert_favorite(title, prompt)
    except Exception as error:
        log_exc(f"save failed: {error}")
        return (error_update(str(error)), *skipped_list())
    log(f"saved {favorite_id} title={title!r}")
    return (error_update(f"Saved {favorite_id}"), *slot_values(search, 0))


def apply_favorite(favorite_id):
    prompt = favorite_prompt(favorite_id)
    if prompt is None:
        log(f"favorite missing: {favorite_id}")
        return gr.skip(), gr.skip()
    log(f"use {favorite_id}")
    return prompt, error_update("")


def use_at(index, id_list):
    favorite_id = id_list[index] if id_list and index < len(id_list) else None
    if not favorite_id:
        log(f"favorite missing: slot {index}")
        return gr.skip(), gr.skip()
    return apply_favorite(favorite_id)


def delete_at(index, id_list, search, page):
    favorite_id = id_list[index] if id_list and index < len(id_list) else None
    if not favorite_id:
        log(f"favorite missing: slot {index}")
        return (gr.skip(), *skipped_list())
    try:
        delete_favorite_row(favorite_id)
    except Exception as error:
        log_exc(f"delete failed: {error}")
        return (error_update(str(error)), *skipped_list())
    log(f"deleted {favorite_id}")
    return (error_update("Deleted"), *slot_values(search, page))


def run_search(text):
    log(f"search {text!r}")
    try:
        return slot_values(text, 0)
    except Exception as error:
        log_exc(f"search failed: {text!r}: {error}")
        return skipped_list()


def clear_search():
    log("search cleared")
    try:
        return ("", *slot_values("", 0))
    except Exception as error:
        log_exc(f"search failed: '': {error}")
        return (gr.skip(), *skipped_list())


class Script(scripts.Script):
    def title(self):
        return "Mossy Generate"

    def show(self, is_img2img):
        return False if is_img2img else scripts.AlwaysVisible

    def ui(self, is_img2img):
        return None

    def after_component(self, component, **kwargs):
        if kwargs.get("elem_id") != "txt2img_prompt" or getattr(self, "_built", False):
            return
        row = getattr(component, "parent", None)
        holder = getattr(row, "parent", None)
        if holder is None:
            print("[mossy-generate-neo] txt2img prompt has no parent to stack under")
            return
        self._built = True
        # Prompt textbox lives in a horizontal row; stack the block on that row's parent.
        previous = get_render_context()
        set_render_context(holder)
        try:
            self._build(component)
        finally:
            set_render_context(previous)

    def _build(self, prompt_component):
        names, value, interactive, error = model_state()
        with gr.Column(elem_id="mossy_generate_neo"):
            with gr.Accordion("Mossy Generate", open=not read_below(), elem_id="mossy_accordion"):
                with gr.Row(elem_classes=["mossy-brief-row"]):
                    brief = gr.Textbox(label="Brief", lines=2, elem_id="mossy_brief")
                    with gr.Column(elem_classes=["mossy-brief-actions"], scale=0, min_width=0):
                        write = gr.Button("Generate", elem_id="mossy_write")
                        save = gr.Button("Save", elem_id="mossy_save")
                with gr.Row(visible=False, elem_classes=["mossy-image-row"]) as image_row:
                    image = gr.Image(
                        show_label=False,
                        sources="upload",
                        type="pil",
                        image_mode="RGB",
                        height=240,
                        width=240,
                        show_download_button=False,
                        show_share_button=False,
                        elem_id="mossy_image",
                        elem_classes=["mossy-image"],
                    )
                    image.do_not_save_to_config = True
                    gr.Button("Paste", elem_id="mossy_paste", elem_classes=["mossy-fit"], scale=0, min_width=0)
                with gr.Row(elem_classes=["mossy-actions"]):
                    ollama_url = gr.Textbox(
                        label="Ollama",
                        value=OLLAMA,
                        elem_id="mossy_ollama",
                    )
                    model_dropdown = gr.Dropdown(
                        label="Model",
                        choices=names,
                        value=value,
                        interactive=interactive,
                        elem_id="mossy_model",
                    )
                    recheck = ToolButton(REFRESH_ICON, elem_id="mossy_recheck", tooltip="Recheck")
                    temperature = gr.Slider(
                        label="Temperature",
                        minimum=0,
                        maximum=2,
                        step=0.1,
                        value=0.7,
                        elem_id="mossy_temperature",
                    )
                    context = gr.Number(
                        label="Context",
                        value=CONTEXT,
                        minimum=1,
                        precision=0,
                        elem_id="mossy_context",
                    )
                    with gr.Row(elem_classes=["mossy-checks"]):
                        show_image = gr.Checkbox(label="Image", value=False, elem_id="mossy_show_image")
                        show_image.do_not_save_to_config = True
                        keep_alive = gr.Checkbox(label="Keep alive", value=False, elem_id="mossy_keep_alive")
                        log_toggle = gr.Checkbox(label="Log", value=False, elem_id="mossy_log")
                        below = gr.Checkbox(label="Below", value=read_below(), elem_id="mossy_below")
                        below.do_not_save_to_config = True
                chosen, chosen_title, chosen_body = active_prompt()
                prompt_total = system_prompt_count()
                prompt_page_index = prompt_page_of(chosen) if chosen else 0
                prompt_page_index, prompt_pages = page_span(prompt_total, prompt_page_index)
                prompt_shown = system_prompt_rows(prompt_page_index) if prompt_total else []
                with gr.Accordion("System prompt", open=False, elem_id="mossy_system"):
                    with gr.Row(elem_classes=["mossy-prompt-row"]):
                        prompt_new = gr.Button("New", variant="secondary", elem_id="mossy_prompt_new", elem_classes=["mossy-fit", "mossy-new"])
                        prompt_save = gr.Button("Save", variant="primary", elem_id="mossy_prompt_save", elem_classes=["mossy-fit", "mossy-save"])
                        prompt_delete = gr.Button("Delete", elem_id="mossy_prompt_delete", elem_classes=["mossy-fit", "mossy-delete"])
                        prompt_load = gr.Button("Load defaults", variant="secondary", elem_id="mossy_prompt_load", elem_classes=["mossy-fit", "mossy-load"])
                    with gr.Row(elem_classes=["mossy-page-row"]):
                        prompt_prev = gr.Button(
                            "Previous",
                            variant="secondary",
                            elem_classes=["mossy-fit"],
                            interactive=prompt_page_index > 0,
                            elem_id="mossy_prompt_prev",
                        )
                        prompt_label = gr.Markdown(
                            "" if prompt_total == 0 else f"{prompt_page_index + 1} / {prompt_pages}",
                            visible=prompt_total > 0,
                            elem_classes=["mossy-page-label"],
                            elem_id="mossy_prompt_page",
                        )
                        prompt_next = gr.Button(
                            "Next",
                            variant="secondary",
                            elem_classes=["mossy-fit"],
                            interactive=prompt_pages > 1 and prompt_page_index < prompt_pages - 1,
                            elem_id="mossy_prompt_next",
                        )
                    prompt_empty = gr.Markdown(
                        "" if prompt_total else "No system prompts",
                        visible=prompt_total == 0,
                        elem_id="mossy_prompt_empty",
                    )
                    prompt_card_rows = []
                    prompt_cards = []
                    with gr.Column(elem_classes=["mossy-prompt-cards"]):
                        for index in range(PAGE_SIZE):
                            visible = index < len(prompt_shown)
                            with gr.Row(visible=visible, elem_classes=["mossy-card-row"]) as prompt_card_row:
                                marked = visible and prompt_shown[index][0] == chosen
                                prompt_cards.append(
                                    gr.Button(
                                        prompt_shown[index][1] if visible else "",
                                        elem_classes=["mossy-card", "mossy-card-on"] if marked else ["mossy-card"],
                                    )
                                )
                            prompt_card_rows.append(prompt_card_row)
                    prompt_title = gr.Textbox(label="Title", value=chosen_title, elem_id="mossy_prompt_title")
                    prompt_body = gr.Textbox(
                        label="System prompt",
                        value=chosen_body,
                        lines=8,
                        elem_id="mossy_prompt_body",
                    )
                    prompt_title.do_not_save_to_config = True
                    prompt_body.do_not_save_to_config = True
                prompt_ids = gr.State([prompt_id for prompt_id, _label in prompt_shown])
                prompt_page = gr.State(prompt_page_index)
                prompt_id_state = gr.State(chosen)
                title = gr.Textbox(visible=False, elem_id="mossy_title")
                error_box = gr.Textbox(
                    value=error,
                    lines=1,
                    interactive=False,
                    show_label=False,
                    visible=bool(error),
                    elem_id="mossy_error",
                )
                total = favorite_count("")
                page_index, pages = page_span(total, 0)
                shown = favorite_rows("", page=page_index) if total else []
                ids = gr.State([favorite_id for favorite_id, _label in shown])
                page_state = gr.State(page_index)
                with gr.Accordion("Favorites", open=False):
                    with gr.Row(elem_classes=["mossy-search-row"]):
                        search = gr.Textbox(
                            show_label=False,
                            placeholder="Search",
                            elem_id="mossy_search",
                        )
                        find = gr.Button("Search", elem_id="mossy_find", elem_classes=["mossy-fit"])
                        clear = gr.Button("Clear", elem_id="mossy_clear", elem_classes=["mossy-fit"])
                    with gr.Row(elem_classes=["mossy-page-row"]):
                        prev = gr.Button(
                            "Previous",
                            variant="secondary",
                            elem_classes=["mossy-fit"],
                            interactive=False,
                            elem_id="mossy_prev",
                        )
                        page_label = gr.Markdown(
                            "" if total == 0 else f"{page_index + 1} / {pages}",
                            visible=total > 0,
                            elem_classes=["mossy-page-label"],
                            elem_id="mossy_page_label",
                        )
                        next_page = gr.Button(
                            "Next",
                            variant="secondary",
                            elem_classes=["mossy-fit"],
                            interactive=pages > 1,
                            elem_id="mossy_next",
                        )
                    empty = gr.Markdown(
                        empty_note("", total),
                        visible=total == 0,
                        elem_id="mossy_empty",
                    )
                    card_rows = []
                    cards = []
                    deletes = []
                    with gr.Column(elem_classes=["mossy-card-list"]):
                        for index in range(PAGE_SIZE):
                            visible = index < len(shown)
                            with gr.Row(visible=visible, elem_classes=["mossy-card-row"]) as card_row:
                                cards.append(
                                    gr.Button(
                                        shown[index][1] if visible else "",
                                        elem_classes=["mossy-card"],
                                    )
                                )
                                deletes.append(ToolButton(DELETE_ICON, tooltip="Delete favorite"))
                            card_rows.append(card_row)

        list_outputs = [ids, page_state, page_label, prev, next_page, empty, *card_rows, *cards]
        log_toggle.change(set_log, inputs=[log_toggle])
        below.change(write_below, inputs=[below])
        # A new page is built from the value at startup, so read the file again on each load.
        prompt_list_outputs = [
            prompt_ids,
            prompt_page,
            prompt_label,
            prompt_prev,
            prompt_next,
            prompt_empty,
            *prompt_card_rows,
            *prompt_cards,
        ]
        prompt_editor_outputs = [prompt_title, prompt_body, prompt_id_state]
        if Context.root_block is not None:
            Context.root_block.load(read_below, outputs=[below], show_progress="hidden")
            Context.root_block.load(
                restore_system_prompt,
                outputs=[*prompt_list_outputs, *prompt_editor_outputs],
                show_progress="hidden",
            )
        show_image.change(
            lambda shown: gr.update(visible=bool(shown)),
            inputs=[show_image],
            outputs=[image_row],
        )
        recheck.click(load_models, inputs=[ollama_url], outputs=[model_dropdown, error_box])
        prompt_new.click(
            new_system_prompt,
            inputs=[prompt_page],
            outputs=[*prompt_list_outputs, *prompt_editor_outputs],
        )
        prompt_save.click(
            save_system_prompt_ui,
            inputs=[prompt_id_state, prompt_title, prompt_body],
            outputs=[error_box, *prompt_list_outputs, *prompt_editor_outputs],
        )
        prompt_delete.click(
            delete_selected_prompt,
            inputs=[prompt_id_state, prompt_page],
            outputs=[error_box, *prompt_list_outputs, *prompt_editor_outputs],
        )
        prompt_load.click(
            load_defaults_ui,
            outputs=[error_box, *prompt_list_outputs, *prompt_editor_outputs],
        )
        prompt_prev.click(
            lambda current, selected: prompt_slot_values(current - 1, selected=selected),
            inputs=[prompt_page, prompt_id_state],
            outputs=prompt_list_outputs,
        )
        prompt_next.click(
            lambda current, selected: prompt_slot_values(current + 1, selected=selected),
            inputs=[prompt_page, prompt_id_state],
            outputs=prompt_list_outputs,
        )
        for index in range(PAGE_SIZE):
            prompt_cards[index].click(
                lambda id_list, page, index=index: use_prompt_at(index, id_list, page),
                inputs=[prompt_ids, prompt_page],
                outputs=[error_box, *prompt_list_outputs, *prompt_editor_outputs],
            )
        write.click(
            lambda: gr.update(interactive=False),
            outputs=[write],
        ).then(
            write_prompt,
            inputs=[brief, model_dropdown, keep_alive, temperature, context, ollama_url, show_image, image, prompt_body, prompt_title],
            outputs=[prompt_component, title, error_box],
        ).then(
            lambda: gr.update(interactive=True),
            outputs=[write],
        )
        save.click(
            save_favorite,
            inputs=[title, prompt_component, search],
            outputs=[error_box, *list_outputs],
        )
        find.click(run_search, inputs=[search], outputs=list_outputs)
        search.submit(run_search, inputs=[search], outputs=list_outputs)
        clear.click(clear_search, outputs=[search, *list_outputs])
        prev.click(
            lambda query, current: slot_values(query, current - 1),
            inputs=[search, page_state],
            outputs=list_outputs,
        )
        next_page.click(
            lambda query, current: slot_values(query, current + 1),
            inputs=[search, page_state],
            outputs=list_outputs,
        )
        for index in range(PAGE_SIZE):
            cards[index].click(
                lambda id_list, index=index: use_at(index, id_list),
                inputs=[ids],
                outputs=[prompt_component, error_box],
            )
            deletes[index].click(
                lambda id_list, text, current, index=index: delete_at(index, id_list, text, current),
                inputs=[ids, search, page_state],
                outputs=[error_box, *list_outputs],
            )


def _self_check():
    assert reply_text("<think>secret</think>a plain line") == "a plain line"
    assert reply_text('{"caption":"A red teapot.","title":"red teapot"}').startswith("{")
    messages = chat_messages("CUSTOM", "brief", None)
    assert messages[0] == {"role": "system", "content": "CUSTOM"}
    assert "images" not in messages[1]
    tiny = PILImage.new("RGB", (2000, 10), (1, 2, 3))
    assert ready_image(False, tiny) is None
    assert ready_image(True, None) is None
    assert ready_image(True, tiny) is tiny
    assert "images" not in user_message("brief", ready_image(False, tiny))
    assert "images" not in user_message("brief", ready_image(True, None))
    attached = user_message("", tiny)
    assert attached["content"] == ""
    assert len(attached["images"]) == 1
    opened = PILImage.open(io.BytesIO(base64.b64decode(attached["images"][0])))
    assert opened.format == "JPEG"
    assert opened.size == (1024, 5)
    assert choose_prompt_id("missing", ["image", "caption"]) == "image"
    assert choose_prompt_id("image", ["image", "caption"]) == "image"
    assert choose_prompt_id(None, ["image"]) == "image"
    assert choose_prompt_id(None, []) is None
    assert fts_match('tea "pot') == '"tea"* "pot"*'
    assert ollama_base(" http://127.0.0.1:9/ ") == "http://127.0.0.1:9"
    assert ollama_base("  ") == OLLAMA
    assert context_size(4096) == 4096
    assert context_size(" 512 ") == 512
    try:
        context_size(0)
    except ValueError as error:
        assert str(error) == "Context length must be a whole number"
    else:
        raise AssertionError("context")
    import tempfile

    assert read_below(Path(tempfile.gettempdir()) / "mossy-place-missing.json") is False

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "favorites.sqlite"
        moment = datetime(2026, 11, 23, 16, 30, 0)
        first = insert_favorite("red teapot", "A red teapot on a wooden table.", path, moment)
        second = insert_favorite("other", "A blue cup.", path, moment)
        assert first == "20261123-163000"
        assert second == "20261123-163000-2"
        assert [row[0] for row in search_favorites("", path)] == [second, first]
        assert [row[0] for row in favorite_rows("", path)] == [second, first]
        assert favorite_rows("wooden", path)[0][1].startswith("red teapot\nA red teapot")
        assert search_favorites("tea", path)[0][0] == first
        assert search_favorites("wooden", path)[0][0] == first
        assert search_favorites("***", path) == []
        assert favorite_prompt(first, path).startswith("A red teapot")
        delete_favorite_row(first, path)
        assert [row[0] for row in search_favorites("", path)] == [second]
        assert search_favorites("tea", path) == []
        assert search_favorites("wooden", path) == []
        assert favorite_prompt(first, path) is None
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "favorites.sqlite"
        moment = datetime(2026, 11, 23, 16, 0, 0)
        made = [
            insert_favorite(f"item {index}", f"prompt {index} tea", path, moment + timedelta(seconds=index))
            for index in range(PAGE_SIZE + 1)
        ]
        first_page = search_favorites("", path, 0)
        second_page = search_favorites("", path, 1)
        assert len(first_page) == PAGE_SIZE
        assert [row[0] for row in first_page] == list(reversed(made[1:]))
        assert [row[0] for row in second_page] == [made[0]]
        assert favorite_count("", path) == PAGE_SIZE + 1
        assert favorite_count("tea", path) == PAGE_SIZE + 1
        assert favorite_count("***", path) == 0
        assert search_favorites("tea", path, 1)[0][0] == made[0]
        assert empty_note("", 0) == "No favorites"
        assert empty_note("tea", 0) == "No matches"
        assert page_span(0, 3) == (0, 0)
        assert page_span(PAGE_SIZE + 1, 9) == (1, 2)
        place = Path(directory) / "place.json"
        assert read_below(place) is False
        assert read_prompt_id(place) is None
        write_prompt_id("caption", place)
        write_below(True, place)
        assert read_below(place) is True
        assert read_prompt_id(place) == "caption"
        write_below(False, place)
        assert read_below(place) is False
        assert read_prompt_id(place) == "caption"
        write_prompt_id(None, place)
        assert read_prompt_id(place) is None
        assert read_below(place) is False
    shipped = {prompt_id: title for prompt_id, title, _body in preset_prompts()}
    assert shipped == {
        "image-2-moss": "Image 2 Moss",
        "txt-to-moss": "txt to moss prompt",
        "random-moss": "random moss",
    }
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "favorites.sqlite"
        place = Path(directory) / "place.json"
        presets = Path(directory) / "presets.json"
        presets.write_text(
            json.dumps(
                [
                    {"id": "caption", "title": "Caption", "body": "caption body"},
                    {"id": "image", "title": "Image", "body": "image body"},
                ]
            ),
            encoding="utf-8",
        )
        assert system_prompt_count(path) == 0
        assert system_prompt_rows(0, path) == []
        load_default_prompts(path, presets)
        load_default_prompts(path, presets)
        assert [row[0] for row in list_system_prompts(path)] == ["caption", "image"]
        assert system_prompt_rows(0, path)[0][1] == "Caption"
        assert prompt_page_of("image", path) == 0
        assert system_prompt_row("caption", path) == ("Caption", "caption body")
        assert system_prompt_row("image", path) == ("Image", "image body")
        save_system_prompt("caption", "Edited", "edited body", path)
        load_default_prompts(path, presets)
        assert system_prompt_row("caption", path) == ("Edited", "edited body")
        write_prompt_id("gone", place)
        assert active_prompt(path, place)[0] == "caption"
        write_prompt_id("image", place)
        assert active_prompt(path, place)[:2] == ("image", "Image")
        delete_system_prompt("caption", path)
        assert system_prompt_row("caption", path) is None
        assert [row[0] for row in list_system_prompts(path)] == ["image"]
        load_default_prompts(path, presets)
        assert system_prompt_row("caption", path)[1] == "caption body"
        made = save_system_prompt(None, "Custom", "hello", path, datetime(2026, 11, 23, 16, 30, 0))
        assert made == "20261123-163000"
        assert system_prompt_row(made, path) == ("Custom", "hello")
        assert save_system_prompt(made, "Renamed", "hello!", path) == made
        assert system_prompt_row(made, path) == ("Renamed", "hello!")
        for n in range(PAGE_SIZE):
            save_system_prompt(None, f"Z{n:02d}", "z", path, datetime(2026, 1, 1, 0, 0, n))
        last = list_system_prompts(path)[-1][0]
        assert prompt_page_of(last, path) == 1
        marked = prompt_slot_values(0, path, selected="caption")
        assert marked[6 + PAGE_SIZE]["elem_classes"] == ["mossy-card", "mossy-card-on"]
        assert marked[7 + PAGE_SIZE]["elem_classes"] == ["mossy-card"]
        assert len(system_prompt_rows(1, path)) == system_prompt_count(path) - PAGE_SIZE
        for title, body, message in (
            ("  ", "x", "System prompt title is empty"),
            ("T", "  ", "System prompt is empty"),
        ):
            try:
                save_system_prompt(None, title, body, path)
            except ValueError as error:
                assert str(error) == message
            else:
                raise AssertionError(message)
    print("mossy self-check ok")


if __name__ == "__main__":
    _self_check()
