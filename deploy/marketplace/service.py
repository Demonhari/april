"""Standalone, opt-in public exchange of moderated instruction packages."""
from contextlib import closing
import hashlib
import hmac
from http import HTTPStatus
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
import unicodedata

from chat import ChatError
from plugin_catalog import discover
from plugin_catalog_sources import validate_catalog, catalog_bytes
from plugin_packages import _unique_object
from work_engine import _redact_text

ROOT = Path(__file__).resolve().parent
TITLE = "APRIL workflow marketplace"
BUNDLED = [{"category":r["category"], "manifest":r["manifest"]} for r in discover()["items"]]
ADMIN = {"/pending", "/approve", "/reject", "/withdraw", "/revision"}
ASSETS = {"/":("index.html","text/html"),"/ui.js":("ui.js","text/javascript"),"/ui.css":("ui.css","text/css")}
MAX_SIZE = 128 * 1024


def init(db, now):
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS submissions(
        id TEXT PRIMARY KEY, package TEXT NOT NULL UNIQUE, entry TEXT NOT NULL,
        digest TEXT NOT NULL, created INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS listings(
        package TEXT PRIMARY KEY, version TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
        entry TEXT, digest TEXT NOT NULL)""")
    db.execute("DELETE FROM submissions WHERE created<=?", (now-7*86400,))


def catalog(db):
    rows = db.execute("SELECT entry FROM listings WHERE entry IS NOT NULL ORDER BY package")
    entries = (json.loads(row[0]) for row in rows)
    return validate_catalog({"schema_version":1, "title":TITLE,
                             "packages":BUNDLED+[entry for entry in entries if allowed(entry["manifest"])]})


def version(text):
    return tuple(map(int,text.split(".")))


def allowed(manifest):
    approved = {url.strip() for url in os.environ.get("APRIL_CATALOG_MCP_ENDPOINTS", "").split(",") if url.strip()}
    return all(item["endpoint"] in approved for item in manifest["extensions"])


def submit(db, payload, revision, now):
    entry = validate_catalog({"schema_version":1,"title":TITLE,"packages":[payload]})["packages"][0]
    manifest = entry["manifest"]
    package = manifest["id"]
    if package.split(".")[0]=="april" or not allowed(manifest):
        raise ValueError()
    for field in ("name","instructions","description"):
        value = manifest[field]
        if _redact_text(value)!=value or any(unicodedata.bidirectional(c) in
                {"LRE","RLE","LRO","RLO","PDF","LRI","RLI","FSI","PDI"} for c in value):
            raise ValueError()
    existing = db.execute("SELECT version FROM listings WHERE package=?", (package,)).fetchone()
    if revision:
        if not existing or version(manifest["version"])<=version(existing[0]):
            return 409, {"error":"Revisions require an existing listing and a higher version."}
    elif existing:
        return 409, {"error":"That ID is reserved. Contact the curator about revisions."}
    if db.execute("SELECT 1 FROM submissions WHERE package=?", (package,)).fetchone():
        return 409, {"error":"That package ID is awaiting review."}
    if db.execute("SELECT count(*) FROM submissions").fetchone()[0]>=50:
        return 429, {"error":"Review queue is full."}
    ident = secrets.token_hex(16)
    raw = json.dumps(entry,ensure_ascii=True,sort_keys=True,separators=(",",":"))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    db.execute("INSERT INTO submissions VALUES(?,?,?,?,?)", (ident,package,raw,digest,now))
    return 201, {"id":ident,"digest":digest}


def review_rows(db, table):
    query = ("SELECT id,digest,entry FROM submissions ORDER BY created" if table=="submissions"
             else "SELECT id,digest,entry FROM listings WHERE entry IS NOT NULL ORDER BY package")
    return [{"id":row["id"],"digest":row["digest"],"entry":json.loads(row["entry"])}
            for row in db.execute(query)]


def execute(db, path, data, now):
    if path=="/healthz":
        return 200, {"ok":True}
    if path=="/catalog.json":
        return 200, catalog_bytes(catalog(db))
    if not isinstance(data,dict):
        raise ValueError()
    if path in {"/submit","/revision"}:
        return submit(db,data,path=="/revision",now)
    if path=="/pending" and not data:
        return 200, {"pending":review_rows(db,"submissions"),"published":review_rows(db,"listings")}
    if set(data)!={"id","digest"} or not all(isinstance(x,str) for x in data.values()):
        raise ValueError()
    args = data["id"], data["digest"]
    stale = (409, {"error":"This review has changed or expired. Reload the queue."})
    if path=="/withdraw":
        # Retain just the reserved ID and version so nobody can claim an old package.
        if not db.execute("UPDATE listings SET entry=NULL WHERE id=? AND digest=? AND entry IS NOT NULL",args).rowcount:
            return stale
        db.execute("DELETE FROM submissions WHERE package=(SELECT package FROM listings WHERE id=?)", (args[0],))
        return 200, {"withdrawn":True}
    if path not in {"/approve","/reject"}:
        raise ValueError()
    row = db.execute("SELECT * FROM submissions WHERE id=? AND digest=?",args).fetchone()
    if not row or hashlib.sha256(row["entry"].encode()).hexdigest()!=row["digest"]:
        return stale
    if path=="/approve":
        manifest = json.loads(row["entry"])["manifest"]
        if not allowed(manifest):
            raise ValueError()
        db.execute("INSERT OR REPLACE INTO listings VALUES(?,?,?,?,?)",
                   (row["package"],manifest["version"],row["id"],row["entry"],row["digest"]))
        # A listing that exceeds the native import budget must roll back with the review intact.
        catalog(db)
    db.execute("DELETE FROM submissions WHERE id=?", (row["id"],))
    return 200, {"approved":path=="/approve"}


def application(environ, start_response):
    path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]

    def send(code, value, mime="application/json"):
        raw = value if isinstance(value,bytes) else json.dumps(value).encode()
        start_response(f"{code} {HTTPStatus(code).phrase}", [
            ("Content-Type",mime+"; charset=utf-8"),("Content-Length",str(len(raw))),
            ("Cache-Control","no-store"), ("X-Content-Type-Options","nosniff"),
            ("Referrer-Policy","no-referrer"),("X-Frame-Options","DENY"),
            ("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; "
             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")])
        return [raw]

    if method=="GET" and path in ASSETS:
        name, mime = ASSETS[path]
        return send(200,(ROOT/name).read_bytes(),mime)
    if not (method=="GET" and path in {"/healthz","/catalog.json"} or
            method=="POST" and path in ADMIN|{"/submit"}):
        return send(404,{})
    key = os.getenv("APRIL_CATALOG_KEY","")
    storage = os.getenv("APRIL_CATALOG_DB","")
    if len(key)<32 or not os.path.isabs(storage):
        return send(503,{"error":"Configure the catalog key and persistent database."})
    if path in ADMIN and not hmac.compare_digest(
            environ.get("HTTP_AUTHORIZATION","").encode(),("Bearer "+key).encode()):
        return send(403,{"error":"Curator key required."})
    try:
        data = None
        if method=="POST":
            size = int(environ.get("CONTENT_LENGTH") or 0)
            if environ.get("CONTENT_TYPE")!="application/json" or not 0<size<=MAX_SIZE:
                raise ValueError()
            raw = environ["wsgi.input"].read(size)
            if len(raw)!=size:
                raise ValueError()
            data = json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_object,
                              parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        now = int(time.time())
        with closing(sqlite3.connect(storage,timeout=4)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            init(db,now)
            result = execute(db,path,data,now)
        return send(*result)
    except (ChatError,ValueError,RecursionError,OverflowError):
        if path=="/approve":
            return send(409,{"error":"Check the review and catalog limits of 50 packages and 512 KB."})
        return send(400,{"error":"Check the category, package format and content. Remove connections, secrets and reserved IDs."})
    except (sqlite3.Error,OSError):
        return send(503,{"error":"Catalog storage unavailable."})
