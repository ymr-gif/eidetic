from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message:         str          = Field(..., min_length=1, max_length=2000)
    conversation_id: str | None   = None
    model_override:  str | None   = None   # for this message only
    locked_model:    str | None   = Field(None, max_length=200)   # for a new chat: its model from the start
    temperature:     float | None = Field(None, ge=0.0, le=2.0)
    max_tokens:      int | None   = Field(None, ge=1, le=4096)
    top_p:           float | None = Field(None, ge=0.0, le=1.0)
    compare:         bool         = False
    image_b64:       str | None   = Field(None, max_length=2_097_152)
    image_mime_type: str | None   = None
    file_ids:        list[str]    = Field(default_factory=list)
    # Live model catalog: explicit model picks for compare mode
    # (max 4, each strict-resolved in api/chat/stream.py — 422 model_unavailable
    # on a bad id). None (default) keeps the original 3-role comparison.
    compare_models:  list[str] | None = None
