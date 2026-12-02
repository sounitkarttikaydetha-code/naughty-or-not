"""Verify release asset SHA-256 calculation and SHA256.txt integrity."""

import hashlib
from pathlib import Path


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def test_sha256_computation_matches_sha256_txt_format(tmp_path: Path):
    f1 = tmp_path / "ClearanceCheck_Setup_test.exe"
    f2 = tmp_path / "ClearanceCheck_test_Portable.zip"
    f1.write_bytes(b"installer-bytes-sample-1")
    f2.write_bytes(b"portable-zip-bytes-sample-2")

    h1 = compute_sha256(f1)
    h2 = compute_sha256(f2)
    assert len(h1) == 64 and len(h2) == 64
    assert h1 != h2

    sha_file = tmp_path / "SHA256.txt"
    sha_file.write_text(f"{h1}  {f1.name}\n{h2}  {f2.name}\n", encoding="utf-8")

    for line in sha_file.read_text(encoding="utf-8").splitlines():
        expected_hash, fname = line.split()
        assert compute_sha256(tmp_path / fname) == expected_hash
