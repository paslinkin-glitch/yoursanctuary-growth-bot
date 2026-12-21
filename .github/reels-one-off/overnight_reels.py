"""Five sequential calibration briefs. Each trial reads the prior structured lessons."""
import json
import os
import re
import traceback
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import autonomy_runner as engine
import reel_direction
import reel_reference_gate
import reels_private_trial as trial

ROOT = Path.cwd()
OUT = ROOT / "private-result"
OUT.mkdir(exist_ok=False)
STYLE = ("Media Design System 3.0: разговорный русский, конкретная ситуация и финальный поворот. "
         "Титр короткий и читаемый, не объясняет то, что видно. Inter Regular 56–76 px, молочный #F7F3EA "
         "или графит #1E1E21. Без плашек, теней и обводок; титр не закрывает важное действие. "
         "Без логотипа в этом тесте. Текущий бриф важнее предыдущих примеров.")
COMMON = ("Без узнаваемых лиц, звука и логотипа. Живой русский, без пересказа пейзажа. "
          "Текст агент пишет после отбора кадров; не использовать готовые реплики.")
BRIEFS = [
 ("01-wind","12 секунд, 2 плана. Сначала трава движется на ветру, затем волны у берега. "
            "Две короткие реплики о человеке, который был готов ответить резко, но взял паузу."),
 ("02-city","12 секунд, 2 плана. Сначала видны огни вечернего города, затем отражение света на воде. "
            "Ожидание на расстоянии: не требовать ответа, а дать понять, что всё ещё ждёшь."),
 ("03-rail","11 секунд, 2 плана. Сначала поезд в движении, затем пустые железнодорожные рельсы. "
            "Вечернее прощание, после которого возвращение домой ощущается иначе. Не выдумывать пассажиров."),
 ("04-snow","12 секунд, 2 плана. Сначала снег на ветке, затем падение снега. "
            "История о двух взрослых: один звонит не ради новостей, а потому что ему хочется услышать голос."),
 ("05-window","12 секунд, 2 плана. Сначала ветер двигает занавеску, затем движение тени на стене. "
              "Поздно вечером человек впервые за день никуда не спешит. Финал меняет смысл первой реплики."),
]
RULES = {
 "scenario": "Дай три отдельных коротких английских слова на плане. Не приклеивай слова друг к другу.",
 "stock": "Ищи один подтверждаемый видимый жест или предмет на сцену; укажи действие и среду отдельно.",
 "source_brief": "Не подменяй обязательное действие похожим кадром. Сохрани объект и причину эффекта в запасном запросе.",
 "author": "До двух коротких строк на план, без меток диктора; используй один конкретный поворот, не набор красивых фраз.",
 "dramaturgy": "Проверь, что финальная реплика меняет смысл первой, а не переводит видимое в слова.",
 "continuity": "Перед склейкой сопоставь направление движения, освещение и перспективу. Не скрывай стык эффектом.",
 "image": "Не используй теряющие главный объект кропы или сильную покраску вместо совместимого материала.",
 "typography": "Сократи реплику или выбери более спокойный участок. Не опускай контраст ниже порога ради выпуска.",
 "technical": "Проверь продолжительность и конечный декодированный файл, включая каждый стык.",
 "unverified": "При отсутствии независимого подтверждения оставь результат черновиком, не засчитывай проход.",
}
HISTORY=[]
ACTIVE=[]
SEEN=set()
ACTUAL_STOCK=engine.stock

def memory():
    selected=[]
    for row in reversed(HISTORY):
        for code in row["lessons"]:
            if code not in selected:
                selected.append(code)
    return " ".join(RULES[code] for code in selected[:5])

def remember(trial_id, report):
    stage=report.get("stage","init")
    judgement=report.get("reference_review",{})
    marks=judgement.get("criteria",{})
    pre=report.get("review") or {}
    tags=[]
    if stage=="scenario":tags.append("scenario")
    if stage=="stock":tags.append("stock")
    if pre.get("brief")=="conflict" or marks.get("brief")=="mismatch":tags.append("source_brief")
    if stage=="render" and not report.get("lines"):tags.append("author")
    for name in ("dramaturgy","continuity","image"):
        if marks.get(name) not in ("match",None):tags.append(name)
    if report.get("weak_layout") or marks.get("type") not in ("match",None):tags.append("typography")
    if stage in ("audit","technical"):tags.append("technical")
    if not tags and not report.get("autonomy_verified"):tags.append("unverified")
    item=dict(trial=trial_id,stage=stage,outcome=report.get("outcome","stopped"),
              autonomy=bool(report.get("autonomy_verified")),lessons=list(dict.fromkeys(tags)),
              applied=[h["trial"] for h in ACTIVE],criteria=marks,style_pass=bool(report.get("mds3",{}).get("pass")))
    HISTORY.append(item)
    (OUT/"overnight-lessons.json").write_text(json.dumps(HISTORY,ensure_ascii=False,indent=2))
    return item

class OvernightRouter(engine.Router):
    def complete(self,role,system,task,**kw):
        # The base adapter reads the first line for visual constraints.
        # Keep task wording and pass learned constraints as a case-local preface to infer().
        return super().complete(role,system,task+"\nУроки предыдущих прогонов: "+memory(),**kw)

    def vision_check(self,system,user,image_paths,**kw):
        from reel_self_edit import AUTHOR, SELECT
        # Base adapter uses these sentinels to choose the schema, so append to user context.
        return super().vision_check(system,user+"\n"+STYLE+"\nУроки предыдущих прогонов: "+memory(),image_paths,**kw)


def stock(*args,**kw):
    kw["excluded_refs"]=sorted(SEEN | set(kw.get("excluded_refs",())))
    return ACTUAL_STOCK(*args,**kw)

def mds_result(report):
    rows=report.get("layout",[])
    text=report.get("lines")
    problems=[]
    if not text or not rows:problems.append("missing_titles")
    if report.get("weak_layout"):problems.append("contrast_or_reading_time")
    for row in rows:
        if row.get("ink") not in ("0xF7F3EA","0x1E1E21"):problems.append("ink")
        if not 270 <= row.get("y",0) <= 1460:problems.append("safe_zone")
        if any(not 56<=size<=76 for size in row.get("font_sizes",[])):problems.append("title_size")
        if row.get("sample_contrast",0)<4.5:problems.append("contrast")
    return {"pass":not problems,"issues":sorted(set(problems)),"profile":"MDS3 / Inter Regular / 56–76 / clean type"}

trial.ModelRouter=OvernightRouter
trial.acquire_verified=stock
reel_direction.FONTS=("assets/fonts/Inter-Regular.ttf","assets/fonts/Inter-Regular.ttf")
reel_direction.TITLE_SIZES=(72,64)
old_context=reel_reference_gate.prompt_block
reel_reference_gate.prompt_block=lambda *a,**kw:old_context(*a,**kw)+"\n"+STYLE+"\n"+memory()
os.environ["GROWTH_DB_PATH"]=str(ROOT/"overnight-isolated.db")

for trial_id, scene in BRIEFS:
    ACTIVE[:] = list(HISTORY)
    os.environ["REELS_BRIEF"]="Собрать рилс. "+scene+" "+COMMON
    trial_out=OUT/trial_id
    trial_out.mkdir()
    engine.TRACE=trial_out/"model-results.jsonl"
    report=dict(publication_authorized=False,stage="init",human_dialogue_supplied=False,
                human_source_supplied=False,author_model=engine.NAME,trial=trial_id,brief=os.environ["REELS_BRIEF"],
                inherited_lessons=[h["trial"] for h in ACTIVE],mds_profile=STYLE)
    print("Trial started:",trial_id,flush=True)
    try:
        with TemporaryDirectory(dir=".") as tmp:
            trial.run(Path(tmp),trial_out,report,reference_gate=True)
    except Exception as exc:
        report["failure"]=f"{type(exc).__name__}: {exc}"
    finally:
        report["mds3"]=mds_result(report)
        if not report["mds3"]["pass"]:
            report["autonomy_verified"]=False
            if (trial_out/"reel.mp4").exists():
                (trial_out/"reel.mp4").replace(trial_out/"manual-review.mp4")
                report["outcome"]="draft"
        for source in report.get("sources",[]):
            if source.get("url"):SEEN.add(source["url"])
        lesson=remember(trial_id,report)
        (trial_out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print("Trial ended:",trial_id,lesson["stage"],lesson["outcome"],lesson["autonomy"],
              ",".join(lesson["lessons"]),flush=True)

summary=dict(total=len(HISTORY),autonomous_passes=sum(row["autonomy"] for row in HISTORY),
             lessons=dict(Counter(k for row in HISTORY for k in row["lessons"])),trials=HISTORY,
             publication_authorized=False)
(OUT/"overnight-summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print("Batch completed:",summary["total"],"Autonomous passes:",summary["autonomous_passes"],flush=True)
