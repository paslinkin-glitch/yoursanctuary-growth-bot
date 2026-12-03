"""Independent Russian Telegram editorial pilot. No AI or image calls.

Run python telegram_editorial.py --admin-preview to deliver a private draft pack.
Never posts to a public channel. Public delivery remains a separate approved action.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from html import escape

SITE = "https://yoursanctuary.ru/"
CHANNEL = "https://t.me/yoursanctuary_ru"


@dataclass(frozen=True)
class Draft:
    day: int
    category: str
    title: str
    body: str
    format: str = "text"
    cta: bool = False


DRAFTS = (
    Draft(1, "Знакомство / закреп", "Другое пространство",
          "YOURSANCTUARY — цифровое пространство, в котором природные сцены складываются в визуальное путешествие. Здесь, в канале, мы будем показывать, как оно создаётся: от выбора кадра и звука до устройства интерфейса.\n\n"
          "Этот канал — не каталог пейзажей. Это дневник проекта и место для разговора о том, каким может быть цифровой опыт.", cta=True),
    Draft(2, "Наблюдение", "Лента без конечной точки?",
          "Иногда открываешь телефон, чтобы посмотреть что-то одно, а через несколько минут уже не помнишь, зачем его взял.\n\n"
          "Интересно, как изменилось бы наше отношение к экрану, если бы содержание складывалось не в бесконечный поток случайных событий, а в последовательное путешествие. Что для вас отличает одно от другого?"),
    Draft(3, "Киноязык", "Один кадр — два пространства",
          "Горный пейзаж можно снять так, чтобы зритель заметил прежде всего вершину. А можно оставить в центре облака, которые скрывают её очертания. В первом случае важен объект, во втором — то, как меняется пространство.\n\n"
          "При отборе сцен для YOURSANCTUARY нас интересует именно второй вопрос: что происходит внутри кадра, а не только насколько он красив."),
    Draft(4, "Обратная связь", "Что важнее в визуальном пространстве?",
          "Предлагаем выбрать один вариант:\n\n"
          "• Природный звук\n• Качество изображения\n• Последовательность сцен\n• Возможность взаимодействовать\n\n"
          "Ответ поможет понять, на чём сосредоточить дальнейшую работу.", format="poll_draft"),
    Draft(5, "Дневник разработки", "Интерфейс не обязан быть главным",
          "Сейчас мы работаем над тем, как текст, элементы управления и природное изображение могут сосуществовать в одном кадре.\n\n"
          "Хороший пример задачи — водопад: надпись может быть красивой сама по себе, но, если она перекрывает движение воды, композиция проигрывает. Поэтому мы экспериментируем с расположением текста и возможностью отказаться от него совсем."),
    Draft(6, "Демонстрация", "Посмотрите, как устроено пространство",
          "Вместо ещё одной подборки красивых пейзажей — сам YOURSANCTUARY. Откройте пространство и посмотрите несколько сцен.\n\n"
          "Интересно, какой момент запомнится именно вам: движение воды, свет, смена пейзажа или что-то другое?", cta=True),
    Draft(7, "Разговор с аудиторией", "Какой цифровой опыт вы хотели бы видеть чаще?",
          "Сейчас у нас есть доступ к огромному количеству изображений, музыки и историй. Но сам способ взаимодействия с ними часто выглядит одинаково.\n\n"
          "Что бы вы изменили в привычном интерфейсе цифровых медиа? Можно ответить одним предложением."),
)


def render(draft: Draft) -> str:
    body = escape(draft.body)
    if draft.cta:
        url = SITE + "?utm_source=telegram&utm_medium=channel&utm_campaign=editorial_pilot&utm_content=day" + str(draft.day)
        body += '\n\n<a href="' + escape(url, quote=True) + '">Открыть YOURSANCTUARY</a>'
    return "<b>" + escape(draft.title) + "</b>\n\n" + body


def preview_messages():
    groups = []
    for start in (0, 3, 5):
        end = {0: 3, 3: 5, 5: 7}[start]
        parts = ["<b>YOURSANCTUARY · редакционный пилот</b>\nЧерновики, не опубликованы."]
        for draft in DRAFTS[start:end]:
            parts.append("День " + str(draft.day) + " · " + escape(draft.category) +
                         (" · опрос: создать вручную" if draft.format == "poll_draft" else "") +
                         "\n\n" + render(draft))
        message = "\n\n──────────\n\n".join(parts)
        if len(message) > 3900:
            raise ValueError("Draft preview too long")
        groups.append(message)
    return groups


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin-preview", action="store_true", required=True)
    parser.parse_args()
    from config import env
    from telegram_client import TelegramAPI
    admin = env("TG_ADMIN_CHAT_ID")
    if not admin:
        raise RuntimeError("Missing admin destination")
    telegram = TelegramAPI(env("TG_BOT_TOKEN"), "", admin)
    if telegram.get_chat(telegram.admin_chat_id).get("type") != "private":
        raise RuntimeError("Private administrator chat required")
    for message in preview_messages():
        result = telegram.send_message(telegram.admin_chat_id, message,
                                       parse_mode="HTML", disable_web_page_preview=True)
        if not result.get("message_id"):
            raise RuntimeError("Telegram did not return message ID")
        print("EDITORIAL_PREVIEW_SENT", result["message_id"])


if __name__ == "__main__":
    main()
