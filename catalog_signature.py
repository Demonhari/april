"""Signed catalogs bind normalized instruction manifests to an independent key pin."""
import base64
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from chat import ChatError
from plugin_catalog_sources import catalog_bytes,validate_catalog
from plugin_packages import _unique_object

CONTEXT=b"APRIL catalog v1\0"


def sign(private,catalog):
    data=validate_catalog(catalog)
    public=private.public_key().public_bytes_raw()
    result={"catalog":data,"key":public.hex(),
            "signature":base64.b64encode(private.sign(CONTEXT+catalog_bytes(data))).decode()}
    return result,hashlib.sha256(public).hexdigest()


def verify(raw,pin):
    try:
        if not isinstance(pin,str) or not re.fullmatch("[a-f0-9]{64}",pin):
            raise ValueError()
        envelope=json.loads(raw,object_pairs_hook=_unique_object)
        if set(envelope)!={"catalog","key","signature"}:
            raise ValueError()
        public=bytes.fromhex(envelope["key"])
        if hashlib.sha256(public).hexdigest()!=pin:
            raise ValueError()
        catalog=validate_catalog(envelope["catalog"])
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(envelope["signature"],validate=True),
                                                       CONTEXT+catalog_bytes(catalog))
        return catalog
    except (KeyError,ValueError,TypeError,RecursionError,InvalidSignature):
        raise ChatError("Catalog signature or publisher fingerprint did not match. No package loaded.") from None
