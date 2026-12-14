"""Offline CSS and picture resources. Keep browser media and density selection."""
import posixpath
import re

from chat import ChatError

# Match the import before any url() inside it. Skip comments and quoted text.
_TOKEN=re.compile(r"""(?P<comment>/\*.*?(?:\*/|$))|(?P<quote>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|"""
    r"""@import\s+(?:url\(\s*)?["']?(?P<file>[^'"\s);]+)["']?\s*\)?(?P<conditions>[^;{}]*);"""
    r"""|url\(\s*["']?(?P<url>[^'")]+)["']?\s*\)""",re.S|re.I)


def stylesheet(page,source,parent="",chain=()):
    if len(chain)>24:
        raise ChatError("Too many nested stylesheets. Choose a compiled build.")
    def replace(match):
        if match["url"] is not None:
            return 'url("'+page.inline(match["url"].strip(),parent)+'")'
        if match["file"] is None:
            return match[0]
        path=page.resolve(match["file"],parent)
        if path in chain:
            page.missing.add("Circular import "+path)
            return ""
        page.stylesheets+=1
        if page.stylesheets>512:
            raise ChatError("Too many imported stylesheets.")
        css=stylesheet(page,page.file(path).decode("utf-8-sig"),posixpath.dirname(path),chain+(path,))
        condition=match["conditions"].strip()
        # Conditional imports preserve CSS layer, supports and media order.
        wrappers=[]
        for key in ("layer","supports"):
            rule=re.match(key+r"\b(?:\(([^;{}]*)\))?(?:\s+|$)",condition,re.I)
            if rule:
                value=rule[1] or ""
                wrappers.append("@"+key+" "+("("+value+")" if key=="supports" else value))
                condition=condition[rule.end():]
        if condition:
            wrappers.append("@media "+condition)
        for wrapper in reversed(wrappers):
            css=wrapper+"{"+css+"}"
        return css
    return _TOKEN.sub(replace,source)


def responsive(page,source,sizes):
    candidates=[]
    widths=[]
    # Commas inside a data URL are part of the URL. A trailing comma
    # terminates a descriptorless candidate.
    offset=0
    while offset<len(source):
        match=re.compile(r"[\s,]*([^\s,]\S*)").match(source,offset)
        if not match:
            break
        name=match[1]
        offset=match.end()
        descriptor=""
        if name.endswith(","):
            name=name.rstrip(",")
        else:
            end=source.find(",",offset)
            end=len(source) if end<0 else end
            descriptor=source[offset:end].strip()
            offset=end+1
        if descriptor and not re.fullmatch(r"(?:[1-9]\d*w|(?:\d+(?:\.\d+)?|\.\d+)x)",descriptor):
            page.missing.add("Invalid image descriptor "+descriptor)
            continue
        value=page.inline(name)
        if value:
            if descriptor.endswith("w"):
                widths.append(int(descriptor[:-1]))
            candidates.append(value+(" "+descriptor if descriptor else ""))
        if len(candidates)>128:
            raise ChatError("Too many responsive image candidates.")
    # Every data URI looks cached to Chromium. It otherwise picks the
    # largest cached alternative even when the viewport is narrow.
    size=re.fullmatch(r"(\d{1,5})(px|vw)",(sizes or "100vw").strip())
    if widths and size and len(widths)==len(candidates):
        target=int(size[1])*(page.width/100 if size[2]=="vw" else 1)
        selected=min((w for w in widths if w>=target),default=max(widths))
        return candidates[widths.index(selected)]
    return ", ".join(candidates)
