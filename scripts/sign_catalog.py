"""Sign an APRIL instruction catalog offline with a passphrase-protected Ed25519 key."""
import argparse
from getpass import getpass
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from catalog_signature import sign
from plugin_catalog_sources import decode_catalog,catalog_bytes,MAX_CATALOG_BYTES


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key",type=Path)
    parser.add_argument("catalog",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--generate",action="store_true")
    args=parser.parse_args()
    if args.key.resolve().is_relative_to(ROOT) or not sys.stdin.isatty():
        parser.error("Use a private terminal and a key outside the repository.")
    catalog=decode_catalog(args.catalog.read_bytes())
    password=getpass("Publisher key passphrase > ").encode()
    if args.generate:
        if len(password)<12 or password!=getpass("Repeat > ").encode():
            parser.error("Use matching passphrases of at least 12 characters.")
        key=Ed25519PrivateKey.generate()
        with args.key.open("xb") as output:
            os.fchmod(output.fileno(),0o600)
            output.write(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                         serialization.BestAvailableEncryption(password)))
    else:
        key=serialization.load_pem_private_key(args.key.read_bytes(),password)
        if not isinstance(key,Ed25519PrivateKey):
            parser.error("Use the original Ed25519 key.")
    signed,fingerprint=sign(key,catalog)
    raw=catalog_bytes(signed)
    if len(raw)>MAX_CATALOG_BYTES:
        parser.error("Publish a smaller catalog.")
    with args.destination.open("xb") as output:
        output.write(raw)
    print("Distribute this fingerprint independently:",fingerprint)


if __name__=="__main__":
    main()
