# Pixabay editorial path (v171)

## Purpose

The channel uses a conceptual, cinematic image plus a short 3–4 paragraph
text in a quiet-luxury but mass-market register. The language model writes
**only the body**: no brand name, no link. The body ends with a one-line
bridge to the link. The script appends the only brand line and the URL, so
those two elements are never left to the model.

The cleaner also rejects three stock phrases that made consecutive posts sound
identical: `Здесь не нужно выбирать`, `история идёт сама` and `без вашего
участия`. A body containing one of them is regenerated or replaced by a
fallback.

## Openings

`OPENING_TYPES` in `pixabay_editorial.py` holds four hard-coded openings:

| Key | Opening |
| --- | --- |
| `question` | a question to the reader |
| `object` | a concrete object and a detail |
| `quote` | a short line spoken by the user |
| `weather` | weather or time of day |

The script picks one at random, passes the instruction to the model and
remembers the last three openings, so four consecutive posts cover all four
types. The cleaner rejects a body that starts with `Телефон`, `Экран`,
`Смартфон`, `phone` or `screen`.

## Keywords

`CONCEPT_KEYWORDS` is the single source of truth for the queries the bot may
send to Pixabay. The first seven are offered to the model; the last two are
conversion targets for the retired abstract tags.

| Keyword | What the photo shows |
| --- | --- |
| `minimalist interior` | empty rooms, quiet interiors |
| `empty corridor` | a hall or corridor without people |
| `dark window` | a dark window, night glass |
| `foggy glass` | fogged or misted glass |
| `rain on window` | rain running down a window |
| `abstract dark shadow` | a hard shadow on a wall or surface |
| `minimalist architecture` | bare walls, concrete geometry |
| `dark street light` | a street lamp in the dark |
| `silhouette` | a human silhouette against light |

The model appends one tag to the body:

```text
[image: rain on window]
```

`extract_image_tag()` removes the tag before delivery. `resolve_image_tag()`
maps synonyms (`window`, `fog`, `rain`, `shadow`, `lamp`), converts the retired
v169 tags and only then falls back to a random allowed query.

With `strict=True` (the production writer) the tag must have lexical support
in the body: `окно` supports `dark window`, `комната` supports
`minimalist interior`, `дождь` supports `rain on window`. If the model's tag
has no support, the bot uses a tag inferred from the body; if nothing can be
inferred, the answer is rejected and the model is asked again.

## Retired tags

`LEGACY_TAG_MAP` converts the old abstract vocabulary instead of searching for
it:

| Model output | Pixabay query |
| --- | --- |
| `cinematic noir` | `dark street light` |
| `abstract shadow` | `silhouette` |
| `dark tunnel` | `empty corridor` |
| `surrealism art` | `foggy glass` |
| `monochrome portrait` | `silhouette` |
| `sculpture dark` | `abstract dark shadow` |

## No nature

The client rejects a hit when its tags contain strong nature vocabulary
(`landscape`, `forest`, `mountain`, `ocean`, `sky`, `sunset`, `tree`, …) and
no conceptual tag (`interior`, `window`, `glass`, `rain`, `fog`, `shadow`,
`architecture`, `street`, `silhouette`, …). This catches noisy Pixabay results
without rejecting a rain-on-window photo merely because it also has the `rain`
tag.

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

The prompt asks for the body only. It forbids the brand name, the link, the
phone/screen opening, the three stock phrases and the heavy philosophical
register. It asks for 3–4 short paragraphs of 1–2 sentences, a final bridge
phrase with a colon (`Если вам нужна эта пауза, она уже ждёт вас:`) and a
`[image: ...]` line. The tag must point at a concrete object or location from
the second paragraph, not at a general mood. The exact text lives in
`PR_DIRECTOR_PROMPT`.

A random everyday situation (`TOPIC_HINTS`, twelve entries) is added to the
user turn so consecutive posts do not share the same scene.

OpenAI is used when `OPENAI_API_KEY` is set (`OPENAI_MODEL`,
`OPENAI_BASE_URL` optional). Otherwise the existing DeepSeek key is used with
the same prompt.

## Final assembly

`finalize_post(body)` appends exactly:

```text
<body ending with a bridge colon:

YOURSANCTUARY
https://yoursanctuary.ru
```

`BRAND_NAME` is written once in the module; the model never sees it. The
link is always the last line, directly under the brand line, so the bridge
phrase flows into the sign-off and the link.

The cleaner enforces:

- 3–4 paragraphs, each 1–2 sentences, the last one a bridge with a colon;
- no headings, lists, emoji or hashtags;
- no sign-up/CTA/infobusiness phrases;
- no heavy philosophical register (`HEAVY_TERMS`);
- no `CLICHE_PHRASES` from the repeated-formula blacklist;
- no brand mention and no URL in the model body;
- no `Телефон`/`Экран` opening;
- a tag with lexical support in the body (`strict=True`);
- the body at most **761 characters**, so the final post fits **800
  characters** together with the brand line and URL, under the 1024-character
  Telegram caption limit.

If the model answer fails any rule, it is discarded, not repaired.

## Fallbacks

`FALLBACK_POSTS` holds twelve short bodies (three paragraphs each, no brand,
no URL). `fallback_post()` adds one of the bridge phrases so the link still
has a lead-in. When the model is unavailable, times out or returns copy that
fails the cleaner, one body is chosen at random — avoiding the tags of the
last three posts. The channel therefore does not publish the same fallback
twice in a row.

## Delivery

`PixabayPoster.create_draft()` sends the image and the finalized text to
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
