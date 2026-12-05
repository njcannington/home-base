"""Files in a chat: a schedule PDF, a CSV or a plain text file.

A file arrives with a message as base64, like a photo (images.py), but in
`"files": [{"name": "Schedule.pdf", "media_type": "application/pdf",
"data": "<base64>"}]`. It's checked, its text is pulled out once (a PDF's
text keeps its columns, so a schedule's table stays readable), and both
are saved in the store. The message keeps only a pointer:

    {"type": "file", "file_id": 7, "name": "Schedule.pdf"}

No model gets the file itself. `for_model` swaps the pointer for a line
saying a file is here and which tool reads it, so a cheap text-only model
can handle it too, and the file's text only goes to a model when a tool
asks for it.
"""

import base64
import binascii
import csv
import io

MAX_FILES = 2                    # per message
MAX_BYTES = 10 * 1024 * 1024     # per file
MAX_TEXT = 200_000               # characters of text kept per file
MAX_PAGES = 30

TAKES = {
    "application/pdf": ".pdf",
    "text/csv": ".csv",
    "text/plain": ".txt",
}

MISSING = "(A file was shared here, but it's no longer saved.)"


class BadFile(ValueError):
    """A file the server won't take. The text is safe to show the user."""


def decode(files):
    """The files sent with a message, as [(name, media_type, bytes, text)].
    Raises BadFile with a reason the person can read."""
    if files is None:
        return []
    if not isinstance(files, list):
        raise BadFile("Files must be sent as a list.")
    if len(files) > MAX_FILES:
        raise BadFile(f"Send up to {MAX_FILES} files at a time.")
    out = []
    for item in files:
        if not isinstance(item, dict):
            raise BadFile("That file didn't come through right. Try it again.")
        name = clean_name(item.get("name"))
        media_type = str(item.get("media_type", "")).lower().split(";")[0].strip()
        if media_type not in TAKES:
            # Phones sometimes send no type, or a generic one, for a CSV.
            media_type = _type_from_name(name)
        if media_type not in TAKES:
            raise BadFile("Files have to be a PDF, a CSV or a plain text file.")
        try:
            data = base64.b64decode(str(item.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise BadFile("That file didn't come through right. Try it again.") from None
        if not data:
            raise BadFile("That file was empty.")
        if len(data) > MAX_BYTES:
            raise BadFile("That file is too big. Keep it under 10 MB.")
        if media_type == "application/pdf" and not data.startswith(b"%PDF-"):
            raise BadFile("That file isn't a PDF.")
        out.append((name, media_type, data, text_of(media_type, data)))
    return out


def clean_name(name):
    name = str(name or "").replace("/", " ").replace("\\", " ").strip()
    name = "".join(ch for ch in name if ch.isprintable())[:120]
    return name or "file"


def _type_from_name(name):
    lower = name.lower()
    for media_type, ending in TAKES.items():
        if lower.endswith(ending):
            return media_type
    return ""


def text_of(media_type, data):
    """The file's text, or "" when none could be read (a scanned PDF)."""
    if media_type == "application/pdf":
        return pdf_text(data)
    text = data.decode("utf-8-sig", errors="replace")
    if media_type == "text/csv":
        # Columns joined by wide gaps, like a PDF table, so one reader
        # (schedule_import.py) handles both.
        rows = csv.reader(io.StringIO(text))
        text = "\n".join("    ".join(cell.strip() for cell in row) for row in rows)
    return text[:MAX_TEXT]


def pdf_text(data):
    """A PDF's text with its layout kept: columns stay apart, each table
    row stays on one line. Pages are separated by a form feed."""
    try:
        from pypdf import PdfReader
    except ImportError:  # setup.sh installs it; say what's missing instead of failing
        raise BadFile("PDFs need the pypdf package. Run ./scripts/setup.sh on the server.") \
            from None
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise BadFile("That PDF is locked with a password.")
        pages = []
        for page in reader.pages[:MAX_PAGES]:
            pages.append(page.extract_text(extraction_mode="layout") or "")
    except BadFile:
        raise
    except Exception:
        raise BadFile("That PDF couldn't be opened.") from None
    return "\f".join(pages)[:MAX_TEXT]


def note(file_id, name, text):
    """What a model sees in place of the file."""
    if not text.strip():
        return (f"[File attached: {name} (file {file_id}). No text could be read from it; "
                "it may be a scan. Ask them for a photo of it instead.]")
    return (f"[File attached: {name} (file {file_id}). For a game, practice or event "
            f"schedule, read it with read_schedule_file using file_id {file_id}.]")


def has_files(messages):
    return any(block.get("type") == "file"
               for message in messages if isinstance(message["content"], list)
               for block in message["content"])


def for_model(messages, store):
    """The conversation with each file pointer swapped for a line of text."""
    out = []
    for message in messages:
        content = message["content"]
        if not isinstance(content, list) or not any(b.get("type") == "file" for b in content):
            out.append(message)
            continue
        blocks = []
        for block in content:
            if block.get("type") != "file":
                blocks.append(block)
                continue
            found = store.get_file(block.get("file_id"))
            text = MISSING if not found else note(found["id"], found["name"], found["text"])
            blocks.append({"type": "text", "text": text})
        out.append({**message, "content": blocks})
    return out
