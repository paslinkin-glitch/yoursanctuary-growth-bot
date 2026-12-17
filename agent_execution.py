"""Production control plane for the single event-driven agent.

No new provider, scheduler, paid API, or publisher. Deterministic routing and
evidence are deliberately kept outside the language model.
"""
from __future__ import annotations
import json, re, subprocess
from datetime import datetime, timezone
from pathlib import Path
from config import BASE_DIR

COLLECTORS = {
    "postzen": ("agent/postzen-private-analytics.mjs", "YS_POST_ANALYTICS "),
    "metrika": ("agent/metrika-owner-report.mjs", "YS_METRIKA_OWNER "),
    "instagram": ("agent/instagram-direct-analytics.mjs", "YS_INSTAGRAM_DIRECT "),
}
PRIORITY = {"decision": -1, "video": 0, "analytics": 1, "photo": 2, "text": 3}


def requested_kind(prompt):
    low = str(prompt).casefold()
    if re.fullmatch(r"\s*(?:[✅❌]\s*)?(?:другая|другой|переделать|согласовано|утверждаю|[12])\s+\d{6,}\s*", low):
        return "decision"
    # Distinguish a request to analyse posts from a request to create a post.
    analytic = re.search(r"аналити[кч]|статистик|метрик|эффективност|охват|удержани|postzen|google analytics", low)
    create = re.search(r"подготов|созда|сдела|смонтиру|сним|напиши|изготов|разработ", low)
    analysis_action = re.search(r"проанализ|проверь|покажи|отч[её]т|сравни|оцени", low)
    if analytic and (analysis_action or not create or re.search(r"подготов\w*\s+(?:отч[её]т|аналитику|статистику)", low)):
        return "analytics"
    if re.search(r"рилс|reels|видео|ролик|shorts|клип|монтаж", low):
        return "video"
    if re.search(r"фото|картин|изображ|облож|визуал|баннер|постер|слайд", low):
        return "photo"
    return "text"


def task_order(tasks):
    # Stable order within a priority. Only already queued/eligible tasks.
    return sorted(tasks, key=lambda t: PRIORITY[requested_kind(t["prompt"])])


def reel_signal_context(now=None, root=BASE_DIR):
    """Real saved comparable observations, not a claim of live market trends."""
    now = now or datetime.now(timezone.utc)
    source = root / "state/post-analytics.json"
    empty = {"status": "unavailable", "external_market_trends": "unverified",
             "observations": [], "instruction": "Не называй гипотезу актуальным трендом."}
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        pairs = []
        for post in raw["posts"]:
            if post.get("platform") != "instagram" or post.get("format") != "reel":
                continue
            published = datetime.fromisoformat(post["publishedAt"].replace("Z", "+00:00"))
            for ob in post.get("reelObservations", []):
                observed = datetime.fromisoformat(ob["observedAt"].replace("Z", "+00:00"))
                age = (observed - published).total_seconds()/3600
                freshness = (now - observed).total_seconds()/3600
                source_url = ob.get("source", {}).get("url", "")
                skip = ob.get("metrics", {}).get("skipRate")
                if not (18 <= age <= 30 and 0 <= freshness <= 168 and
                        type(skip) in (int, float) and 0 <= skip <= 100 and
                        source_url.startswith("https://github.com/") and
                        post.get("publicUrl","").startswith("https://www.instagram.com/reel/")):
                    continue
                pairs.append({"id": post["id"], "published_at": post["publishedAt"],
                              "observed_at": ob["observedAt"], "age_hours": round(age,1),
                              "skip_rate_pct": skip, "reference": post["publicUrl"],
                              "evidence": source_url})
        # One nearest 24-hour observation per Reel; do not reward multiple observations.
        best = {}
        for row in pairs:
            prior = best.get(row["id"])
            if prior is None or abs(row["age_hours"]-24)<abs(prior["age_hours"]-24):
                best[row["id"]] = row
        rows = sorted(best.values(), key=lambda r: r["observed_at"], reverse=True)[:6]
        return {**empty, "status": "comparison" if len(rows) >= 2 else "insufficient_sample",
                "observations": rows, "observed_as_of": now.isoformat(),
                "instruction": "Сравнивай только удержание через 24 часа; не делай вывод о причинности. "
                               "Проверяемая гипотеза Reels: выразительное действие в начале, переход состояния и самостоятельный финал. "
                               "Внешние рыночные тренды не подтверждены; не обещай тренд или охваты."}
    except (OSError, ValueError, TypeError, KeyError):
        return empty


def collect_readonly(name, root=BASE_DIR):
    script, prefix = COLLECTORS[name]
    # Existing read-only collectors perform their own account and scope checks.
    # Never print a raw response or secret to Telegram.
    try:
        p = subprocess.run(["node", script], cwd=root, capture_output=True, text=True, timeout=240)
    except (OSError,subprocess.TimeoutExpired):
        return {"checks": {name: {"result": "unavailable", "reason": "collector_unavailable"}}}
    lines = [s[len(prefix):] for s in p.stdout.splitlines() if s.startswith(prefix)]
    if len(lines) != 1:
        return {"checks": {name: {"result": "unavailable", "reason": "collector_failed"}}}
    try:
        data = json.loads(lines[0])
    except ValueError:
        return {"checks": {name: {"result": "unavailable", "reason": "invalid_collector_result"}}}
    if not isinstance(data, dict):
        return {"checks": {name: {"result": "unavailable", "reason": "invalid_collector_result"}}}
    return data


def analytics_report(prompt, collect=collect_readonly):
    """Use real read-only report evidence; never use AI to invent numbers."""
    low = prompt.casefold()
    explicit_ig = bool(re.search(r"instagram|инстаграм", low))
    explicit_post = bool(re.search(r"postzen|пост|рилс|reels|контент|охват|удержани", low))
    explicit_web = bool(re.search(r"метрик|яндекс|сайт|посещ", low))
    explicit_ga = bool(re.search(r"google analytics|\bga4\b|гугл", low))
    names = []
    if explicit_post or (not explicit_web and not explicit_ga): names.append("postzen")
    if explicit_web or (not explicit_post and not explicit_ig and not explicit_ga): names.append("metrika")
    if explicit_ig: names.append("instagram")
    reports = {name: collect(name) for name in dict.fromkeys(names)}
    parts=[]; verified=0; complete_sources=0
    for name, r in reports.items():
        checks = r.get("checks") or {}
        # Direct collector's checks are keyed by the account/provider.
        good = any(isinstance(v,dict) and v.get("result")=="verified" for v in checks.values()) if isinstance(checks,dict) else False
        if name == "metrika":
            identity=(r.get("identity") or {}).get("status","unavailable")
            periods=r.get("periods") or {}
            want7=bool(re.search(r"(?<!\d)7\s*(?:д|и\s*30|[/,–-]\s*30)",low))
            want30=bool(re.search(r"(?<!\d)30\s*д",low))
            wanted=["7","30"] if want7==want30 else ["7"] if want7 else ["30"]
            found=[]
            for n in wanted:
                period=periods.get(n) or {}
                candidate=period.get("externalCandidate") or {}
                totals=candidate.get("totals")
                if (candidate.get("status")==200 and candidate.get("sampled") is False and
                    isinstance(totals,list) and len(totals)>=3 and type(totals[0]) in (int,float)):
                    found.append(f"{n} дней ({period.get('date1')}–{period.get('date2')}): "
                                 f"пользователей {totals[0]}, визитов {totals[1]}, просмотров {totals[2]}")
            if found:
                verified+=1
                if len(found)==len(wanted):complete_sources+=1
                else:found.append("Не все запрошенные интервалы имеют подтверждённые данные.")
                parts.append("Яндекс Метрика — кандидаты во внешнюю аудиторию после исключения классифицированных роботов и известных служебных посещений. "
                    +"\n"+"\n".join(found)+"\nИдентификация: "+str(identity)+". Неотмеченные устройства владельца могут остаться; это верхняя оценка, не число гарантированно внешних людей.")
                continue
        else:
            posts=[p for p in r.get("posts",[]) if isinstance(p,dict) and p.get("format")=="reel" and
                   p.get("platform")=="instagram" and any(type(x) is int for x in (p.get("metrics") or {}).values())]
            if posts:
                verified += 1
                complete_sources += 1
                latest=sorted(posts,key=lambda p:p.get("publishedAt",""),reverse=True)[:3]
                lines=[f"{p.get('publicUrl','')}: просмотры {p['metrics'].get('views','н/д')}, охват {p['metrics'].get('reach','н/д')}" for p in latest]
                parts.append(f"{name}: Reels с фактическими метриками — {len(posts)}. Снимки на {r.get('observedAt','не указано')}.\n"+"\n".join(lines)+"\nСравнение эффективности требует одинакового возраста публикаций.")
                continue
        parts.append(f"{name}: подтверждённые запрошенные показатели недоступны.")
    if explicit_ga:
        parts.append("Google Analytics: в агенте нет проверенного read-only сборщика/доступа.")
    requested=len(reports)+int(explicit_ga)
    return {"reports":reports,"verified_sources":verified,"requested_sources":requested,"complete":requested>0 and complete_sources==requested,"text":"\n\n".join(parts) or "Нет проверенного источника данных."}
