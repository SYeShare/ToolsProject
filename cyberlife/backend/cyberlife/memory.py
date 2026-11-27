import re

def terms(text):
    text=text.lower()
    words=set(re.findall(r"[a-z0-9_]{2,}",text))
    for part in re.findall(r"[\u3400-\u9fff]+",text):
        words.update(part[i:i+2] for i in range(len(part)-1))
    return words

def candidate(text):
    # Explicit local extraction only; no model or network.
    text=text.strip()
    if len(text)>1000:
        return None
    return text if re.match(r"^(我喜欢|我不喜欢|我习惯|我通常|我希望|我最近|我的爱好|我更喜欢|我计划)",text) else None

def relevant(rows,query,limit=3,max_bytes=2048):
    keys=terms(query)
    ranked=[(len(keys & terms(row["content"])),row) for row in rows]
    ranked.sort(key=lambda pair:(pair[0],pair[1]["updated_at"],pair[1]["id"]),reverse=True)
    result=[]
    remaining=max_bytes
    for score,row in ranked:
        if not score or len(result)>=limit:
            break
        size=len(row["content"].encode("utf-8"))
        if size<=remaining:
            result.append(row)
            remaining-=size
    return result
