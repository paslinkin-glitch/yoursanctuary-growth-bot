# Pixabay editorial path (v169)

## Purpose

The channel uses a conceptual, cinematic image plus a short 3–4 paragraph
text in a quiet-luxury but mass-market register. The text is written first and
names the image mood in a trailing tag; the picture is then picked from that
tag. No landscapes, no forests, no sea, no app screenshots.

## Keywords

`CONCEPT_KEYWORDS` in `pixabay_editorial.py` is the single source of truth for
the eight queries the bot may send to Pixabay. Free-form search is rejected by
`PixabayClient.search()`.

| Keyword | Role |
| --- | --- |
| `minimalist architecture` | minimalism, empty geometry |
| `dark tunnel` | threshold, the descent |
| `abstract shadow` | the Shadow |
| `surrealism art` | dream logic |
| `monochrome portrait` | noir portrait |
| `sculpture dark` | statues, art, stone |
| `minimalist interior` | empty rooms |
| `cinematic noir` | cinematic noir |

The language model does not search freely. It appends one tag to the copy:

```text
[image: minimalist interior]
```

`extract_image_tag()` removes the tag before delivery. `resolve_image_tag()`
maps loose synonyms (`shadow`, `empty room`, `statue`, `dream`) onto the
canonical query, infers a tag from the text when the model forgot it, and
finally falls back to a random allowed query. The last three used tags are
passed back to the writer so the same room or tunnel is not reused post after
post.

## No nature

The client rejects a hit when its tags contain strong nature vocabulary
(`landscape`, `forest`, `mountain`, `ocean`, `sky`, `sunset`, `tree`, …) and
no conceptual tag (`architecture`, `tunnel`, `shadow`, `interior`, `noir`,
`sculpture`, …). This catches noisy Pixabay results without rejecting an
architecture photo merely because it also has a patch of sky.

## Image rules

- Search: `GET https://pixabay.com/api/` with `image_type=photo`,
  `safesearch=true`, `order=popular`.
- Download the `largeImageURL` only.
- Minimum 800 px on the short side, maximum 2048 px after resizing.
- 30 KB – 20 MB.
- Converted to RGB JPEG (quality 92, progressive) so Telegram receives a
  stable `image/jpeg` file.
- Every downloaded image ID is recorded in SQLite (`pixabay_used:<id>`) and
  a repeat is retried, so the channel does not publish the same picture twice.

## Text prompt

The exact prompt lives in `PR_DIRECTOR_PROMPT`:

> Ты — PR-директор YOURSANCTUARY, цифрового убежища для тех, кто устал от
> стресса и выгорания. Вместо бесконечной ленты здесь короткое интерактивное
> кино: человек перестаёт выбирать и просто смотрит.
>
> Аудитория — занятые люди, которые устали от уведомлений, решений и
> необходимости всё контролировать. Пиши так, чтобы понял человек после
> работы, с телефоном в руке.
>
> Формат: 3–4 коротких абзаца, в каждом 1–2 предложения. Одна мысль на
> абзац. Тон: Quiet Luxury — спокойный, простой, без давления.
>
> Первое предложение — конкретная сцена: место, предмет, действие, без
> времени на часах. Без обобщений вроде «иногда хочется». Не повторяй
> формулу «здесь нет ленты» в каждом посте и не начинай абзац с названия
> бренда. Не пиши «YOURSANCTUARY — это»; вплети название в обычное
> предложение.
>
> Запрещено: философские термины (Юнг, Данте, архетип, психоанализ),
> метафоры ради метафор, эмодзи, хэштеги, заголовки, списки, призывы
> подписаться, купить или успеть. Не обещай лечение, терапию, улучшение
> сна или психологические эффекты.
>
> Весь текст вместе со ссылкой — не больше 700 символов. Перед ссылкой
> отдельной строкой укажи тег изображения в формате `[image: <тег>]`.
> Последняя строка — https://yoursanctuary.ru.

A random everyday situation (`TOPIC_HINTS`, twelve entries) is added to the
user turn so consecutive posts do not open with the same scene.

OpenAI is used when `OPENAI_API_KEY` is set (`OPENAI_MODEL`,
`OPENAI_BASE_URL` optional). Otherwise the existing DeepSeek key is used with
the same prompt.

The cleaner enforces:

- 3–4 paragraphs, each 1–2 sentences;
- no headings, lists, emoji or hashtags;
- no sign-up/CTA/infobusiness phrases;
- no heavy philosophical register (`HEAVY_TERMS`);
- the final line is exactly `https://yoursanctuary.ru`;
- at most **800 characters**, URL included, under the 1024-character Telegram
  caption limit.

If the model answer fails any rule, it is discarded, not repaired.

## Fallbacks

`FALLBACK_POSTS` holds twelve short, ready posts (three paragraphs and the
URL each). When the model is unavailable, times out or returns copy that fails
the cleaner, one post is chosen at random — avoiding the tags of the last three
posts. The channel therefore does not publish the same fallback twice in a
row.

## Delivery

`PixabayPoster.create_draft()` sends the image and text to
`TG_ADMIN_CHAT_ID` with the existing approve/reject buttons. The public
channel is still updated only by `publish_approved()` through `copyMessage`,
so an unapproved image never reaches the channel.

## Configuration

`.env`:

```dotenv
PIXABAY_API_KEY=...
# optional, otherwise DeepSeek is used
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
```

GitHub Actions: add `PIXABAY_API_KEY` (and optionally `OPENAI_API_KEY`) to the
repository secrets. `sanctuary-bot.yml` already passes both names into the
cloud task.

## Commands

```powershell
.venv\Scripts\python.exe scripts\check_pixabay_editorial.py
.venv\Scripts\python.exe main.py --pixabay-preview
.venv\Scripts\python.exe main.py --pixabay-test
```

`--pixabay-preview` needs only `PIXABAY_API_KEY`; `--pixabay-test` also needs
Telegram. When the key is absent, both commands exit with
`PIXABAY_*_ERROR missing=PIXABAY_API_KEY` instead of publishing a landscape.

## Legacy path

`media_generator.py`, `studio_compositor.py`, `content_pipeline.py` and the
Dribbble flow are untouched. They remain available behind
`YS_ALLOW_LEGACY_NATURE=true`, so an existing deployment does not stop posting
during the migration.
