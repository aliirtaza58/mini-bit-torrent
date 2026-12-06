# Name: Imdad Ali
# Roll Number: 24P-0605
# Section: BCS-5B
"""Create and validate MiniTorrent manifests and rebuild verified files."""

import hashlib
import json
import re
import tempfile
from pathlib import Path

from minitorrent.protocol import MAX_DATA

DEFAULT_CHUNK_SIZE = 256 * 1024


def _check_chunk_size(size):
    if type(size) is not int or not 1 <= size <= MAX_DATA:
        raise ValueError(f"chunk_size must be between 1 and {MAX_DATA} bytes")


def validate_metadata(meta):
    """Check local and tracker-supplied metadata before using it."""
    if not isinstance(meta, dict):
        raise ValueError("expected a metadata object")
    name = meta.get("name")
    if (not isinstance(name, str) or name in ("", ".", "..")
            or any(c in name for c in "/\\:\0")):
        raise ValueError("expected a plain file name")
    size = meta.get("size")
    if type(size) is not int or size < 0:
        raise ValueError("invalid file size")
    step = meta.get("chunk_size")
    _check_chunk_size(step)
    count = (size + step - 1) // step
    if type(meta.get("num_chunks")) is not int or meta["num_chunks"] != count:
        raise ValueError("chunk count does not match file size")
    hashes = meta.get("hashes")
    if not isinstance(hashes, list) or len(hashes) != count:
        raise ValueError("expected one hash per chunk")
    for digest in hashes:
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{40}", digest):
            raise ValueError("invalid SHA-1 hash")
    tracker = meta.get("tracker")
    if (not isinstance(tracker, str) or not re.fullmatch(r"[^:\s]+:[0-9]{1,5}", tracker)
            or not 1 <= int(tracker.split(":")[1]) <= 65535):
        raise ValueError("expected tracker host:port")


def create_metadata(file_path, tracker, chunk_size=DEFAULT_CHUNK_SIZE):
    """Read one chunk at a time and save its hash in file order."""
    _check_chunk_size(chunk_size)
    path = Path(file_path)
    hashes = []
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            hashes.append(hashlib.sha1(chunk).hexdigest())
            size += len(chunk)
    meta = dict(name=path.name, size=size, chunk_size=chunk_size,
                num_chunks=len(hashes), hashes=hashes, tracker=tracker)
    validate_metadata(meta)
    destination = path.with_name(path.name + ".meta")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "manifest"
        temp.write_text(json.dumps(meta), encoding="utf-8")
        temp.replace(destination)
    return str(destination)


def load_metadata(meta_path):
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    validate_metadata(meta)
    return meta


def verify_chunk(meta, index, data):
    """Check the index, expected byte length and hash against a valid manifest."""
    if type(index) is not int or not 0 <= index < meta["num_chunks"]:
        return False
    step = meta["chunk_size"]
    expected = min(step, meta["size"] - index * step)
    return (isinstance(data, bytes) and len(data) == expected
            and hashlib.sha1(data).hexdigest() == meta["hashes"][index])


def reassemble_file(meta, chunks, out_dir):
    """Write indexed chunks in order. Publish only after every check passes."""
    validate_metadata(meta)
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / meta["name"]
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        temp = Path(folder) / "download"
        with temp.open("wb") as output:
            for index in range(meta["num_chunks"]):
                data = chunks.get(index)
                if not verify_chunk(meta, index, data):
                    raise ValueError(f"missing or corrupt chunk {index}")
                output.write(data)
        temp.replace(destination)
    return str(destination)
