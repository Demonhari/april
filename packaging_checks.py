"""Build-time crypto linkage checks and credential-free packaged smoke tests.

An Intel source build can link cryptography against Homebrew OpenSSL while
Python links another libssl.3 with the same bundle basename. Keep the installed
cryptography version and rebuild it with its own static OpenSSL instead of
replacing Python's libraries or selecting an older cryptography release.

The supported static-build procedure is documented at
https://cryptography.io/en/stable/installation/#building-cryptography-on-macos
"""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


class PackagingError(RuntimeError):
    pass


def cryptography_extension():
    distribution=metadata.distribution("cryptography")
    candidates=[distribution.locate_file(file) for file in distribution.files or ()
                if str(file).startswith("cryptography/hazmat/bindings/_rust.") and str(file).endswith(".so")]
    if len(candidates)!=1 or not Path(candidates[0]).is_file():
        raise PackagingError("The installed cryptography native extension could not be located. Reinstall the build dependencies.")
    return Path(candidates[0]).resolve()


def dynamic_openssl(extension):
    """Inspect native dependency paths without importing the crypto extension."""
    try:
        result=subprocess.run(["/usr/bin/otool","-L",str(extension)],capture_output=True,text=True,timeout=30,check=False)
    except (OSError,subprocess.SubprocessError):
        raise PackagingError("Cannot inspect cryptography linkage. Install the Xcode command-line tools before building APRIL.") from None
    if result.returncode or "compatibility version" not in result.stdout:
        raise PackagingError("otool could not inspect the cryptography native extension. No application was packaged.")
    dependencies=[]
    for line in result.stdout.splitlines():
        path=line.strip().split(" (",1)[0]
        if re.fullmatch(r"lib(?:ssl|crypto)(?:\.[A-Za-z0-9_-]+)*\.dylib",Path(path).name):
            dependencies.append(path)
    return sorted(set(dependencies))


def static_openssl_directory():
    """Use an explicit owner path or the current Homebrew OpenSSL 3 prefix."""
    selected=os.environ.get("OPENSSL_DIR")
    if not selected:
        brew=shutil.which("brew")
        if brew:
            try:
                result=subprocess.run([brew,"--prefix","openssl@3"],capture_output=True,text=True,timeout=30,check=False)
                if result.returncode==0:selected=result.stdout.strip()
            except (OSError,subprocess.SubprocessError):
                pass
    guidance=("A static OpenSSL build is required for this cryptography installation. "
              "Install the Xcode command-line tools, Rust and Homebrew openssl@3 "
              "(brew install openssl@3 rust), or set OPENSSL_DIR to an installed OpenSSL prefix "
              "containing include/openssl/ssl.h, lib/libssl.a and lib/libcrypto.a, then rebuild.")
    if not selected:
        raise PackagingError(guidance)
    prefix=Path(selected).expanduser().resolve()
    if not all((prefix/name).is_file() for name in ("include/openssl/ssl.h","lib/libssl.a","lib/libcrypto.a")):
        raise PackagingError(guidance)
    return prefix


def prepare_cryptography():
    """Repair dynamic source builds, including those retained in an old venv."""
    if sys.platform!="darwin":
        raise PackagingError("Native packaging linkage checks require macOS.")
    version=metadata.version("cryptography")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}",version):
        raise PackagingError("Use an installed stable cryptography release from APRIL's dependency requirements.")
    before=dynamic_openssl(cryptography_extension())
    if not before:
        return {"cryptography_version":version,"openssl_linkage":"static","rebuilt":False}
    prefix=static_openssl_directory()
    environment=dict(os.environ)
    # These alternate directory settings must not silently override the prefix
    # selected above. They are removed only from this build subprocess.
    for name in tuple(environment):
        if name in {"OPENSSL_LIB_DIR","OPENSSL_INCLUDE_DIR","OPENSSL_LIBS"} or re.fullmatch(
                r"[A-Z0-9_]+_OPENSSL_(?:DIR|LIB_DIR|INCLUDE_DIR|STATIC|LIBS)",name):
            environment.pop(name,None)
    environment.update(OPENSSL_DIR=str(prefix),OPENSSL_STATIC="1")
    print("Rebuilding cryptography "+version+" with static OpenSSL to avoid conflicting bundled libraries.",flush=True)
    try:
        result=subprocess.run([sys.executable,"-m","pip","install","--no-cache-dir","--force-reinstall",
            "--no-binary=cryptography","--no-deps","cryptography=="+version],env=environment,timeout=1200,check=False)
    except (OSError,subprocess.SubprocessError):
        raise PackagingError("The static cryptography build did not finish. Check Xcode, Rust and OPENSSL_DIR; no application was packaged.") from None
    if result.returncode:
        raise PackagingError("The static cryptography build failed. Check Xcode, Rust and OPENSSL_DIR; the cryptography version was not downgraded.")
    if metadata.version("cryptography")!=version or dynamic_openssl(cryptography_extension()):
        raise PackagingError("cryptography still has incompatible dynamic OpenSSL linkage after rebuilding. No application was packaged.")
    return {"cryptography_version":version,"openssl_linkage":"static","rebuilt":True}


def runtime_smoke():
    """Exercise Python TLS and application crypto in the same fresh process.

    No network, Keychain, user profile or durable files are accessed. The
    packaged entry point calls this only after the normal app imports succeed.
    """
    import hashlib
    import ssl
    import certifi
    import cryptography
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.backends.openssl.backend import backend
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    import jwt
    import websockets
    from websockets.asyncio.client import connect as websocket_connect
    if not callable(websocket_connect):
        raise PackagingError("The packaged real-time audio transport is unavailable.")

    # HTTPX uses certifi by default. Verify the same packaged CA source rather
    # than accidentally depending on the builder's external Python CA files.
    tls=ssl.create_default_context(cafile=certifi.where())
    if tls.verify_mode!=ssl.CERT_REQUIRED or not tls.check_hostname or not tls.get_ca_certs():
        raise PackagingError("The packaged Python TLS runtime has no usable default certificate trust or verification settings.")
    if len(ssl.RAND_bytes(16))!=16 or hashlib.sha256(b"APRIL packaging check").digest_size!=32:
        raise PackagingError("The packaged Python SSL/hash runtime failed its smoke check.")
    key=Scrypt(salt=b"april-build-only",length=32,n=1024,r=8,p=1).derive(b"not-a-user-secret")
    cipher=AESGCM(key);nonce=bytes(range(12));associated=b"APRIL build check";plain=b"authenticated package smoke"
    encrypted=cipher.encrypt(nonce,plain,associated)
    if cipher.decrypt(nonce,encrypted,associated)!=plain:
        raise PackagingError("The packaged authenticated encryption runtime failed its roundtrip.")
    try:
        cipher.decrypt(nonce,encrypted[:-1]+bytes([encrypted[-1]^1]),associated)
    except InvalidTag:
        pass
    else:
        raise PackagingError("The packaged authenticated encryption runtime accepted altered ciphertext.")
    signing_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    encoded=jwt.encode({"sub":"packaging-smoke","aud":"april-build"},signing_key,algorithm="RS256")
    decoded=jwt.decode(encoded,signing_key.public_key(),algorithms=["RS256"],audience="april-build")
    if decoded.get("sub")!="packaging-smoke":
        raise PackagingError("The packaged JWT signature runtime failed its smoke check.")
    return {"python_version":".".join(map(str,sys.version_info[:3])),"python_openssl":ssl.OPENSSL_VERSION,
            "cryptography_version":cryptography.__version__,"cryptography_openssl":backend.openssl_version_text(),
            "tls_default_trust":"passed","tls_ca_source":"certifi","aes_gcm":"passed","scrypt":"passed","jwt_rs256":"passed",
            "realtime_transport_version":websockets.__version__}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-cryptography",action="store_true")
    parser.add_argument("--runtime-smoke",action="store_true")
    args=parser.parse_args()
    if args.prepare_cryptography==args.runtime_smoke:
        parser.error("Choose exactly one packaging check.")
    try:
        result=prepare_cryptography() if args.prepare_cryptography else runtime_smoke()
    except PackagingError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":main()
