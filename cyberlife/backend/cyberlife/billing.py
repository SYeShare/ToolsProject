"""Local estimates, never a provider invoice. Integer nanos avoid float accumulation."""
import csv
import tempfile
from pathlib import Path
import io
import json
import hashlib
from .storage import OWNER,now,encode
from .gateway import normalize_lan_url
from .service import Problem

CURRENCIES=("CNY","USD","JPY","EUR","HKD")
def identity(model):
    return [model["base_url"],model["model_name"]]

def rate_for(db,model):
    if model["provider"]=="mock":
        return None
    row=db.one("SELECT * FROM model_prices WHERE model_id=?",(model["id"],))
    if not row or json.loads(row["target_json"])!=identity(model):
        return None
    return json.loads(row["price_json"])

def cost(rate,a,b,cached):
    if rate is None:
        return None
    cache=rate["cache_mills"]
    if cache is not None and cache!=rate["input_mills"] and cached is None:
        return None
    if cache is None or cached is None:
        return a*rate["input_mills"]+b*rate["output_mills"]
    return (a-cached)*rate["input_mills"]+cached*cache+b*rate["output_mills"]

def money(n):
    if n is None:
        return None
    return str(n//1000000000)+"."+str(n%1000000000).zfill(9)

class Billing:
    def __init__(self,svc):
        self.svc=svc
        self.db=svc.db
        self.limit_file=svc.settings.data_dir/"token-budget.json"
        self.limits=dict(enabled=True,daily_limit=svc.settings.daily_token_limit,
                         monthly_limit=svc.settings.monthly_token_limit,revision=0)
        if self.limit_file.exists():
            saved=json.loads(self.limit_file.read_text(encoding="utf8"))
            if (not isinstance(saved,dict) or saved.keys()!=self.limits.keys()
                    or type(saved["enabled"]) is not bool
                    or type(saved["revision"]) is not int or saved["revision"]<1
                    or any(type(saved[k]) is not int or not 1<=saved[k]<=10**9
                           for k in ("daily_limit","monthly_limit"))):
                raise ValueError("Invalid token-budget.json")
            self.limits=saved

    def save_limits(self,body):
        if body.expected_revision!=self.limits["revision"]:
            raise Problem("REVISION_CONFLICT","预算已更新，请重新载入设置",409)
        updated=dict(enabled=body.enabled,daily_limit=body.daily_limit,
                     monthly_limit=body.monthly_limit,revision=body.expected_revision+1)
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.limit_file.parent,delete=False) as f:
                tmp=Path(f.name)
                f.write(json.dumps(updated).encode())
            tmp.replace(self.limit_file)
        except OSError:
            raise Problem("STORAGE_ERROR","未能保存预算，原设置仍有效",500) from None
        finally:
            if tmp is not None:tmp.unlink(missing_ok=True)
        self.limits=updated

    def remaining(self,stamp):
        if not self.limits["enabled"]:
            return float("inf")
        totals=self.token_usage(stamp)
        return min(self.limits["daily_limit"]-totals["global_daily_reserved"],
                   self.limits["monthly_limit"]-totals["global_monthly_reserved"])


    def lan(self):
        row=self.db.one("SELECT * FROM lan_settings WHERE owner_id=?",(OWNER,))
        return {"revision":row["revision"],"urls":json.loads(row["urls_json"]) if row["urls_json"] is not None else list(self.svc.settings.trusted_lan_base_urls),"managed":row["urls_json"] is not None}

    def save_lan(self,urls,rev):
        try:
            normalized=list(dict.fromkeys(normalize_lan_url(x) for x in urls))
        except ValueError:
            raise Problem("INVALID_ARGUMENT","仅允许明确的私有IPv4地址、端口及API Base URL，不可填写 /keys") from None
        with self.db.tx():
            old=self.lan()
            if old["revision"]!=rev:
                raise Problem("REVISION_CONFLICT","局域网配置已变化",409)
            removed=set(old["urls"])-set(normalized)
            for url in removed:
                self.db.execute("UPDATE model_profiles SET enabled=0,revision=revision+1 WHERE owner_id=? AND base_url=?",(OWNER,url))
            self.db.execute("UPDATE lan_settings SET urls_json=?,revision=revision+1 WHERE owner_id=?",(encode(normalized),OWNER))
        self.svc.gateway.lan_urls=tuple(normalized)
        return self.lan()

    def price(self,mid):
        m=self.svc.model(mid)
        row=self.db.one("SELECT revision FROM model_prices WHERE model_id=?",(mid,))
        return {"revision":row["revision"] if row else 0,"price":rate_for(self.db,m),"target":identity(m)}

    def save_price(self,mid,model_revision,rev,price):
        with self.db.tx():
            m=self.svc.model(mid)
            if m["provider"]=="mock":
                raise Problem("INVALID_ARGUMENT","Mock不计费")
            if m["revision"]!=model_revision or self.price(mid)["revision"]!=rev:
                raise Problem("REVISION_CONFLICT","模型或价格已修改",409)
            # Null explicitly disables pricing without deleting the revision.
            self.db.execute("INSERT INTO model_prices VALUES(?,?,?,?,?) ON CONFLICT(model_id) DO UPDATE SET target_json=excluded.target_json,price_json=excluded.price_json,revision=excluded.revision,updated_at=excluded.updated_at",(mid,encode(identity(m)),encode(price),rev+1,now()))
        return self.price(mid)

    def budgets(self):
        return {"items":[{"currency":r["currency"],"daily":money(r["daily_nanos"]),"monthly":money(r["monthly_nanos"]),"revision":r["revision"]} for r in self.db.all("SELECT * FROM money_budgets ORDER BY currency")]}

    def set_budget(self,currency,rev,daily,monthly):
        with self.db.tx():
            row=self.db.one("SELECT revision FROM money_budgets WHERE currency=?",(currency,))
            if (row["revision"] if row else 0)!=rev:
                raise Problem("REVISION_CONFLICT","金额预算已变化",409)
            self.db.execute("INSERT INTO money_budgets VALUES(?,?,?,?) ON CONFLICT(currency) DO UPDATE SET daily_nanos=excluded.daily_nanos,monthly_nanos=excluded.monthly_nanos,revision=excluded.revision",(currency,daily,monthly,rev+1))
        return self.budgets()

    def token_usage(self,stamp):
        # 两张表各汇总一次，使用同一 UTC 日期。渠道调用结果未知时也要保留占用。
        totals=self.db.one("""
            SELECT * FROM (
                SELECT COALESCE(SUM(CASE WHEN created_at LIKE :day THEN reserved_tokens END),0) AS daily_reserved,
                       COALESCE(SUM(reserved_tokens),0) AS monthly_reserved
                FROM usage WHERE created_at LIKE :month
            ) CROSS JOIN (
                SELECT COALESCE(SUM(CASE WHEN created_at LIKE :day THEN tokens END),0) AS channel_daily_reserved,
                       COALESCE(SUM(tokens),0) AS channel_monthly_reserved
                FROM channel_model_attempts WHERE created_at LIKE :month
            )
        """,{"day":stamp[:10]+"%","month":stamp[:7]+"%"})
        for key,prefix in (("daily",stamp[:10]),("monthly",stamp[:7])):
            totals["life_"+key+"_reserved"]=self.life_spend(prefix)
        totals["global_daily_reserved"]=totals["life_daily_reserved"]+totals["daily_reserved"]+totals["channel_daily_reserved"]
        totals["global_monthly_reserved"]=totals["life_monthly_reserved"]+totals["monthly_reserved"]+totals["channel_monthly_reserved"]
        return totals

    def check_token_budget(self,amount,stamp,message):
        if amount>self.remaining(stamp):
            raise Problem("BUDGET_EXCEEDED",message,429)

    def reserve(self,usage_id,turn,amount,stamp):
        snap=json.loads(self.db.one("SELECT model_snapshot_json FROM turns WHERE id=?",(turn,))["model_snapshot_json"])
        model=snap["model"]
        if model["provider"]=="mock":
            return
        rate,currency,reserve=self.check_money(model,amount,stamp,"vision_guard" in snap)
        self.db.execute("INSERT INTO billing_entries VALUES(?,?,?,?,?,?,?)",(usage_id,encode(rate),currency,reserve,None,None,"live"))

    def life_spend(self,prefix,currency=None):
        life=getattr(self.svc,"life",None)
        if not life:return 0
        return sum(row.get(currency or "tokens",0) for day,row in life.data.spending.items() if day.startswith(prefix))

    def check_money(self,model,amount,stamp,vision=False):
        rate=None if vision else rate_for(self.db,model)
        if rate is None and self.db.one("SELECT currency FROM money_budgets WHERE daily_nanos IS NOT NULL OR monthly_nanos IS NOT NULL LIMIT 1"):
            raise Problem("PRICE_REQUIRED","已启用金额预算，外部模型须配置有效价格",429)
        currency=rate["currency"] if rate else None
        reserve=amount*max(rate["input_mills"],rate["output_mills"],rate["cache_mills"] or 0) if rate else None
        budget=self.db.one("SELECT * FROM money_budgets WHERE currency=?",(currency,)) if rate else None
        if budget:
            for prefix,limit in ((stamp[:10],budget["daily_nanos"]),(stamp[:7],budget["monthly_nanos"])):
                if limit is None:
                    continue
                values=self.db.all("SELECT COALESCE(b.cost_nanos,b.reserved_nanos) AS n FROM billing_entries b JOIN usage u ON u.id=b.usage_id WHERE b.currency=? AND u.created_at LIKE ?",(currency,prefix+"%"))
                channel_reserved=self.db.one("SELECT COALESCE(SUM(nanos),0) n FROM channel_model_attempts WHERE currency=? AND created_at LIKE ?",(currency,prefix+"%"))["n"]
                if sum(v["n"] or 0 for v in values)+channel_reserved+self.life_spend(prefix,currency)+reserve>limit:
                    raise Problem("MONEY_BUDGET_EXCEEDED","本地预估金额预算不足",429)
        return rate,currency,reserve

    def settle(self,turn,usage):
        a,b=usage[:2]
        cached=usage[2] if len(usage)==3 else None
        row=self.db.one("SELECT b.* FROM billing_entries b JOIN usage u ON u.id=b.usage_id WHERE u.turn_id=?",(turn,))
        n=cost(json.loads(row["price_json"]),a,b,cached) if row else None
        self.db.execute("UPDATE usage SET status='reported',input_tokens=?,output_tokens=?,reserved_tokens=?,estimated_cost=?,currency=? WHERE turn_id=?",(a,b,a+b,n/1000000000 if n is not None else None,row["currency"] if row else None,turn))
        if row:
            self.db.execute("UPDATE billing_entries SET cached_tokens=?,cost_nanos=? WHERE usage_id=?",(cached,n,row["usage_id"]))

    def rows(self,period):
        stamp=now()
        prefix=stamp[:10] if period=="today" else stamp[:7] if period=="month" else ""
        return self.db.all("SELECT u.id,u.created_at,u.status,u.input_tokens,u.output_tokens,t.character_id,json_extract(t.model_snapshot_json,'$.character.name') AS character_name,json_extract(t.model_snapshot_json,'$.model.id') AS model_id,json_extract(t.model_snapshot_json,'$.model.label') AS model_label,json_extract(t.model_snapshot_json,'$.model.model_name') AS model_name,json_extract(t.model_snapshot_json,'$.model.base_url') AS base_url,json_extract(t.model_snapshot_json,'$.model.provider') AS provider,b.currency,b.cost_nanos,b.reserved_nanos,b.cached_tokens,b.source,json_type(t.model_snapshot_json,'$.vision_guard') IS NOT NULL AS vision FROM usage u JOIN turns t ON t.id=u.turn_id LEFT JOIN billing_entries b ON b.usage_id=u.id WHERE u.created_at LIKE ? ORDER BY u.created_at DESC,u.id",(prefix+"%",))

    def summarize(self,rows,dimension=None):
        groups={}
        for r in rows:
            if r["provider"]=="mock":
                continue
            if dimension=="date":
                key=(r["created_at"][:10],)
            elif dimension=="model":
                key=(r["model_id"],r["model_label"],r["model_name"],r["base_url"])
            elif dimension=="character":
                key=(r["character_id"],r["character_name"])
            elif dimension=="supplier":
                key=(r["base_url"],)
            else:
                key=()
            key+=(r["currency"] or "unknown",)
            g=groups.setdefault(key,{"known":0,"unknown":0,"cost":0,"reserved":0,"input_tokens":0,"output_tokens":0})
            g["input_tokens"]+=r["input_tokens"] or 0
            g["output_tokens"]+=r["output_tokens"] or 0
            if r["cost_nanos"] is not None:
                g["known"]+=1;g["cost"]+=r["cost_nanos"]
            else:
                g["unknown"]+=1;g["reserved"]+=r["reserved_nanos"] or 0
        return [{"key":list(k[:-1]),"currency":k[-1],"known":v["known"],"unknown":v["unknown"],"cost":money(v["cost"]) if v["known"] else None,"reserved":money(v["reserved"]),"input_tokens":v["input_tokens"],"output_tokens":v["output_tokens"]} for k,v in sorted(groups.items(),key=lambda x:tuple(str(k) for k in x[0]))]

    def report(self,period,dimension):
        all_rows=self.rows("all")
        stamp=now()
        today=[r for r in all_rows if r["created_at"].startswith(stamp[:10])]
        month=[r for r in all_rows if r["created_at"].startswith(stamp[:7])]
        rows={"today":today,"month":month,"all":all_rows}[period]
        return {"today":self.summarize(today),"month":self.summarize(month),"all":self.summarize(all_rows),"groups":self.summarize(rows,dimension),"rows":len(rows)}

    def backfill(self,mid,revision,model_revision,confirm,preview_token=None):
        model=self.svc.model(mid)
        state=self.price(mid)
        rate=state["price"]
        if not rate or state["revision"]!=revision or model["revision"]!=model_revision:
            raise Problem("REVISION_CONFLICT","价格或模型已变化",409)
        if rate["cache_mills"] is not None and rate["cache_mills"]!=rate["input_mills"]:
            raise Problem("INVALID_ARGUMENT","历史补算仅支持统一输入价格（历史缓存量可能缺失）")
        with self.db.tx():
            rows=[r for r in self.rows("all") if r["model_id"]==mid and [r["base_url"],r["model_name"]]==identity(model) and r["status"]=="reported" and r["cost_nanos"] is None and not r["vision"] and (r["source"] is None or r["currency"] is None)]
            total=sum(cost(rate,r["input_tokens"],r["output_tokens"],None) for r in rows)
            token=hashlib.sha256(encode([mid,revision,model_revision,sorted(r["id"] for r in rows)]).encode()).hexdigest()
            if confirm:
                if preview_token!=token:
                    raise Problem("REVISION_CONFLICT","历史范围已变化，请重新预览",409)
                for r in rows:
                    n=cost(rate,r["input_tokens"],r["output_tokens"],None)
                    self.db.execute("INSERT INTO billing_entries VALUES(?,?,?,?,?,?,?) ON CONFLICT(usage_id) DO UPDATE SET price_json=excluded.price_json,currency=excluded.currency,reserved_nanos=NULL,cost_nanos=excluded.cost_nanos,source=excluded.source",(r["id"],encode(rate),rate["currency"],None,n,r["cached_tokens"],"backfill"))
                    self.db.execute("UPDATE usage SET estimated_cost=?,currency=? WHERE id=?",(n/1000000000,rate["currency"],r["id"]))
        return {"count":len(rows),"cost":money(total),"currency":rate["currency"],"applied":confirm,"preview_token":token}

    def export_csv(self,period):
        rows=self.rows(period)
        if len(rows)>100000:
            raise Problem("INVALID_ARGUMENT","导出超过10万条，请缩小日期范围")
        f=io.StringIO(newline="")
        writer=csv.writer(f)
        writer.writerow(["UTC","角色","模型","模型ID","供应商地址","状态","输入Token","输出Token","缓存命中Token","币种","本地估算费用","未结算预留","来源"])
        def safe(v):
            return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@","\t","\r","\n")) else v
        for r in rows:
            writer.writerow([safe(v) for v in [r["created_at"],r["character_name"],r["model_label"],r["model_name"],r["base_url"],r["status"],r["input_tokens"],r["output_tokens"],r["cached_tokens"],r["currency"],money(r["cost_nanos"]),money(r["reserved_nanos"]) if r["cost_nanos"] is None else None,r["source"]]])
        return "\ufeff"+f.getvalue()
