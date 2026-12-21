"""Single isolated proof: automatic sourcing, writing, local repair, independent review."""
import base64
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import requests

from ai_client import DeepSeekError, TokenBudgetTracker
from reel_self_edit import AUTHOR, SELECT
import reels_private_trial as trial

NAME = "Qwen3.5-4B local"
WRITER = "http://127.0.0.1:9331/v1/chat/completions"
REAL_ACQUIRE = trial.acquire_verified
TRACE = Path.cwd() / "private-result" / "model-results.jsonl"

def object_schema(properties):
    return dict(type="object",properties=properties,required=list(properties),additionalProperties=False)


def infer(messages,schema,tokens,label,temperature):
    with requests.Session() as s:
        s.trust_env = False
        print("Model stage:",label,flush=True)
        r=s.post(WRITER,json={"messages":messages,"temperature":temperature,"max_tokens":tokens,
                 "chat_template_kwargs":{"enable_thinking":False},"reasoning_budget":0,
                 "response_format":{"type":"json_schema","json_schema":{
                     "name":"reels_result","schema":schema,"strict":True}}},
                 timeout=(5,360))
        if not r.ok:
            print("Local model status:",r.status_code,flush=True)
        r.raise_for_status()
        data=r.json()
    out=data["choices"][0]["message"]["content"]
    with TRACE.open("a",encoding="utf-8") as stream:
        stream.write(json.dumps({"stage":label,"output":out,"usage":data["usage"]},ensure_ascii=False)+"\n")
    return out,data["usage"]


def required_visible_terms(brief, roles):
    """Preserve explicitly ordered visual atoms on every retry, not selected assets."""
    parts = re.split(r"(?i)\b(?:сначала|затем|потом)\b", brief, maxsplit=len(roles))
    if len(parts) != len(roles) + 1:
        return {}
    rules = (
        (r"дожд", ("rain","raindrops")),
        (r"снег", ("snow","snowfall")),
        (r"ветр", ("wind","breeze")),
    )
    objects = (
        (r"стекл|окн", ("glass","window")),
        (r"\bвод[аеуы]", ("water","ripples")),
        (r"рельс", ("tracks","rails")),
    )
    out = {}
    for role, fragment in zip(roles, parts[1:]):
        # Later story instructions do not turn into mandatory visual objects.
        note = fragment.split(".",1)[0]
        cause = next((values for pattern,values in rules if re.search(pattern,note,re.I)),None)
        obj = next((values for pattern,values in objects if re.search(pattern,note,re.I)),None)
        if cause and obj:
            out[role] = (cause,obj)
    return out


class Router:
    self_edit_enabled = True

    def __init__(self):
        self.tracker=TokenBudgetTracker()
        self.session=requests.Session()

    def complete(self,role,system,task,*,response_schema,max_tokens):
        # Let the local model choose short, bounded search tokens. The adapter
        # owns only the legacy field format; it does not hand-pick any footage.
        roles=[k for k,v in response_schema["properties"].items() if "$ref" in v]
        word={"type":"string","minLength":2,"maxLength":18,"pattern":"^[a-z]{2,18}$"}
        local_schema=object_schema({role: object_schema({
            "cue":{"type":"string","minLength":8,"maxLength":90},
            "words":{"type":"array","items":word,"minItems":3,"maxItems":3},
            "subject":word,
            "people":{"type":"boolean"},
        }) for role in roles})
        brief=task.splitlines()[0].removeprefix("Поручение владельца: ")
        required = required_visible_terms(brief, roles)
        guide=("Turn ordered visual events into basic English stock search terms. "
               "Give three independent short English words (main physical object, action, setting). "
               "Use common words, not glued terms; no words such as nopeople, visibility, text, "
               "realfootage, logo or watermarks. Subject must occur among your words. Start each cue in Russian. "
               "Search for the physical action, not the emotional idea. In the past a train clip was "
               "mistaken for a passenger trip: describe only what can be independently checked in the video. "
               "Do not confuse the object in one scene with the next one. " + task.partition("Уроки предыдущих прогонов: ")[2])
        error=""
        for attempt in range(2):
            try:
                self.tracker.ensure_available(1200)
                text,usage=infer([{"role":"system","content":guide},
                                 {"role":"user","content":brief+"\nOrder: "+", ".join(roles)+error}],
                                 local_schema,400,"stock_plan",.17)
                self.tracker.record(usage,model=NAME,provider="local",role=role)
                raw=json.loads(text)
                payload=dict(setting_source="",setting=[],concept=brief,visual_title="",visual_subtitle="",brand_connection="")
                for role_name in roles:
                    item=raw[role_name]
                    subject=item["subject"]
                    terms=list(dict.fromkeys(item["words"]+[subject]))
                    if len(terms)<2 or any(not re.fullmatch(r"[a-z]{2,18}",x) for x in terms):
                        raise ValueError("stock words must be distinct simple English terms")
                    cue=item["cue"]
                    payload[role_name]=dict(cue=cue if re.match("^[А-Яа-яЁё].+",cue) else "Кадр: "+cue,
                      query=" ".join(terms[:4]),fallback_query=" ".join(reversed(terms[:2])),
                      subject=subject,subject_synonym="",context="",context_synonym="",
                      seconds_hint=max(3,12//len(roles)),people=item["people"] and not bool(re.search(r"без людей",brief,re.I)),
                      exclude=[])
                    if role_name in required:
                        cause,obj=required[role_name]
                        payload[role_name].update(
                            query=" ".join(dict.fromkeys((cause[0],obj[0],*terms)))[:80],
                            fallback_query=f"{cause[0]} {obj[1]}",
                            subject=obj[0],subject_synonym=obj[1],
                            context=cause[0],context_synonym=cause[1])
                return type("Response",(),{"text":json.dumps(payload,ensure_ascii=False)})()
            except (requests.RequestException,LookupError,ValueError,TypeError) as exc:
                error="\nFirst attempt invalid: output complete JSON using three short words per role."
        raise DeepSeekError("Local planning failed after two bounded attempts")

    def vision_check(self,system,user,image_paths,*,max_tokens):
        count_match=re.search(r"Планов (\d+)\.",user)
        if not count_match: return None
        count=int(count_match[1])
        if system == AUTHOR:
            # Flat alternatives prevent a small model from copying the same
            # nested list into both shots or producing three beats for two.
            fields=[f"v{v}_s{i}" for v in range(1,4) for i in range(1,count+1)]
            schema=object_schema({field:{"type":"string","minLength":3,"maxLength":28}
                                  for field in fields})
            system=("Ты пишешь SMS между двумя близкими взрослыми. Пиши по-русски, в первом лице, "
                    "без имен говорящих и без пояснений. Не повторяй бриф и не описывай кадры. "
                    "У каждого варианта в последнем сообщении есть ответ, меняющий смысл первого. "
                    "Одна законченная короткая реплика на поле, до 5 слов. "
                    "Не начинай с «иногда», «важно» или общих советов. Три РАЗНЫХ варианта. "
                    "v1_s1 и v1_s2 — начало и конец первого варианта, затем отдельные пары v2 и v3.")
            label="alternatives"
        elif system == SELECT:
            schema=object_schema({"choice":{"type":"integer","minimum":-1,"maximum":3},
                                  **{k:{"type":"boolean"} for k in ("natural","grounded","turn")},
                                  "reason":{"type":"string","maxLength":250}})
            label="local_editor"
        else:
            return None
        images=[{"type":"image_url","image_url":{
                    "url":"data:image/jpeg;base64,"+base64.b64encode(Path(p).read_bytes()).decode("ascii")}}
                for p in image_paths]
        self.tracker.ensure_available(max_tokens+700)
        try:
            text,usage=infer([{"role":"system","content":system},
                             {"role":"user","content":[{"type":"text","text":user},*images]}],
                            schema,max_tokens,label,.5 if label=="alternatives" else .1)
        except (requests.RequestException,LookupError,ValueError):
            return None
        self.tracker.record(usage,model=NAME,provider="local",role=label)
        if label == "alternatives":
            try:
                raw=json.loads(text)
                text=json.dumps({"variants":[{"lines":[[raw[f"v{v}_s{i}"].strip()]
                           for i in range(1,count+1)]} for v in range(1,4)]},ensure_ascii=False)
            except (ValueError,TypeError,KeyError,AttributeError):
                return None
        return type("Response",(),{"text":text})()


def stock(*args,**kw):
    # Preserve source licence terms: Coverr is not used in this benchmarking trial.
    kw["provider_priority"]=("mixkit","pexels","dareful","wikimedia")
    return REAL_ACQUIRE(*args,**kw)


if __name__ == "__main__":
    trial.ModelRouter=Router
    trial.acquire_verified=stock
    os.environ["GROWTH_DB_PATH"]=str(Path.cwd()/"autonomy-isolated.db")
    out=Path("private-result")
    out.mkdir()
    report=dict(publication_authorized=False,stage="init",human_dialogue_supplied=False,
                human_source_supplied=False,author_model=NAME)
    try:
        with TemporaryDirectory(dir=".") as tmp:
            trial.run(Path(tmp),out,report,reference_gate=True)
    except Exception as exc:
        report["failure"]=str(exc)
        print("Stopped at",report["stage"],type(exc).__name__)
        raise SystemExit(1) from None
    finally:
        (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print("Stage:",report["stage"],"Outcome:",report.get("outcome","not_delivered"),
              "autonomous pass:",report.get("autonomy_verified",False))
