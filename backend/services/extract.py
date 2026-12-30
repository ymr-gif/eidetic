"""Reads a Word, Excel or PDF file in its own process, so it can be stopped:
python -m services.extract <path> <mime type> <seconds>, text on stdout as UTF-8."""
import asyncio
import os
import sys
from pathlib import Path

import config

# Memory one reader may take: well under the container's, so the reader ends and not the API.
# Reading text out of pictures loads a large model.
_MAX_MEMORY = int(os.getenv("EXTRACT_MAX_MB") or (2048 if config.IMAGE_OCR_ENABLED else 400)) * 1024 * 1024
_TOO_BIG    = "This file is too big to read here. You can still download it."
_TOO_LONG   = "This file takes too long to read here. You can still download it."

# Heavy work: two at a time in each program that uses this.
running = asyncio.Semaphore(2)


class CannotRead(Exception):
    """A file can't be read now. The text is plain enough for the page."""


async def run_extract(path: str, mime: str | None, seconds: float) -> str:
    """Text of the file. The caller holds a place in `running`.

    The reader is stopped when it takes too long or nobody waits for it any more, and
    this returns only after it has really ended."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "services.extract", path, mime or "", str(int(seconds) + 1),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        cwd=Path(__file__).resolve().parent.parent,
    )
    try:
        async with asyncio.timeout(seconds):
            out, _ = await proc.communicate()
    except TimeoutError:
        raise CannotRead(_TOO_LONG) from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await asyncio.shield(proc.wait())
    if proc.returncode != 0:
        raise CannotRead(_TOO_BIG)
    return out.decode("utf-8", errors="replace")


def _main() -> None:
    import resource
    path, mime, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3])
    try:  # if memory runs out all the same, this program goes first
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    resource.setrlimit(resource.RLIMIT_DATA, (_MAX_MEMORY, _MAX_MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    from services.processor import extract_text
    text = extract_text(path, mime)
    # The Word reader calls running out of memory an "unknown error" and gives no text.
    if not text and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024 > _MAX_MEMORY / 2:
        sys.exit(1)
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))


if __name__ == "__main__":
    _main()
