"""The work done in the reader's child process: open one picture with care, read
its words (RapidOCR), then say what it shows (SmolVLM-256M on onnxruntime).

Only serve() and the small helpers are imported by the server; the heavy
libraries are imported inside, so they live and die with the child."""
import io
import logging
import math
import os
from pathlib import Path

logger = logging.getLogger("picture-reader")

MODEL_DIR = Path(os.getenv("MODEL_DIR", "/models"))
THREADS = int(os.getenv("THREADS", "2"))
DESCRIBE = os.getenv("DESCRIBE", "1") != "0"

MAX_PIXELS = 30_000_000
MAX_SIDE = 2000           # longer pictures are scaled down before anything reads them
FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "BMP")
MIN_SCORE = 0.5           # below this the letters are mostly guesses
MAX_TEXT = 4000
MAX_WORDS_OUT = 60        # tokens of description
WORDY = 12                # with this many words read, the small model's guess only misleads
COLUMNS = 80              # words keep their place across the picture, in this many columns
VIEW = 512                # the description model's picture size
MIN_SIDE = 64             # thinner pictures get a white border before the words are read
MAX_RATIO = 4

_QUESTION = "Describe this image in one or two sentences."
# <fake_token_around_image><global-img> + 64 x <image> + <fake_token_around_image>
_IMAGE_TOKEN = 49190
_IMAGE_TOKENS = 64
_END_TOKEN = 49279        # <end_of_utterance>
_LAYERS, _KV_HEADS, _HEAD_DIM = 30, 3, 64


class TooBig(Exception):
    pass


def load_picture(data: bytes):
    """An upright RGB picture no larger than MAX_SIDE. The size is checked from
    the header, before any pixel is decoded."""
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        im = Image.open(io.BytesIO(data), formats=FORMATS)
    except Image.DecompressionBombError:
        raise TooBig
    if im.width * im.height > MAX_PIXELS:
        raise TooBig
    im.draft("RGB", (MAX_SIDE, MAX_SIDE))  # a cheaper decode for large JPEGs
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        white = Image.new("RGBA", im.size, "white")
        white.alpha_composite(im)
        im = white
    im = im.convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    return im


def in_reading_order(result, width: int = 0) -> str:
    """RapidOCR's boxes as lines: top to bottom, left to right. With the picture's
    width, each stays about where it stood across it, so a number above a chart's
    bar stays above that bar's name."""
    boxes = []
    for box, text, score in result or []:
        if float(score) < MIN_SCORE or not text.strip():
            continue
        ys = [p[1] for p in box]
        boxes.append(((min(ys) + max(ys)) / 2, max(ys) - min(ys), min(p[0] for p in box), text.strip()))
    lines: list[list] = []
    for middle, height, left, text in sorted(boxes):
        if lines and abs(middle - lines[-1][0]) <= height * 0.6:
            lines[-1][1].append((left, text))
        else:
            lines.append([middle, [(left, text)]])
    margin = min((left for _, _, left, _ in boxes), default=0)
    out = []
    for _, parts in lines:
        line = ""
        for left, text in sorted(parts):
            column = int((left - margin) / width * COLUMNS) if width else 0
            line += " " * max(column - len(line), 1 if line else 0) + text
        out.append(line)
    return "\n".join(out)[:MAX_TEXT]


def roomy(im):
    """The word finder scales a picture up until its short side is large. For a thin
    strip that is gigabytes, so it gets white around it first."""
    from PIL import Image

    width = max(im.width, MIN_SIDE, math.ceil(im.height / MAX_RATIO))
    height = max(im.height, MIN_SIDE, math.ceil(im.width / MAX_RATIO))
    if (width, height) == im.size:
        return im
    canvas = Image.new("RGB", (width, height), "white")
    canvas.paste(im, ((width - im.width) // 2, (height - im.height) // 2))
    return canvas


def nothing_on_it(im) -> bool:
    """One flat colour. Asked about such a picture the small model makes things up."""
    low, high = im.convert("L").getextrema()
    return high - low < 8


class Words:
    def __init__(self):
        import cv2
        from rapidocr_onnxruntime import RapidOCR

        cv2.setNumThreads(THREADS)
        self._ocr = RapidOCR(intra_op_num_threads=THREADS, inter_op_num_threads=1,
                             rec_model_path=str(MODEL_DIR / "en_PP-OCRv3_rec_infer.onnx"))

    def __call__(self, im) -> str:
        import numpy as np

        # It expects BGR. No upside-down check: it flipped lines that were upright.
        seen = roomy(im)
        result, _ = self._ocr(np.array(seen)[:, :, ::-1], use_cls=False)
        return in_reading_order(result, seen.width)


class Describer:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")

        def session(name):
            return ort.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"])

        self._vision = session("vision_encoder.onnx")
        self._embed = session("embed_tokens_int8.onnx")
        self._decoder = session("decoder_model_merged_int8.onnx")
        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))

    def _ids(self, text: str) -> list[int]:
        return self._tokenizer.encode(text, add_special_tokens=False).ids

    def __call__(self, im) -> str:
        import numpy as np
        from PIL import Image

        view = im.resize((VIEW, VIEW), Image.Resampling.LANCZOS)
        pixels = (np.asarray(view, dtype=np.float32) / 127.5 - 1.0).transpose(2, 0, 1)[None, None]
        seen = self._vision.run(["image_features"], {
            "pixel_values": pixels,
            "pixel_attention_mask": np.ones((1, 1, VIEW, VIEW), dtype=bool),
        })[0].reshape(-1, 576)

        prompt = (self._ids("<|im_start|>User:<fake_token_around_image><global-img>")
                  + [_IMAGE_TOKEN] * _IMAGE_TOKENS
                  + self._ids(f"<fake_token_around_image>{_QUESTION}<end_of_utterance>\nAssistant:"))
        ids = np.array([prompt], dtype=np.int64)
        embeds = self._embed.run(None, {"input_ids": ids})[0]
        embeds[ids == _IMAGE_TOKEN] = seen
        mask = np.ones_like(ids)
        positions = np.cumsum(mask, axis=-1) - 1
        past = {f"past_key_values.{layer}.{kind}": np.zeros((1, _KV_HEADS, 0, _HEAD_DIM), dtype=np.float32)
                for layer in range(_LAYERS) for kind in ("key", "value")}

        said: list[int] = []
        for _ in range(MAX_WORDS_OUT):
            logits, *present = self._decoder.run(None, {
                "inputs_embeds": embeds, "attention_mask": mask, "position_ids": positions, **past})
            token = int(logits[0, -1].argmax())
            if token == _END_TOKEN:
                break
            said.append(token)
            if len(said) >= 12 and said[-6:] == said[-12:-6]:  # it started going round in circles
                said = said[:-6]
                break
            past = dict(zip(past, present))
            embeds = self._embed.run(None, {"input_ids": np.array([[token]], dtype=np.int64)})[0]
            mask = np.concatenate([mask, np.ones((1, 1), dtype=np.int64)], axis=1)
            positions = positions[:, -1:] + 1
        return whole_sentences(self._tokenizer.decode(said, skip_special_tokens=True))


def whole_sentences(text: str) -> str:
    """Cut a description that ran out of room back to its last full sentence."""
    text = text.strip()
    if not text or text[-1] in ".!?":
        return text
    end = max(text.rfind(mark) for mark in ".!?")
    return text[: end + 1] if end > 0 else text


def serve(conn):
    """The child's loop: one picture in, its words and description out."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        Path("/proc/self/oom_score_adj").write_text("500")  # out of memory: end this, not the server
    except OSError:
        pass
    words = describer = None
    while True:
        try:
            data = conn.recv_bytes()
        except (EOFError, OSError):
            return
        try:
            im = load_picture(data)
            del data
        except TooBig:
            conn.send(("error", "too_big"))
            continue
        except Exception:
            conn.send(("error", "unreadable"))
            continue
        if nothing_on_it(im):
            conn.send(("done", None))
            continue
        try:
            words = words or Words()
            text = words(im)
            conn.send(("text", text))
        except Exception:
            logger.exception("reading the words failed")
            conn.send(("error", "failed"))
            continue
        if DESCRIBE and len(text.split()) < WORDY:
            try:
                describer = describer or Describer(MODEL_DIR)
                conn.send(("description", describer(im)))
            except Exception:
                logger.exception("describing failed")
        conn.send(("done", None))
