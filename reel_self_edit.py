"""Bounded autonomous editorial repair. Not the independent final gate."""
import json
import re

AUTHOR = """Верни короткие варианты реплик для уже отобранных планов, на русском.
Не повторяй то, что уже видно. Не называй вид транспорта, действие или место, если не уверен.
Сделай разговор, который мог бы произойти в жизни: первая фраза задаёт конкретную ситуацию,
последняя меняет её смысл. Не пиши вывод, совет, метафорическую подпись или описание пейзажа.
У каждого варианта один список строк на план; допускаются 0–2 строки на план.
Строка до 30 знаков; максимум 7 слов на план. Включи несколько существенно разных вариантов.
Верни JSON {"variants":[{"lines":[["реплика"],["ответ"]]}, ...]}.
"""
SELECT = """Ты редактор русского короткометражного ролика. Выбери один из предложенных вариантов
или отклони все. Смотри на кадры и исходный бриф, а не только на слова. Проверь отдельно:
1) короткая живая речь без ошибок; 2) текст не пересказывает кадр и не выдаёт домысел за действие;
3) финал даёт понятный новый смысл первой фразе. Красивая, но пустая фраза не проходит.
Если выбранный вариант отвечает всем трём условиям, верни его номер с нуля.
Иначе -1, и в reason напиши конкретное замечание для переписывания.
Верни JSON {"choice":0,"natural":true,"grounded":true,"turn":true,"reason":"..." }.
"""


def _json(result):
    if result is None:
        raise ValueError("model returned no result")
    return json.loads(result.text)


def variants(raw, count):
    choices = raw.get("variants") if isinstance(raw, dict) else None
    if not isinstance(choices, list):
        return []
    out = []
    for v in choices[:4]:
        rows = v.get("lines") if isinstance(v, dict) else None
        if not isinstance(rows,list) or len(rows)!=count or not rows[0] or not rows[-1]:
            continue
        if not all(isinstance(row,list) and len(row)<=2 and
                   all(isinstance(s,str) and s==s.strip() and len(s)<=30 and
                       s.isprintable() and re.search(r"[А-Яа-яЁё]",s) and not re.match(r"^(?:он|она|герой|голос)\s*:",s,re.I)
                       for s in row) and sum(len(s.split()) for s in row)<=7 for row in rows):
            continue
        canonical = [" ".join(row).strip(" .!?—–").casefold() for row in rows if row]
        if len(set(canonical))!=len(canonical) or rows in out:
            continue
        out.append(rows)
    return out


def self_edit(router, prompt, count, paths):
    """At most two authoring attempts, each with a separate local editorial decision."""
    failures, observed = [], []
    for attempt in range(1, 3):
        instruction = prompt
        if failures:
            instruction += "\nИсправь замечание редактора: " + failures[-1]
        try:
            raw = _json(router.vision_check(AUTHOR,instruction,paths,max_tokens=520))
            options = variants(raw,count)
            if not options:
                raise ValueError("Ни одного законченного варианта нужной длины.")
            past = json.dumps(observed,ensure_ascii=False)
            options = [rows for rows in options if json.dumps(rows,ensure_ascii=False) not in past]
            if not options:
                raise ValueError("Автор повторил отклонённые реплики. Нужен другой поворот.")
            observed.extend(options)
            choice = _json(router.vision_check(SELECT,instruction+"\nВарианты: "+json.dumps(options,ensure_ascii=False),
                                                paths,max_tokens=230))
            idx = choice.get("choice")
            if (type(idx) is int and 0 <= idx < len(options)
                    and all(choice.get(key) is True for key in ("natural","grounded","turn"))):
                return options[idx], {"attempt": attempt,"variants": len(options),"editorial_feedback": failures}
            failures.append(str(choice.get("reason") or "Непонятна причинная связь.")[:250])
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            failures.append(str(exc)[:250])
    raise RuntimeError("Автоправка текста исчерпана: " + failures[-1])
