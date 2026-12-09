"""Fetch a pinned Windows x64 development runtime and check its npm integrity hash."""
import base64
import hashlib
import tarfile
from pathlib import Path
from urllib.request import urlretrieve

OUT = Path(__file__).resolve().parent / "output"
URL = "https://registry.npmjs.org/@embedded-postgres/windows-x64/-/windows-x64-17.6.0-beta.15.tgz"
SHA512 = "zzoF/J8NA6cePJPnWcWBti4IXt3347A9zD7ucSHx4ccuS5v/uhip4Cm1Oc+isI8TIjW/jtEL9pKsu6J1upoHSA=="


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    archive = OUT / "pg.tgz"
    if not archive.exists() or hashlib.sha512(archive.read_bytes()).digest() != base64.b64decode(SHA512):
        urlretrieve(URL, archive)
    if hashlib.sha512(archive.read_bytes()).digest() != base64.b64decode(SHA512):
        raise SystemExit("Unexpected PostgreSQL download checksum")
    with tarfile.open(archive) as bundle:
        bundle.extractall(OUT / "pg-verified", filter="data")
    print("Verified PostgreSQL runtime installed under output/pg-verified.")
