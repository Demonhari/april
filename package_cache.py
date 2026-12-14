"""Account-partitioned cache of public, pinned tarballs. Never cache project trees."""
import base64
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from contextlib import closing

MAX_BYTES = 384 * 1024 * 1024


class PackageCache:
    def __init__(self, folder, owner):
        folder=Path(folder)
        if not folder.is_absolute() or not owner:
            raise ValueError("Invalid cache location or account.")
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        info=folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
            raise ValueError("Use a private dependency cache directory.")
        self.path=folder/"packages.sqlite3"
        if self.path.is_symlink():
            raise ValueError("Invalid cache database.")
        self.scope=hashlib.sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS packages(
                owner TEXT, integrity TEXT, touched REAL, raw BLOB NOT NULL,
                PRIMARY KEY(owner,integrity))""")

    def get(self, integrity):
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                row=db.execute("SELECT raw FROM packages WHERE owner=? AND integrity=? AND length(raw)<=30000000",
                               (self.scope,integrity)).fetchone()
                if row and isinstance(row[0],bytes) and matches(integrity,row[0]):
                    db.execute("UPDATE packages SET touched=? WHERE owner=? AND integrity=?",
                               (time.time(),self.scope,integrity))
                    return row[0]
        except sqlite3.Error:
            pass
        return None

    def put(self, integrity, raw):
        if len(raw)>30_000_000 or not matches(integrity,raw):
            return
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("INSERT OR REPLACE INTO packages VALUES(?,?,?,?)",
                           (self.scope,integrity,time.time(),raw))
                db.execute("""DELETE FROM packages WHERE rowid IN
                    (SELECT id FROM (SELECT rowid id,sum(length(raw)) OVER
                    (ORDER BY touched DESC,rowid DESC) used FROM packages) WHERE used>?)""",(MAX_BYTES,))
        except sqlite3.Error:
            pass  # Cache failure cannot turn a successful verified build into a failure.


def matches(integrity,raw):
    return "sha512-"+base64.b64encode(hashlib.sha512(raw).digest()).decode()==integrity


def for_account(owner):
    path=os.environ.get("APRIL_DEPENDENCY_CACHE")
    if path is None and sys.platform=="darwin":
        path=str(Path.home()/"Library/Caches/APRIL/verified-npm")
    if path:
        try:
            return PackageCache(path,owner)
        except (OSError,ValueError,sqlite3.Error):
            pass
    return None
