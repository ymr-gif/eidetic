# Configuration

See `.env.example` for all variables. Commonly changed:

| Variable | Default | Description |
|---|---|---|
| `NVIDIA_API_KEY` | — | NIM API key (required) |
| `JWT_SECRET_KEY` | — | JWT signing secret (required) |
| `DATABASE_URL` | — | PostgreSQL via pgBouncer |
| `REDIS_URL` | — | Redis connection string |
| `NEO4J_URI` | — | Bolt URI; omit to disable graph memory |
| `REQUIRE_INVITE` | `false` | Gate registration behind invite tokens |
| `REQUEST_TIMEOUT` | `30` | NIM request timeout (seconds) |
| `MAX_CONCURRENT_REQUESTS` | `10` | Max parallel NIM requests (cap 50) |
| `MODEL_LLAMA` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | Override general model |
| `MODEL_CODER` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | Override coder model |
| `MODEL_REASONING` | `nvidia/nemotron-3-super-120b-a12b` | Override reasoning model |
| `MODEL_EMBEDDING` | `nvidia/nemotron-3-embed-1b` | Changing this triggers a full re-embed (now 2048d) |
| `EMBEDDING_AT_ONCE` / `EMBEDDING_TIMEOUT` | `4` / `15` | Pieces of a file sent to the search model together, and seconds to wait for one. Use `1` / `60` for a model on a computer without a graphics card |
| `CATALOG_CHECK_DAY` / `CATALOG_CHECK_HOUR` / `CATALOG_CHECK_TZ` | `sun` / `4` / `Asia/Manila` | When all models are checked, once a week |
| `CATALOG_SMALL_CHECK_HOURS` | `6` | Hours between checks of only the models in use; `0` turns it off |
| `AUTO_USE_CHECKED_MODELS` | `true` | Auto skips models that did not answer their last check and has other checked ones as backup |
| `BACKUP_SCHEDULE` | `0 2 * * *` | Cron for automated DB backup |
| `LLM_BACKEND` | `nim` | `nim` \| `homeserver` — flip to local llama.cpp stack |
| `INTEGRATION_SECRET` | — | Fernet key (44-char base64url) for connector credentials; OAuth endpoints 503 without it |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | — | Shared Google OAuth app (Drive + Calendar + Gmail) |
| `NOTION_CLIENT_ID` / `NOTION_CLIENT_SECRET` | — | Notion OAuth app |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | — | GitHub OAuth app |
| `IMAGE_OCR_ENABLED` | `false` | CPU PaddleOCR for scanned PDFs, and for pictures when the picture reader is off |
| `PICTURE_READER_URL` | `http://picture-reader:8100` | Local picture reader; empty turns it off |
| `LOGIN_MAX_FAILURES` / `LOGIN_FAILURE_WINDOW_SEC` | `0` / `900` | Wrong passwords allowed per caller and name in the window; `0` = no pause |
| `VOICE_ENABLED` | `false` | Enable `POST /api/transcribe` voice input |

## Models

NVIDIA retires and adds models on its hosted endpoint within days, so treat the table below as a
snapshot (2026-09-25), not a guarantee. The live answer is the model catalog: once a week
every listed chat model is asked for an answer, and the ones in use every six hours. A model that answered
is shown to everyone signed in (`GET /api/models`) unless an admin hid it (`ADMIN -> MODELS` in the UI, or
`PATCH /api/admin/models/{id}`). A check missed while the computer was off is made up at the next start.

| Role | Model | Env var |
|---|---|---|
| General | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | `MODEL_LLAMA` |
| Coder | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | `MODEL_CODER` |
| Reasoning | `nvidia/nemotron-3-super-120b-a12b` | `MODEL_REASONING` |
| Embedding | `nvidia/nemotron-3-embed-1b` (2048d) | `MODEL_EMBEDDING` |

Model selection priority: `per-request override > conversation lock > keyword router`. A chosen model that
isn't answering is kept as the choice; the keyword router picks another one for that message and the chat says so.

> Setting `LLM_BACKEND=homeserver` (live-toggleable via `/admin/env`) repoints inference to a local OpenAI-compatible endpoint, collapses to a single Mixtral model, sizes context to 32k, swaps the embedder to `bge-large-en-v1.5` (1024-d, no re-embed), and drops the NIM-key requirement.
