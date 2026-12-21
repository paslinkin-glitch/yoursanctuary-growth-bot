"""Licensed, bounded source acquisition for owner-triggered media requests.
No preview scraping, no local fallback, no image generation, no unverified rights.
"""
from __future__ import annotations
import hashlib,html,json,re,time
from pathlib import Path
from html.parser import HTMLParser
from PIL import Image,ImageOps
from urllib.parse import urlsplit,quote_plus,urlencode,urljoin
from stock_media import (reel_pixels, StockCandidate, download_stock_file, USER_AGENT, PUBLIC_VIDEO_PROVIDERS,
                         enrich_video_candidate, video_pre_download_issues)
from config import BASE_DIR
from reel_scenario import Scene

LICENSES={"pixabay":"https://pixabay.com/service/license-summary/",
          "pexels":"https://www.pexels.com/license/",
          "unsplash":"https://unsplash.com/license",
          "mixkit":"https://mixkit.co/license/#videoFree",
          "coverr":"https://coverr.co/license",
          "vidsplay":"https://www.vidsplay.com/terms-of-use/",
          "dareful":"https://creativecommons.org/licenses/by/4.0/",
          "beachfront":"https://creativecommons.org/licenses/by/3.0/",
          "nps":"https://www.nps.gov/aboutus/disclaimer.htm"}
HOSTS={"pixabay":{"pixabay.com","www.pixabay.com","cdn.pixabay.com"},
       "pexels":{"pexels.com","www.pexels.com","images.pexels.com","videos.pexels.com"},
       "unsplash":{"unsplash.com","www.unsplash.com","images.unsplash.com"},
       "wikimedia":{"commons.wikimedia.org","upload.wikimedia.org"},
       "stocksnap":{"cdn.stocksnap.io","stocksnap.io","www.stocksnap.io"},
       "wordpress":{"pd.w.org"},
       "flickr":{"live.staticflickr.com","staticflickr.com","farm1.staticflickr.com","farm2.staticflickr.com","farm3.staticflickr.com","farm4.staticflickr.com","farm5.staticflickr.com","farm6.staticflickr.com","farm7.staticflickr.com","farm8.staticflickr.com","farm9.staticflickr.com"},
       "mixkit":{"mixkit.co","www.mixkit.co","assets.mixkit.co"},
       "coverr":{"coverr.co","www.coverr.co","cdn.coverr.co"},
       "vidsplay":{"vidsplay.com","www.vidsplay.com"},
       "dareful":{"dareful.com","www.dareful.com"},
       "beachfront":{"beachfrontbroll.com","www.beachfrontbroll.com"},
       "nps":{"nps.gov","www.nps.gov"}}
PAGE_HOSTS={"pixabay":{"pixabay.com","www.pixabay.com"},
            "pexels":{"pexels.com","www.pexels.com"},
            "unsplash":{"unsplash.com","www.unsplash.com"},
            "wikimedia":{"commons.wikimedia.org"},
            "stocksnap":{"stocksnap.io","www.stocksnap.io"}, "wordpress":{"wordpress.org"},"flickr":{"www.flickr.com","flickr.com"},
            "mixkit":{"mixkit.co","www.mixkit.co"},
            "coverr":{"coverr.co","www.coverr.co"},
            "vidsplay":{"vidsplay.com","www.vidsplay.com"},
            "dareful":{"dareful.com","www.dareful.com"},
            "beachfront":{"beachfrontbroll.com","www.beachfrontbroll.com"},
            "nps":{"nps.gov","www.nps.gov"}}
VIDEO_PROVIDERS=("pexels","mixkit","pixabay","coverr","wikimedia","dareful","vidsplay","beachfront","nps")
CACHE_DIR=BASE_DIR/"state"/"stock-cache"
OPENVERSE_PROVIDERS=("stocksnap","wordpress","flickr")
CC0="https://creativecommons.org/publicdomain/zero/1.0/"
class SourceExhausted(RuntimeError):
    """Bounded search found too few rights-verified candidates; retry with fresh queries."""
    def __init__(self,message,candidates=(),searches=(),*,inspections=None):
        super().__init__(message);self.candidates=list(candidates);self.searches=list(searches);self.inspections=inspections
def allowed_url(url,hosts):
    p=urlsplit(url or "")
    return p.scheme=="https" and p.hostname in hosts and not p.username and not p.password
def select_license(c,session=None):
    if c.provider not in HOSTS or not c.author.strip() or not allowed_url(c.page_url,PAGE_HOSTS[c.provider]) or not allowed_url(c.download_url,HOSTS[c.provider]):
        raise RuntimeError("Нет проверяемого автора или официального адреса исходника")
    if c.provider in LICENSES:
        return LICENSES[c.provider]
    if c.provider in OPENVERSE_PROVIDERS:
        if session is None:raise RuntimeError("Нужна проверка оригинальной страницы фотобанка")
        verify_upstream(c,session)
    if c.license_name.strip().lower() in {"cc0","cc0 1.0","cc0 1.0 universal"} and c.license_url=="https://creativecommons.org/publicdomain/zero/1.0/":
        return c.license_url
    raise RuntimeError("Лицензия конкретного медиа не доказана без дополнительных условий")

class DownloadLinks(HTMLParser):
    def __init__(self):
        super().__init__();self.urls=[]
    def handle_starttag(self,tag,attrs):
        for key,value in attrs:
            if value and key in ("href","src","data-src","data-download","data-download-url"):
                self.urls.append(value)

def stocksnap_original(c,raw,item_id):
    parser=DownloadLinks();parser.feed(raw)
    for ref in parser.urls:
        url=urljoin(c.page_url,ref)
        if not allowed_url(url,HOSTS["stocksnap"]):continue
        path=urlsplit(url).path
        # Only an explicitly linked full-file or official download endpoint; never construct CDN URLs from the thumbnail.
        if re.fullmatch(r"/(?:download|img)/"+re.escape(item_id)+r"(?:\.(?:jpg|jpeg|png))?/?",path,re.I):
            return url
    raise RuntimeError("StockSnap: нет подтверждённой ссылки на полноразмерный оригинал")

def verified_photo_dimensions(path):
    with Image.open(path) as im:
        im.load()
        w,h=ImageOps.exif_transpose(im).size
        if min(w,h)<700:
            raise RuntimeError("Недостаточное фактическое разрешение исходника")
        return w,h

def verify_upstream(c,session):
    # Openverse is a discovery index, not a rights authority. Both the real
    # upstream item page and its official file must refer to the same photo.
    page_path=urlsplit(c.page_url).path.rstrip("/")
    file_path=urlsplit(c.download_url).path
    if c.provider=="stocksnap":
        item=re.fullmatch(r"/photo/(?:[\w-]+-)?([a-zA-Z0-9]{10})",page_path)
        same=item and item.group(1).lower() in file_path.lower()
    elif c.provider=="flickr":
        item=re.fullmatch(r"/photos/[^/]+/(\d+)",page_path)
        same=item and re.search(r"/"+re.escape(item.group(1))+r"_[^/]+\.(?:jpg|jpeg|png)$",file_path,re.I)
    else:
        item=re.fullmatch(r"/photos/photo/([a-zA-Z0-9]+)",page_path)
        same=item and item.group(1).lower() in file_path.lower()
    if not same:raise RuntimeError("Оригинальная страница и файл не совпадают")
    resp=session.get(c.page_url,headers={"User-Agent":USER_AGENT},timeout=(5,10),allow_redirects=False)
    if resp.status_code!=200:raise RuntimeError("Не удалось подтвердить оригинальную страницу")
    raw=html.unescape(resp.text)
    plain=" ".join(re.sub(r"<[^>]+>"," ",raw).split()).casefold()
    author=" ".join(c.author.split()).casefold()
    if author not in plain or not re.search(r"\bcc0\b|creativecommons\.org/publicdomain/zero/1\.0",plain+" "+raw.lower()):
        raise RuntimeError("На оригинальной странице не подтверждены автор и CC0")
    if c.provider=="stocksnap":
        c.download_url=stocksnap_original(c,resp.text,item.group(1))
def normalize_source(url):
    p=urlsplit(url);return p.hostname.removeprefix("www.")+p.path.rstrip("/")

def public_video_search_url(provider,query):
    stop={"a","an","the","on","in","at","of","and","or","with","for","to","by","from"}
    fillers={"calm","quiet","minimalist","warm","empty","dark","soft","slow","gentle","peaceful","misty"}
    tokens=[t for t in re.findall(r"[a-z0-9]+",query.lower()) if t not in stop and t not in fillers]
    if provider=="mixkit":
        return "https://mixkit.co/free-stock-video/"+quote_plus((tokens or re.findall(r"[a-z0-9]+",query.lower()) or ["nature"])[0])+"/"
    if provider=="coverr":return "https://coverr.co/s?q="+quote_plus(query)
    if provider=="vidsplay":return "https://www.vidsplay.com/?s="+quote_plus(query)
    if provider=="dareful":return "https://dareful.com/?s="+quote_plus(query)
    if provider=="beachfront":return "https://www.beachfrontbroll.com/search?q="+quote_plus(query)
    if provider=="nps":return "https://www.nps.gov/yose/learn/photosmultimedia/videos.htm"
    return ""
def _cache_api(stock,provider,query,kind):
    cache_key=hashlib.sha256((provider+"|"+kind+"|"+query+("|rank-v2" if kind=="photo" else "")).encode()).hexdigest()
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

def rank_photo_candidates(found,query):
    """Rank available metadata, not purported visual quality; actual originals still go through review."""
    ignored={"a","the","of","in","on","and","with","quiet","calm","cinematic","atmospheric","peaceful","beautiful","minimalist","soft"}
    def terms(x):
        return [w for w in re.findall(r"[a-z0-9]+",str(x).lower()) if w not in ignored and len(w)>2]
    wanted=terms(query)
    def score(c):
        words=terms(str(c.title or "")+" "+str(c.tags or ""))
        relevant=sum(any(w==q or (min(len(w),len(q))>=4 and (w.startswith(q) or q.startswith(w))) for w in words) for q in wanted)
        ratio=c.width/c.height if c.width>0 and c.height>0 else 1.0
        # 4:5 cropping retains more of a near-portrait original; never reject landscape solely for orientation.
        crop=min(ratio/.8,.8/ratio)
        return (relevant,crop,min(c.width,c.height))
    return sorted(found,key=score,reverse=True)

def _scene_words(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in tokens}


def rank_video_candidates(found,query, *, scene=False, series_id="", preferred_author=""):
    """Rank only provider metadata; source license and pixels are still independently checked."""
    ignored={"a","the","of","in","on","and","with","quiet","calm","cinematic","atmospheric","peaceful","beautiful","minimalist","soft","movement","wide"}
    def words(x):
        if scene:
            return _scene_words(x) - ignored
        return {w for w in re.findall(r"[a-z0-9]+",str(x).lower()) if w not in ignored and len(w)>2}
    wanted=words(query)
    terms = query.lower().split() if scene else []
    phrases = [f" {a} {b} " for a, b in zip(terms, terms[1:])]
    def score(c):
        text = f"{c.title} {c.description}" if scene else f"{c.title} {c.tags}"
        tagged = words(text)
        relevant = len(wanted & tagged) if scene else sum(
            any(w == q or (min(len(w), len(q)) >= 4 and (w.startswith(q) or q.startswith(w))) for w in tagged)
            for q in wanted
        )
        # «Pouring coffee» точнее, чем «pouring sugar in a cup of coffee».
        description = " " + re.sub("[^a-z0-9]+", " ", text.lower()) + " " if phrases else ""
        adjacent = sum(phrase in description for phrase in phrases)
        ratio=c.width/c.height if c.width>0 and c.height>0 else 1.0
        crop=min(ratio/(9/16),(9/16)/ratio)
        same_series = bool(series_id and c.series_id == series_id and relevant >= 2)
        # При равном покрытии слов предпочитаем точный объект в названии,
        # а не совпадение по фону из длинного описания.
        # У Pixabay заголовком служит длинный список тегов, первые лучше отражают основной сюжет.
        title = ",".join(c.title.split(",", 5)[:5]) if scene and c.provider == "pixabay" else c.title
        in_title = len(wanted & words(title)) if scene else 0
        same_author = bool(preferred_author and relevant >= 2 and c.author
                           and c.author.strip().casefold() == preferred_author.strip().casefold())
        return same_series,relevant,in_title,adjacent,same_author,min(reel_pixels(c.width,c.height),1080),crop
    return sorted(found,key=score,reverse=True)

_PEOPLE = set("person people man men woman women boy girl child children couple family tourist "
              "surfer photographer model selfie portrait swimmer friend fisherman guy".split())


def _scene_actions(tokens: set[str]) -> set[str]:
    # Forms that lose a silent e otherwise produce different stems (move/moving).
    return {"move" if token in {"move", "moving", "moved"} else re.sub(r"^([a-z]{3,})(?:ing|ed)$", r"\1", token) for token in tokens}


def _description_excluded(description, scene, raw=""):
    # Match whole words/phrases, not substrings or unrelated background glass.
    normalized = " " + " ".join(re.findall(r"[a-z]+", raw.casefold())) + " "
    if any(f" {phrase} " in normalized for phrase in scene.get("owner_exclusions", ())):
        return True
    return bool(_scene_actions(description) & _scene_actions(_scene_words(" ".join(scene["exclude"])))
                or (not scene["people"] and description & _PEOPLE))


def _required_object_evidence(description, candidate, scene):
    groups = scene.get("required_object_metadata", ())
    if not groups:
        return True
    words = description | _scene_words(candidate.tags or "")
    return all(words.intersection(group) for group in groups)


def matches_scene(candidate: StockCandidate, scene: Scene, *, retry: bool = False) -> bool:
    """Confirm all specified metadata signals when possible."""
    raw = f"{candidate.title} {candidate.description}"
    description = _scene_words(raw)
    if (_description_excluded(description, scene, raw)
            or not _required_object_evidence(description, candidate, scene)):
        return False
    setting = _scene_words(" ".join(scene["setting"]))
    if setting and not setting & description:
        return False
    context = _scene_words(" ".join(scene["context"]))
    if context and not _scene_actions(context) & _scene_actions(description):
        return False
    subjects = _scene_words(" ".join(scene["subjects"]))
    if subjects & description:
        return True
    # На повторном поиске «пляж на закате» подходит при подтверждённых тегах и моря, и волн.
    return retry and not context and bool(setting) and len(subjects & _scene_words(candidate.tags)) >= 2



def warrants_frame_review(candidate: StockCandidate, scene: Scene) -> bool:
    """Missing context is unknown, not false; an explicit exclusion still rejects."""
    raw = f"{candidate.title} {candidate.description}"
    description = _scene_words(raw)
    return (not _description_excluded(description, scene, raw)
            and _required_object_evidence(description, candidate, scene)
            and (bool(scene.get("required_object_metadata"))
                 or bool(_scene_words(" ".join(scene["subjects"])) & description)))


def acquire_verified(stock,queries,kind,workdir,checkpoint,excluded_hashes=(),excluded_refs=(),*,search_round=0,video_limit=5,
                     scenes: dict[str, Scene] | None = None, series_id: str = "", compare: bool = False, anchor=None,
                     provider_priority: tuple[str, ...] = (), allow_incomplete_metadata: bool = False):
    """Для нового ролика ищем по одному исходнику на каждый запрошенный план."""
    excluded_h=set(excluded_hashes)|stock.used_hashes
    excluded_u={normalize_source(u) for u in excluded_refs if u.startswith("https://")}
    excluded_u|={normalize_source(u) for u in stock.used_urls if u.startswith("https://")}
    candidates=[]; searches=[]; refs=set(); downloaded_hashes=set()
    # Unsplash and the open video catalogs are owner-authorized and still need
    # an exact official file, license proof and independent visual inspection.
    limit=max(1,min(8,video_limit)) if kind=="video" else 3  # bounded shortlist; each candidate still gets an independent review
    unique_queries = list(dict.fromkeys(q for q in queries if q.strip()))[:limit if scenes else 3]
    providers=VIDEO_PROVIDERS if kind=="video" else ("pixabay","pexels","unsplash","wordpress","flickr","wikimedia","stocksnap")
    if search_round:
        offset=(2*search_round if kind=="photo" else 3*search_round)%len(providers)
        providers=providers[offset:]+providers[:offset]
    for position,q in enumerate(unique_queries):
        # Reserve one slot for each later search idea; avoid three near-identical picks from query one.
        target=limit if position==len(unique_queries)-1 else min(limit,len(candidates)+(2 if kind=='photo' else 1))
        ordered=providers
        if kind=="video":
            shift=(position*3)%len(providers)
            ordered=providers[shift:]+providers[:shift]
        scene = scenes[q] if scenes else None
        if scene:
            # Сначала источники с полнотекстовым поиском. NPS всегда выдаёт одну страницу Йосемити.
            target = min(limit, len(candidates) + 1)
            full_search = provider_priority or ("pexels", "pixabay", "coverr")
            start = (position + search_round) % len(full_search)
            ordered = full_search[start:] + full_search[:start]
            if search_round >= 2:
                ordered += tuple(p for p in ("mixkit", "wikimedia") if p not in ordered)
        if scene and anchor and anchor.provider in ordered:
            ordered = (anchor.provider,) + tuple(p for p in ordered if p != anchor.provider)
        for provider in ordered:
            if scene and len(candidates) >= target:
                break
            if scene and ((provider == "pexels" and not stock.pexels_key)
                          or (provider == "pixabay" and not stock.pixabay_key)):
                continue
            checkpoint()
            try:found,cached=_cache_api(stock,provider,q,kind)
            except Exception as e:
                searches.append({"provider":provider,"completed":False,"reason":type(e).__name__,"query":q})
                continue
            if provider in PUBLIC_VIDEO_PROVIDERS:
                search_url=public_video_search_url(provider,q)
            elif provider=="unsplash":
                search_url="https://api.unsplash.com/search/photos?"+urlencode({"query":q,"per_page":12})
            elif provider in OPENVERSE_PROVIDERS:
                search_url="https://api.openverse.org/v1/images/?"+urlencode({"q":q,"source":provider,"license":"cc0","category":"photograph","page_size":30})
            else:
                base=("https://pixabay.com/"+("images/search/" if kind=="photo" else "videos/search/") if provider=="pixabay"
                      else "https://www.pexels.com/"+("search/" if kind=="photo" else "search/videos/") if provider=="pexels"
                      else "https://commons.wikimedia.org/w/index.php")
                search_url=base+"?q="+quote_plus(q)
            rec={"provider":provider,"query":q,"search_url":search_url,
                 "completed":True,"observation":f"Official API returned {len(found)} candidates after basic filters; cache_24h={cached}. Only downloaded and visually inspected files may be eligible.","candidates":[]}
            needs_frames = False
            if scene:
                rec["scene"] = scene["role"]
                strict = [c for c in found if matches_scene(c, scene, retry=search_round > 0)]
                rec["matching_descriptions"] = len(strict)
                if not strict and allow_incomplete_metadata and kind == "video":
                    found = [c for c in found if warrants_frame_review(c, scene)]
                    needs_frames = bool(found)
                    rec["pending_frame_review"] = len(found)
                else:
                    found = strict
            searches.append(rec)
            if kind=="photo":
                import logging
                logging.getLogger("licensed_media").info("STOCK_SEARCH provider=%s query=%s discovered=%s cache=%s",provider," ".join(q.split())[:100],len(found),cached)
            # One retrieval from each source per query; no bulk downloads.
            if kind == "photo":
                shortlisted = rank_photo_candidates(found, q)
            else:
                related = anchor if anchor and anchor.provider == provider else None
                shortlisted = rank_video_candidates(
                    found, q, scene=bool(scene), series_id=related.series_id if related else series_id,
                    preferred_author=related.author if related else "")
            # На замену одного плана берём максимум один резерв из той же выдачи.
            spare = bool(not needs_frames and compare and scene and len(queries) == 1 and limit >= 2)
            for cand in shortlisted[:16 if kind=="photo" else 12]:
                if len(candidates) >= target and not spare:
                    break
                checkpoint()
                reason_row=None
                try:
                    if cand.provider!=provider or not allowed_url(cand.page_url,PAGE_HOSTS[provider]):continue
                    reason_row={"url":cand.page_url,"disposition":"rejected","reason":"Источник не прошёл проверку."}
                    rec["candidates"].append(reason_row)
                    key=normalize_source(cand.page_url)
                    if key in refs or key in excluded_u:
                        reason_row["reason"]="URL уже использован или ранее отклонён.";continue
                    lic=select_license(cand,stock.session)
                    if cand.provider=="pixabay" and cand.origin_verified is not True:
                        # Provider allows AI-generated media; require historical camera-source metadata or an explicit non-AI flag.
                        reason_row["reason"]="Камерное происхождение не подтверждено.";continue
                    if kind=="video" and (cand.provider not in VIDEO_PROVIDERS or cand.origin_verified is not True):
                        reason_row["reason"]="Камерное происхождение видеозаписи не подтверждено.";continue
                    if kind=="video":
                        if cand.provider=="mixkit" and float(getattr(cand,"duration",0) or 0)<=0:
                            try:
                                enrich_video_candidate(cand,stock.session)
                            except Exception as exc:
                                reason_row["reason"]="Метаданные клипа до загрузки не подтверждены: "+str(exc)[:180]
                                continue
                        pre_issues=video_pre_download_issues(cand)
                        if pre_issues:
                            reason_row["reason"]="Отбраковано до загрузки: "+"; ".join(pre_issues)
                            continue
                    if len(candidates) >= target:
                        # Не пробуем третий файл при ошибке загрузки резерва.
                        spare = False
                    path,sha,size=download_stock_file(cand.download_url,kind,Path(workdir),"source-"+str(len(candidates)+1),session=stock.session,allowed_hosts=HOSTS[provider])
                    if sha in excluded_h or sha in downloaded_hashes:
                        reason_row["reason"]="SHA уже использован или ранее осмотрен.";path.unlink(missing_ok=True);continue
                    if kind=="photo":
                        try:cand.width,cand.height=verified_photo_dimensions(path)
                        except Exception:
                            reason_row["reason"]="Фактическое разрешение или декодирование не прошло проверку.";path.unlink(missing_ok=True);continue
                    if scene:
                        cand.scene_role = scene["role"]
                        series_id = series_id or cand.series_id
                    cand.local_path=str(path);cand.sha256=sha;cand.bytes_size=size;cand.license_url=lic
                    refs.add(key);downloaded_hashes.add(sha);candidates.append(cand)
                    reason_row.update(reason="Downloaded; independent source inspection still pending.",
                                      downloaded_sha256=sha,
                                      selection_basis="frames_required" if needs_frames else "description")
                    if not spare:
                        break
                except Exception as e:
                    if reason_row is not None:reason_row["reason"]="Проверка прав, страницы или загрузки не пройдена: "+type(e).__name__+"."
                    continue
        completed={s["provider"] for s in searches if s["completed"]}
        if len(candidates)>=limit and (kind=="video" or len(completed)>=2):break
    if kind=="photo" and len({s["provider"] for s in searches if s["completed"]})<2:
        raise SourceExhausted("Нет двух завершённых поисков по разным лицензированным фотобанкам",candidates,searches)
    if len(candidates)<(1 if kind=="photo" or scenes else 2):raise SourceExhausted("Недостаточно разных скачанных источников с доказанными правами и происхождением",candidates,searches)
    return candidates,searches
