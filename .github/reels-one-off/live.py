"""Run the exact staging pipeline with real, local models instead of a billed API."""
import base64
import json
import os
import re
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import requests

import ai_client
import reel_review
import reel_reference_gate
import reels_private_trial as trial

ROOT = Path(__file__).resolve().parent
WRITER = "Qwen2.5-VL-3B-Instruct (local)"
JUDGE = "Gemma 3 4B IT (local)"
WRITER_URL = "http://127.0.0.1:9331/v1/chat/completions"
JUDGE_URL = "http://127.0.0.1:9332/v1/chat/completions"
c = requests.Session()
c.trust_env = False

def schema_obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def completion(url, messages, schema, limit, label):
    print(f"model_start {label}", flush=True)
    response = c.post(url, json={"messages": messages, "temperature": .18, "top_p": .9,
                      "seed": 20261221, "max_tokens": limit, "stream": False,
                      "response_format": {"type": "json_schema", "json_schema": {
                          "name": "result", "strict": True, "schema": schema}}}, timeout=(5, 380))
    if response.status_code != 200:
        print(f"model_error {label} {response.status_code}", flush=True)
    response.raise_for_status()
    data = response.json()
    text = data["choices"][0]["message"]["content"]
    now = datetime.now(timezone.utc).isoformat()
    with (ROOT / "model-results.jsonl").open("a") as o:
        o.write(json.dumps({"when": now, "stage": label, "usage": data.get("usage"), "result": text},
                           ensure_ascii=False) + "\n")
    print(f"model_done {label} {data.get('usage')}", flush=True)
    return text, data["usage"]


def picture(path):
    return {"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii")}}


class LocalDecisions:
    def post(self, url, *, headers, json, timeout, allow_redirects):
        assert url == "local://independent-review" and not allow_redirects
        return self.assess(json)

    def assess(self, payload):
        questions = payload["questions"]
        spec = {k: {"type": "string", "enum": list(v["criteria"])} if v["type"] == "choice"
                else {"type": "integer", "enum": list(range(len(v["criteria"])))}
                for k,v in questions.items()}
        spec["evidence"] = {"type": "string"}
        question_blocks = ["\nОцени вопросы независимо. Для score: целые числа с нуля. "
                           "Не засчитывай названия поисковых запросов как видимые предметы или действия. "
                           "evidence: 1–2 коротких конкретных предложения о видимом повороте или главном браке."]
        for k,v in questions.items():
            options = v["criteria"] if v["type"] == "choice" else dict(enumerate(v["criteria"]))
            question_blocks.append(f"{k}: {v['instructions']}\n{options}")
        content = [{"type": "text", "text": x} if isinstance(x,str)
                   else {"type": "image_url", "image_url":{"url":x["image_url"]["url"]}}
                   for x in payload["state"]]
        content.append({"type": "text", "text": "\n".join(question_blocks)})
        name = "review_export" if "dramaturgy" in questions else "review_sources"
        try:
            text, usage = completion(JUDGE_URL, [{"role": "user", "content": content}],
                                     schema_obj(spec), 520, name)
            values = __import__("json").loads(text)
            answers = {k: {"type": v["type"], v["type"]: values[k]} for k,v in questions.items()}
            data = {"answers": answers, "usage": {"input_tokens": usage["prompt_tokens"], "cost": 0.0}}
            return SimpleNamespace(status_code=200, json=lambda: data)
        except (KeyError, ValueError, requests.RequestException) as e:
            print(f"real_judge_unavailable {type(e).__name__}", flush=True)
            return SimpleNamespace(status_code=503, json=lambda: {})


class LocalRouter:
    def __init__(self):
        self.tracker = ai_client.TokenBudgetTracker()
        self.session = LocalDecisions()

    def complete(self, role, system, task, *, response_schema, max_tokens):
        content = ("Создай только короткий поисковый план Reels по брифу ниже. "
                   "JSON уже ограничен схемой. Не пиши сценарий диалога и не бери примеры из других заданий. "
                   "Для каждой сцены опиши видимое действие короткой фразой по-русски в cue. "
                   "query — 2–5 английских слов: реальный предмет и действие из текущего брифа. "
                   "fallback_query — ровно два английских слова для того же события. "
                   "subject и synonym — по одному слову или пустой синоним. "
                   "context и context_synonym пустые, если это не буквальное условие. "
                   "setting_source и setting пустые, если пользователь не указал погоду, время или сезон. "
                   "Если людей нет, people=false. Без рекламы brand_connection пустая. "
                   "Запросы разных сцен обязаны различаться и сохранять порядок.\n\n" + task)
        try:
            self.tracker.ensure_available(max_tokens + 800)
            text, usage = completion(WRITER_URL, [{"role": "user", "content": content}],
                                     response_schema, max_tokens, "plan")
        except requests.RequestException as e:
            raise ai_client.DeepSeekError("Local writer unavailable") from e
        # Recover missing administrative fields, not footage or artistic decisions.
        record = json.loads(text)
        if not str(record.get("concept", "")).strip():
            record["concept"] = task.splitlines()[0].removeprefix("Поручение владельца: ")
        for item in record.values():
            if not isinstance(item, dict) or "cue" not in item:
                continue
            if not re.match(r"^[А-Яа-яЁё].+", item["cue"]):
                item["cue"] = "Кадр: " + item["cue"]
            # Normalize only the broad English search seed corresponding to each
            # scene, not the concept, visible action, candidate, or dialogue.
            cue = item["cue"].casefold()
            if re.search(r"рельс|пут[ьи]", cue) and not re.search(r"поезд.{0,18}(ид[её]т|проезжает|уезжает)", cue):
                item.update(subject="railway", subject_synonym="tracks",
                            query="railway tracks", fallback_query="train tracks",
                            context="", context_synonym="")
            elif re.search(r"поезд|электричк|метро", cue):
                item.update(subject="train", subject_synonym="railway",
                            query="train passing", fallback_query="train moving",
                            context="", context_synonym="")
        return SimpleNamespace(text=json.dumps(record, ensure_ascii=False),
                               usage=self.tracker.record(usage,model=WRITER,provider="local",role="route"))

    def vision_check(self, system, user, image_paths, *, max_tokens):
        self.tracker.ensure_available(max_tokens + 800)
        direction = (
            "Write a tiny text-message exchange in natural Russian between two close adults. "
            "The first is worried they are late. The reply reveals staying together was intentional, "
            "not a mistake. The words must directly answer the question and work in the two shots below. "
            "Do not describe the visuals, mention unrelated work, or invent a third person. "
            "Use no speaker labels. One compact line per message, at most five words each. "
            "The last message is an answer, never a question."
        )
        content = [{"type":"text","text": direction + "\n\nRussian brief:\n" + user},
                   *map(picture, image_paths)]
        fields = ("question", "answer")
        schema = schema_obj({field: {"type":"string", "minLength": 4, "maxLength": 35} for field in fields})
        raw, usage = completion(WRITER_URL,[{"role":"user","content":content}], schema, 180, "typography")
        rows = json.loads(raw)
        text = json.dumps({"lines": [[rows[field].strip()] for field in fields]}, ensure_ascii=False)
        return SimpleNamespace(text=text,usage=self.tracker.record(usage,model=WRITER,provider="local",role="captions"))



def log_acquire(original):
    def acquire(*a, **kw):
        print(f"stock_search {a[1]}", flush=True)
        try:
            clips, traces = original(*a, **kw)
        except trial.SourceExhausted as e:
            print(f"stock_empty {a[1]} " + str([(s.get('provider'),s.get('matching_descriptions')) for s in e.searches]), flush=True)
            raise
        print("stock_return", [c.page_url for c in clips], flush=True)
        return clips,traces
    return acquire


