"""Owner-chosen skill rules, image imports and offline column summaries."""
import base64
import io
import re
import statistics
import unicodedata
from PIL import Image, ImageOps
from chat import ChatError
from dataset_analysis import number


def words(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def rules(skills, owner):
    store = skills.store
    with store.lock, store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS skill_triggers(
            owner TEXT NOT NULL, skill_id TEXT NOT NULL REFERENCES instruction_skills(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL, phrase TEXT NOT NULL, PRIMARY KEY(owner,skill_id))""")
        return [dict(row) for row in store.db.execute("""
            SELECT s.id,s.title,s.revision,t.phrase,t.revision AS approved
            FROM instruction_skills s LEFT JOIN skill_triggers t
            ON s.id=t.skill_id AND s.owner=t.owner WHERE s.owner=? ORDER BY lower(s.title),s.id""",(owner,))]


def set_rule(skills, owner, ident, revision, phrase, confirm):
    if (type(revision) is not int or not isinstance(ident, str) or not isinstance(phrase, str)
            or len(phrase)>90 or (phrase and (any(len(words(part))<3 for part in phrase.split("|")) or not phrase.isprintable()))):
        raise ChatError("Use a short phrase with at least three letters or numbers.")
    rules(skills, owner)
    row = skills.get(owner, ident)
    if row["revision"] != revision:
        raise ChatError("Reload the changed skill first.")
    phrase=" | ".join(("~" if part.strip().startswith("~") else "")+words(part) for part in phrase.split("|"))
    if phrase and not confirm("Automatically use this skill?",
            f'When your submitted request contains any of these phrases “{phrase}”, use {row["title"]} revision {revision}.\n'
            'A ~ prefix permits similar meaning using on-device embeddings. Applies to ordinary chats while matching is enabled. App access stays separate.\n\n'+row["instructions"]):
        return False
    with skills.store.lock, skills.store.db:
        if skills.get(owner, ident) != row:
            raise ChatError("The skill changed during review.")
        if phrase:
            skills.store.db.execute("INSERT OR REPLACE INTO skill_triggers VALUES(?,?,?,?)",
                                    (owner, ident, revision, phrase))
        else:
            skills.store.db.execute("DELETE FROM skill_triggers WHERE owner=? AND skill_id=?", (owner, ident))
    return True


def route_skills(skills, owner, text, manual):
    if not isinstance(text,str) or len(text)>16000:
        return []
    query = " "+words(text)+" "
    candidates, meanings = [], []
    for row in rules(skills,owner):
        if row["approved"]!=row["revision"] or row["id"] in manual:
            continue
        phrases=[p.strip() for p in row["phrase"].split("|")]
        if any(" "+p.lstrip("~")+" " in query for p in phrases):
            candidates.append(row)
        else:
            meanings.extend((row,p[1:]) for p in phrases if p.startswith("~"))
    if meanings and len(query.split())>=2:
        from semantic_recall import score_candidates
        scores=score_candidates(text,[p for _,p in meanings],enabled=True,threshold=.82)["scores"]
        for index in sorted(scores,key=scores.get,reverse=True):
            if meanings[index][0] not in candidates:
                candidates.append(meanings[index][0])
    chosen = []
    for row in sorted(candidates, key=lambda item: -len(item["phrase"])):
        if len(chosen)+len(manual)>=6:
            break
        try:
            skills.context(owner, manual+[s["id"] for s in chosen]+[row["id"]])
        except ChatError:
            continue
        chosen.append({k:row[k] for k in ("id","title","revision")})
    return chosen


def prepare_image(data):
    if not isinstance(data,str) or len(data)>16*1024*1024:
        raise ChatError("Select an image up to 12 MiB.")
    try:
        source=base64.b64decode(data,validate=True)
        with Image.open(io.BytesIO(source), formats=["PNG","JPEG","WEBP"]) as image:
            if image.width*image.height>20000000 or getattr(image,"is_animated",False):
                raise ChatError("Use a still image up to 20 megapixels.")
            image=ImageOps.exif_transpose(image).convert("RGBA")
            image.info.clear()
            out=io.BytesIO()
            image.save(out,"PNG")
            raw=out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        raise ChatError("Use a valid PNG, JPEG or WebP image.") from None
    if len(raw)>19*1024*1024:
        raise ChatError("The decoded image is too large.")
    return {"name":"Screenshot.png","size":len(raw),
            "part":{"type":"input_image","image_url":"data:image/png;base64,"+base64.b64encode(raw).decode()}},image.size


def profile(dataset):
    """Scan all rows. Quantiles use linear interpolation. No arbitrary code execution."""
    result=[]
    for idx, name in enumerate(dataset.columns):
        values=[]
        missing=0
        for row in dataset.rows:
            value=row[idx] if idx<len(row) else None
            if value is None or not str(value).strip():
                missing+=1
            else:
                v=number(value)
                if v is not None:
                    values.append(v)
        item={"column":str(name)[:140],"missing":missing,"numeric":len(values),
              "other":len(dataset.rows)-missing-len(values)}
        if values:
            values.sort()
            q1,q2,q3=statistics.quantiles(values,n=4,method="inclusive") if len(values)>1 else values*3
            low,high=q1-1.5*(q3-q1),q3+1.5*(q3-q1)
            item.update(q1=q1,q3=q3,deviation=statistics.pstdev(values),minimum=values[0],mean=statistics.fmean(values),median=q2,maximum=values[-1],
                        outliers=sum(n<low or n>high for n in values))
        result.append(item)
    return {"name":dataset.name,"rows":len(dataset.rows),"columns":result}
