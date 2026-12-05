"""Additional bounded static diagram grammars; unknown syntax is never executed."""
import datetime as dt
import json
import math
import re
from html import escape

from diagram import IDENT, label, text, wrapped, svg_document, graph_svg, marker


def sequence(lines):
    participants, events, stack, groups, activations, active = {}, [], [], [], [], {}
    numbered=False
    def participant(ident, caption=None):
        if ident not in participants:participants[ident]=caption or ident
        elif caption is not None:participants[ident]=caption
        if len(participants)>8:raise ValueError("Sequence supports up to eight participants")
    for line in lines[1:]:
        match=re.fullmatch(r"(?:participant|actor)\s+("+IDENT+r")(?:\s+as\s+(.+))?",line)
        if match:participant(match[1],label(match[2]) if match[2] else None);continue
        if line=="autonumber":numbered=True;continue
        match=re.fullmatch(r"("+IDENT+r")\s*(-->>|->>|-->|->|--x|-x|--\)|-\))([+-]?)\s*("+IDENT+r")\s*:\s*(.*)",line)
        if match:
            a,arrow,activation,b,message=match.groups();participant(a);participant(b)
            events.append({"kind":"message","a":a,"b":b,"label":label(message),"dashed":arrow.startswith("--"),"cross":arrow.endswith("x")})
            if activation=="+":
                if b in active:raise ValueError("Nested participant activation unsupported")
                active[b]=len(events)-1
            elif activation=="-":
                if a not in active:raise ValueError("Unmatched deactivation")
                activations.append((a,active.pop(a),len(events)-1))
            continue
        match=re.fullmatch(r"(activate|deactivate)\s+("+IDENT+r")",line)
        if match:
            participant(match[2])
            if match[1]=="activate":
                if match[2] in active:raise ValueError("Nested activation")
                active[match[2]]=len(events)
            else:
                if match[2] not in active:raise ValueError("Unmatched activation")
                activations.append((match[2],active.pop(match[2]),max(0,len(events)-1)))
            continue
        match=re.fullmatch(r"[Nn]ote\s+(over|left of|right of)\s+("+IDENT+r")(?:\s*,\s*("+IDENT+r"))?\s*:\s*(.*)",line)
        if match:
            participant(match[2]);participant(match[3] or match[2]);events.append({"kind":"note","a":match[2],"b":match[3] or match[2],"label":label(match[4]),"position":match[1]});continue
        match=re.fullmatch(r"(loop|alt|opt|par|critical|break)\s*(.*)",line)
        if match:
            if len(stack)>=4:raise ValueError("Too many sequence groups")
            events.append({"kind":"group","label":match[1]+(": "+label(match[2]) if match[2] else "")})
            stack.append(len(events)-1);continue
        if line=="end":
            if not stack:raise ValueError("Unmatched sequence end")
            groups.append((stack.pop(),len(events)));events.append({"kind":"end"});continue
        match=re.fullmatch(r"(?:else|and)\s*(.*)",line)
        if match and stack:events.append({"kind":"branch","label":label(match[1])});continue
        raise ValueError("Unsupported sequence syntax")
    if stack or not participants or not events or len(events)>100:raise ValueError("Incomplete or oversized sequence")
    activations.extend((key,start,len(events)-1) for key,start in active.items())
    width=max(420,len(participants)*180+100);height=140+len(events)*55
    positions={key:100+index*180 for index,key in enumerate(participants)};parts=[]
    for start,end in groups:
        parts.append(f'<rect x="25" y="{78+start*55}" width="{width-50}" height="{(end-start+1)*55}" rx="5" fill="none" stroke="currentColor" opacity=".4"/>')
    for key,caption in participants.items():
        x=positions[key];parts.append(f'<path d="M{x} 60 V{height-30}" class="diagram-edge" stroke-dasharray="5 5"/>')
        parts.append(f'<rect x="{x-70}" y="10" width="140" height="48" rx="5" class="diagram-node"/>')
        for i,row in enumerate(wrapped(caption,19,2)):parts.append(text(x,30+i*16,row))
    for key,start,end in activations:
        parts.append(f'<rect x="{positions[key]-5}" y="{100+start*55}" width="10" height="{max(30,(end-start)*55)}" class="diagram-node"/>')
    message_no=0
    for index,event in enumerate(events):
        y=105+index*55;kind=event["kind"]
        if kind=="message":
            message_no+=1;x1,x2=positions[event["a"]],positions[event["b"]]
            dash=' stroke-dasharray="5 4"' if event["dashed"] else ''
            if x1==x2:
                parts.append(f'<path d="M{x1} {y} h65 v22 h-65" class="diagram-edge"{dash}/>');end_y=y+22;angle=math.pi;lx=x1+70;anchor="start"
            else:
                parts.append(f'<path d="M{x1} {y} H{x2}" class="diagram-edge"{dash}/>');end_y=y;angle=0 if x2>x1 else math.pi;lx=(x1+x2)/2;anchor="middle"
            parts.append(marker(x2,end_y,angle,"cross" if event["cross"] else "arrow"))
            caption=(str(message_no)+". " if numbered else "")+event["label"]
            for n,row in enumerate(wrapped(caption,40,2)):parts.append(text(lx,y-10-n*14,row,anchor=anchor,size=12))
        elif kind=="note":
            center=(positions[event["a"]]+positions[event["b"]])/2
            if event["position"]=="left of":center-=78
            if event["position"]=="right of":center+=78
            center=max(105,min(width-105,center))
            parts.append(f'<rect x="{center-95}" y="{y-25}" width="190" height="45" rx="3" class="diagram-node"/>')
            for n,row in enumerate(wrapped(event["label"],26,2)):parts.append(text(center,y-7+n*15,row,size=12))
        elif kind in {"group","branch"}:
            if kind=="branch":parts.append(f'<path d="M25 {y-24} H{width-25}" class="diagram-edge" stroke-dasharray="4 4"/>')
            parts.append(text(35,y-7,event["label"],anchor="start",size=12))
    summary="; ".join(participants[e["a"]]+" → "+participants[e["b"]]+": "+e["label"] for e in events if e["kind"]=="message")
    return svg_document("Sequence diagram",width,height,parts,summary)


def entities(lines,kind):
    nodes,edges={},[];block=None;direction="LR"
    def ensure(key):
        nodes.setdefault(key,{"label":key,"shape":"rectangle","members":[]})
        if len(nodes)>48:raise ValueError("Too many entities")
    for line in lines[1:]:
        if block:
            if line=="}":block=None;continue
            if len(nodes[block]["members"])>=20:raise ValueError("Too many members")
            nodes[block]["members"].append(label(line));continue
        if line.startswith("direction ") and line.split()[1] in {"LR","RL","TD","TB","BT"}:direction=line.split()[1];continue
        match=re.fullmatch((r"class\s+" if kind=="class" else "")+r"("+IDENT+r")\s*\{",line)
        if match:ensure(match[1]);block=match[1];continue
        if kind=="class":
            match=re.fullmatch(r"class\s+("+IDENT+r")(?:\[\"([^\"]+)\"\])?",line)
            if match:ensure(match[1]);nodes[match[1]]["label"]=label(match[2] or match[1]);continue
            match=re.fullmatch(r"("+IDENT+r")\s*:\s*(.+)",line)
            if match:ensure(match[1]);nodes[match[1]]["members"].append(label(match[2]));continue
            match=re.fullmatch(r"("+IDENT+r")(?:\s+\"([^\"]{1,30})\")?\s*(<\|--|--\|>|\*--|o--|--\*|--o|\.\.\|>|<\|\.\.|\.\.>|--> |-->|--|\.\.)(?:\s*\"([^\"]{1,30})\")?\s*("+IDENT+r")(?:\s*:\s*(.*))?",line)
            if not match:raise ValueError("Unsupported class relation")
            a,left,op,right,b,caption=match.groups();ensure(a);ensure(b)
            edge={"a":a,"b":b,"label":" · ".join(v for v in [left,caption,right] if v),"dashed":".." in op,"head":"none","tail":"none"}
            if op.startswith("<|"):edge["tail"]="triangle"
            elif op.endswith("|>"):edge["head"]="triangle"
            elif op.endswith(">"):edge["head"]="arrow"
            elif op.startswith(("*","o")):edge["tail"]="filled_diamond" if op[0]=="*" else "diamond"
            elif op.endswith(("*","o")):edge["head"]="filled_diamond" if op[-1]=="*" else "diamond"
            edges.append(edge)
        else:
            match=re.fullmatch(r"("+IDENT+r")\s+([|o}{]{1,2})(--|\.\.)([|o}{]{1,2})\s+("+IDENT+r")\s*:\s*(.*)",line)
            if not match:raise ValueError("Unsupported entity relation")
            a,left,op,right,b,caption=match.groups();ensure(a);ensure(b)
            cardinality={"||":"1","o|":"0..1","|o":"0..1","o{":"0..*","}o":"0..*","|{":"1..*","}|":"1..*","{":"many","}":"many"}
            if left not in cardinality or right not in cardinality:raise ValueError("Unknown cardinality")
            edges.append({"a":a,"b":b,"label":cardinality[left]+" : "+cardinality[right]+" · "+label(caption),"dashed":op=="..","head":"none"})
    if block:raise ValueError("Unclosed entity")
    return graph_svg(nodes,edges,direction,title="Class diagram" if kind=="class" else "Entity relationship diagram")


def states(lines):
    nodes,edges,groups,stack={},[],[],[];direction="TD"
    def ensure(key,final=False):
        if key=="[*]":
            key="@"+("final" if final else "initial")+str(stack[-1]["scope"] if stack else "root")
            nodes.setdefault(key,{"label":"End" if final else "Start","shape":"final" if final else "initial"})
        else:nodes.setdefault(key,{"label":key,"shape":"rounded"})
        for group in stack:group["nodes"].add(key)
        return key
    for line in lines[1:]:
        if line.startswith("direction ") and line.split()[1] in {"LR","RL","TD","TB","BT"}:direction=line.split()[1];continue
        if line=="}":
            if not stack:raise ValueError("Unmatched state group")
            stack.pop();continue
        match=re.fullmatch(r"state\s+("+IDENT+r")\s*\{",line)
        if match:
            if len(stack)>=3 or len(groups)>=10:raise ValueError("Nested state limit")
            group={"label":match[1],"nodes":set(),"scope":len(groups)};stack.append(group);groups.append(group);continue
        match=re.fullmatch(r'state\s+"([^\"]+)"\s+as\s+('+IDENT+r')',line)
        if match:nodes[ensure(match[2])]["label"]=label(match[1]);continue
        match=re.fullmatch(r"state\s+("+IDENT+r")(?:\s+<<(choice|fork|join)>>)?",line)
        if match:nodes[ensure(match[1])]["shape"]="diamond" if match[2]=="choice" else "bar" if match[2] in {"fork","join"} else "rounded";continue
        match=re.fullmatch(r"("+IDENT+r"|\[\*\])\s*-->\s*("+IDENT+r"|\[\*\])(?:\s*:\s*(.*))?",line)
        if match:edges.append({"a":ensure(match[1]),"b":ensure(match[2],True),"label":label(match[3] or "")});continue
        match=re.fullmatch(r"("+IDENT+r")\s*:\s*(.+)",line)
        if match:nodes[ensure(match[1])].setdefault("members",[]).append(label(match[2]));continue
        raise ValueError("Unsupported state syntax")
    if stack:raise ValueError("Unclosed state group")
    return graph_svg(nodes,edges,direction,groups,"State diagram")


def timeline(lines):
    title="Timeline";entries=[];section=""
    for line in lines[1:]:
        if line.startswith("title "):title=label(line[6:]);continue
        if line.startswith("section "):section=label(line[8:]);continue
        parts=[label(value) for value in line.split(":")]
        if len(parts)<2:raise ValueError("Timeline needs period and events")
        if not parts[0] and entries:entries[-1]["events"].extend(parts[1:]);continue
        if not parts[0]:raise ValueError("Timeline period missing")
        entries.append({"period":parts[0],"events":parts[1:],"section":section})
    if not entries or len(entries)>80:raise ValueError("Timeline size limit")
    parts=[text(420,30,title,size=18)];y=65
    for item in entries:
        content=wrapped("; ".join(item["events"]),65,6);height=max(70,len(content)*19+30)
        parts.append(f'<path d="M215 {y-10} V{y+height}" class="diagram-edge"/><circle cx="215" cy="{y+12}" r="6" class="diagram-arrow"/>')
        for i,row in enumerate(wrapped(item["period"],24,2)):parts.append(text(195,y+16+i*16,row,anchor="end"))
        if item["section"]:parts.append(text(240,y,item["section"],anchor="start",size=11))
        for i,row in enumerate(content):parts.append(text(240,y+23+i*19,row,anchor="start"))
        y+=height
    return svg_document(title,840,y+20,parts,"; ".join(item["period"]+": "+"; ".join(item["events"]) for item in entries))


def gantt(lines):
    title="Gantt chart";tasks=[];by_id={};section="";axis="%Y-%m-%d"
    for line in lines[1:]:
        if line.startswith("title "):title=label(line[6:]);continue
        if line=="dateFormat YYYY-MM-DD":continue
        if line.startswith("axisFormat "):
            axis=line[11:].strip()
            if axis not in {"%Y-%m-%d","%d/%m","%m/%d","%b %d","%d %b"}:raise ValueError("Unsupported date axis")
            continue
        if line.startswith("section "):section=label(line[8:]);continue
        if ":" not in line:raise ValueError("Unsupported Gantt instruction")
        caption,raw=line.split(":",1);fields=[field.strip() for field in raw.split(",")];tags=[]
        while fields and fields[0] in {"done","active","crit","milestone"}:tags.append(fields.pop(0))
        ident="task_"+str(len(tasks)+1)
        if fields and re.fullmatch(IDENT,fields[0]) and not fields[0].startswith("after "):ident=fields.pop(0)
        if len(fields)!=2 or ident in by_id:raise ValueError("Task needs a distinct ID, start and end/duration")
        if fields[0].startswith("after "):
            previous=fields[0][6:].split()
            if not previous or any(key not in by_id for key in previous):raise ValueError("Unknown dependency")
            start=max(by_id[key]["end"] for key in previous)
        else:start=dt.datetime.strptime(fields[0],"%Y-%m-%d")
        duration=re.fullmatch(r"([1-9][0-9]{0,3})([dhw])",fields[1])
        end=start+dt.timedelta(hours=int(duration[1])*({"h":1,"d":24,"w":168}[duration[2]])) if duration else dt.datetime.strptime(fields[1],"%Y-%m-%d")
        if end<start or end==start and "milestone" not in tags:raise ValueError("Invalid task dates")
        row={"id":ident,"label":label(caption),"start":start,"end":end,"tags":tags,"section":section}
        by_id[ident]=row;tasks.append(row)
    if not tasks or len(tasks)>80:raise ValueError("Gantt size limit")
    start=min(row["start"] for row in tasks);end=max(row["end"] for row in tasks);span=max(86400,(end-start).total_seconds())
    if span>3660*86400:raise ValueError("Gantt date span limit")
    width,height=1000,105+len(tasks)*43;parts=[text(500,25,title,size=18)]
    def x(date):return 265+(date-start).total_seconds()/span*700
    for tick in range(6):
        at=start+dt.timedelta(seconds=span*tick/5);xx=x(at)
        parts.append(f'<path d="M{xx:.2f} 67 V{height-20}" class="diagram-edge" opacity=".3"/>');parts.append(text(xx,55,at.strftime(axis),size=11))
    for i,row in enumerate(tasks):
        y=83+i*43;parts.append(text(250,y+10,row["label"][:32],anchor="end",size=12))
        if row["section"]:parts.append(text(250,y+25,row["section"][:40],anchor="end",size=10))
        color="#bf425a" if "crit" in row["tags"] else "#238566" if "done" in row["tags"] else "#2878b5"
        a,b=x(row["start"]),x(row["end"]);tip=escape(row["label"]+": "+row["start"].isoformat()+" — "+row["end"].isoformat())
        if "milestone" in row["tags"]:parts.append(f'<polygon points="{a:.2f},{y} {a+8:.2f},{y+10} {a:.2f},{y+20} {a-8:.2f},{y+10}" fill="{color}"><title>{tip}</title></polygon>')
        else:parts.append(f'<rect x="{a:.2f}" y="{y}" width="{max(1,b-a):.2f}" height="20" rx="3" fill="{color}"><title>{tip}</title></rect>')
    return svg_document(title,width,height,parts,"; ".join(row["label"]+": "+str(row["start"].date())+" to "+str(row["end"].date()) for row in tasks))


def data_chart(lines):
    from chart_render import render_chart
    from artifacts import ArtifactError
    title="Chart";labels=None;series=[];kind="pie" if lines[0].startswith("pie") else None;axis={}
    for line in lines[1:]:
        if line.startswith("title "):title=label(line[6:]);continue
        if kind=="pie":
            match=re.fullmatch(r'"([^\"]+)"\s*:\s*([0-9]+(?:\.[0-9]+)?)',line)
            if not match:raise ValueError("Unsupported pie value")
            if labels is None:labels=[];series=[{"name":"Value","values":[]}]
            labels.append(label(match[1]));series[0]["values"].append(float(match[2]));continue
        match=re.fullmatch(r"x-axis(?:\s+\"([^\"]*)\")?\s+(\[.*\])",line)
        if match:
            if match[1]:axis["x_label"]=label(match[1])
            try:labels=json.loads(match[2])
            except ValueError:labels=[label(value) for value in match[2][1:-1].split(",")]
            if not isinstance(labels,list):raise ValueError("Invalid XY labels")
            labels=[str(v) for v in labels];continue
        match=re.fullmatch(r'y-axis(?:\s+"([^\"]*)")?(?:\s+(-?\d+(?:\.\d+)?)\s*-->\s*(-?\d+(?:\.\d+)?))?',line)
        if match:
            if match[1]:axis["y_label"]=label(match[1])
            if match[2] is not None:axis.update(y_min=float(match[2]),y_max=float(match[3]))
            continue
        match=re.fullmatch(r"(bar|line)\s+(\[.*\])",line)
        if match:
            if kind and kind!=match[1]:raise ValueError("Mixed XY chart types are unsupported")
            kind=match[1];series.append({"name":"Series "+str(len(series)+1),"values":json.loads(match[2])});continue
        raise ValueError("Unsupported chart syntax")
    try:return render_chart({"type":kind,"title":title,"labels":labels,"series":series,**axis})
    except ArtifactError as exc:raise ValueError(str(exc)) from None


def render_extended(lines):
    header=lines[0]
    if header=="sequenceDiagram":return sequence(lines)
    if header=="classDiagram":return entities(lines,"class")
    if header=="erDiagram":return entities(lines,"er")
    if header in {"stateDiagram","stateDiagram-v2"}:return states(lines)
    if header=="timeline":return timeline(lines)
    if header=="gantt":return gantt(lines)
    if header in {"pie","pie showData","xychart-beta"}:return data_chart(lines)
    if header=="quadrantChart":
        from diagram_additional import quadrant
        return quadrant(lines)
    return None
