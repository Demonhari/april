"""Resolve references against an in-memory repository. Only the preview sandbox receives this HTML."""
import base64
from html import escape
from html.parser import HTMLParser
import posixpath
import re
from urllib.parse import unquote, urlsplit

from chat import ChatError
from preview_assets import stylesheet, responsive
from interactive_preview import ProjectHTML, validate_html

TYPES = {"png":"image/png","jpg":"image/jpeg","jpeg":"image/jpeg","webp":"image/webp",
         "gif":"image/gif","svg":"image/svg+xml","woff":"font/woff","woff2":"font/woff2"}


class Bundle(HTMLParser):
    def __init__(self, files):
        super().__init__(convert_charrefs=False)
        self.files = files
        self.pieces = []
        self.size = self.assets = self.stylesheets = 0
        self.missing = set()
        self.modules = {}
        self.names = {}
        self.script = self.style = False

    def scan(self, source, parent="", depth=0):
        from preview_modules import rewrite
        def resolve(name):
            if not name.startswith(("./","../","/")):
                self.missing.add(name)
                return None
            return self.module(self.resolve(name,parent),depth+1)
        return rewrite(source,resolve,self.missing.add)

    def css(self, source, parent=""):
        return stylesheet(self,source,parent)

    def module(self, path, depth=0):
        if path in self.modules:
            return self.names[path]
        if not path.endswith((".mjs", ".js")) or path not in self.files:
            self.missing.add(path or "external module")
            return None
        if depth > 100 or len(self.modules) >= 500:
            raise ChatError("Module graph exceeds 500 scripts or 100 levels.")
        raw=self.file(path)
        self.names[path]="april-local-"+str(len(self.modules))
        self.modules[path]=b""
        rewritten=self.scan(raw.decode("utf-8-sig"),posixpath.dirname(path),depth)
        self.modules[path]=rewritten.encode()
        return self.names[path]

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
        raw=self.file(path)
        return "data:" + kind + ";base64," + base64.b64encode(raw).decode() if raw else ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.script = tag=="script" and (values.get("type") or "").lower() in ("","module","application/javascript","text/javascript")
        self.style = tag=="style"
        if values.get("style"):
            values["style"]=self.css(values["style"])
        if tag == "link" and values.get("rel") == "stylesheet" and values.get("href"):
            path = self.resolve(values["href"])
            css = self.file(path).decode()
            css = stylesheet(self,css,posixpath.dirname(path),(path,))
            media=values.get("media")
            self.add(("<style media=\""+escape(media,quote=True)+"\">" if media else "<style>") + re.sub("</style",r"<\\/style",css,flags=re.I) + "</style>")
        elif tag == "script" and values.get("src"):
            path = self.resolve(values["src"])
            if path.endswith((".ts", ".jsx", ".tsx")):
                raise ChatError("This project needs a build first. Choose npm run build and its output folder.")
            if (values.get("type") or "").lower() == "module":
                target=self.module(path)
                self.add('<script type="module">'+('import "' + target + '";' if target else ''))
                return
            js = self.file(path).decode()
            js = self.scan(js,posixpath.dirname(path))
            if "defer" in values or "async" in values:
                # External data URLs preserve the native parser's defer/async timing.
                data=base64.b64encode(js.encode()).decode()
                attrs=" ".join(k for k in ("defer","async","nomodule") if k in values)
                self.add('<script '+attrs+' src="data:text/javascript;base64,'+data+'">')
                return
            self.add("<script>"+re.sub("</script",r"<\\/script",js,flags=re.I))
        elif tag in ("img","source") and ("srcset" in values or tag=="img"):
            if values.get("srcset"):
                values["srcset"]=responsive(self,values["srcset"],values.get("sizes"))
            if values.get("src"):
                values["src"]=self.inline(values["src"])
            self.add("<"+tag+" "+" ".join(k+'="'+escape(v or "",quote=True)+'"' for k,v in values.items())+">")
        elif values.get("style"):
            self.add("<"+tag+" "+" ".join(k+'="'+escape(v or "",quote=True)+'"' for k,v in values.items())+">")
        else:
            self.add(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)

    def handle_endtag(self, tag):
        self.script = self.style = False
        self.add("</"+tag+">")

    def handle_data(self, data):
        if self.script:
            data = self.scan(data)
        elif self.style:
            data = self.css(data)
        self.add(data)

    def handle_entityref(self, name):
        self.add("&"+name+";")

    def handle_charref(self, name):
        self.add("&#"+name+";")


def bundle(files, handler=None, viewport="desktop"):
    if "index.html" not in files:
        raise ChatError("No index.html found. Check the project folder or choose a build.")
    try:
        page = Bundle(files)
        page.width={"phone":390,"tablet":768,"desktop":1100}.get(viewport,1100)
        page.feed(files["index.html"].decode("utf-8-sig"))
        page.close()
        return validate_html(ProjectHTML("".join(page.pieces), page.modules, handler, viewport)), len(page.missing)
    except (ValueError, UnicodeError, RecursionError, AssertionError):
        raise ChatError("Could not parse the static entry point and its local assets.") from None
