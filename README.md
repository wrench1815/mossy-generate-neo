# Mossy Generate

An accordion named Mossy Generate under the txt2img positive prompt in [Forge Neo](https://github.com/Haoming02/sd-webui-forge-classic/tree/neo). It sends a system prompt and a short brief to a local [Ollama](https://ollama.com) model, takes the reply, and replaces the positive prompt with it. An optional image can go with the brief. It can also save that prompt and paste a saved one back later.

The extension does not generate the image. After the reply is in the prompt, use Forge's own Generate button.

It is txt2img only. img2img is unchanged.

## Requirements

- Forge Neo.
- Ollama running where Forge can reach it. The default address is `http://127.0.0.1:11434`.
- At least one model already pulled in Ollama. This extension does not download models.

Pull a local instruct model. The reply is plain text and is written straight into the positive prompt. Gemma writes the stronger prose. Qwen follows instructions more tightly and the prose is flatter. The abliterated tags are the same bases with the refusal filter removed, so they take an adult brief that the stock model refuses. A refusal comes back as the reply text, not as an error line.

| Brief | Pull | About |
| --- | --- | --- |
| Adult | `huihui_ai/gemma-4-abliterated:12b` | Abliterated Gemma 4. Best prose of this set. About 7.6 GB. Vision-capable. |
| Adult, when Gemma drifts | `huihui_ai/qwen3-abliterated:14b` | Abliterated Qwen3. Tighter instructions, flatter prose. About 9 GB. Text only. |
| Ordinary | `gemma4:12b` | Stock Gemma 4. Same prose, refusals left on. |
| Ordinary, when Gemma drifts | `qwen3:14b` | Stock Qwen3. Text only. |
| Ordinary, if it fits | `gpt-oss:20b` | Stock. About 14 GB. |

`huihui_ai/gemma-4-abliterated:31b` is the step up from the 12B when you have about 24 GB free. The Model menu lists whatever that Ollama server already has.

Use a vision model when **Image** is on. A text-only model rejects the attached picture.

| Image | Pull | About |
| --- | --- | --- |
| Adult | `huihui_ai/qwen3-vl-abliterated` | Abliterated Qwen3-VL. Reads the attached picture. |
| Adult | `huihui_ai/gemma-4-abliterated:12b` | Abliterated Gemma 4 12B. Same prose as the text table, and it can see the picture. |
| Adult, recommended | `user-v4/joycaption-beta` | JoyCaption beta. Recommended for an attached picture. Trained on Danbooru, e621, and similar tag sets, so it names those tags directly. |

No extra Python packages and no `install.py`. Gradio and the standard library are enough.

## Install

Clone this repository into the WebUI `extensions` directory so the path is `extensions/mossy-generate-neo`. From Forge, **Extensions → Install from URL** does the same thing once this repository has a git URL.

Restart the WebUI, or use Reload UI. The folder name is the name on the Extensions tab. Disable it there and reload to turn the accordion off.

Nothing is created at install time. The first time txt2img builds the accordion, the extension creates `data/` and `data/favorites.sqlite` inside its own folder, then creates the favorites and system-prompt tables if they are missing. An existing database is left as it is. Changing **Below**, or choosing a system prompt, writes `data/place.json` beside that database. Those files are not in the git repository. Updating or reinstalling the extension does not ship your favorites, system prompts, or the Below choice, and deleting the extension folder deletes them.

## What the accordion contains

- **Image** — off by default, on the line under the Ollama controls with Keep alive, Log, and Below. On shows the picture box and **Paste** under the brief. A picture is sent only when this box is on and a picture is in the box. If either is missing, the request is text only. The picture is not stored with a favorite. A text-only model fails on the error line.
- **Brief** — the short request sent to the model. With [TagComplete Neo](https://github.com/eduardoabreu81/sd-webui-tagcomplete-neo) enabled, this box gets the same tag, embedding, and LoRA suggestions as the positive prompt. That uses TagComplete's **Active in third party textboxes** option, which is on by default. Without TagComplete, the box is plain text.
- **Generate** — ask Ollama with the system prompt and the brief, and write the reply into the positive prompt.
- **Save** — store the current positive prompt as a favorite.
- **Ollama** — base URL. A trailing slash is ignored. An empty field uses `http://127.0.0.1:11434`.
- **Model** — models reported by that Ollama server. The first one is selected. The dropdown stays disabled when the server cannot be reached.
- **Recheck** — ask Ollama for the model list again. Use it after changing the URL or pulling a model.
- **Keep alive** — off by default. Off tells Ollama to unload the model when the request finishes. On leaves Ollama's normal keep-alive behavior.
- **Log** — off by default. On prints `[mossy-generate-neo]` lines to the Forge console, including the brief, the system prompt title, whether an image was attached, the raw model output, and errors. Off silences those lines.
- **Below** — off by default, so the Mossy Generate accordion stays under the positive prompt. On moves it to the top of the txt2img script stack, above ControlNet and the Script dropdown. The choice is written to `data/place.json` and restored on reload. A saved Below starts the accordion closed.
- **Temperature** — sent to Ollama with the request. Range 0 to 2, step 0.1, default 0.7.
- **Context** — Ollama context length, `num_ctx`. Default 4096. A value below 1 shows `Context length must be a whole number` and does not call Ollama.
- An error line under those controls. It shows while something failed and hides after the next successful action.
- **System prompt** — a closed accordion. Generate sends the body box as the whole system message, including edits that are not saved yet. An empty body shows `System prompt is empty` and does not call Ollama.
- **Favorites** — a closed accordion with search, 20 prompts per page, and previous/next.

## System prompt

Each saved prompt has a title and a body, stored in `data/favorites.sqlite` in the `system_prompts` table. **New**, **Save**, **Delete**, and **Load defaults** sit above a card list. **New** uses the secondary button, **Save** the accent, **Delete** the error color, and **Load defaults** a secondary button with an accent border. The list shows 20 prompts per page, with previous and next. Several cards sit on one row. The list grows with the cards and scrolls once it passes its max height. Press a card to load that prompt into the title and the system prompt. The open card is highlighted with the accent. **New** clears that highlight. The system prompt box stays a fixed height and scrolls inside itself. The last used prompt id is written to `data/place.json` and restored on reload. If that prompt was deleted, the first remaining prompt is used. These boxes are not stored in Forge's UI config.

- **Load defaults** reads [presets.json](presets.json) and saves each preset into the database when that id is missing. It does not replace a prompt you already edited. Delete one and press the button again to bring that default back.
  - **Image 2 Moss** turns the attached image into one prompt paragraph.
  - **txt to moss prompt** expands the brief into one prompt paragraph.
  - **random moss** invents a scene and writes it as one prompt paragraph.
- **Save** updates the selected prompt, including a renamed title. With nothing selected, it stores a new prompt. An empty title shows `System prompt title is empty`. An empty body shows `System prompt is empty`. The error line reports `Saved` plus the id.
- **New** clears the selection and both boxes so the next Save inserts a prompt.
- **Delete**, next to **Save**, removes the prompt open in the boxes. The error line says `Deleted`, or `No system prompt selected` when the boxes are a new unsaved prompt. An empty list says `No system prompts`.

A new prompt gets an id of the form `YYYYMMDD-HHMMSS`, same as a favorite. The presets keep the ids `image-2-moss`, `txt-to-moss`, and `random-moss`.

## Generate

1. Start Ollama and confirm a model is listed. If the server is down at page load, the error line says `Ollama is not running`. Start it and press Recheck.
2. Open **System prompt** and press **Load defaults** the first time, then press a card. The body box is the whole system message. Nothing is added to it before it is sent.
3. Write a brief. Turn **Image** on and add a picture, or press **Paste** to use the image on the clipboard. The image is shrunk so its long side is at most 1024 and sent as a JPEG. **Image** off, or an empty box, leaves the picture off the request.
4. Press **Generate**. The button stays disabled until the request finishes, including when it fails.

On success the reply replaces the whole positive prompt. Thinking tags are stripped. Save names the favorite from the first 60 characters of that prompt. The brief and the image are not written into the prompt and are not saved.

Each request uses the Context value, 4096 unless you change it, and allows up to 2048 tokens back. The call waits up to five minutes.

The error line also shows `No model selected` when Generate is pressed with an empty model dropdown, `Ollama returned an empty message` when the reply has no text, and the Ollama error text when the server rejects the request. A text-only model rejects an attached image that way.

## Favorites

**Save** stores the current positive prompt, including edits you made after Generate. It does not store the brief. The name is the first 60 characters of the prompt. Saving an empty prompt shows `Positive prompt is empty` and writes nothing.

Each favorite gets an id of the form `YYYYMMDD-HHMMSS`. A second save in the same second becomes `YYYYMMDD-HHMMSS-2`, then `-3`, and so on. The error line reports `Saved` plus that id.

Open **Favorites** to see the newest saved prompts, 20 per page. **Previous** and **Next** move between pages. The card list has a fixed height and scrolls inside it. Each row shows the title, the first line of the prompt, and a delete button. An empty list says `No favorites`.

- Press the row to replace the positive prompt with the full saved prompt.
- Press delete to remove that favorite. The row disappears and the error line says `Deleted`. The page stays put, and steps back when that page no longer has rows.
- **Search** matches words in the title and the prompt. Each word matches from the start of a word, so `tea` matches `teapot`. Several words must all match. Press the button or Enter. A search with no hits says `No matches`. A search made only of punctuation does the same.
- **Clear** empties the search box and shows the newest page again.
- **Save** and **Search** open the first page.

The database file is `extensions/mossy-generate-neo/data/favorites.sqlite`.

## License

Mossy Generate sends a brief to a local model and stores favorite prompts.
Copyright (C) 2026 wrench1815

This program is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License along with this program. If not, see <https://www.gnu.org/licenses/>. The full text is in [LICENSE](LICENSE).
