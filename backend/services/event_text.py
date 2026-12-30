"""One line saying what a webhook event was. It is outside text, so it is short and starts with
one of EVENT_STARTS: chats skip such insights, so the model never takes them as the person's words."""

_FILE, _REMINDER, _DATA, _OTHER = EVENT_STARTS = (
    "New file uploaded: ", "Reminder triggered: ", "External data received: ", "Event received: ",
)


def _short(value, limit: int) -> str:
    return " ".join(str(value)[:limit * 2].split())[:limit]


def event_line(event_type: str, payload: dict) -> str:
    if event_type == "file.uploaded":
        return _FILE + _short(payload.get("filename", "unknown"), 200)
    if event_type == "reminder":
        return _REMINDER + _short(payload.get("message", ""), 500)
    if event_type == "external.data":
        return f"{_DATA}{_short(payload.get('source', 'unknown'), 100)} — {_short(payload, 200)}"
    return _OTHER + _short(event_type, 100)
