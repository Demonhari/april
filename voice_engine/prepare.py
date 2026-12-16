"""Build-time only. Pin inputs and bundle CPU models for fully local voice."""
from hashlib import sha256
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / ".april-build"
CACHE = BUILD / "voice-source"
MODELS = BUILD / "voice-models"
WAKE = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
VERSION = "whisper.cpp-1.8.3"
LIB = "libapril_whisper" + (".dylib" if sys.platform == "darwin" else ".so")


def digest(path):
    with path.open("rb") as stream:
        hasher = sha256()
        for data in iter(lambda: stream.read(1 << 20), b""):
            hasher.update(data)
        return hasher.hexdigest()


def asset(name, url, expected, *, directory=CACHE):
    path = directory / name
    if not path.exists() or digest(path) != expected:
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            file = Path(temp) / name
            subprocess.run(["curl", "--fail", "--location", "--proto", "=https", "--proto-redir", "=https",
                            "--retry", "2", "--max-time", "900", "--max-filesize", "670000000",
                            "--output", str(file), url], check=True)
            if digest(file) != expected:
                raise ValueError("Voice component failed verification: " + name)
            file.replace(path)
    return path


def compile_library(source):
    import cmake
    command = str(Path(cmake.CMAKE_BIN_DIR) / "cmake")
    stamp = CACHE / "build-id"
    signature = ":".join([platform.machine(), digest(source), digest(HERE/"CMakeLists.txt"), digest(HERE/"transcribe.cpp")])
    if stamp.exists() and (BUILD/LIB).is_file() and stamp.read_text() == signature + digest(BUILD/LIB):
        return
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        with tarfile.open(source) as archive:
            # The source digest is pinned. Ignore links and unrelated files.
            for item in archive:
                if item.isfile() and item.name.startswith(VERSION + "/") and ".." not in Path(item.name).parts:
                    archive.extract(item, tmp)
        subprocess.run([command, "-S", str(HERE), "-B", tmp, "-DCMAKE_BUILD_TYPE=Release",
                        "-DWHISPER_SOURCE=" + str(Path(tmp) / VERSION)], check=True)
        subprocess.run([command, "--build", tmp, "--target", "april_whisper", "-j", "4"], check=True)
        shutil.copyfile(Path(tmp) / VERSION / "LICENSE", MODELS / "whisper.cpp.LICENSE")
        (Path(tmp)/LIB).replace(BUILD/LIB)
    stamp.write_text(signature + digest(BUILD/LIB))


def prepare():
    CACHE.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(exist_ok=True)
    source = asset("whisper.tar.gz", "https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v1.8.3",
                   "870ba21409cdf66697dc4db15ebdb13bc67037d76c7cc63756c81471d8f1731a")
    compile_library(source)
    asset("ggml-base.bin", "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin",
          "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe", directory=MODELS)
    indic = "https://huggingface.co/Gowtham-Docglasses-AI/indic-conformer-600m-sherpa-onnx-int8/resolve/main/"
    for name, expected in (
        ("indicconformer-ml.int8.onnx", "5f4961492d8110ebf05b081fd1d8dc6980c8162661dd7a0f81ef416e990792cd"),
        ("indicconformer-tokens.txt", "d4130fcac3d8300b5c225070b01a23487087835465b6898ea5ebf7023e7e55b4"),
    ):
        asset(name, indic + name, expected, directory=MODELS)
    kws = asset("wake.tar.bz2", f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{WAKE}.tar.bz2",
                "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a")
    files = {name+".onnx": name+"-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
             for name in ("encoder", "decoder", "joiner")}
    with tarfile.open(kws) as archive:
        for name, member in {**files, "tokens.txt": "tokens.txt", "wake-model.md": "README.md"}.items():
            with archive.extractfile(WAKE + "/" + member) as stream:
                (MODELS / name).write_bytes(stream.read())
    # Encoded using the archive's bpe.model. No general-purpose alias dictionary.
    (MODELS / "keywords.txt").write_text("▁HE Y ▁A P RI L @APRIL\n", encoding="utf-8")
    for notice in HERE.glob("*.LICENSE"):
        shutil.copyfile(notice, MODELS / notice.name)


if __name__ == "__main__":
    prepare()
