"""Fixed CSS controls in the isolated browser, with no script or selector input."""
import re
from chat import ChatError

PROPERTIES={"color":None,"background-color":None,"font-size":(8,160),
            "padding":(0,160),"border-radius":(0,200),"gap":(0,160)}


def validate(action):
    kind=action.get("kind")
    if kind=="select" and set(action)=={"kind","x","y"}:
        return all(type(action[k]) is int and 0<=action[k]<n for k,n in (("x",1100),("y",760)))
    if kind=="undo" and set(action)=={"kind"}:
        return True
    if kind!="style" or set(action)!={"kind","property","value","selection"}:
        return False
    key,value=action["property"],action["value"]
    if not isinstance(key,str) or key not in PROPERTIES or type(action["selection"]) is not int:
        return False
    limits=PROPERTIES[key]
    if limits is None:
        return isinstance(value,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",value) is not None
    return type(value) is int and limits[0]<=value<=limits[1]


class Design:
    def __init__(self):
        self.selected=None
        self.index=0
        self.history=[]

    def apply(self,page,action):
        if not validate(action):
            raise ChatError("Choose a supported visual edit.")
        if action["kind"]=="select":
            iframe=page.locator("iframe").element_handle()
            box=iframe.bounding_box()
            point=[action["x"]-box["x"],action["y"]-box["y"]]
            if any(not 0<=value<box[key] for value,key in zip(point,("width","height"))):
                raise ChatError("Choose an element inside the page.")
            element=iframe.content_frame().evaluate_handle("([x,y])=>document.elementFromPoint(x,y)",point)
            selector=element.evaluate("""el=>{
              if(!el||el.closest('input,textarea,select,[contenteditable],iframe'))return '';
              let parts=[];
              for(let n=el;n;n=n.parentElement){
                if(parts.length>26)return '';
                let index=1;
                for(let p=n.previousElementSibling;p;p=p.previousElementSibling)index++;
                parts.unshift(n.localName+':nth-child('+index+')');
              }
              return parts.join(' > ').slice(0,1025);
            }""")
            if not isinstance(selector,str) or len(selector)>1024 or not re.fullmatch(
                    r"[a-z][a-z0-9-]*:nth-child\(\d+\)(?: > [a-z][a-z0-9-]*:nth-child\(\d+\))*",selector):
                element.dispose()
                raise ChatError("Choose a visible non-editable element.")
            if self.selected and not any(entry[0] is self.selected[0] for entry in self.history):
                self.selected[0].dispose()
            self.index+=1
            self.selected=(element,selector)
        elif action["kind"]=="undo":
            if not self.history:
                raise ChatError("No edits to undo.")
            el,selector,key,value,original=self.history[-1]
            el.evaluate("""(e,[key,prior])=>{
                if(!e.isConnected)throw Error();
                if(prior[0])e.style.setProperty(key,prior[0],prior[1]);
                else e.style.removeProperty(key);
            }""",[key,original])
            self.history.pop()
            if self.selected[0] is not el and not any(entry[0] is el for entry in self.history):
                el.dispose()
        else:
            if not self.selected or action["selection"]!=self.index or len(self.history)>=40:
                raise ChatError("Select the current element. Limit 40 changes.")
            el,selector=self.selected
            key=action["property"]
            value=str(action["value"])+("px" if PROPERTIES[key] else "")
            original=el.evaluate("""(e,[selector,key,value])=>{
                if(!e.isConnected||document.querySelector(selector)!==e) throw Error();
                const prior=[e.style.getPropertyValue(key).slice(0,256), e.style.getPropertyPriority(key)];
                e.style.setProperty(key,value,'important');
                return prior;
            }""",[selector,key,value])
            self.history.append((el,selector,key,value,original))
        return {"selection":self.index,"selector":self.selected[1] if self.selected else "",
                "css":"\n".join(f"{path} {{ {name}: {value} !important; }}" for _,path,name,value,_ in self.history)}
