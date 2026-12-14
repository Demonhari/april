"""Resolve references against an in-memory repository. Only the preview sandbox receives this HTML."""
import base64
from html import escape
from html.parser import HTMLParser
import posixpath
import re
from urllib.parse import unquote, urlsplit

from chat import ChatError
from interactive_preview import ProjectHTML, validate_html

TYPES = {"png":"image/png","jpg":"image/jpeg","jpeg":"image/jpeg","webp":"image/webp",
         "gif":"image/gif","svg":"image/svg+xml","woff":"font/woff","woff2":"font/woff2"}


class Bundle(HTMLParser):
    def __init__(self, files):
        super().__init__(convert_charrefs=False)
        self.files = files
        self.pieces = []
        self.size = self.assets = 0
        self.missing = set()

    def add(self, data):
        self.size += len(data)
        if self.size > 6_000_000:
            raise ChatError("The inlined preview exceeds 6 MB.")
        self.pieces.append(data)

    def resolve(self, name, parent=""):
        url = urlsplit(name)
        if url.netloc or url.scheme or not url.path:
            return ""
        return posixpath.normpath(posixpath.join(parent, unquote(url.path))).lstrip("/")

    def file(self, path):
        if path not in self.files:
            self.missing.add(path or "external resource")
            return b""
        raw = self.files[path]
        self.assets += len(raw)
        if self.assets > 6_000_000:
            raise ChatError("The page references more than 6 MB of local assets.")
        return raw

    def inline(self, name, parent=""):
        if name.startswith(("data:", "#")):
            return name
        path = self.resolve(name, parent)
        kind = TYPES.get(path.split(".")[-1].lower())
        if not kind:
            self.missing.add(path or "external resource")
            return ""
        return "data:" + kind + ";base64," + base64.b64encode(self.file(path)).decode()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "stylesheet" and values.get("href"):
            path = self.resolve(values["href"])
            css = self.file(path).decode()
            css = re.sub(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""",
                         lambda m:'url("' + self.inline(m[1],posixpath.dirname(path)) + '")',css)
            self.add("<style>" + re.sub("</style",r"<\\/style",css,flags=re.I) + "</style>")
        elif tag == "script" and values.get("src"):
            path = self.resolve(values["src"])
            if path.endswith((".ts", ".jsx", ".tsx")):
                raise ChatError("This project needs a build first. Choose npm run build and its output folder.")
            js = self.file(path).decode()
            attr = ' type="module"' if values.get("type") == "module" else ""
            self.add("<script"+attr+">"+re.sub("</script",r"<\\/script",js,flags=re.I))
        elif tag == "img" and values.get("src"):
            values.pop("srcset", None)
            values["src"] = self.inline(values["src"])
            self.add("<img "+" ".join(k+'="'+escape(v or "", quote=True)+'"' for k,v in values.items())+">")
        else:
            self.add(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)

    def handle_endtag(self, tag):
        self.add("</"+tag+">")

    def handle_data(self, data):
        self.add(data)

    def handle_entityref(self, name):
        self.add("&"+name+";")

    def handle_charref(self, name):
        self.add("&#"+name+";")


def bundle(files):
    if "index.html" not in files:
        raise ChatError("No index.html found. Check the project folder or choose a build.")
    try:
        page = Bundle(files)
        page.feed(files["index.html"].decode("utf-8-sig"))
        page.close()
        return validate_html(ProjectHTML("".join(page.pieces))), len(page.missing)
    except (ValueError, UnicodeError, RecursionError, AssertionError):
        raise ChatError("Could not parse the static entry point and its local assets.") from None
