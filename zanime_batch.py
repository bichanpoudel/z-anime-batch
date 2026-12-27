# zanime_batch.py - Z-ANIME batch tool: make many images in ComfyUI from a prompt file.
# Model: Z-Image Turbo (realistic), 16:9 1344x768 + quality pass to 2016x1152, 8 steps, CFG 1.0.
#
# EASIEST: double-click run_zanime_gui.bat for the window version (zanime_gui.py).
#
# HOW TO USE (console version)
#   1. Keep ComfyUI open and running.
#   2. Put your prompt file (.txt) in this folder, e.g. my_prompts.txt
#   3. DRAG the .txt file onto run_zanime_batch.bat
#      (or double-click run_zanime_batch.bat and type the number of the file).
#   4. It shows how many images it found and asks you to confirm. Type Y and press Enter.
#
# PROMPT FILE FORMATS (both work)
#   A) Script format - only the "Prompt:" lines are used, everything else is ignored:
#        IMAGE 7 [CONTENT] | 00:48-00:56 | close-up of the screen
#        SRT text: ...
#        Prompt: Korean webtoon comic panel. ...
#      The image is saved as 7.png (the IMAGE number).
#   B) Simple format - one prompt per line (lines starting with # are skipped).
#      Images are saved as 1.png, 2.png, 3.png ... in order.
#
# WHERE IMAGES GO
#   A folder with the same name as the .txt file, next to this script:
#        my_prompts.txt  ->  my_prompts\1.png, my_prompts\2.png ...
#
# STOP / CONTINUE / REDO
#   Close the window to stop. Run the same .txt again: it skips images that already exist.
#   To redo one image, delete it (e.g. 7.png) and run the same .txt again.

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# ---------------- SETTINGS (change these if you want) ----------------

# An all-in-one file in models\checkpoints, or a model in models\diffusion_models (see below).
MODEL_FILE = "z_image_turbo_int8_convrot.safetensors"
# Models in models\diffusion_models (e.g. z_image_turbo_int8_convrot.safetensors) are not all-in-one:
# they also need a text encoder (models\text_encoders) and a VAE (models\vae).
TEXT_ENCODER = "qwen_3_4b_fp8_mixed.safetensors"
VAE_FILE = "ae.safetensors"
WIDTH = 1344          # 16:9 YouTube. For vertical use 768 x 1344
HEIGHT = 768
STEPS = 8
CFG = 1.0
SAMPLER = "res_multistep"
SCHEDULER = "simple"
NEGATIVE_PROMPT = ""  # Z-Anime ignores most of it, leave empty

# Added to the end of a prompt ONLY if the prompt doesn't already have style words.
STYLE_SUFFIX = (
    "Cinematic film still, photorealistic, natural skin texture, realistic faces and hands, "
    "dramatic natural lighting, shallow depth of field, 35mm lens, detailed sets and costumes, "
    "sharp focus, high dynamic range."
)

# Text in the images (speech bubbles, signs, sound effects) only in English.
# Added to every prompt, except prompts that already say "no text" (it would invite text there).
# This must be in the prompt itself: at CFG 1.0 ComfyUI ignores the negative prompt.
# Don't name other languages here ("no Korean ..."): tested, naming them makes the model draw them.
# Off by default: tested, the line itself makes the model add speech bubbles and gibberish lettering.
ENGLISH_TEXT = False
ENGLISH_TEXT_LINE = ("Every word in the image is English, written in capital Latin letters A-Z "
                     "like an American comic book.")
RE_NO_TEXT = re.compile(r"\bno (text|written words|words|letters|lettering|writing)\b", re.IGNORECASE)

# High quality pass: after the normal image, enlarge it (1.5 = 1344x768 -> 2016x1152) and let the
# model redraw it lightly. Sharper lines, better faces, hands and background. About 2-3x slower.
# STRENGTH = how much it may change (0.3 = just sharpen, 0.5 = redraw details, above 0.6 drifts).
HIRES = True
HIRES_SCALE = 1.5
HIRES_STRENGTH = 0.35
HIRES_STEPS = 6

# 1 = one image per prompt (7.png).  2-4 = extra versions to pick from (7.png, 7_v2.png, 7_v3.png).
IMAGES_PER_PROMPT = 1

# File names: 0 = 1.png, 2.png ... 10.png
#             3 = 001.png, 002.png ... (sorts correctly in every video editor)
ZERO_PAD = 0

# Where the image folders go. "" = next to this script.  Example: SAVE_TO = r"D:\Videos\images"
SAVE_TO = ""

# Ask "Start? Y/N" before making images.
ASK_BEFORE_START = True

# Rough time per image on your laptop, only used for the time estimate before starting.
SECONDS_PER_IMAGE = 15

# Give up on one image if ComfyUI hasn't finished it after this many seconds.
MAX_SECONDS_PER_IMAGE = 900

# Breaks: after making images for REST_EVERY_MIN minutes, wait REST_FOR_MIN minutes
# (lets the laptop cool down). 0 = no breaks.
REST_EVERY_MIN = 30
REST_FOR_MIN = 3
FREE_MEMORY_ON_REST = True   # unload the model from ComfyUI during the break (frees GPU memory)

# Speed limit: at most this many images per minute (2 = one every 30 s). 0 = as fast as possible.
MAX_PER_MINUTE = 0

# If one image fails (timeout, ComfyUI error), try it again this many times.
RETRIES = 1

# If ComfyUI closes or crashes during a batch, keep trying to reach it for this many minutes.
RECONNECT_MINUTES = 3

# ComfyUI Desktop usually uses port 8000, the portable version uses 8188.
SERVERS_TO_TRY = ["http://127.0.0.1:8000", "http://127.0.0.1:8188"]

# The window version starts ComfyUI itself if it isn't running, and closes it again when you quit.
# Empty = the ComfyUI that Comfy Desktop installed (runs hidden on port 8188, log in comfyui_log.txt).
# For the portable version put the path of run_nvidia_gpu.bat here (or pick it in Settings).
COMFY_APP = ""
START_COMFY = True

# ---------------------------------------------------------------------

# Next to the .exe when built with PyInstaller, so settings and sheets stay in this folder.
HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
SKIP_TXT = {"readme.txt", "done.txt", "error_log.txt"}

RE_IMAGE = re.compile(r"^\s*IMAGE\s+(\d+)\b(.*)$", re.IGNORECASE)
RE_PROMPT = re.compile(r"^\s*Prompt\s*:\s*(.*)$", re.IGNORECASE)
RE_OTHER_KEY = re.compile(r"^\s*(SRT text|Text|Notes?|Shot|Time)\s*:", re.IGNORECASE)


def default_settings():
    """The settings above as a dict. The GUI edits a copy of this."""
    return {
        "model": MODEL_FILE, "text_encoder": TEXT_ENCODER, "vae": VAE_FILE, "width": WIDTH, "height": HEIGHT, "steps": STEPS, "cfg": CFG,
        "sampler": SAMPLER, "scheduler": SCHEDULER, "negative": NEGATIVE_PROMPT,
        "style_suffix": STYLE_SUFFIX, "english_text": ENGLISH_TEXT, "images_per_prompt": IMAGES_PER_PROMPT,
        "zero_pad": ZERO_PAD, "save_to": SAVE_TO, "seed": -1,
        "max_seconds": MAX_SECONDS_PER_IMAGE, "servers": list(SERVERS_TO_TRY),
        "rest_every_min": REST_EVERY_MIN, "rest_for_min": REST_FOR_MIN,
        "free_on_rest": FREE_MEMORY_ON_REST, "max_per_minute": MAX_PER_MINUTE,
        "retries": RETRIES, "reconnect_min": RECONNECT_MINUTES,
        "comfy_app": COMFY_APP, "start_comfy": START_COMFY, "theme": "dark",
        "hires": HIRES, "hires_scale": HIRES_SCALE, "hires_strength": HIRES_STRENGTH, "hires_steps": HIRES_STEPS,
    }


class FatalError(Exception):
    """ComfyUI can't continue the batch (wrong model, ComfyUI closed ...)."""


class ConnectionLost(FatalError):
    """ComfyUI stopped answering. The batch waits for it to come back."""


class ImageFailed(Exception):
    """Only this image failed; the batch can go on."""


class Stopped(Exception):
    """The user pressed Stop."""


# ---------------- reading the prompt file ----------------

def read_lines(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16", errors="replace")          # Notepad "Unicode" files
    else:
        try:
            text = raw.decode("utf-8-sig")                     # normal UTF-8 files
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")      # Notepad "ANSI" files
    return text.splitlines()


def parse_prompt_file(path):
    """Returns (items, mode, empty). items = list of dicts: number, prompt, info.
    empty = IMAGE numbers that have no Prompt: line (script format only)."""
    lines = read_lines(path)

    if any(RE_PROMPT.match(l) for l in lines):
        items, empty = [], []
        current_no, current_info = None, ""
        i = 0
        while i < len(lines):
            line = lines[i]
            m_img = RE_IMAGE.match(line)
            if m_img:
                if current_no is not None:
                    empty.append(current_no)       # previous IMAGE never got a prompt
                current_no = int(m_img.group(1))
                current_info = m_img.group(2).strip().lstrip("|").strip()
                i += 1
                continue
            m_p = RE_PROMPT.match(line)
            if m_p:
                parts = [m_p.group(1).strip()]
                j = i + 1
                # a prompt may continue on the next lines until an empty line or a new key
                while j < len(lines):
                    nxt = lines[j]
                    if (not nxt.strip() or RE_IMAGE.match(nxt) or RE_PROMPT.match(nxt)
                            or RE_OTHER_KEY.match(nxt) or nxt.strip().startswith("====")):
                        break
                    parts.append(nxt.strip())
                    j += 1
                text = " ".join(p for p in parts if p)
                if text:
                    if current_no is None:
                        current_no = (items[-1]["number"] + 1) if items else 1
                    items.append({"number": current_no, "prompt": text, "info": current_info})
                elif current_no is not None:
                    empty.append(current_no)
                current_no, current_info = None, ""
                i = j
                continue
            i += 1
        if current_no is not None:
            empty.append(current_no)
        return items, "script", empty

    items = []
    for line in lines:
        text = line.strip()
        if text and not text.startswith("#"):
            items.append({"number": len(items) + 1, "prompt": text, "info": ""})
    return items, "simple", []


def make_names_unique(items, zero_pad=ZERO_PAD):
    """If an IMAGE number appears twice, the second becomes e.g. 7b, the third 7c."""
    seen = {}
    dups = []
    for it in items:
        n = it["number"]
        if n in seen:
            seen[n] += 1
            it["label"] = "{}{}".format(fmt_no(n, zero_pad), suffix_letters(seen[n] - 2))
            dups.append(n)
        else:
            seen[n] = 1
            it["label"] = fmt_no(n, zero_pad)
    return sorted(set(dups))


def suffix_letters(k):
    """0 -> b, 1 -> c ... 24 -> z, 25 -> zb ... (never runs out, never collides)."""
    letters = "bcdefghijklmnopqrstuvwxyz"
    return "z" * (k // len(letters)) + letters[k % len(letters)]


def fmt_no(n, zero_pad=ZERO_PAD):
    return str(n).zfill(zero_pad) if zero_pad else str(n)


def image_names(label, count=None):
    count = IMAGES_PER_PROMPT if count is None else count
    names = ["{}.png".format(label)]
    for v in range(2, count + 1):
        names.append("{}_v{}.png".format(label, v))
    return names


def is_done(out_dir, label, count=None):
    return all(os.path.exists(os.path.join(out_dir, n)) for n in image_names(label, count))


# A prompt that already says one of these has its own style: the style suffix is not added.
STYLE_WORDS = ("film still", "photorealistic", "photograph", "ink outlines", "webtoon quality", "cel shading")


def finish_prompt(text, suffix=STYLE_SUFFIX, english=ENGLISH_TEXT):
    text = text.strip()
    low = text.lower()
    has_style = any(w in low for w in STYLE_WORDS)
    if suffix and not has_style:
        text = text.rstrip(". ") + ". " + suffix
    if english and not RE_NO_TEXT.search(text):
        text = text.rstrip(". ") + ". " + ENGLISH_TEXT_LINE
    return text


# ---------------- character & place sheets ----------------
# A sheet is a list of characters / places / items, each with a trigger word and a description.
# Write the trigger word in a prompt ("mira_baker kneading dough, bakery_inside, morning light")
# and it is replaced with the description before the image is made.
# Sheets are made in the window version (tab "Characters & places") and saved in the sheets folder.

SHEETS_DIR = os.path.join(HERE, "sheets")
SHEET_TYPES = ("character", "place", "item")
GUI_SETTINGS_FILE = os.path.join(HERE, "zanime_gui_settings.json")


def ref_path(rel):
    """Full path of a sheet's reference picture, or None if it points outside the sheets folder
    (a sheet file from someone else must not be able to open or delete your other files)."""
    root = os.path.realpath(SHEETS_DIR)
    path = os.path.realpath(os.path.join(root, str(rel)))
    return path if path.startswith(root + os.sep) else None


def sheet_path(name):
    return os.path.join(SHEETS_DIR, name + ".json")


def list_sheets():
    if not os.path.isdir(SHEETS_DIR):
        return []
    return sorted(os.path.splitext(f)[0] for f in os.listdir(SHEETS_DIR) if f.lower().endswith(".json"))


def load_sheet(name):
    with open(sheet_path(name), encoding="utf-8") as f:
        sheet = json.load(f)
    sheet.setdefault("keep_trigger", False)
    sheet.setdefault("entries", [])
    return sheet


def save_sheet(name, sheet):
    os.makedirs(SHEETS_DIR, exist_ok=True)
    tmp = sheet_path(name) + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sheet, f, indent=2, ensure_ascii=False)
    os.replace(tmp, sheet_path(name))


def sheet_key(prompt_file):
    return os.path.normcase(os.path.abspath(prompt_file))


def sheet_for_file(prompt_file):
    """(name, sheet) the window version picked for this prompt file, or (None, None)."""
    try:
        with open(GUI_SETTINGS_FILE, encoding="utf-8") as f:
            name = json.load(f).get("sheet_for", {}).get(sheet_key(prompt_file))
        if name:
            return name, load_sheet(name)
    except Exception:
        pass
    return None, None


def apply_sheet(text, sheet):
    """Replaces every trigger word in the prompt with its description (whole words, any case)."""
    if not sheet:
        return text
    by_trigger = {e["trigger"].strip().lower(): e for e in sheet.get("entries", [])
                  if e.get("trigger", "").strip() and e.get("text", "").strip()}
    if not by_trigger:
        return text
    words = sorted(by_trigger, key=len, reverse=True)       # longest first: mira_baker before mira
    pattern = r"(?<!\w)(" + "|".join(re.escape(w) for w in words) + r")(?!\w)"
    keep = sheet.get("keep_trigger")

    def repl(m):
        e = by_trigger[m.group(1).lower()]
        body = e["text"].strip().rstrip(".,; ")
        return "{}, {}".format(e["trigger"].strip(), body) if keep else body
    return re.sub(pattern, repl, text, flags=re.IGNORECASE)


RE_TRIGGER_LINE = re.compile(r"^\s*Trigger word\s*:\s*(\S+)", re.IGNORECASE)
RE_TRIGGER_INLINE = re.compile(r"^(.+?)\s+[—–-]+\s*trigger\s*:\s*(\S+)\s*$", re.IGNORECASE)
RE_SHORT_TAGS = re.compile(r"^\s*Short tags\s*:\s*(.+)$", re.IGNORECASE)
RE_FULL_DESC = re.compile(r"^\s*Full description\s*:\s*(.*)$", re.IGNORECASE)
RE_NOT_LOOK = re.compile(r"^\s*(Short tags|Expressions?|Poses|Keep consistent|Lighting|Always include|"
                         r"Personality|Mood|Signature pose|Younger version|Flashback|Variant|Disguise|"
                         r"Later|Final)\b[^:]{0,40}:",
                         re.IGNORECASE)
RE_RULE = re.compile(r"^\s*[-=_]{5,}\s*$")
RE_PART = re.compile(r"^\s*PART\s+\d+", re.IGNORECASE)
RE_ITEM_LINE = re.compile(r"^\s*-\s*([A-Z0-9][A-Z0-9' ]+?)\s*:\s*(.+)$")


def _sheet_name_from_header(header):
    h = re.sub(r"^\s*L?\d+\.\s*", "", header).strip()
    parts = re.split(r"\s+[—–-]+\s+", h, maxsplit=1)
    main = re.split(r"\s*\(", parts[0])[0].strip()
    if main.isupper():
        main = " ".join(w.capitalize() for w in main.lower().split())
    return main + (" - " + parts[1].strip() if len(parts) > 1 else "")


def _look_text(body):
    """The 'Short tags' line if there is one, else the description up to Lighting / Poses etc."""
    for line in body:
        m = RE_SHORT_TAGS.match(line)
        if m:
            return m.group(1).strip()
    parts = []
    for line in body:
        if RE_NOT_LOOK.match(line):
            break
        m = RE_FULL_DESC.match(line)
        parts.append(m.group(1) if m else line)
    return " ".join(" ".join(parts).split())


def import_sheet_text(path):
    """Reads a character / location sheet written as text. Understands blocks with a
    'Trigger word: x' line, one-line entries like '14. OLD SAILOR ... - trigger: old_sailor',
    and item lines like '- THE BRASS KEY: ...' under a PART ... ITEMS heading.
    Returns a list of entries (name, type, trigger, text)."""
    lines = read_lines(path)
    found = {}
    kind = "character"

    def block_end(start, stop_at_blank):
        j = start
        while j < len(lines):
            l = lines[j]
            if (RE_RULE.match(l) or RE_PART.match(l) or RE_TRIGGER_LINE.match(l)
                    or RE_TRIGGER_INLINE.match(l) or (stop_at_blank and not l.strip())):
                break
            j += 1
        return j

    for i, line in enumerate(lines):
        if RE_PART.match(line):
            low = line.lower()
            kind = "place" if "location" in low else "item" if "item" in low else "character"
            continue
        m, mi = RE_TRIGGER_LINE.match(line), RE_TRIGGER_INLINE.match(line)
        if m:
            k = i - 1
            while k >= 0 and (not lines[k].strip() or RE_RULE.match(lines[k])):
                k -= 1
            header = lines[k] if k >= 0 else m.group(1)
            trigger, body = m.group(1), lines[i + 1:block_end(i + 1, False)]
        elif mi:
            header, trigger = mi.group(1), mi.group(2)
            body = lines[i + 1:block_end(i + 1, True)]
        elif kind == "item" and RE_ITEM_LINE.match(line):
            mt = RE_ITEM_LINE.match(line)
            raw = mt.group(1).strip()
            trigger = re.sub(r"[^a-z0-9]+", "_", re.sub(r"^the\s+", "", raw.lower()).replace("'", ""))
            found[trigger.strip("_")] = {"name": _sheet_name_from_header(raw), "type": "item",
                                         "trigger": trigger.strip("_"), "text": mt.group(2).strip()}
            continue
        else:
            continue
        trigger = trigger.strip(".,;")
        text = _look_text(body)
        if not text:
            continue
        etype = "place" if re.match(r"^\s*L\d+\.", header) else kind
        found[trigger.lower()] = {"name": _sheet_name_from_header(header), "type": etype,
                                  "trigger": trigger, "text": text}
    return list(found.values())


# ---------------- reference pictures -> character description ----------------
# The image model can't take a picture as input, so a vision language model in ComfyUI (Qwen3.5, the MOSS-Image text encoder) looks at the
# reference pictures and writes the character description that the sheet puts into prompts.

VISION_ENCODERS = ("qwen3.5", "qwen3_5", "qwen35")
DESCRIBE_ASK = (
    "Describe the main character in this picture so an anime image generator can draw the exact same "
    "character again in new scenes. Write one line of comma-separated English tags: gender, rough age "
    "(boy, young man, middle-aged woman ...), build, face, hair (color, length, style), eye color, every "
    "piece of clothing with its color, material and patterns, footwear, accessories, scars or marks. "
    "Only the character's look: no background, no pose, no expression, no art style, no lighting. "
    "Never mention things that are not there. 40 to 80 words.")
MERGE_ASK = (
    "These are descriptions of the same character from different pictures. Merge them into one line of "
    "comma-separated English tags for the character's permanent look. Keep what the pictures agree on, "
    "leave out pose, expression and background. 40 to 90 words. Output only the line.")


def find_vision_encoder(server):
    """File name of a text encoder in ComfyUI that can look at pictures, or None."""
    try:
        info = http_json(server + "/object_info/CLIPLoader", timeout=15)
        names = _combo_options(info["CLIPLoader"]["input"]["required"]["clip_name"])
    except Exception:
        return None
    return next((n for n in names if any(k in n.lower() for k in VISION_ENCODERS)), None)


def upload_image(server, path):
    """Copies a picture into ComfyUI's input folder. Returns the name for a LoadImage node."""
    with open(path, "rb") as f:
        data = f.read()
    ext = os.path.splitext(path)[1].lower() or ".png"
    ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "image/png")
    name = "zanime_ref_" + hashlib.sha256(data).hexdigest()[:16] + ext
    boundary = uuid.uuid4().hex
    body = (("--{0}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{1}\"\r\n"
             "Content-Type: {2}\r\n\r\n").format(boundary, name, ctype).encode("utf-8") + data +
            ("\r\n--{0}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n"
             "--{0}--\r\n").format(boundary).encode("utf-8"))
    req = urllib.request.Request(server + "/upload/image", data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))["name"]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        raise ConnectionLost("Could not send {} to ComfyUI ({}).".format(os.path.basename(path), e))


def _run_text(server, workflow, max_seconds=300, should_stop=None):
    """Runs a workflow whose output is text (PreviewAny). Returns the text."""
    try:
        resp = http_json(server + "/prompt", {"prompt": workflow, "client_id": str(uuid.uuid4())})
    except urllib.error.HTTPError as e:
        raise FatalError("ComfyUI rejected the job:\n" + _rejection_text(e.read().decode("utf-8", "ignore")))
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionLost("Can't reach ComfyUI ({}).".format(e))
    prompt_id = resp["prompt_id"]
    start = time.time()
    while True:
        time.sleep(1.0)
        if should_stop and should_stop():
            remove_from_queue(server, prompt_id)
            interrupt(server)
            raise Stopped()
        try:
            hist = http_json(server + "/history/" + prompt_id, timeout=30)
        except Exception:
            continue
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                raise ImageFailed(_error_text(status))
            for out in entry.get("outputs", {}).values():
                if out.get("text"):
                    return " ".join(str(t) for t in out["text"]).strip()
            raise ImageFailed("ComfyUI finished but returned no text.")
        if max_seconds and time.time() - start > max_seconds:
            remove_from_queue(server, prompt_id)
            interrupt(server)
            raise ImageFailed("Took longer than {} s.".format(max_seconds))


def _clean_tags(text):
    """One line of tags, without "no accessories" style tags (they only confuse the image model)."""
    text = " ".join(text.replace('"', "").split()).strip().rstrip(".")
    tags = [t.strip() for t in text.split(",")]
    return ", ".join(t for t in tags if t and not re.match(r"(?i)^(no|without|none)\b", t))


def describe_character(server, paths, hint="", on_step=None, should_stop=None):
    """Looks at the reference pictures with the vision model in ComfyUI and returns one line
    of tags describing the character. hint = the character's name / role, helps with crowded pictures."""
    encoder = find_vision_encoder(server)
    if not encoder:
        raise FatalError("ComfyUI has no text encoder that can look at pictures.\nDownload "
                         "qwen3.5_9b_w4a8_gptq.safetensors (huggingface.co/Comfy-Org/MOSS-Image) into "
                         "ComfyUI's models\\text_encoders folder and restart ComfyUI.")

    def generate(prompt, picture=None):
        wf = {"1": {"class_type": "CLIPLoader",
                    "inputs": {"clip_name": encoder, "type": "moss_image", "device": "default"}},
              "3": {"class_type": "TextGenerate",
                    "inputs": {"clip": ["1", 0], "prompt": prompt, "max_length": 300,
                               "sampling_mode": "off", "thinking": False}},
              "4": {"class_type": "PreviewAny", "inputs": {"source": ["3", 0]}}}
        if picture:
            wf["2"] = {"class_type": "LoadImage", "inputs": {"image": upload_image(server, picture)}}
            wf["3"]["inputs"]["image"] = ["2", 0]
        return _clean_tags(_run_text(server, wf, 300, should_stop))

    ask = DESCRIBE_ASK + (" The character is: {}.".format(hint) if hint else "")
    parts = []
    for k, path in enumerate(paths, start=1):
        if on_step:
            on_step(k, len(paths))
        parts.append(generate(ask, path))
    if len(parts) == 1:
        return parts[0]
    if on_step:
        on_step(len(paths) + 1, len(paths))
    return generate(MERGE_ASK + "\n\n" + "\n".join(
        "Picture {}: {}".format(i, p) for i, p in enumerate(parts, start=1)))


def output_dir(prompt_file, save_to=SAVE_TO):
    name = os.path.splitext(os.path.basename(prompt_file))[0]
    return os.path.join(save_to if save_to else HERE, name)


# ---------------- talking to ComfyUI ----------------

def http_json(url, data=None, timeout=30):
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw.strip() else {}


def http_bytes(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def find_server(servers=None):
    for s in servers or SERVERS_TO_TRY:
        s = s.strip().rstrip("/")
        if not s:
            continue
        if not s.startswith("http"):
            s = "http://" + s
        try:
            http_json(s + "/system_stats", timeout=5)
            return s
        except Exception:
            pass
    return None


COMFY_LOG = os.path.join(HERE, "comfyui_log.txt")


def _desktop_install():
    """The ComfyUI the Comfy Desktop app installed: (python.exe, install folder, launch args) or None."""
    base = os.path.join(os.environ.get("APPDATA", ""), "Comfy Desktop")
    try:
        with open(os.path.join(base, "installations.json"), encoding="utf-8") as f:
            installs = [i for i in json.load(f) if i.get("installPath") and i.get("status") == "installed"]
    except Exception:
        return None
    try:
        with open(os.path.join(base, "last-session.json"), encoding="utf-8") as f:
            last = json.load(f).get("installationId")
        installs.sort(key=lambda i: i.get("id") != last)       # the one used last comes first
    except Exception:
        pass
    try:
        with open(os.path.join(base, "settings.json"), encoding="utf-8") as f:
            folders = json.load(f)
    except Exception:
        folders = {}
    for inst in installs:
        root = inst["installPath"]
        python = os.path.join(root, "ComfyUI", ".venv", "Scripts", "python.exe")
        if not os.path.isfile(python):
            continue
        args = ["-s", os.path.join("ComfyUI", "main.py")] + (inst.get("launchArgs") or "").split()
        paths = os.path.join(base, "instance-model-paths", inst["id"] + ".yaml")
        if os.path.isfile(paths):
            args += ["--extra-model-paths-config", paths]
        for key, flag in (("inputDir", "--input-directory"), ("outputDir", "--output-directory")):
            if folders.get(key):
                args += [flag, folders[key]]
        return python, root, args
    return None


def comfy_command(path=""):
    """How to start ComfyUI: (command, folder, name) or None.
    path = a .bat (portable version) or .exe; empty = the Comfy Desktop install, without its window."""
    local = os.environ.get("LOCALAPPDATA", "")
    if not path:
        inst = _desktop_install()
        if inst:
            python, root, args = inst
            return [python] + args, root, "ComfyUI (Comfy Desktop install)"
        path = next((p for p in (os.path.join(local, "Programs", "Comfy Desktop", "Comfy Desktop.exe"),
                                 os.path.join(local, "Programs", "@comfyorgcomfyui-electron", "ComfyUI.exe"))
                     if os.path.isfile(p)), "")
    if not path or not os.path.isfile(path):
        return None
    if path.lower().endswith((".bat", ".cmd")):
        return ["cmd", "/c", path], os.path.dirname(path), path
    return [path], os.path.dirname(path), path


def start_comfy(cmd):
    """Starts a comfy_command(). The Desktop install runs hidden with its output in comfyui_log.txt.
    Returns the process."""
    args, folder, _name = cmd
    if args[0].lower().endswith("python.exe"):
        log = open(COMFY_LOG, "w", encoding="utf-8", errors="replace")
        return subprocess.Popen(args + ["--port", "8188"], cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if args[0] == "cmd":
        return subprocess.Popen(args, cwd=folder, creationflags=subprocess.CREATE_NEW_CONSOLE)
    return subprocess.Popen(args, cwd=folder)


def stop_comfy(proc):
    """Closes a ComfyUI started by start_comfy() (and everything it started)."""
    if proc and proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)


def _combo_options(spec):
    # old ComfyUI: [["a", "b"], {...}]   new ComfyUI: ["COMBO", {"options": ["a", "b"]}]
    if not spec:
        return []
    if isinstance(spec[0], list):
        return spec[0]
    if len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1].get("options", [])
    return []


def server_options(server):
    """Models (all-in-one checkpoints), diffusion models, text encoders, VAEs, samplers and schedulers
    ComfyUI actually has. Empty lists if unknown."""
    out = {"models": [], "unets": [], "text_encoders": [], "vaes": [], "samplers": [], "schedulers": []}
    for node, field, key in (("CheckpointLoaderSimple", "ckpt_name", "models"), ("UNETLoader", "unet_name", "unets"),
                             ("CLIPLoader", "clip_name", "text_encoders"), ("VAELoader", "vae_name", "vaes")):
        try:
            info = http_json(server + "/object_info/" + node, timeout=15)
            out[key] = _combo_options(info[node]["input"]["required"][field])
        except Exception:
            pass
    try:
        req = http_json(server + "/object_info/KSampler", timeout=15)["KSampler"]["input"]["required"]
        out["samplers"] = _combo_options(req["sampler_name"])
        out["schedulers"] = _combo_options(req["scheduler"])
    except Exception:
        pass
    return out


def check_model(server, s):
    """Returns an error message if ComfyUI doesn't have the model (or its text encoder / VAE), else None.
    Sets s["model_type"]: "checkpoint" (one all-in-one file) or "diffusion" (model + text encoder + VAE)."""
    o = server_options(server)
    if s["model"] in o["unets"] and s["model"] not in o["models"]:
        s["model_type"] = "diffusion"
        for key, have, what in (("text_encoder", o["text_encoders"], "text encoder"), ("vae", o["vaes"], "VAE")):
            if have and s[key] not in have:
                return "ComfyUI doesn't have the {} '{}'.\nIt has:\n  {}".format(what, s[key], "\n  ".join(have[:30]))
        return None
    s["model_type"] = "checkpoint"
    models = o["models"] + o["unets"]
    if o["models"] and s["model"] not in models:
        return ("ComfyUI doesn't have the model '{}'.\nModels it has:\n  {}".format(
            s["model"], "\n  ".join(models[:30])))
    return None


def interrupt(server):
    """Stops the image ComfyUI is making right now."""
    try:
        http_json(server + "/interrupt", {}, timeout=5)
    except Exception:
        pass


def remove_from_queue(server, prompt_id):
    try:
        http_json(server + "/queue", {"delete": [prompt_id]}, timeout=5)
    except Exception:
        pass


def build_workflow(prompt_text, s=None, seed=None):
    s = s or default_settings()
    if seed is None or seed < 0:
        seed = int.from_bytes(os.urandom(6), "big")
    if s.get("model_type") == "diffusion":
        # separate files (Z-Image Turbo): model + text encoder + VAE, shift 3 like ComfyUI's own template
        wf = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": s["model"], "weight_dtype": "default"}},
              "12": {"class_type": "CLIPLoader", "inputs": {"clip_name": s["text_encoder"], "type": "lumina2"}},
              "13": {"class_type": "VAELoader", "inputs": {"vae_name": s["vae"]}},
              "14": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}}}
        model, clip, vae = ["14", 0], ["12", 0], ["13", 0]
    else:
        wf = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": s["model"]}}}
        model, clip, vae = ["1", 0], ["1", 1], ["1", 2]
    wf.update({
        "2": {"class_type": "CLIPTextEncode",
              "inputs": {"text": finish_prompt(prompt_text, s["style_suffix"], s.get("english_text", True)),
                         "clip": clip}},
        "3": {"class_type": "CLIPTextEncode",
              "inputs": {"text": s["negative"], "clip": clip}},
        "4": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": int(s["width"]), "height": int(s["height"]),
                         "batch_size": int(s["images_per_prompt"])}},
        "5": {"class_type": "KSampler",
              "inputs": {"model": model, "positive": ["2", 0], "negative": ["3", 0],
                         "latent_image": ["4", 0], "seed": seed, "steps": int(s["steps"]),
                         "cfg": float(s["cfg"]), "sampler_name": s["sampler"],
                         "scheduler": s["scheduler"], "denoise": 1.0}},
        "6": {"class_type": "VAEDecode",
              "inputs": {"samples": ["5", 0], "vae": vae}},
        # PreviewImage keeps ComfyUI's copy in its temp folder; this script saves the real file.
        "7": {"class_type": "PreviewImage",
              "inputs": {"images": ["6", 0]}},
    })
    if s.get("hires"):
        # enlarge the finished picture, then a short second pass redraws the details at full size
        wf.update({
            "8": {"class_type": "ImageScaleBy",
                  "inputs": {"image": ["6", 0], "upscale_method": "lanczos",
                             "scale_by": float(s.get("hires_scale", HIRES_SCALE))}},
            "9": {"class_type": "VAEEncode", "inputs": {"pixels": ["8", 0], "vae": vae}},
            "10": {"class_type": "KSampler",
                   "inputs": {"model": model, "positive": ["2", 0], "negative": ["3", 0],
                              "latent_image": ["9", 0], "seed": seed,
                              "steps": int(s.get("hires_steps", HIRES_STEPS)), "cfg": float(s["cfg"]),
                              "sampler_name": s["sampler"], "scheduler": s["scheduler"],
                              "denoise": float(s.get("hires_strength", HIRES_STRENGTH))}},
            "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": vae}},
        })
        wf["7"]["inputs"]["images"] = ["11", 0]
    return wf


def _in_queue(server, prompt_id):
    """True / False, or None if ComfyUI didn't answer."""
    try:
        q = http_json(server + "/queue", timeout=10)
    except Exception:
        return None
    for job in q.get("queue_running", []) + q.get("queue_pending", []):
        if len(job) > 1 and job[1] == prompt_id:
            return True
    return False


def wait_for(server, prompt_id, max_seconds=MAX_SECONDS_PER_IMAGE, should_stop=None):
    """Waits until ComfyUI finishes. Returns the list of images.
    Raises ImageFailed, FatalError (ComfyUI gone) or Stopped."""
    start = time.time()
    last_ok = time.time()
    missing = 0
    while True:
        time.sleep(1.0)
        if should_stop and should_stop():
            raise Stopped()
        try:
            hist = http_json(server + "/history/" + prompt_id, timeout=30)
            last_ok = time.time()
        except Exception:
            if time.time() - last_ok > 60:
                raise ConnectionLost("Lost connection to ComfyUI.")
            continue
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                raise ImageFailed(_error_text(status))
            if status.get("completed", True):
                images = []
                for node_out in entry.get("outputs", {}).values():
                    images.extend(node_out.get("images", []))
                if not images:
                    raise ImageFailed("ComfyUI finished but returned no image.")
                return images
        else:
            # Not in history yet: it must still be queued. If it isn't (ComfyUI restarted,
            # or someone cleared the queue) the old script waited forever.
            queued = _in_queue(server, prompt_id)
            missing = missing + 1 if queued is False else 0
            if missing >= 3:
                raise ImageFailed("The job vanished from ComfyUI's queue (restarted or cleared?).")
        if max_seconds and time.time() - start > max_seconds:
            interrupt(server)
            remove_from_queue(server, prompt_id)
            raise ImageFailed("Took longer than {} s, skipped.".format(max_seconds))


def _error_text(status):
    for msg in status.get("messages", []):
        if len(msg) > 1 and msg[0] == "execution_interrupted":
            return "Interrupted in ComfyUI."
        if len(msg) > 1 and msg[0] == "execution_error":
            d = msg[1]
            return "{}: {}".format(d.get("node_type", "?"), d.get("exception_message", "").strip())
    return json.dumps(status)[:500]


def save_images(server, images, out_dir, label, count=None):
    names = image_names(label, count)
    saved = []
    for img, name in zip(images, names):
        query = urllib.parse.urlencode({"filename": img["filename"],
                                        "subfolder": img.get("subfolder", ""),
                                        "type": img.get("type", "temp")})
        data = None
        for _ in range(3):
            try:
                data = http_bytes(server + "/view?" + query)
                break
            except Exception:
                time.sleep(2)
        if data is None:
            raise ImageFailed("Could not download the image from ComfyUI.")
        tmp = os.path.join(out_dir, name + ".part")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(out_dir, name))
        saved.append(os.path.join(out_dir, name))
    if len(saved) < len(names):
        raise ImageFailed("ComfyUI returned {} of {} images.".format(len(saved), len(names)))
    return saved


def submit(server, client_id, prompt_text, s):
    """Sends one job to ComfyUI and returns its prompt_id."""
    try:
        resp = http_json(server + "/prompt",
                         {"prompt": build_workflow(prompt_text, s, s.get("seed")),
                          "client_id": client_id})
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")
        raise FatalError("ComfyUI rejected the job:\n" + _rejection_text(detail))
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionLost("Can't reach ComfyUI ({}).".format(e))
    if "prompt_id" not in resp:
        raise FatalError("ComfyUI rejected the job:\n" + json.dumps(resp)[:800])
    return resp["prompt_id"]


def _rejection_text(detail):
    try:
        d = json.loads(detail)
    except ValueError:
        return detail[:800]
    lines = [d.get("error", {}).get("message", "")]
    for node in d.get("node_errors", {}).values():
        for err in node.get("errors", []):
            lines.append("  - {} {}".format(err.get("message", ""), err.get("details", "")))
    return "\n".join(l for l in lines if l)[:800] or detail[:800]


def make_one(server, client_id, item, s, out_dir, should_stop=None):
    """Makes the image(s) for one prompt and saves them. Returns the saved paths."""
    prompt_id = submit(server, client_id, item["prompt"], s)
    try:
        images = wait_for(server, prompt_id, s.get("max_seconds"), should_stop)
    except Stopped:
        remove_from_queue(server, prompt_id)
        interrupt(server)
        raise
    os.makedirs(out_dir, exist_ok=True)
    return save_images(server, images, out_dir, item["label"], s["images_per_prompt"])


def free_memory(server):
    """Unloads the model and frees GPU memory in ComfyUI (it loads again for the next image)."""
    try:
        http_json(server + "/free", {"unload_models": True, "free_memory": True}, timeout=10)
    except Exception:
        pass


# ---------------- speed limit, breaks, retries ----------------

def job_gap(s):
    """Seconds from the start of one prompt to the start of the next (speed limit), 0 = none."""
    per_min = float(s.get("max_per_minute") or 0)
    return 60.0 * int(s["images_per_prompt"]) / per_min if per_min > 0 else 0.0


def estimate_seconds(n_jobs, s, per_job=None):
    """Rough time for n prompts, with the speed limit and the breaks."""
    per = per_job or SECONDS_PER_IMAGE * int(s["images_per_prompt"])
    total = n_jobs * max(per, job_gap(s))
    every = float(s.get("rest_every_min") or 0) * 60
    rest = float(s.get("rest_for_min") or 0) * 60
    if every > 0 and rest > 0:
        total += int(total // every) * rest
    return total


def fmt_duration(seconds):
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return "{} s".format(seconds)
    if seconds < 3600:
        return "{} min".format(int(round(seconds / 60.0)))
    return "{} h {:02d} min".format(seconds // 3600, (seconds % 3600) // 60)


def _wait(seconds, why, should_stop=None, on_wait=None):
    """Waits, telling on_wait(why, seconds_left) every second. Raises Stopped."""
    end = time.time() + seconds
    while True:
        left = end - time.time()
        if left <= 0:
            break
        if should_stop and should_stop():
            raise Stopped()
        if on_wait:
            on_wait(why, left)
        time.sleep(min(1.0, left))
    if on_wait:
        on_wait(None, 0)


class Pacer:
    """Pause, cool-down breaks and the speed limit, checked before every prompt."""

    def __init__(self, s, should_stop=None, on_wait=None, should_pause=None):
        self.s = s
        self.should_stop = should_stop
        self.on_wait = on_wait
        self.should_pause = should_pause
        self.work_start = None
        self.last_start = None

    def before_job(self, server):
        if self.work_start is None:
            self.work_start = time.time()
        self._pause()
        every = float(self.s.get("rest_every_min") or 0) * 60
        rest = float(self.s.get("rest_for_min") or 0) * 60
        if every > 0 and rest > 0 and time.time() - self.work_start >= every:
            if self.s.get("free_on_rest") and server:
                free_memory(server)
            _wait(rest, "break", self.should_stop, self.on_wait)
            self.work_start = time.time()
            self.last_start = None
        gap = job_gap(self.s)
        if gap and self.last_start:
            left = self.last_start + gap - time.time()
            if left > 0.5:
                _wait(left, "speed", self.should_stop, self.on_wait)
        self._pause()                          # Pause pressed during a break / speed wait
        self.last_start = time.time()

    def _pause(self):
        if not (self.should_pause and self.should_pause()):
            return
        t0 = time.time()
        while self.should_pause():
            if self.should_stop and self.should_stop():
                raise Stopped()
            if self.on_wait:
                self.on_wait("paused", time.time() - t0)
            time.sleep(0.3)
        if self.on_wait:
            self.on_wait(None, 0)
        paused = time.time() - t0
        rest = float(self.s.get("rest_for_min") or 0) * 60
        if rest > 0 and paused >= rest:
            self.work_start = time.time()      # a long pause counts as the break
        else:
            self.work_start += paused          # paused time is not working time


def wait_for_server(servers, minutes, should_stop=None, on_wait=None):
    """Tries to reach ComfyUI again for some minutes. Returns the server or None."""
    end = time.time() + float(minutes or 0) * 60
    while time.time() < end:
        server = find_server(servers)
        if server:
            return server
        _wait(min(10, max(end - time.time(), 0)), "reconnect", should_stop, on_wait)
    return None


def run_batch(server, jobs, s, out_dir, on_event=None, should_stop=None, should_pause=None):
    """Makes all jobs one after another. Reports with on_event(kind, *data):
       running(label)  done(label, paths, seconds)  failed(label, error)  log(text, tag)
       wait(why, seconds)  progress(k, n, avg_seconds, seconds_left)  fatal(text)  server(url)
    Returns (made, not_made_labels, stopped)."""
    on_event = on_event or (lambda *a: None)
    problem = check_model(server, s)
    if problem:
        on_event("fatal", problem + "\n\nPick the right model.")
        return 0, [j["label"] for j in jobs], False
    pacer = Pacer(s, should_stop, lambda why, left: on_event("wait", why, left), should_pause)
    client_id = str(uuid.uuid4())
    made, failed, work, current = 0, [], 0.0, 0
    try:
        for current, it in enumerate(jobs):
            attempt, paths = 0, None
            while True:
                pacer.before_job(server)
                on_event("running", it["label"])
                t0 = time.time()
                try:
                    paths = make_one(server, client_id, it, s, out_dir, should_stop)
                except ConnectionLost as e:
                    on_event("log", "{} Waiting up to {} min for it to come back...".format(
                        e, s.get("reconnect_min", 0)), "err")
                    server = wait_for_server(s["servers"], s.get("reconnect_min"), should_stop,
                                             lambda why, left: on_event("wait", why, left))
                    if not server:
                        raise FatalError("{} Open ComfyUI and start again to continue.".format(e))
                    on_event("server", server)
                    on_event("log", "ComfyUI is back at " + server, "ok")
                    continue
                except ImageFailed as e:
                    attempt += 1
                    if attempt <= int(s.get("retries") or 0):
                        on_event("log", "{}.png failed ({}) - trying again.".format(it["label"], e), "err")
                        continue
                    on_event("failed", it["label"], str(e))
                    failed.append(it["label"])
                break
            if paths:
                made += 1
                took = time.time() - t0
                work += took
                on_event("done", it["label"], paths, took)
            avg = work / made if made else None
            on_event("progress", current + 1, len(jobs), avg,
                     estimate_seconds(len(jobs) - current - 1, s, avg))
        return made, failed, False
    except Stopped:
        failed.extend(j["label"] for j in jobs[current:])
        return made, failed, True
    except FatalError as e:
        on_event("fatal", str(e))
        failed.extend(j["label"] for j in jobs[current:] if j["label"] not in failed)
        return made, failed, False


# ---------------- choosing the file and confirming ----------------

def pick_prompt_file():
    if len(sys.argv) > 1:
        path = os.path.abspath(sys.argv[1])
        if os.path.isfile(path) and path.lower().endswith(".txt"):
            return path
        print("This is not a .txt file:", sys.argv[1])
        sys.exit(1)

    files = sorted(f for f in os.listdir(HERE)
                   if f.lower().endswith(".txt") and f.lower() not in SKIP_TXT)
    if not files:
        print("No .txt prompt files found in", HERE)
        sys.exit(1)
    if len(files) == 1:
        return os.path.join(HERE, files[0])

    print("Which prompt file do you want to run?")
    for i, f in enumerate(files, start=1):
        print("  {}. {}".format(i, f))
    while True:
        choice = input("Type a number and press Enter: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(files):
            return os.path.join(HERE, files[int(choice) - 1])
        print("Please type a number from 1 to {}.".format(len(files)))


def short(text, n=90):
    text = " ".join(text.split())
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace("\u2019", "'")
    text = text.encode("ascii", "replace").decode("ascii")
    return text if len(text) <= n else text[: n - 3] + "..."


def confirm(items, todo, mode, dups, empty, out_dir):
    numbers = [it["number"] for it in items]
    print("Found {} prompts ({} format).".format(len(items), mode))
    if numbers:
        print("Image numbers: {} to {}".format(min(numbers), max(numbers)))
        if mode == "script":
            missing = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers))
            if missing:
                print("  ! Missing IMAGE numbers:", ", ".join(map(str, missing[:20])),
                      "..." if len(missing) > 20 else "")
    if empty:
        print("  ! These IMAGE blocks have no 'Prompt:' line and are skipped:",
              ", ".join(map(str, empty)))
    if dups:
        print("  ! These IMAGE numbers appear more than once:", ", ".join(map(str, dups)),
              "(extra ones are saved as 7b, 7c ...)")
    done = len(items) - len(todo)
    total_imgs = len(todo) * IMAGES_PER_PROMPT
    print("Already made: {}   |   To make now: {} prompts = {} images".format(
        done, len(todo), total_imgs))
    if todo:
        s = default_settings()
        print("Estimated time: about {}".format(fmt_duration(estimate_seconds(len(todo), s))))
        if s["rest_every_min"] and s["rest_for_min"]:
            print("  (with a {} min break every {} min)".format(s["rest_for_min"], s["rest_every_min"]))
        if s["max_per_minute"]:
            print("  (speed limit: {} images per minute)".format(s["max_per_minute"]))
        print("Saving to:", out_dir)
        print("")
        print("First:  {}.png  {}".format(todo[0]["label"], short(todo[0]["info"] or todo[0]["prompt"])))
        if len(todo) > 1:
            print("Last:   {}.png  {}".format(todo[-1]["label"], short(todo[-1]["info"] or todo[-1]["prompt"])))
    print("")
    if not todo:
        return False
    if not ASK_BEFORE_START:
        return True
    while True:
        ans = input("Start making {} images? Type Y (yes) or N (no) and press Enter: ".format(
            total_imgs)).strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False


def set_title(text):
    # os.system("title ...") broke (and ran commands) when the file name had & | ( ) in it.
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(text)
        except Exception:
            pass


# ---------------- main ----------------

def main():
    s = default_settings()
    prompt_file = pick_prompt_file()
    name = os.path.splitext(os.path.basename(prompt_file))[0]
    out_dir = output_dir(prompt_file, s["save_to"])

    items, mode, empty = parse_prompt_file(prompt_file)
    if not items:
        print("No prompts found in", prompt_file)
        print("Use 'Prompt: ...' lines, or one prompt per line.")
        return
    dups = make_names_unique(items, s["zero_pad"])
    sheet_name, sheet = sheet_for_file(prompt_file)
    for it in items:
        it["prompt"] = apply_sheet(it["prompt"], sheet)

    set_title("Z-Anime batch - {}".format(name))

    print("=" * 64)
    print(" Z-ANIME BATCH")
    print(" Model:     ", MODEL_FILE)
    print(" Size:       {} x {} | steps {} | cfg {}".format(WIDTH, HEIGHT, STEPS, CFG))
    print(" Prompts:   ", prompt_file)
    if sheet:
        print(" Sheet:      {} ({} characters / places)".format(sheet_name, len(sheet["entries"])))
    print(" Python:    ", sys.version.split()[0])
    print("=" * 64)

    todo = [it for it in items if not is_done(out_dir, it["label"])]
    if not confirm(items, todo, mode, dups, empty, out_dir):
        print("Nothing started." if todo else "Nothing left to make. Delete images to make them again.")
        return

    server = find_server(s["servers"])
    if not server:
        print("Could not reach ComfyUI. Open ComfyUI first, then run this again.")
        print("If it still fails, check the port in ComfyUI (Settings > Server-Config)")
        print("and add it to SERVERS_TO_TRY at the top of this file.")
        return
    print("Connected to ComfyUI at", server)
    problem = check_model(server, s)
    if problem:
        print("\n" + problem)
        print("\nFix MODEL_FILE at the top of this script.")
        return
    os.makedirs(out_dir, exist_ok=True)

    start = time.time()
    last = {"label": "", "took": 0.0, "waiting": False}
    waits = {"break": "Break - cooling down, {} left", "speed": "Speed limit - next image in {}",
             "reconnect": "Waiting for ComfyUI, next try in {}"}

    def on_event(kind, *d):
        if kind == "wait":
            why, left = d
            if why in waits:
                print("\r  " + waits[why].format(fmt_duration(left)).ljust(60), end="", flush=True)
                last["waiting"] = True
            elif last["waiting"]:
                print("\r" + " " * 64 + "\r", end="")
                last["waiting"] = False
            return
        if kind == "done":
            last["label"], last["took"] = d[0], d[2]
        elif kind == "progress":
            k, n, _avg, left = d
            if last["label"]:
                print("[{}/{}] {}.png saved in {:.1f}s | about {} left".format(
                    k, n, last["label"], last["took"], fmt_duration(left)))
            last["label"] = ""
        elif kind == "failed":
            print("Image {} failed: {}".format(d[0], d[1]))
        elif kind in ("log", "fatal"):
            print(d[0])

    made, failed, _ = run_batch(server, todo, s, out_dir, on_event)

    print("\nMade {} in {}. Images are in: {}".format(made, fmt_duration(time.time() - start), out_dir))
    if failed:
        print("Not made (run again to retry):", ", ".join(failed))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same .txt again to continue where you left off.")
    except SystemExit:
        raise
    except Exception:
        import traceback
        report = traceback.format_exc()
        print("\n" + "!" * 64)
        print(" Something went wrong. Please send a screenshot of this window.")
        print("!" * 64)
        print(report)
        try:
            with open(os.path.join(HERE, "error_log.txt"), "w", encoding="utf-8") as f:
                f.write("Python " + sys.version + "\n\n" + report)
            print("(Also saved to error_log.txt in the tool folder.)")
        except Exception:
            pass
