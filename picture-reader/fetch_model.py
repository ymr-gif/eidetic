"""Run while the image is built: fetch the two models at pinned revisions and
refuse anything whose checksum differs. The running reader has no internet.

SmolVLM-256M-Instruct says what a picture shows; PaddleOCR's English text
recogniser (as packaged by RapidOCR) reads words with their spaces. Apache 2.0."""
import hashlib
import sys
import urllib.request
from pathlib import Path

_VLM = "https://huggingface.co/HuggingFaceTB/SmolVLM-256M-Instruct/resolve/d039ab0d4b9311b617e8ffec1d06c8464364aeb3"
_OCR = "https://huggingface.co/SWHL/RapidOCR/resolve/1cfba2e90fc938db55889873735088de210cc173"
FILES = {
    f"{_VLM}/onnx/vision_encoder.onnx": "e27ad810eabfa7c881b409e1ca357e7a951541019add228ff73c72718fcf6218",
    f"{_VLM}/onnx/embed_tokens_int8.onnx": "4b919b829fe2bf225e42431230c56891116f0149e5170e36c99bcc0cfae0d2ef",
    f"{_VLM}/onnx/decoder_model_merged_int8.onnx": "306fad6cec3b5b7613600b74abf1e410fa50000fbc81292c0d083bd8d85b5fe2",
    f"{_VLM}/tokenizer.json": "5ece781dc8d2b2f3e2f289ca0ae50b17cfc27dd27bfe7971bb8241e0b964331a",
    f"{_OCR}/PP-OCRv3/en_PP-OCRv3_rec_infer.onnx": "ef7abd8bd3629ae57ea2c28b425c1bd258a871b93fd2fe7c433946ade9b5d9ea",
}


def main(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    for url, expected in FILES.items():
        name = url.rsplit("/", 1)[1]
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=300) as response, (folder / name).open("wb") as out:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected:
            sys.exit(f"checksum mismatch for {name}")
        print("fetched", name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
