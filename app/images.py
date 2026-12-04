"""Photos in a chat: checking what comes in, and handing them to a model.

A photo arrives with a message as base64 (the web page and the app shrink
it first, to about 1600 px on the long side). It's checked, saved in the
store, and the message keeps only a pointer to it:

    {"type": "image", "image_id": 3}

When the conversation goes to a model, `for_model` swaps each pointer for
the photo itself (Anthropic's image block). A model that can't read photos
gets a line of text instead, so a chat that had a photo earlier can still
go to a cheaper text-only model later.
"""

import base64
import binascii

MAX_IMAGES = 4                  # per message
MAX_BYTES = 5 * 1024 * 1024     # per photo; the Claude API's own limit is 5 MB

# What each kind of file starts with, so a file can't claim to be a photo.
_SIGNATURES = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),   # and "WEBP" at byte 8, checked below
}

NOT_SEEN = ("(A photo was shared here. You can't see photos on this step: go by "
            "what was said about it.)")
MISSING = "(A photo was shared here, but it's no longer saved.)"


class BadImage(ValueError):
    """A photo the server won't take. The text is safe to show the user."""


def decode(images):
    """The photos sent with a message, as [(media_type, bytes)]. Raises
    BadImage with a reason the person can read."""
    if images is None:
        return []
    if not isinstance(images, list):
        raise BadImage("Photos must be sent as a list.")
    if len(images) > MAX_IMAGES:
        raise BadImage(f"Send up to {MAX_IMAGES} photos at a time.")
    out = []
    for image in images:
        if not isinstance(image, dict):
            raise BadImage("That photo didn't come through right. Try it again.")
        media_type = str(image.get("media_type", "")).lower()
        if media_type not in _SIGNATURES:
            raise BadImage("Photos have to be JPEG, PNG, WebP or GIF.")
        try:
            data = base64.b64decode(str(image.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise BadImage("That photo didn't come through right. Try it again.") from None
        if not data:
            raise BadImage("That photo was empty.")
        if len(data) > MAX_BYTES:
            raise BadImage("That photo is too big. Try a smaller one.")
        if not data.startswith(_SIGNATURES[media_type]) or (
                media_type == "image/webp" and data[8:12] != b"WEBP"):
            raise BadImage("That file isn't the kind of photo it says it is.")
        out.append((media_type, data))
    return out


def has_images(messages):
    """Whether any message in this list carries a photo."""
    return any(block.get("type") == "image"
               for message in messages if isinstance(message["content"], list)
               for block in message["content"])


def for_model(messages, store, sees_images):
    """The conversation as a model gets it: photo pointers swapped for the
    photos (or for a line of text, when the model can't read them)."""
    out = []
    for message in messages:
        content = message["content"]
        if not isinstance(content, list) or not any(b.get("type") == "image" for b in content):
            out.append(message)
            continue
        blocks = []
        for block in content:
            if block.get("type") != "image" or "image_id" not in block:
                blocks.append(block)
                continue
            image = store.get_image(block["image_id"])
            if not image:
                blocks.append({"type": "text", "text": MISSING})
            elif not sees_images:
                blocks.append({"type": "text", "text": NOT_SEEN})
            else:
                blocks.append({"type": "image", "source": {
                    "type": "base64", "media_type": image["media_type"],
                    "data": base64.b64encode(image["data"]).decode("ascii")}})
        out.append({**message, "content": blocks})
    return out
