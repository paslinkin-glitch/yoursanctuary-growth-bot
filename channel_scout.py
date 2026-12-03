"""Public editorial partner research. No messages to third parties."""
import json, re, argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
from config import env
from telegram_client import TelegramAPI

STATE=Path("state/channel-scout.json")
OUT=Path("state/channel-scout-report.json")
SEEDS="pavelkosenkophoto okolofoto projectionmedia sarakhanovinspiration Photoulove sredafilmlab dehancer framewayclub evgenyfeldman photoapparat kamill_cinema alisatells watch_once takeonemovie IZOmozga skopishe".split()
TOPICS={
 "кино":("кинематограф кино операторск монтаж фильм киноязык cinematography", "короткий этюд о свете и композиции кадра"),
 "фотография":("фотограф пейзаж природа цветокоррекц фотопроект photography", "визуальный этюд о природном свете и цвете"),
 "моушн":("моушн моушен motion анимаци типографик vfx", "motion-эксперимент и разбор композиции"),
 "искусство":("визуальн искусств дизайн график арт худож visual", "авторский визуальный эксперимент с пояснением художественной идеи"),
}
HANDLE=re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
def fetch(url):
    try:
        r=requests.get(url,timeout=(4,10),headers={"User-Agent":"YoursanctuaryEditorialScout/1.0"},allow_redirects=False)
        if r.status_code==200 and len(r.content)<4_000_000:
            return BeautifulSoup(r.content,"html.parser")
    except requests.RequestException:
        pass
    return None
def count(s):
    m=re.fullmatch(r"([\d.,\s]+)\s*([KMКМ]?)",s.strip(),re.I)
    if not m:return None
    n=m[1].replace(" ","").replace("\u00a0","")
    try:
        return int(float(n.replace(",","."))*(1000 if m[2].upper() in ("K","К") else 1000000)) if m[2] else int(n.replace(",",""))
    except ValueError:return None
def discover_links(soup):
    if soup is None:return []
    result=[]
    for a in soup.select("a[href]"):
        u=urlparse(a["href"])
        if u.hostname in ("t.me","telegram.me"):
            h=u.path.strip("/").removeprefix("s/").split("/")[0]
        elif u.hostname in (None,"tgstat.ru") and u.path.startswith("/channel/@"):
            h=u.path.split("/")[2].removeprefix("@")
        else:continue
        if HANDLE.fullmatch(h) and h.lower() not in ("share","joinchat","login","proxy"):
            result.append(h.lower())
    return list(dict.fromkeys(result))
# These are editorial allocation targets, not measured audience demographics.
QUOTAS={"искусство":4,"фотография":3,"кино":1,"моушн":1,"философия":1}
TOPICS["философия"]=("эстетик философ созерц внимани смысл искусств", "визуальное эссе о восприятии пространства")
# Only a contact explicitly advertised for collaboration in the public description.
def public_contact(desc,h):
    if desc is None:return None
    for line in desc.get_text("\n",strip=True).splitlines():
        label=re.sub(r"@[A-Za-z0-9_]+|(?:https?://)?t\.me/[^\s]+|https?://[^\s]+","",line)
        if not re.search(r"сотруднич|реклам|контакт|связь|по вопрос|collab|contact|inquir",label,re.I):continue
        handles=re.findall(r"@([A-Za-z][A-Za-z0-9_]{4,31})|(?:https?://)?t\.me/([A-Za-z][A-Za-z0-9_]{4,31})",line)
        for a,b in handles:
            handle=(a or b).lower()
            if handle!=h.lower():return "https://t.me/"+handle
    # Telegram may render link text on a separate line, so use explicit contact anchor text.
    for a in desc.select("a[href]"):
        if not re.search(r"сотруднич|реклам|контакт|связь|collab|contact",a.get_text(" ",strip=True),re.I):continue
        u=urlparse(a["href"])
        h2=u.path.strip("/")
        if u.hostname=="t.me" and HANDLE.fullmatch(h2) and h2.lower()!=h.lower():return "https://t.me/"+h2
    return None

def select_rows(rows,limit=10):
    ranked=sorted(rows,key=lambda r:(r["score"],r["views"] or 0),reverse=True)
    selected=[]
    for topic,n in QUOTAS.items():
        selected.extend([r for r in ranked if r["topic"]==topic][:n])
    used={r["handle"] for r in selected}
    selected.extend([r for r in ranked if r["handle"] not in used][:max(0,limit-len(selected))])
    return sorted(selected[:limit],key=lambda r:r["score"],reverse=True)

def scan(h):
    s=fetch("https://t.me/s/"+h)
    if s is None:return None,[]
    header=s.select_one(".tgme_channel_info")
    if not header:return None,[]
    title=header.select_one(".tgme_channel_info_header_title")
    desc=header.select_one(".tgme_channel_info_description")
    name=title.get_text(" ",strip=True) if title else h
    description=desc.get_text(" ",strip=True) if desc else ""
    followers=None
    for c in header.select(".tgme_channel_info_counter"):
        t=c.select_one(".counter_type");v=c.select_one(".counter_value")
        if t and v and "subscriber" in t.get_text(" ",strip=True).lower():
            followers=count(v.get_text(" ",strip=True))
    now=datetime.now(timezone.utc);posts=[]
    for p in s.select(".tgme_widget_message[data-post]")[-20:]:
        pid=p.get("data-post","");stamp=p.select_one("time[datetime]")
        if not stamp or not re.fullmatch(re.escape(h)+r"/\d+",pid,re.I):continue
        try:d=datetime.fromisoformat(stamp["datetime"].replace("Z","+00:00"))
        except ValueError:continue
        if d.tzinfo is None or not now-timedelta(days=45)<=d<=now+timedelta(hours=1):continue
        node=p.select_one(".tgme_widget_message_text");v=p.select_one(".tgme_widget_message_views")
        posts.append((d,node.get_text(" ",strip=True) if node else "",pid,count(v.get_text(strip=True)) if v else None))
    text=(name+" "+description+" "+" ".join(p[1] for p in posts)).lower()
    scores={k:sum(text.count(w) for w in words.split()) for k,(words,_) in TOPICS.items()}
    topic=max(scores,key=scores.get)
    if scores[topic]<2:return None,[]
    links=discover_links(s)[:12]
    if not followers or not 200<=followers<=5000 or len(posts)<3 or max(p[0] for p in posts)<now-timedelta(days=14):return None,links
    if any(x in (name+" "+description).lower() for x in ("вакансии","ставки","криптовалют","психотерап","психологическ","психиатр")):return None,links
    words,offer=TOPICS[topic]
    evidence=max(posts,key=lambda p:(sum(w in p[1].lower() for w in words.split()),p[0]))
    if not any(w in evidence[1].lower() for w in words.split()):return None,links
    views=[p[3] for p in posts if p[3] is not None and now-p[0]>=timedelta(hours=24)]
    contact=public_contact(desc,h)
    observed=round(median(views)) if views else None
    ratio=round(observed/followers*100,1) if observed is not None else None
    # Prefer concrete visual/editorial fit and reachable contacts; reach is a secondary signal.
    hits=[w for w in words.split() if w in evidence[1].lower()][:3]
    excerpt=re.sub(r"\s+"," ",evidence[1]).strip()[:130]
    score=min(scores[topic],20)+min(len(posts),10)+(12 if contact else 0)+min((ratio or 0)/4,8)
    return dict(handle=h,title=name[:100],followers=followers,topic=topic,offer=offer,last_post=max(p[0] for p in posts).date().isoformat(),views=observed,view_n=len(views),ratio=ratio,contact=contact,evidence="https://t.me/"+evidence[2],excerpt=excerpt,match=hits,score=round(score,2)),links
def prepare():
    state=json.loads(STATE.read_text()) if STATE.exists() else {"dates":{},"sent":[],"pool":[]}
    day=datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    if day in state["dates"]:
        print("SCOUT_ALREADY_CLAIMED");return
    with ThreadPoolExecutor(max_workers=4) as ex:
        directories=list(ex.map(fetch,["https://tgstat.ru/"+c+"?page="+str(p) for c in ("design","art","video") for p in (2,3,4)]))
        pool=list(dict.fromkeys(state.get("pool",[])+[h.lower() for h in SEEDS]+[h for s in directories for h in discover_links(s)]))
        excluded=set(state["sent"])
        candidates=[h for h in pool if h not in excluded][:75]
        first=list(ex.map(scan,candidates))
        linked=list(dict.fromkeys(h for _,ls in first for h in ls))
        more=[h for h in linked if h not in set(candidates)|excluded][:35]
        second=list(ex.map(scan,more))
    rows=select_rows([r for r,_ in first+second if r])
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps({"date":day,"checked":len(candidates)+len(more),"rows":rows},ensure_ascii=False,indent=2))
    state["dates"][day]="claimed"
    state["sent"]+= [r["handle"] for r in rows]
    ledger=state.setdefault("partners",{})
    for h in state["sent"]:
        ledger.setdefault(h,{"status":"previously_selected","contacted":None,"placement":None,"joins":None})
    for row in rows:
        ledger[row["handle"]]={"status":"selected","selected_date":day,"topic":row["topic"],"title":row["title"],"contact":row["contact"],"evidence":row["evidence"],"contacted":None,"placement":None,"joins":None}
    state["pool"]=list(dict.fromkeys([h for h in pool+linked if h not in set(candidates)|set(more)]+candidates+more))[:500]
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2))
    print("SCOUT_PREPARED",len(rows),"CHECKED",len(candidates)+len(more))
def deliver():
    if not OUT.exists():return
    data=json.loads(OUT.read_text())
    admin=env("TG_ADMIN_CHAT_ID")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin or tg.get_chat(admin).get("type")!="private":raise RuntimeError("Private administrator required")
    rows=data["rows"]
    lines=[f"GROWTH ENGINE · {data['date']}\nПроверено {data['checked']}, отобрано {len(rows)}/10. Только публичные данные."]
    for i,r in enumerate(rows,1):
        views=f"≈{r['views']} просмотров (медиана {r['view_n']} постов)" if r["views"] is not None else "Просмотры не видны"
        ratio=f" · {r['ratio']}% от подписчиков" if r["ratio"] is not None else ""
        contact=r["contact"] or "Не найден в публичном описании"
        reason=", ".join(r["match"])
        lines.append(f"{i}. {r['title']} — ≈{r['followers']}\nhttps://t.me/{r['handle']}\n{r['topic']} · {r['last_post']} · {views}{ratio}\nКонтакт: {contact}\nПочему подходит: общая тема ({reason}); пересечение аудиторий — гипотеза.\nПример: {r['evidence']}\nИдея: {r['offer']}.")
    # One compact digest plus three tailored draft messages, no external outreach.
    for r in sorted(rows,key=lambda r:(bool(r["contact"]),r["score"]),reverse=True)[:3]:
        lines.append(f"Черновик для {r['title']}:\nЗдравствуйте! Готовим авторские визуальные материалы YOURSANCTUARY. В вашей публикации {r['evidence']} обратили внимание на тему: {', '.join(r['match'])}. Предлагаем обсудить {r['offer']} для вашей аудитории с указанием авторства. Если интересно, пришлём пример для оценки.")
    from growth_tracker import report
    lines.append(report(json.loads(STATE.read_text())))
    message="\n\n".join(lines)
    chunks=[];chunk=""
    for line in lines:
        if len(chunk)+len(line)+2>3900:
            chunks.append(chunk);chunk=""
        chunk+=("\n\n" if chunk else "")+line
    if chunk:chunks.append(chunk)
    for chunk in chunks:
        result=tg.send_message(admin,chunk)
        if not result.get("message_id"):raise RuntimeError("Unconfirmed delivery")
        print("SCOUT_SENT",result["message_id"],flush=True)
if __name__=="__main__":
    import sys
    if sys.argv[-1]=="prepare":prepare()
    elif sys.argv[-1]=="deliver":deliver()
    elif sys.argv[-1]=="test":
        assert count("4.13K")==4130 and count("1,234")==1234
        assert public_contact(BeautifulSoup("Сотрудничество: @example_contact","html.parser"),"example")=="https://t.me/example_contact"
        assert public_contact(BeautifulSoup("Читайте @example_contact","html.parser"),"example") is None
        assert len(select_rows([{"handle":"one","topic":"кино","score":10,"views":100}]))==1
        print("SCOUT_TEST_OK")
    else:raise SystemExit("prepare/deliver/test")
