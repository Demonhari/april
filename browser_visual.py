"""Reviewed canvas coordinates bound to a fresh screenshot and selected origin."""
import asyncio
import hashlib
import io
import time
import uuid

from PIL import Image


def remember_visual(session, data):
    from browser_tools import BrowserError
    try:
        with Image.open(io.BytesIO(data)) as picture:
            width,height=picture.size
        if not 1<=width<=5000 or not 1<=height<=5000:raise ValueError()
    except Exception:raise BrowserError("The browser screenshot could not be measured safely.") from None
    ident=uuid.uuid4().hex
    session._visual_snapshot={"id":ident,"page":session._page,"url":session._page.url,
        "digest":hashlib.sha256(data).hexdigest(),"width":width,"height":height,"created":time.monotonic()}
    return {"visual_id":ident,"width":width,"height":height,
            "coordinates":"Image pixels. Canvas-only clicks require a fresh unchanged viewport and native review."}


async def click_visual(session,args):
    from browser_tools import BrowserError,_origin,_public_url
    from browser_recovery import begin_action, uncertain_action, action_snapshot, prior_action_warning
    saved=getattr(session,"_visual_snapshot",None)
    if (not saved or args.get("visual_id")!=saved["id"] or session._closed
            or session._page is not saved["page"] or session._page.url!=saved["url"]
            or time.monotonic()-saved["created"]>90 or getattr(session,"_selected_frame",None) is not None
            or _origin(session._page.url) not in session._domains):
        raise BrowserError("Take a fresh screenshot of the approved main page before a visual action.")
    x,y=args.get("x"),args.get("y")
    if type(x) is not int or type(y) is not int or not 0<=x<saved["width"] or not 0<=y<saved["height"]:
        raise BrowserError("Use an integer point inside the latest screenshot.")
    async def verify():
        if session._closed or session._page is not saved["page"] or session._page.url!=saved["url"]:
            raise BrowserError("The reviewed page changed. Take another screenshot.")
        dimensions=session._page.viewport_size
        if not isinstance(dimensions,dict) or any(type(dimensions.get(key)) is not int or not 1<=dimensions[key]<=5000 for key in ("width","height")):
            raise BrowserError("The browser viewport cannot be verified for a visual action.")
        px=x*dimensions["width"]/saved["width"];py=y*dimensions["height"]/saved["height"]
        info=await session._page.evaluate("""p => {const e=document.elementFromPoint(p.x,p.y);return e?{
            tag:e.tagName.toLowerCase(),label:(e.getAttribute('aria-label')||e.getAttribute('title')||'').slice(0,300),
            covered:!!e.closest('form,[contenteditable=true],[role=textbox]')}:null;}""",{"x":px,"y":py})
        if not info or info.get("tag")!="canvas" or info.get("covered"):
            raise BrowserError("Visual clicks are limited to canvas controls outside forms. Use a numbered control for other elements.")
        from browser_tools import _sensitive
        if _sensitive(info):raise BrowserError("This canvas is labelled as a sensitive control.")
        current=await session._page.screenshot(type="jpeg",quality=60,full_page=False)
        if hashlib.sha256(current).hexdigest()!=saved["digest"]:
            raise BrowserError("The viewport changed after the screenshot. Inspect a fresh screenshot before acting.")
        return px,py,info
    px,py,info=await verify()
    await session._confirm("Click this canvas point?",_public_url(saved["url"])+"\n"+
        (info.get("label") or "Canvas control")+"\nImage position: "+str(x)+", "+str(y)+
        "\nInspect the visible browser before approving. The canvas may perform an action when clicked."+prior_action_warning(session))
    px,py,_=await verify()
    if session._closed or session._page is not saved["page"] or session._page.url!=saved["url"]:
        raise BrowserError("The reviewed page changed before the click. Take another screenshot.")
    attempted=begin_action(session,"click_visual")
    try:
        await session._page.mouse.click(px,py)
    except asyncio.CancelledError:
        uncertain_action(session,attempted)
        raise
    except Exception:
        return uncertain_action(session,attempted)
    return await action_snapshot(session,attempted,nested=True,details={"clicked":{"x":x,"y":y}})
