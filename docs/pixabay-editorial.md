# Pixabay editorial path (v168)

## Purpose

The channel leaves the nature-first visual language. A post is now a
conceptual, cinematic image plus a 3–4 paragraph text in the quiet-luxury
register of Jung and Dante. No landscapes, no forests, no sea, no app
screenshots.

## Keywords

Exactly one keyword is chosen at random for each post. Free-form search is
not allowed; `PixabayClient.search()` rejects any keyword outside this list.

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

`CONCEPT_KEYWORDS` in `pixabay_editorial.py` is the single source of truth.

## No nature

The client rejects a hit when its tags contain strong nature vocabulary
(`landscape`, `forest`, `mountain`, `ocean`, `sky`, `sunset`, `tree`, …) and
no conceptual tag (`architecture`, `tunnel`, `shadow`, `interior`, `noir`,
`sculpture`, …). This catches noisy Pixabay results without rejecting an
architecture photo merely because it also has a patch of sky.

The same filter is checked in `scripts/check_pixabay_editorial.py`.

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

The exact PR-director prompt lives in `PR_DIRECTOR_PROMPT`:

> Ты — PR-директор YOURSANCTUARY (психоанализ Юнга, путь Данте, цифровое
> убежище). Напиши пост (3-4 абзаца). Тон: загадочный, Quiet Luxury, без
> инфобизнеса. Темы: встреча с Тенью, уход от суеты, отказ от иллюзии
> выбора. В конце: https://yoursanctuary.ru

OpenAI is used when `OPENAI_API_KEY` is set (`OPENAI_MODEL`,
`OPENAI_BASE_URL` optional). Otherwise the existing DeepSeek key is used with
the same prompt. If the model is unavailable or returns infobusiness
vocabulary, a curated four-paragraph fallback is used.

The cleaner enforces:

- 3–4 paragraphs;
- no headings, lists, emoji or hashtags;
- no sign-up/CTA/infobusiness phrases;
- the final line is exactly `https://yoursanctuary.ru`;
- at most 1000 characters, so the text fits a Telegram photo caption.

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
Dribbble flow are untouched. They remain available as a fallback when
`PIXABAY_API_KEY` is not configured, so an existing deployment does not stop
posting during the migration.
