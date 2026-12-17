"""Local, auditable outcome memory. No model calls, prompts or media in the index."""
from collections import Counter, defaultdict
from pathlib import Path
import hashlib, json, re
from config import BASE_DIR

ROOT=BASE_DIR/"state"/"stock-cache"/"reel-lessons"
REPORTS=BASE_DIR/"reports"/"agent"
RULES={
 "rights":r"логотип|водян|товарн|бренд.{0,8}на |watermark|logo|лицензи|чужо",
 "cut":r"склей|скач|смена сцен|визуальный сбой|переход|рывок|монтажн",
 "focus":r"размыт|резкост|расфокус|blur|фокус",
 "light":r"черн.{0,8}кадр|вспыш|экспози|засвет|темнот",
 "anatomy":r"анатом|пальц|деформац|конечност",
 "type":r"титр|типограф|читаем|контраст|надпис|названи.{0,8}бренд|публичное названи",
 "story":r"драматург|сюжет|сценари|связ[ьи] с продукт|композиц|стил|эстет|похож|повтор|балл|художествен",
 "coverage":r"frame_coverage|неполное|не подтвержден|segments_|unknown",
 "source":r"исходник|поиск|недостаточно клип|сток",
 "transport":r"timeout|http [45]|недоступ|тайм.аут",
 "budget":r"лимит|токен|бюджет|резерв|времен[и]",
 "text":r"подпис|текст|орфограф",
 "format":r"кодек|размер|длительност|ffmpeg|битрейт|разрешени",
}
def causes(reason):
    s=str(reason).casefold().replace("ё","е")
    found=[k for k,p in RULES.items() if re.search(p,s)]
    if found:return found
    return ["other-"+hashlib.sha256(re.sub(r"\d+","#",s).encode()).hexdigest()[:12]]

def load(path):
    try:
        v=json.loads(path.read_text())
        return v if isinstance(v,dict) else {}
    except (ValueError,OSError):return {}

class Memory:
    def __init__(self,uid,root=ROOT,reports=REPORTS,readonly=False):
        self.path=root/f"{uid}.json"
        self.readonly=readonly
        self.rows=load(self.path).get("events",[])
        self.stats=defaultdict(Counter)
        self.accepted_plans=Counter()
        self.counts=Counter()
        self.banned=set()
        self.bad_pairs=set()
        self.tried=Counter()
        self.rejected=set()
        known=set()
        for f in root.glob("*.json"):
            events=load(f).get("events",[])
            if events:known.add(f.stem)
            for e in events:
                self.observe(e,f==self.path)
        # Historical reports have no proof of the outcome of a corrective action.
        for f in reports.glob("task-*.json"):
            if f.name.split("-")[1].split(".")[0] in known:continue
            d=load(f)
            stages=d.get("production_stages") or {}
            if not isinstance(stages,dict):continue
            reasons=[d.get("reason","")]+[r.get("reason","") for r in stages.get("recovery",[]) or [] if isinstance(r,dict)]
            for reason in reasons:
                if isinstance(reason,str) and reason and (d.get("kind")=="video" or re.search("видео|монтаж|рилс|reel|группы|окна|frame_|segments_",reason,re.I) or "editorial_timeline" in d):
                    for part in re.split(r"Попытка \d+,",reason):
                        if part.strip(" ;"):self.counts.update(causes(part))

    def observe(self,e,local):
        if e.get("stage")=="accepted_plan":
            if type(e.get("shots")) is int and 2<=e["shots"]<=8:
                self.accepted_plans[e["shots"]]+=1
            return
        self.counts.update(e["causes"])
        if local and e.get("export"):self.rejected.add(e["export"])
        if e.get("exclude") and e.get("source") and (local or "rights" in e["causes"]):
            self.banned.add(e["source"])
        if e.get("pair"):self.bad_pairs.add(tuple(e["pair"]))
        if e.get("action"):
            for c in e["causes"]:
                if local:self.tried[c,e["action"]]+=1
                if e.get("result") in ("pass","fail"):self.stats[c,e["action"]][e["result"]]+=1

    def save(self):
        if self.readonly:return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"events":self.rows},ensure_ascii=False))
        tmp.replace(self.path)

    def outcome(self,result):
        for row in reversed(self.rows):
            if not row.get("action"):continue
            if row.get("result") or row.get("action")=="untried":break
            row["result"]=result
            for c in row["causes"]:self.stats[c,row["action"]][result]+=1
            self.save()
            break

    def record(self,reason,stage,options=(),**details):
        keys=causes(reason)
        def score(action):
            values=[self.stats[k,action] for k in keys]
            return sum((v["pass"]+1)/(v.total()+2)-.35*self.tried[k,action] for k,v in zip(keys,values))
        action=max(options,key=score) if options else None
        if action=="replace":details["exclude"]=True
        if action=="recut":details["pair"]=None
        event=dict(causes=keys,stage=stage,action=action,**details)
        self.rows.append(event)
        self.observe(event,True)
        self.save()
        return action

    def accepted(self,shots):
        self.outcome("pass")
        self.rows.append(dict(stage="accepted_plan",shots=shots,causes=[]))
        self.save()

    def guidance(self):
        hints={"rights":"проверь даже мелкие марки на одежде и обуви","focus":"чёткий главный объект во всём плане",
               "cut":"совмести свет, направление движения и фокус на стыке","light":"без провалов экспозиции",
               "story":"выразительная смена состояния без повтора сюжета","anatomy":"естественные руки и контакт",
               "type":"резерв под читаемые титры и название бренда","source":"нужны разные роли планов"}
        return ". ".join(hints[k] for k,n in self.counts.most_common() if k in hints)[:260]

    def filter(self,sequences,by,anchor=None):
        def sha(i):return by[i]["source_sha256"]
        choices=[s for s in sequences if not any(sha(i) in self.banned for i in s)
                 and not any((sha(a),sha(b)) in self.bad_pairs for a,b in zip(s,s[1:]))]
        if anchor and choices:
            def cost(s):return abs(len(s)-len(anchor))+sum(i!=j for i,j in zip(s,anchor))
            best=min(map(cost,choices))
            choices=[s for s in choices if cost(s)==best]
        # Tie-break only among feasible, inspected plans. Never reuse footage here.
        return sorted(choices,key=lambda seq:-self.accepted_plans[len(seq)])

def target(exc,meta,selected):
    import bisect
    frame=getattr(exc,"frame_number",None)
    if type(frame)!=int or frame<0:return None
    pos=bisect.bisect_right([round(t*30) for t in meta["cut_times"]],frame)
    return pos if pos<len(selected) else None
