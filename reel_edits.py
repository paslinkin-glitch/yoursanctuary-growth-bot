"""MDS template priority and bounded edits to a verified Telegram draft."""
import json
import re
from pathlib import Path

def is_edit(text):
    return bool(re.search(r"(?i)\bсогласованн?о\s*[,.:—–-]?\s*с\s+замечани(?:ями|ем)\b",text))

def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        return {}

def choose(prompt,route,reports):
    from design_reference import select_reel_template, REELS_DIR
    index=_read(REELS_DIR/"index.json")
    match=re.search(r"(?i)\b[RР](\d{1,2})\b",prompt)
    explicit=f"R{int(match[1]):02d}" if match else route.get("template_id")
    if not explicit:
        explicit=next((c["id"] for c in index if c["name"].casefold() in prompt.casefold()),None)
    mode="ad" if re.search(r"реклам|баннер|промо",prompt,re.I) else "organic"
    card=select_reel_template(mode,prompt,route.get("concept",""),template_id=explicit)
    if explicit and (not card or card["id"]!=f"R{int(str(explicit)[1:]):02d}"):
        raise RuntimeError("Не найден указанный шаблон Reels")
    recent=[]
    for p in sorted(reports.glob("task-*-*.manual-review.json"),reverse=True):
        d=_read(p)
        if d.get("delivery_status")=="verified" and d.get("kind")=="video":
            recent.append(d.get("render_meta",{}))
        if len(recent)>=24:break
    if not card:
        used=[m.get("selection",{}).get("template") for m in recent[:4]]
        pool=[c for c in index if c["mode"]==mode]
        item=min(pool,key=lambda c:used.count(c["id"]))
        card=select_reel_template(mode,prompt,template_id=item["id"])
    if not card:raise RuntimeError("Шаблон Reels недоступен")
    style=dict(card.get("style") or {})
    learned={}
    for meta in recent:
        if meta.get("selection",{}).get("template")!=card["id"]:continue
        for k,v in meta.get("template_feedback",{}).items():
            if k in ("profile","y","ink","grade","size_factor","exposure"):
                learned.setdefault(k,v)
    style.update(learned)
    return dict(card,style=style,learned=learned)

def plan(card,count):
    beats=card.get("beats",[])
    weights=[b.get("seconds_hint",1) for b in beats]
    if count==2:weights=card.get("compact_seconds_hint") or weights
    if len(weights)!=count or not all(isinstance(w,(int,float)) and w>0 for w in weights):return None
    return [{"weight":w,"start_fraction":.15} for w in weights]

def revision(prompt,reports,uid):
    ids=set(re.findall(r"(?<!\d)(\d{9,12})(?!\d)",prompt))
    if len(ids)>1:raise RuntimeError("Укажите один номер исходного ролика")
    old=None
    for p in sorted(reports.glob("task-*-*.manual-review.json"),reverse=True):
        d=_read(p)
        if d.get("kind")!="video" or d.get("delivery_status")!="verified":continue
        if int(d["update_id"])>=uid or (ids and str(d["update_id"]) not in ids):continue
        old=d
        break
    if not old:raise RuntimeError("Не найден доставленный ролик. Укажите номер поручения.")
    meta=old["render_meta"]
    sel=meta.get("selection",{})
    requested=re.search(r"(?i)\b[RР](\d{1,2})\b",prompt)
    if requested and sel.get("template")!=f"R{int(requested[1]):02d}":
        raise RuntimeError("Шаблон не совпадает с исходным. Укажите номер нужного ролика.")
    original=_read(reports/f"task-{old['update_id']}.json").get("route",{})
    style=meta.get("style_recipe",{})
    bbox=meta.get("title_bbox_pct")
    title=sel.get("title",original.get("visual_title","")) if bbox else ""
    if bbox and not title:raise RuntimeError("Не удалось восстановить исходный титр")
    y=style.get("text_position")
    if y is None and bbox:y=min((37,50,62),key=lambda v:abs(v-bbox[1]-bbox[3]/2))
    settings=dict(profile=style.get("title_profile"),grade=style.get("look","mds"),
                  y=y,ink=style.get("text_ink"),size_factor=sel.get("size_factor",1),exposure=sel.get("exposure",0))
    changes={}
    text=re.sub(r'[«"][^»"]+[»"]','',prompt.casefold().replace("ё","е"))
    if re.search(r"не (?:меня|трог|изменя|подним|опуска|увелич|уменьш)",text):
        text=re.sub(r"не (?:меня|трог|изменя|подним|опуска|увелич|уменьш)[^,.!;\n]*","",text)
    if re.search(r"заменить кадр|замени кадр|другой клип|другой шаблон|поменяй местами|ускор|замедл|переход|склейк|длительност|музык",text):
        raise RuntimeError("Эта правка требует изменения монтажа. Исходный ролик сохранён.")
    for key,options in {
        "y":[("выше|подним|вверх",37),("ниже|опуст|вниз",62),("по центру|посередине",50)],
        "ink":[("белым|белый текст|светлый титр","light"),("черным|черный текст|темный титр","dark")],
        "profile":[("manrope|манроп","diary"),("cormorant|корморан","literary"),("inter|интер\\b","direct")],
        "exposure":[("светлее|осветл|слишком темно",.045),("темнее|затемн",-.045)],
        "size_factor":[("крупнее|увеличь шрифт|мелкий текст",1.15),("мельче|меньше|уменьш",.87)]
    }.items():
        hits=[v for pat,v in options if re.search(pat,text)]
        if len(hits)>1:raise RuntimeError("Противоречивые замечания к ролику")
        if hits:changes[key]=hits[0]
    new=re.search(r'(?i)(?:титр|надпись|заголовок|текст)\s*(?:на|:|—)?\s*[«"]([^»"]+)[»"]',prompt)
    if new:
        from media_production import photo_title_valid
        if not photo_title_valid(new[1]):raise RuntimeError("Нужен короткий корректный титр")
        title=new[1]
    if "y" in changes and y is not None:
        if ("ниже" in text and y>=62) or ("выше" in text and y<=37):
            raise RuntimeError("Титр уже на крайней разрешённой позиции шаблона.")
    if not new and not changes:raise RuntimeError("Уточните правку, например «титр ниже и крупнее»")
    for k,lo,hi in [("exposure",-.12,.12),("size_factor",.74,1.35)]:
        if k in changes:changes[k]=max(lo,min(hi,settings[k]+changes[k] if k=="exposure" else settings[k]*changes[k]))
    settings.update(changes)
    if not title and set(changes)-{"exposure"}:raise RuntimeError("Укажите текст титра в кавычках")
    return {"parent":old,"title":title,"subtitle":sel.get("subtitle",original.get("visual_subtitle","")) if bbox else "",
            "brand":sel.get("brand",""),"style":settings,"template":sel.get("template"),
            "feedback":{} if "только для этого" in text or "только в этом" in text else changes}

def restore(runner,rev,work,checkpoint):
    from stock_media import StockCandidate,download_stock_file,OWNER_REJECTED_SHA256
    from licensed_media import HOSTS,select_license
    sources=rev["parent"]["sources"]
    if len(sources)!=len(rev["parent"]["render_meta"]["editorial_timeline"]):
        raise RuntimeError("Не совпадает число исходников")
    clips=[]
    for i,s in enumerate(sources):
        checkpoint(runner)
        c=StockCandidate(provider=s["provider"],kind="video",title="",page_url=s["page_url"],
            download_url=s["download_url"],license_name=s.get("license_name",""),author=s["author"],
            license_url=s["license_url"])
        if select_license(c,runner.stock.session)!=c.license_url or s["sha256"] in OWNER_REJECTED_SHA256:
            raise RuntimeError("Не подтверждены права на исходник")
        path,sha,size=download_stock_file(c.download_url,"video",work,"original-"+str(i),
            session=runner.stock.session,allowed_hosts=HOSTS[c.provider])
        if sha!=s["sha256"]:raise RuntimeError("Исходник изменился. Подмена запрещена.")
        c.local_path=str(path)
        c.sha256=sha
        c.bytes_size=size
        c.origin_verified=True
        clips.append(c)
    return clips
