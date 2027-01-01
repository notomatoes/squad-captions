"""Fetch the exact sherpa-onnx assets used by Squad Captions."""
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "models"
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
ASR = "sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-punct-int8-2026-06-05"
ARCHIVE_HASH = "8a6fca056e1a342546edd78be4d50274e2c01898e7b8ae8fc336f6410319c399"
ASR_FILES = {
    "encoder.int8.onnx": "68633dced8b8891be5b9309496cd939bbeba9188f1c1774957196f11a491aa25",
    "decoder.onnx": "a1cbc9eac2d5e3fb6617a218c67ad6daaa7f4e0fd225f08b2c22ab0413c8c257",
    "joiner.int8.onnx": "aedb7fa697b2ab43f20499826fff7c997eea7d67db77be97769aeeeb726e63b3",
    "tokens.txt": "b818a60878b9aae978cbb8ad594acbd403d76d1af2e31ef4197c84e2dbdba27c",
}
MODELS = {
    "vad.onnx": (
        "asr-models/silero_vad.onnx",
        "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    ),
    "cam.onnx": (
        "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
        "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
    ),
}


def matches(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def download(asset, path, digest):
    print(f"Downloading {asset}", flush=True)
    with urlopen(f"{RELEASES}/{asset}", timeout=90) as response, path.open("wb") as output:
        shutil.copyfileobj(response, output)
    if not matches(path, digest):
        raise ValueError(f"SHA-256 mismatch for {asset}")


def install_asr(temp):
    destination = ROOT / "asr"
    destination.mkdir(exist_ok=True)
    if all(matches(destination / name, digest) for name, digest in ASR_FILES.items()):
        return
    archive = temp / "asr.tar.bz2"
    download(f"asr-models/{ASR}.tar.bz2", archive, ARCHIVE_HASH)
    with tarfile.open(archive, "r|bz2") as bundle:
        for member in bundle:
            name = Path(member.name).name
            if name not in ASR_FILES or member.name != f"{ASR}/{name}" or not member.isfile():
                continue
            with bundle.extractfile(member) as source, (temp / name).open("wb") as output:
                shutil.copyfileobj(source, output)
    for name, digest in ASR_FILES.items():
        if not matches(temp / name, digest):
            raise ValueError(f"Missing or invalid ASR file: {name}")
    for name in ASR_FILES:
        (temp / name).replace(destination / name)


def main():
    ROOT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as staging:
        temp = Path(staging)
        install_asr(temp)
        for name, (asset, digest) in MODELS.items():
            if not matches(ROOT / name, digest):
                download(asset, temp / name, digest)
                (temp / name).replace(ROOT / name)
    print("All models verified.")


if __name__ == "__main__":
    main()
