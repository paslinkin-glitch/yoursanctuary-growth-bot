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


class Router:
    self_edit_enabled = True

    def __init__(self):
        self.tracker=TokenBudgetTracker()
        self.session=requests.Session()

    def complete(self,role,system,task,*,response_schema,max_tokens):
        guide=("Спланируй поиск реальных видеокадров, не сочиняй реплики на этом этапе. "
               "cue описывает только видимое событие по-русски; concept не пустой. query и fallback_query "
               "на английском, с конкретным объектом и действием, минимум два слова; не ставь камеру, "
               "пресет или эмоции в запрос. Разные запросы для разных сцен, не меняй порядок брифа. "
               "context — только отдельное буквальное условие, если оно есть. Учитывай историю как "
               "предупреждения, не копируй старые сюжеты. Текущий бриф выше истории.\n")
        try:
            self.tracker.ensure_available(max_tokens+700)
            text,usage=infer([{"role":"system","content":guide},{"role":"user","content":task}],
                             response_schema,max_tokens,"stock_plan",.12)
            payload=json.loads(text)
            if isinstance(payload,dict) and not str(payload.get("concept","")).strip():
                payload["concept"]=task.splitlines()[0]
            for item in payload.values():
                if isinstance(item,dict) and isinstance(item.get("cue"),str) and not re.match(r"^[А-Яа-яЁё].+",item["cue"]):
                    item["cue"]="Кадр: "+item["cue"]
            text=json.dumps(payload,ensure_ascii=False)
        except (requests.RequestException,LookupError,ValueError) as exc:
            raise DeepSeekError("Local planning failed") from exc
        self.tracker.record(usage,model=NAME,provider="local",role=role)
        return type("Response",(),{"text":text})()

    def vision_check(self,system,user,image_paths,*,max_tokens):
        count_match=re.search(r"Планов (\d+)\.",user)
        if not count_match: return None
        count=int(count_match[1])
        if system == AUTHOR:
            rows={"type":"array","minItems":count,"maxItems":count,"items":{
                  "type":"array","minItems":0,"maxItems":2,"items":{"type":"string","minLength":1,"maxLength":30}}}
            schema=object_schema({"variants":{"type":"array","minItems":3,"maxItems":3,
                                  "items":object_schema({"lines":rows})}})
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
