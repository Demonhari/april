"""Lex JS before resolving local imports. No JavaScript runs during bundling."""
from collections import deque
from itertools import chain

from pygments.lexers.javascript import JavascriptLexer
from pygments.token import Comment, Keyword, Name, String

from chat import ChatError


def _literal(token):
    _, kind, text = token
    if kind in (String.Single, String.Double) and len(text)<=1026 and "\\" not in text:
        return text[1:-1]
    return None


def rewrite(source, resolve, unavailable):
    # Keep relative offsets and untouched text (including strings, regexes,
    # templates and comments) byte-for-byte. Resolve a variable only when its
    # value at the call site actually matches a known literal.
    tokens = ((i,k,s) for i,k,s in JavascriptLexer().get_tokens_unprocessed(source)
              if k not in Comment and not s.isspace())
    window = deque(maxlen=6)
    constants = {}
    pieces = []
    previous = ""
    cursor = 0
    for item in chain(tokens, [(len(source),None,"")]*5):
        window.append(item)
        if len(window)<6:
            continue
        first,a,b,c,d,e = window
        prev, previous = previous, first[2]
        if first[1] not in Keyword or prev in (".","?."):
            continue
        if first[2]=="const" and a[1] in Name and b[2]=="=" and _literal(c) is not None:
            if len(constants)<2048:
                constants[a[2]] = c
            continue
        if first[2] not in ("from","import"):
            continue
        dynamic = first[2]=="import" and a[2]=="("
        token = b if dynamic else a
        literal = _literal(token)
        variable = False
        if dynamic:
            if b[2]=="`" and d[2]=="`" and c[1] in String.Backtick and e[2] in (")",","):
                token=(b[0],String.Double,"`"+c[2]+"`")
                literal=_literal(token)
            elif c[2] not in (")",","):
                literal=None
            elif b[1] in Name and b[2] in constants:
                variable=True
                literal=_literal(constants[b[2]])
            if literal is None:
                unavailable("computed import at "+str(first[0]))
                continue
        elif literal is None:
            continue
        target=resolve(literal)
        if target:
            start,_,text=token
            if variable:
                replacement="("+text+"==="+constants[text][2]+"?'"+target+"':"+text+")"
            else:
                replacement=text[0]+target+text[-1]
            pieces.extend((source[cursor:start],replacement))
            cursor=start+len(text)
            if len(pieces)>20000:
                raise ChatError("Too many imports in a single file. Choose a bundled build.")
    pieces.append(source[cursor:])
    return "".join(pieces)
