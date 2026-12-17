"""Licensed, bounded source acquisition for owner-triggered media requests.
No preview scraping, no local fallback, no image generation, no unverified rights.
"""
from __future__ import annotations
import hashlib,json,re,time
from pathlib import Path
from urllib.parse import urlsplit,quote_plus
from stock_media import StockCandidate, download_stock_file
from config import BASE_DIR

LICENSES={"pixabay":"https://pixabay.com/service/license-summary/",
          "pexels":"https://www.pexels.com/license/"}
HOSTS={"pixabay":{"pixabay.com","www.pixabay.com","cdn.pixabay.com"},
       "pexels":{"pexels.com","www.pexels.com","images.pexels.com","videos.pexels.com"},
       "wikimedia":{"commons.wikimedia.org","upload.wikimedia.org"}}
PAGE_HOSTS={"pixabay":{"pixabay.com","www.pixabay.com"},
            "pexels":{"pexels.com","www.pexels.com"},"wikimedia":{"commons.wikimedia.org"}}
CACHE_DIR=BASE_DIR/"state"/"stock-cache"
def allowed_url(url,hosts):
    p=urlsplit(url or "")
    return p.scheme=="https" and p.hostname in hosts and not p.username and not p.password
def select_license(c):
    if c.provider not in HOSTS or not c.author.strip() or not allowed_url(c.page_url,PAGE_HOSTS[c.provider]) or not allowed_url(c.download_url,HOSTS[c.provider]):
        raise RuntimeError("Нет проверяемого автора или официального адреса исходника")
    if c.provider in LICENSES:
        return LICENSES[c.provider]
    if c.license_name.strip().lower() in {"cc0","cc0 1.0","cc0 1.0 universal"} and c.license_url=="https://creativecommons.org/publicdomain/zero/1.0/":
        return c.license_url
    raise RuntimeError("Лицензия конкретного медиа не доказана без дополнительных условий")

def normalize_source(url):
    p=urlsplit(url);return p.hostname.removeprefix("www.")+p.path.rstrip("/")
def _cache_api(stock,provider,query,kind):
    cache_key=hashlib.sha256((provider+"|"+kind+"|"+query).encode()).hexdigest()
    path=CACHE_DIR/(cache_key+".json")
    if provider=="pixabay" and path.is_file():
        try:
            data=json.loads(path.read_text())
            if 0<=time.time()-data["timestamp"]<86400:
                return [StockCandidate(**c) for c in data["candidates"]],True
        except (ValueError,TypeError,KeyError,OSError):
            pass
    found=getattr(stock,"_search_"+provider)(query,kind)
    if provider=="pixabay":
        from dataclasses import asdict
        CACHE_DIR.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix(".tmp")
        temp.write_text(json.dumps({"timestamp":time.time(),"candidates":[asdict(c) for c in found]},ensure_ascii=False))
        temp.replace(path)
    return found,False

def acquire_verified(stock,queries,kind,workdir,checkpoint,excluded_hashes=(),excluded_refs=()):
    """At most 3 owner-derived queries; materialize 2–5 actual eligible choices."""
    excluded_h=set(excluded_hashes)|stock.used_hashes
    excluded_u={normalize_source(u) for u in excluded_refs if u.startswith("https://")}
    excluded_u|={normalize_source(u) for u in stock.used_urls if u.startswith("https://")}
    candidates=[]; searches=[]; refs=set(); downloaded_hashes=set()
    # Unsplash API guidelines disallow automated use. Other catalog scrapes lack individual proof.
    limit=5 if kind=='photo' else 3
    unique_queries=list(dict.fromkeys(queries))[:3]
    for position,q in enumerate(unique_queries):
        # Reserve one slot for each later search idea; avoid three near-identical picks from query one.
        target=limit if position==len(unique_queries)-1 else min(limit,len(candidates)+(2 if kind=='photo' else 1))
        for provider in ("pixabay","pexels","wikimedia"):
            if kind=="video" and provider=="wikimedia":continue
            checkpoint()
            try:found,cached=_cache_api(stock,provider,q,kind)
            except Exception as e:
                searches.append({"provider":provider,"completed":False,"reason":type(e).__name__,"query":q})
                continue
            base=("https://pixabay.com/"+("images/search/" if kind=="photo" else "videos/search/") if provider=="pixabay"
                  else "https://www.pexels.com/"+("search/" if kind=="photo" else "search/videos/") if provider=="pexels"
                  else "https://commons.wikimedia.org/w/index.php")
            rec={"provider":provider,"query":q,"search_url":base+"?q="+quote_plus(q),
                 "completed":True,"observation":f"Official API returned {len(found)} candidates after basic filters; cache_24h={cached}. Only downloaded and visually inspected files may be eligible.","candidates":[]}
            searches.append(rec)
            # One retrieval from each source per query; no bulk downloads.
            for cand in found[:12]:
                if len(candidates)>=target:break
                try:
                    lic=select_license(cand)
                    key=normalize_source(cand.page_url)
                    if key in refs or key in excluded_u:continue
                    if cand.provider=="pixabay" and cand.origin_verified is not True:
                        # Provider allows AI-generated media; require historical camera-source metadata or an explicit non-AI flag.
                        continue
                    if kind=="video" and cand.provider not in ("pixabay","pexels"):continue
                    checkpoint()
                    path,sha,size=download_stock_file(cand.download_url,kind,Path(workdir),"source-"+str(len(candidates)+1),session=stock.session,allowed_hosts=HOSTS[provider])
                    if sha in excluded_h or sha in downloaded_hashes:
                        path.unlink(missing_ok=True);continue
                    cand.local_path=str(path);cand.sha256=sha;cand.bytes_size=size;cand.license_url=lic
                    refs.add(key);downloaded_hashes.add(sha);candidates.append(cand)
                    rec["candidates"].append({"url":cand.page_url,"disposition":"rejected","reason":"Downloaded; independent source inspection still pending.", "downloaded_sha256":sha})
                    if len(candidates)>=target:break
                except Exception:
                    continue
        completed={s["provider"] for s in searches if s["completed"]}
        if len(candidates)>=limit and (kind=="video" or len(completed)>=2):break
    if kind=="photo" and len({s["provider"] for s in searches if s["completed"]})<2:
        raise RuntimeError("Нет двух завершённых поисков по разным лицензированным фотобанкам")
    if len(candidates)<2:raise RuntimeError("Нет двух разных скачанных источников с доказанными правами и происхождением")
    return candidates,searches
