"""Local facts for text chats and autonomous turns. No remote lookups."""
from datetime import timedelta

# HKO calendar, UTC+8 only. https://www.hko.gov.hk/tc/gts/time/calendar/pdf/files/2026.pdf
# https://www.hko.gov.hk/tc/gts/time/calendar/pdf/files/2027.pdf
TERMS="小寒 大寒 立春 雨水 惊蛰 春分 清明 谷雨 立夏 小满 芒种 夏至 小暑 大暑 立秋 处暑 白露 秋分 寒露 霜降 立冬 小雪 大雪 冬至".split()
DAYS={
    2026:(5,20,4,18,5,20,5,20,5,21,5,21,7,23,7,23,7,23,8,23,7,22,7,22),
    2027:(5,20,4,19,6,21,5,20,6,21,6,21,7,23,8,23,8,23,8,23,7,22,7,22),
}


def calendar_note(local):
    note=local.strftime("%Y-%m-%d %H:%M %z")+" 星期"+"一二三四五六日"[local.weekday()]
    for delta,label in enumerate(("今天","明天")):
        day=local+timedelta(days=delta)
        if day.utcoffset()==timedelta(hours=8) and day.year in DAYS:
            start=2*(day.month-1)
            term=next((TERMS[i] for i in (start,start+1) if DAYS[day.year][i]==day.day),"无节气")
            note+=f"，{label}{term}"
    return note+"。没有可靠资料时不要猜节气或当地天气。"


def memory_note(mode,guard):
    if guard is None:
        return "记忆关闭" if mode=="off" else "本轮未授权引用长期记忆"
    count=len(guard["memories"])
    note=f"本轮已提供 {count} 条长期记忆" if count else "本轮没有匹配且允许提供的长期记忆"
    return note+("，已提供关系资料" if guard["relation"] else "")


def chat_note(local,status):
    return ("\n当前时间 "+calendar_note(local)+"\n"+status+
            "。仅在相关时说明：应用保存同一会话的聊天，重开可接续，长历史可能截断。"
            "获准后可引用相关已审核记忆，同角色私聊可引用获准的角色记忆，不继承旧聊天全文。不要说每轮清空或承诺永久记得。")
