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
    # 仅在本地按规则提取候选，不调用模型或联网。
    text=text.strip()
    if len(text)>1000:
        return None
    return text if re.match(r"^(我喜欢|我不喜欢|我习惯|我通常|我希望|我最近|我的爱好|我更喜欢|我计划)",text) else None

# 本地同类词用于匹配爱好、习惯等主题。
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

# 补充少量中英文同义词，减少不同说法造成的漏选。
CONCEPTS=(
    ("羽毛球","badminton","打羽毛球"),
    ("电影","影片","影视","movie","film"),
    ("科幻","科学幻想","sci-fi","science fiction"),
    ("跑步","慢跑","跑步运动","jogging","running"),
    ("编程","写代码","软件开发","coding","programming"),
    ("音乐","听歌","歌曲","music"),
    ("旅行","旅游","出游","travel"),
    ("读书","阅读","看书","reading"),
    ("咖啡","coffee"),
    ("健身","锻炼","运动","workout","exercise"),
    ("面试","应聘","复试","interview"),
    ("调试设备","设备调试","调机","现场联调"),
    ("拍摄","相机","摄影","拍照","照相","photography"),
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

def discovery_topic(content):
    # Role opinions, template wording and source IDs are not topical evidence.
    header,sep,body=content.partition("】")
    fields=header.rsplit("·",2)
    subject=fields[-2] if len(fields)==3 else ""
    title=body.partition("角色当时的想法")[0].removeprefix("当时看到的搜索摘要标题")
    return (subject+" "+title).strip() if sep else ""


def discovery_match(q,doc):
    shared=(q & doc)-{"什么","怎么","每天","就是","还是","一个","感觉","想法","好像","看到","可以",
                      "你能","这个","内容","视频","链接","看看","最近","今天","知道","真的","这种","喜欢"}
    return len(shared)>=2 or any(t.startswith("concept:") or len(t)>=3 for t in shared) or (bool(shared) and len(q)<=2)


def relevant(rows,query,limit=3,max_bytes=2048):
    linked=bool(re.search(r"https?://",query,re.I))
    if linked:
        query=re.sub(r"https?://[^\s<>，。！？]+"," ",query,flags=re.I)
        query=re.sub(r"(?:你能|能不能|可以)?(?:看到|打开|读到|看看|总结|分析)(?:这条|这个|这篇)?(?:内容|链接|文章|网页)?(?:吗|么)?|的回答\s*-\s*知乎"," ",query)
        if not terms(query):
            return []
    # 仅整句要求综合回顾时允许用最近记忆兜底。“记得我的生日吗”仍须匹配生日。
    broad=re.fullmatch(
        r"(?:你|您)?还?(?:记得我(?:什么|哪些事)?|了解我什么|关于我的记忆|记得什么|知道我什么|对我了解(?:多少|什么)?)[吗呢么呀啊]?",
        normalize(query),
    ) is not None
    # Keep role discoveries separate from user preferences and generic recall.
    discovery=re.fullmatch(
        r"(?:你|你们)?(?:最近|这几天|今天|这两天)?(?:有|有没有|发现了|刷到|刷到了|看到|看到了)"
        r"(?:什么|啥|哪些)?(?:有意思的|好玩的|好看的|有趣的)?(?:新发现|新鲜事|视频|内容|东西)?(?:吗|呢|呀|啊)?",
        normalize(query))
    asking=bool(discovery and re.search(r"发现|新鲜事|刷到|有意思|好玩|有趣|视频|好看",query))
    if asking:
        found=[r for r in rows if r["content"].startswith("【角色新发现｜")]
        if found:
            latest=max(found,key=lambda r:(r["content"].split("｜")[1],r["updated_at"]))
            return [latest] if limit>0 and len(latest["content"].encode())<=max_bytes else []
    cats=set() if linked else categories(query)
    # 问句中的“我的”等不能单独作为命中依据，空格防止两侧文字拼出新词。
    topic=re.sub(r"(?:你|您)?还?(?:记得|知道|了解)|我的|是?(?:什么|哪些|多少)", " ", query)
    q=features(topic)
    filtered=[]
    docs=[]
    for row in rows:
        content=row["content"]
        if content.startswith("【角色新发现｜"):
            if broad or "我的" in query or "我喜欢" in query:
                continue
            content=discovery_topic(content)
        doc=features(content)
        if (linked or row["content"].startswith("【角色新发现｜")) and not discovery_match(q,doc):
            continue
        filtered.append(row)
        docs.append(doc)
    rows=filtered
    # Specific topics should not pull in every memory sharing a generic preference.
    concepts={term for term in q if term.startswith("concept:")}
    if concepts and not broad:
        matching=[(row,doc) for row,doc in zip(rows,docs) if concepts & doc]
        if matching:
            rows,docs=zip(*matching)
    df=Counter(t for doc in docs for t in doc)
    weights={t:(1+math.log((len(rows)+1)/(df[t]+1)))*(2 if t.startswith("concept:") else 1) for t in set(df)|q}
    ranked=[]
    for row,doc in zip(rows,docs):
        content=row["content"]
        if content.startswith("【角色新发现｜"):
            content=discovery_topic(content)
        score=round(vector_score(q,doc,weights)*10,8)+3*len(cats & categories(content))+int(broad)
        ranked.append((score,row))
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
