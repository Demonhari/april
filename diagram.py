"""Bounded Mermaid data parsing and static SVG; never runs supplied HTML or JS."""
import math
import re
from html import escape

MAX_SOURCE, MAX_NODES, MAX_EDGES = 24000, 48, 96
IDENT = r"[A-Za-z_][A-Za-z0-9_]{0,39}"
_NODE = re.compile(r"("+IDENT+r")(?:\[\[([^\]\r\n]*)\]\]|\(\(([^)\r\n]*)\)\)|\(\[([^\]\r\n]*)\]\)|\[([^\]\r\n]*)\]|\{([^}\r\n]*)\}|\(([^)\r\n]*)\))?")
_FORBIDDEN = re.compile(r"^(?:click|style|classDef|linkStyle|callback|init|config|accDescr)\b|^%%\{|^---$", re.I)


def label(value):
    value=value.strip()
    if len(value)>=2 and value[0]==value[-1] and value[0] in "\"'":value=value[1:-1]
    if len(value)>400 or any(ord(c)<32 for c in value):raise ValueError("Unbounded label")
    return value


def text(x,y,value,*,anchor="middle",size=13):
    return f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="currentColor" font-size="{size}">{escape(str(value))}</text>'


def wrapped(value,width=25,lines=3):
    rows,current=[],""
    for word in str(value).split():
        while len(word)>width:
            if current:rows.append(current);current=""
            rows.append(word[:width]);word=word[width:]
        if current and len(current)+len(word)+1>width:rows.append(current);current=""
        current=(current+" "+word).strip()
    if current:rows.append(current)
    if len(rows)>lines:rows=rows[:lines];rows[-1]=rows[-1][:width-1]+"…"
    return rows or [""]


def svg_document(title,width,height,parts,summary=""):
    return ('<figure class="diagram-scroll"><svg class="flow-diagram" xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width:.2f} {height:.2f}" role="img" aria-label="'+escape(title,quote=True)+'"><title>'+escape(title)+
        '</title><desc>'+escape(summary or title)+'</desc>'+''.join(parts)+'</svg>'+
        ('<figcaption class="caption">'+escape(summary)+'</figcaption>' if summary else '')+'</figure>')


def _node(source,position=0):
    match=_NODE.match(source,position)
    if not match:raise ValueError("Invalid node")
    shapes=("subroutine","circle","rounded","rectangle","diamond","rounded")
    values=match.groups()[1:]
    shape=next((shapes[i] for i,v in enumerate(values) if v is not None),"rectangle")
    value=next((v for v in values if v is not None),match[1])
    return match[1],{"label":label(value),"shape":shape,"explicit":any(v is not None for v in values)},match.end()


def _put(nodes,ident,spec):
    if ident not in nodes or spec.get("explicit"):nodes[ident]=spec
    if len(nodes)>MAX_NODES:raise ValueError("Too many nodes")


def _flow(lines):
    direction=lines[0].split()[1].upper()
    nodes,edges,groups,stack={},[],[],[]
    for line in lines[1:]:
        if line.startswith("subgraph "):
            if len(stack)>=3 or len(groups)>=10:raise ValueError("Too many subgraphs")
            value=line[9:].strip();match=re.fullmatch(r"("+IDENT+r")\s*\[(.*)\]",value)
            group={"label":label(match[2] if match else value),"nodes":set()}
            groups.append(group);stack.append(group);continue
        if line=="end":
            if not stack:raise ValueError("Unmatched end")
            stack.pop();continue
        if line.startswith("direction "):
            if stack or line.split()[1].upper() not in {"TD","TB","BT","LR","RL"}:raise ValueError("Unsupported group direction")
            direction=line.split()[1].upper();continue
        line=line.rstrip(";").strip();a,spec,position=_node(line);_put(nodes,a,spec)
        for group in stack:group["nodes"].add(a)
        while line[position:].strip():
            remaining=line[position:].lstrip();edge_label=""
            named=re.match(r"--\s+(.{1,160}?)\s+-->",remaining)
            if named:operator="-->";edge_label=label(named[1]);remaining=remaining[named.end():].lstrip()
            else:
                arrow=re.match(r"(<-->|-->|---|==>|-\.->|--o|--x)",remaining)
                if not arrow:raise ValueError("Unsupported edge")
                operator=arrow[1];remaining=remaining[arrow.end():].lstrip()
                if remaining.startswith("|"):
                    end=remaining.find("|",1)
                    if end<0:raise ValueError("Unclosed edge label")
                    edge_label=label(remaining[1:end]);remaining=remaining[end+1:].lstrip()
            b,spec,consumed=_node(remaining);_put(nodes,b,spec)
            for group in stack:group["nodes"].add(b)
            edges.append({"a":a,"b":b,"label":edge_label,"dashed":operator=="-.->",
                "head":"none" if operator=="---" else "circle" if operator=="--o" else "cross" if operator=="--x" else "arrow",
                "tail":"arrow" if operator=="<-->" else "none"})
            if len(edges)>MAX_EDGES:raise ValueError("Too many edges")
            a=b;line=remaining;position=consumed
    if stack or not nodes:raise ValueError("Incomplete flowchart")
    return graph_svg(nodes,edges,direction,groups,"Flowchart")


def _ranks(nodes,edges):
    """Condense cycles before ranking; bound every rendered row to five nodes."""
    adjacent={key:[] for key in nodes}
    for edge in edges:adjacent[edge["a"]].append(edge["b"])
    serial,index,low,active,stack,components=[0],{},{},set(),[],[]
    def visit(key):
        index[key]=low[key]=serial[0];serial[0]+=1;stack.append(key);active.add(key)
        for child in adjacent[key]:
            if child not in index:visit(child);low[key]=min(low[key],low[child])
            elif child in active:low[key]=min(low[key],index[child])
        if low[key]==index[key]:
            group=[]
            while True:
                child=stack.pop();active.remove(child);group.append(child)
                if child==key:break
            components.append(group)
    for key in nodes:
        if key not in index:visit(key)
    component_of={key:i for i,group in enumerate(components) for key in group}
    parents={i:set() for i in range(len(components))}
    for edge in edges:
        a,b=component_of[edge["a"]],component_of[edge["b"]]
        if a!=b:parents[b].add(a)
    ranks={}
    def rank(ident):
        if ident not in ranks:ranks[ident]=max((rank(parent)+1 for parent in parents[ident]),default=0)
        return ranks[ident]
    grouped={}
    for key in nodes:grouped.setdefault(rank(component_of[key]),[]).append(key)
    return [grouped[n][i:i+5] for n in sorted(grouped) for i in range(0,len(grouped[n]),5)]


def marker(x,y,angle,kind):
    if kind=="none":return ""
    if kind=="circle":return f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" class="diagram-node"/>'
    if kind=="cross":return f'<path d="M{x-4:.2f} {y-4:.2f} l8 8 m-8 0 l8 -8" class="diagram-edge"/>'
    dx,dy=math.cos(angle),math.sin(angle);bx,by=x-dx*10,y-dy*10
    points=f'{x:.2f},{y:.2f} {bx-dy*4:.2f},{by+dx*4:.2f} '
    if kind in {"diamond","filled_diamond"}:points+=f'{x-dx*17:.2f},{y-dy*17:.2f} '
    points+=f'{bx+dy*4:.2f},{by-dx*4:.2f}'
    return '<polygon points="'+points+'" class="'+("diagram-node" if kind in {"triangle","diamond"} else "diagram-arrow")+'"/>'


def graph_svg(nodes,edges,direction="TD",groups=None,title="Diagram"):
    if not nodes or len(nodes)>MAX_NODES or len(edges)>MAX_EDGES:raise ValueError("Diagram size limit")
    if any(e["a"] not in nodes or e["b"] not in nodes for e in edges):raise ValueError("Unknown node")
    horizontal=direction in {"LR","RL"};rows=_ranks(nodes,edges)
    max_height=max(72+min(8,len(n.get("members",[])))*17 for n in nodes.values());dx,dy=215,max_height+85
    across,depth=max(map(len,rows)),len(rows)
    width,height=(depth*265+100,across*dy+80) if horizontal else (across*dx+100,depth*dy+80)
    positions={}
    for layer,row in enumerate(rows):
        for number,key in enumerate(row):
            x,y=(135+layer*265,height/2+(number-(len(row)-1)/2)*dy) if horizontal else (width/2+(number-(len(row)-1)/2)*dx,max_height/2+40+layer*dy)
            if direction=="RL":x=width-x
            if direction=="BT":y=height-y
            w,h=180,64+min(8,len(nodes[key].get("members",[])))*17
            if nodes[key].get("shape")=="bar":w,h=(12,64) if horizontal else (180,12)
            positions[key]=(x,y,w,h)
    parts=[]
    for group in groups or []:
        members=[positions[k] for k in group["nodes"] if k in positions]
        if not members:continue
        x1=min(x-w/2 for x,y,w,h in members)-18;x2=max(x+w/2 for x,y,w,h in members)+18
        y1=max(2,min(y-h/2 for x,y,w,h in members)-30);y2=max(y+h/2 for x,y,w,h in members)+18
        parts.append(f'<rect x="{x1:.2f}" y="{y1:.2f}" width="{x2-x1:.2f}" height="{y2-y1:.2f}" rx="12" fill="none" stroke="currentColor" opacity=".3" stroke-dasharray="5 4"/>')
        parts.append(text(x1+8,y1+16,group["label"],anchor="start",size=12))
    for edge in edges:
        ax,ay,aw,ah=positions[edge["a"]];bx,by,bw,bh=positions[edge["b"]]
        dash=' stroke-dasharray="5 4"' if edge.get("dashed") else ""
        if edge["a"]==edge["b"]:
            x1,y1=ax+aw/2,ay-12;x2,y2=ax+aw/2,ay+12
            parts.append(f'<path d="M{x1:.2f} {y1:.2f} C{x1+65:.2f} {y1-50:.2f} {x2+65:.2f} {y2+50:.2f} {x2:.2f} {y2:.2f}" class="diagram-edge"{dash}/>')
            angle=math.pi;lx,ly=x1+42,ay
        else:
            vx,vy=bx-ax,by-ay
            ra=min((aw/2+3)/abs(vx) if vx else math.inf,(ah/2+3)/abs(vy) if vy else math.inf)
            rb=min((bw/2+3)/abs(vx) if vx else math.inf,(bh/2+3)/abs(vy) if vy else math.inf)
            x1,y1=ax+vx*ra,ay+vy*ra;x2,y2=bx-vx*rb,by-vy*rb
            shift=22 if any(other is not edge and other["a"]==edge["b"] and other["b"]==edge["a"] for other in edges) else 0
            length=math.hypot(vx,vy);cx,cy=(x1+x2)/2-vy/length*shift,(y1+y2)/2+vx/length*shift
            parts.append(f'<path d="M{x1:.2f} {y1:.2f} Q{cx:.2f} {cy:.2f} {x2:.2f} {y2:.2f}" class="diagram-edge"{dash}/>')
            angle=math.atan2(y2-cy,x2-cx);lx,ly=cx,cy-7
        parts.append(marker(x2,y2,angle,edge.get("head","arrow")));parts.append(marker(x1,y1,angle+math.pi,edge.get("tail","none")))
        if edge.get("label"):
            for i,row in enumerate(wrapped(edge["label"],24,2)):parts.append(text(lx,ly+i*14,row,size=11))
    for key,node in nodes.items():
        x,y,w,h=positions[key];shape=node.get("shape","rectangle")
        tip='<title>'+escape(node["label"]+("; "+"; ".join(node.get("members",[])) if node.get("members") else ""))+'</title>'
        if shape=="bar":
            parts.append(f'<rect x="{x-w/2:.2f}" y="{y-h/2:.2f}" width="{w}" height="{h}" rx="2" class="diagram-arrow">{tip}</rect>');continue
        if shape=="diamond":parts.append(f'<polygon points="{x:.2f},{y-h/2:.2f} {x+w/2:.2f},{y:.2f} {x:.2f},{y+h/2:.2f} {x-w/2:.2f},{y:.2f}" class="diagram-node">{tip}</polygon>')
        elif shape in {"circle","initial","final"}:
            if shape in {"initial","final"}:
                parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="10" class="diagram-arrow">{tip}</circle>')
                if shape=="final":parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="15" fill="none" stroke="currentColor"/>')
                continue
            parts.append(f'<ellipse cx="{x:.2f}" cy="{y:.2f}" rx="{w/2:.2f}" ry="{h/2:.2f}" class="diagram-node">{tip}</ellipse>')
        else:
            parts.append(f'<rect x="{x-w/2:.2f}" y="{y-h/2:.2f}" width="{w}" height="{h}" rx="{18 if shape=="rounded" else 5}" class="diagram-node">{tip}</rect>')
            if shape=="subroutine":parts.append(f'<path d="M{x-w/2+8:.2f} {y-h/2:.2f} V{y+h/2:.2f} M{x+w/2-8:.2f} {y-h/2:.2f} V{y+h/2:.2f}" class="diagram-edge"/>')
        members=node.get("members",[])
        if members:
            parts.append(text(x,y-h/2+22,node["label"][:25]));parts.append(f'<path d="M{x-w/2:.2f} {y-h/2+33:.2f} H{x+w/2:.2f}" class="diagram-edge"/>')
            for i,member in enumerate(members[:8]):parts.append(text(x-w/2+8,y-h/2+50+i*17,member[:25],anchor="start",size=11))
        else:
            rt=wrapped(node["label"],23,3)
            for i,row in enumerate(rt):parts.append(text(x,y+4+(i-(len(rt)-1)/2)*15,row))
    summary="; ".join(nodes[e["a"]]["label"]+" → "+nodes[e["b"]]["label"]+(": "+e["label"] if e.get("label") else "") for e in edges)
    return svg_document(title,width,height,parts,summary)


def flowchart_svg(source):
    """Compatibility entry point; now dispatches all supported diagram kinds."""
    if not isinstance(source,str) or len(source)>MAX_SOURCE or any(c in {"\x00","\ufffe","\uffff"} or 0xD800<=ord(c)<=0xDFFF for c in source):return None
    lines=[line.strip() for line in source.splitlines() if line.strip()]
    if not lines or len(lines)>240 or any(_FORBIDDEN.search(line) for line in lines):return None
    lines=[line for line in lines if not line.startswith("%%")]
    if not lines:return None
    try:
        if lines[0]=="mindmap":
            from diagram_additional import mindmap
            return mindmap(source)
        if re.fullmatch(r"(?:flowchart|graph)\s+(?:TD|TB|BT|LR|RL)",lines[0],re.I):return _flow(lines)
        from diagram_types import render_extended
        return render_extended(lines)
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError):return None
