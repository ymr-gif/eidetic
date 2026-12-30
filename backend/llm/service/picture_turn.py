"""A chat turn with a picture: NVIDIA's model that sees gets one quick try, else the picture
is read on this server and the normal chat model answers from the words."""
import base64
import binascii

from llm import pictures
from llm.service import kept_pictures
from llm.service.chain import PICTURE_FAILED


async def picture_turn(turn, args: tuple, kw: dict):
    if pictures.nvidia_worth_asking():
        refused: list[int] = []
        async for ev in turn(*args, **kw, nvidia_refused=refused):
            if ev.get("code") == "all_models_failed":
                break
            if ev["type"] == "done":
                pictures.nvidia_answered()
            yield ev
        else:
            return
        pictures.nvidia_refused(refused, kw.get("user_id"))

    yield {"type": "status", "stage": "ocr", "detail": "Reading the picture on Eidetic's own computer", "level": "info"}
    try:
        data = base64.b64decode(kw["image_b64"], validate=True)
    except (binascii.Error, ValueError):
        yield {"type": "error", "message": pictures.SAYS["unreadable"]}
        return
    status, found = await pictures.read(
        data, kw.get("user_id"), await pictures.is_guest(kw.get("db"), kw.get("user_id")))
    if status != "ok":
        yield {"type": "error", "message": pictures.SAYS.get(status, PICTURE_FAILED)}
        return

    picture = pictures.block(found)
    if picture is None:
        yield {"type": "token", "content": pictures.NOTHING}
        yield {"type": "done", "model": "picture-reader", "cache_hit": False, "fallback_used": False,
               "web_searched": False, "url_fetched": False}
        return

    # For the caller to keep with the message, so later questions can be answered from it.
    yield {"type": "picture_text", "text": kept_pictures.keep(pictures.words_of(found))}

    # The note is part of the answer, so it is still there when the chat is opened again.
    noted = False
    async for ev in turn(*args, **kw, picture_text=picture):
        if ev["type"] == "preamble_discard":
            noted = False
        elif ev["type"] == "token" and not noted:
            yield {"type": "token", "content": pictures.NOTE + "\n\n"}
            noted = True
        yield ev
