import unicodedata
import re
import math
from collections import Counter

def terms(text):
    text=unicodedata.normalize('NFKC',text).casefold()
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

# Small local synonym categories, not embeddings or AI semantic understanding.
CATEGORIES=(
    ("爱好","兴趣","喜好","喜欢","偏好","最爱","不喜欢","讨厌","热爱","擅长"),
    ("习惯","通常","经常","每天","每周","作息"),
    ("工作","职业","公司","上班","开发","项目"),
    ("家乡","住址","住在","来自","出生"),
    ("生日","年龄","岁","出生"),
    ("计划","打算","目标","希望","准备"),
)
def normalize(text):
    return re.sub(r"\s+","",unicodedata.normalize("NFKC",text).casefold()).strip("。！？!?.")

def categories(text):
    return {i for i,words in enumerate(CATEGORIES) if any(w in text for w in words)}

# Curated concepts supplement lexical vectors; no neural embedding or network.
CONCEPTS=(
    ("羽毛球","badminton","打羽毛球"),
    ("电影","影片","影视","movie","film"),
    ("科幻","科学幻想","sci-fi","science fiction"),
    ("摄影","拍照","照相","photography"),
    ("跑步","慢跑","跑步运动","jogging","running"),
    ("编程","写代码","软件开发","coding","programming"),
    ("音乐","听歌","歌曲","music"),
    ("旅行","旅游","出游","travel"),
    ("读书","阅读","看书","reading"),
    ("咖啡","coffee"),
    ("健身","锻炼","运动","workout","exercise"),
)
def features(text):
    text=unicodedata.normalize("NFKC",text).casefold()
    result=terms(text)
    result.update("concept:"+str(i) for i,words in enumerate(CONCEPTS) if any(w in text for w in words))
    return result

def vector_score(q,doc,weights):
    shared=q & doc
    if not shared:
        return 0.0
    numerator=sum(weights[t]**2 for t in sorted(shared))
    denominator=math.sqrt(sum(weights[t]**2 for t in sorted(q))*sum(weights[t]**2 for t in sorted(doc)))
    return numerator/denominator if denominator else 0.0

def relevant(rows,query,limit=3,max_bytes=2048):
    cats=categories(query)
    broad=bool(re.search(r"(记得我|了解我什么|关于我的记忆|你记得什么|你知道我什么|你对我了解|我的爱好|我喜欢什么|我的兴趣|我的习惯)",normalize(query)))
    q=features(query)
    docs=[features(row["content"]) for row in rows]
    df=Counter(t for doc in docs for t in doc)
    weights={t:(1+math.log((len(rows)+1)/(df[t]+1)))*(2 if t.startswith("concept:") else 1) for t in set(df)|q}
    ranked=[(round(vector_score(q,doc,weights)*10,8)+3*len(cats & categories(row["content"]))+int(broad),row) for row,doc in zip(rows,docs)]
    ranked.sort(key=lambda pair:(pair[0],pair[1]["updated_at"],pair[1]["id"]),reverse=True)
    result=[]
    remaining=max_bytes
    seen=set()
    for score,row in ranked:
        if not score or len(result)>=limit:
            break
        key=normalize(row["content"])
        if key in seen:
            continue
        size=len(row["content"].encode("utf-8"))
        if size<=remaining:
            result.append(row)
            seen.add(key)
            remaining-=size
    return result
