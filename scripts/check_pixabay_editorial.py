"""Offline self-check for the Pixabay v171 editorial path.

Run from the repository root:

    .venv\\Scripts\\python.exe scripts\\check_pixabay_editorial.py

The check never touches Pixabay, Telegram or the language model. It exercises
the same code with deterministic fakes, so it can run in CI before the tick.
"""
from __future__ import annotations

import io
import logging
import random
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.disable(logging.CRITICAL)

import requests
from PIL import Image

from db import GrowthDB
from channel_poster import ChannelPoster, format_preview_generated
from pixabay_editorial import (
    BRAND_NAME,
    BRIDGE_PHRASES,
    CLICHE_PHRASES,
    CONCEPT_KEYWORDS,
    EDITORIAL_URL,
    EDITORIAL_VERSION,
    FALLBACK_POSTS,
    MAX_POST_CHARS,
    OPENING_KEYS,
    OPENING_TYPES,
    PR_DIRECTOR_PROMPT,
    PROMPT_KEYWORDS,
    EditorialCopy,
    EditorialWriter,
    PixabayClient,
    PixabayError,
    PixabayImage,
    PixabayPoster,
    _normalized_text,
    choose_opening,
    clean_generated_post,
    clean_post,
    extract_image_tag,
    fallback_post,
    finalize_post,
    resolve_image_tag,
    tag_supports_text,
)


class FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        payload: Any = None,
        content: bytes = b"",
        content_type: str = "application/json",
    ):
        self.status_code = status
        self._payload = payload
        self._content = content
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def iter_content(self, chunk_size: int = 131072):
        for start in range(0, len(self._content), chunk_size):
            yield self._content[start:start + chunk_size]


class FakeSession:
    def __init__(self, payload: Dict[str, Any], image_bytes: bytes):
        self.payload = payload
        self.image_bytes = image_bytes
        self.calls: List[str] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append(url)
        if url.startswith("https://pixabay.com/api/"):
            return FakeResponse(payload=self.payload)
        return FakeResponse(content=self.image_bytes, content_type="image/jpeg")


class FakeClient:
    """Return a fresh image for every call and remember the requested tag."""

    def __init__(self, image_path: Path):
        self.image_path = image_path
        self.available = True
        self.calls: List[str] = []
        self._next_id = 900

    def fetch_random(self, keyword=None, **kwargs):
        self.calls.append(keyword or "")
        self._next_id += 1
        tag = keyword or "minimalist interior"
        return PixabayImage(
            keyword=tag,
            image_id=self._next_id,
            page_url=f"https://pixabay.com/photos/{self._next_id}/",
            image_url=f"https://cdn.pixabay.com/photo/{self._next_id}.jpg",
            width=1600,
            height=2000,
            author="editorial",
            tags="interior, window, light",
            local_path=str(self.image_path),
        )


BODY = (
    "За окном темно. Дождь стучит по стеклу.\n\n"
    "Комната затихает, и вопросы можно на время отложить.\n\n"
    "Короткая история идёт без спешки, и вы просто смотрите.\n\n"
    "Попробуйте просто посмотреть:"
)


class FakeWriter:
    def __init__(self, tag: str = "dark window", opening: str = "object"):
        self.tag = tag
        self.opening = opening
        self.seen_avoid: List[str] = []
        self.seen_openings: List[str] = []

    def write(self, hint: str = "", avoid_tags=(), avoid_openings=()) -> EditorialCopy:
        self.seen_avoid = list(avoid_tags)
        self.seen_openings = list(avoid_openings)
        return EditorialCopy(
            text=BODY,
            source="deepseek",
            image_tag=self.tag,
            opening=self.opening,
        )


class RaisingModel:
    def chat(self, *args: Any, **kwargs: Any) -> str:
        raise RuntimeError("model is down")


class FakeTelegram:
    admin_chat_id = "42"
    channel_id = "@test"

    def __init__(self):
        self.media: List[Dict[str, Any]] = []
        self.messages: List[Dict[str, Any]] = []

    def send_media_to(self, chat_id, image_path, caption="", parse_mode=None):
        self.media.append(
            {"chat_id": chat_id, "image_path": image_path, "caption": caption, "parse_mode": parse_mode}
        )
        return {"message_id": 101, "kind": "photo_file"}

    def send_message(self, chat_id, text, **kwargs):
        self.messages.append({"chat_id": chat_id, "text": text})
        return {"message_id": 102}

    def api_call(self, method, payload=None, **kwargs):
        return {"ok": True}


def make_image_bytes() -> bytes:
    image = Image.new("RGB", (1200, 1500), (7, 7, 9))
    for y in range(0, 1500, 40):
        for x in range(0, 1200, 40):
            if (x // 40 + y // 40) % 7 == 0:
                image.putpixel((x, y), (214, 199, 178))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def make_payload() -> Dict[str, Any]:
    return {
        "totalHits": 3,
        "hits": [
            {
                "id": 111,
                "pageURL": "https://pixabay.com/photos/111/",
                "largeImageURL": "https://cdn.pixabay.com/photo/111.jpg",
                "imageWidth": 1600,
                "imageHeight": 2000,
                "user": "architect",
                "tags": "interior, window, light, shadow",
            },
            {
                "id": 222,
                "pageURL": "https://pixabay.com/photos/222/",
                "largeImageURL": "https://cdn.pixabay.com/photo/222.jpg",
                "imageWidth": 1600,
                "imageHeight": 2000,
                "user": "hiker",
                "tags": "forest, mountain, landscape, sky",
            },
            {
                "id": 333,
                "pageURL": "https://pixabay.com/photos/333/",
                "largeImageURL": "https://cdn.pixabay.com/photo/333.jpg",
                "imageWidth": 1400,
                "imageHeight": 1800,
                "user": "painter",
                "tags": "rain, window, glass, light",
            },
        ],
    }


def check_editorial_contract() -> None:
    assert EDITORIAL_VERSION == "171"
    assert MAX_POST_CHARS == 800
    assert len(CONCEPT_KEYWORDS) == 9
    assert list(PROMPT_KEYWORDS) == list(CONCEPT_KEYWORDS[:7])
    assert BRAND_NAME not in PR_DIRECTOR_PROMPT
    assert EDITORIAL_URL not in PR_DIRECTOR_PROMPT
    assert "3–4 коротких абзаца" in PR_DIRECTOR_PROMPT
    assert "фраза-мостик" in PR_DIRECTOR_PROMPT
    assert "двоеточием" in PR_DIRECTOR_PROMPT
    assert "втором абзаце" in PR_DIRECTOR_PROMPT
    assert "Здесь не нужно выбирать" in PR_DIRECTOR_PROMPT
    assert "Не начинай текст со слов «Телефон»" in PR_DIRECTOR_PROMPT
    assert "[image: <тег>]" in PR_DIRECTOR_PROMPT
    assert [key for key, _ in OPENING_TYPES] == list(OPENING_KEYS)
    assert list(OPENING_KEYS) == ["question", "object", "quote", "weather"]
    assert len(BRIDGE_PHRASES) >= 2
    assert all(phrase.endswith(":") for phrase in BRIDGE_PHRASES)
    assert len(CLICHE_PHRASES) >= 3


def check_openings() -> None:
    chosen = choose_opening(["question", "object", "quote"], rng=random.Random(1))
    assert chosen[0] == "weather", chosen
    for _ in range(30):
        key, instruction = choose_opening()
        assert key in OPENING_KEYS
        assert instruction


def check_tags() -> None:
    assert resolve_image_tag("cinematic noir") == "dark street light"
    assert resolve_image_tag("abstract shadow") == "silhouette"
    assert resolve_image_tag("dark tunnel") == "empty corridor"
    assert resolve_image_tag("empty room") == "minimalist interior"
    assert resolve_image_tag("rain on window") == "rain on window"
    assert resolve_image_tag("banana", "Дождь стучит по стеклу.") == "rain on window"
    assert resolve_image_tag("banana", "В пустой комнате становится тихо.") == "minimalist interior"
    assert resolve_image_tag("banana", "Сегодня хорошая погода.") in CONCEPT_KEYWORDS

    assert tag_supports_text("minimalist interior", "В комнате тихо") is True
    assert tag_supports_text("dark window", "За окном темно") is True
    assert tag_supports_text("rain on window", "Дождь по стеклу") is True
    assert tag_supports_text("rain on window", "Сегодня хорошая погода") is False

    assert resolve_image_tag("rain on window", "За окном темно.", strict=True) == "dark window"
    assert (
        resolve_image_tag("minimalist interior", "В комнате тихо.", strict=True)
        == "minimalist interior"
    )
    assert resolve_image_tag("rain on window", "Сегодня хорошая погода.", strict=True) == ""
    assert (
        resolve_image_tag("cinematic noir", "Фонарь на улице.", strict=True)
        == "dark street light"
    )

    raw = (
        "Первый абзац.\n\nВторой абзац.\n\n[image: cinematic noir]\n\n"
        "https://yoursanctuary.ru"
    )
    body, tag = extract_image_tag(raw)
    assert tag == "cinematic noir"
    assert "[image" not in body
    assert body.endswith("https://yoursanctuary.ru")


def check_client(tmp: Path) -> None:
    client = PixabayClient(api_key="test", session=FakeSession(make_payload(), make_image_bytes()))
    hits = client.search("minimalist interior")
    assert len(hits) == 3
    assert client.is_conceptual(hits[0]) is True
    assert client.is_conceptual(hits[1]) is False
    rainy = client.search("rain on window")
    assert client.is_conceptual(rainy[2]) is True
    selected = client.select("minimalist interior", rng=random.Random(1))
    assert selected.image_id in {111, 333}, selected
    downloaded = client.download(selected, media_dir=tmp)
    assert Path(downloaded.local_path).exists()
    with Image.open(downloaded.local_path) as image:
        assert image.mode == "RGB"
        assert max(image.size) <= 2048
    try:
        client.search("forest landscape")
    except PixabayError:
        pass
    else:
        raise AssertionError("a non-conceptual keyword must be rejected")

    no_key = PixabayClient(api_key="", session=FakeSession(make_payload(), make_image_bytes()))
    assert no_key.available is False


def check_clean_post() -> None:
    raw = (
        "За окном темно. Комната затихает.\n\n"
        "Вопросы можно на время отложить. Ничего не нужно решать.\n\n"
        "Короткая история идёт без спешки, и вы просто смотрите.\n\n"
        "Попробуйте просто посмотреть:\n\n"
        "[image: dark window]\n\n"
        "https://example.com #тень 🙂"
    )
    cleaned, tag = clean_generated_post(raw)
    assert tag == "dark window"
    assert cleaned.endswith("Попробуйте просто посмотреть:")
    assert "example.com" not in cleaned
    assert "🙂" not in cleaned
    assert "[image" not in cleaned
    assert cleaned.count("\n\n") == 3
    assert len(cleaned) <= MAX_POST_CHARS

    final = finalize_post(cleaned)
    assert final.endswith(EDITORIAL_URL)
    assert final.count(BRAND_NAME) == 1
    assert f"\n\n{BRAND_NAME}\n{EDITORIAL_URL}" in final
    assert len(final) <= MAX_POST_CHARS

    assert clean_post("Подпишись на курс и успей купить") == ""
    assert clean_post("Встреча с Тенью — путь Юнга и Данте.") == ""
    assert clean_post("Здесь не нужно выбирать.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post("История идёт сама.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post("Всё без вашего участия.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post(f"{BRAND_NAME} — это тишина.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post("Телефон лежит на столе.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post("Экран погас.\n\nВторой абзац.\n\nТретий абзац.\n\nПопробуйте:") == ""
    assert clean_post("За окном темно.\n\nВторой абзац.\n\nТретий абзац без мостика.") == ""

    two_blocks = (
        "За окном темно. В комнате тихо.\n\n"
        "Короткая история идёт без спешки. Попробуйте просто посмотреть:"
    )
    split_cleaned = clean_post(two_blocks)
    assert split_cleaned.endswith(":"), split_cleaned

    long_raw = "\n\n".join(
        ["Очень длинный абзац о вечере и шуме, который не заканчивается. " * 8] * 3
    ) + "\n\nПопробуйте просто посмотреть:"
    long_final = finalize_post(clean_post(long_raw))
    assert long_final.endswith(EDITORIAL_URL)
    assert long_final.count(BRAND_NAME) == 1
    assert len(long_final) <= MAX_POST_CHARS, len(long_final)

    unbroken = "\n\n".join(["слово " * 90] * 3) + "\n\nПопробуйте просто посмотреть:"
    unbroken_final = finalize_post(clean_post(unbroken))
    assert unbroken_final.endswith(EDITORIAL_URL)
    assert len(unbroken_final) <= MAX_POST_CHARS, len(unbroken_final)


def check_fallbacks() -> None:
    assert len(FALLBACK_POSTS) == 12
    assert len({text for _, text in FALLBACK_POSTS}) == 12
    for tag, body in FALLBACK_POSTS:
        assert tag in CONCEPT_KEYWORDS, tag
        assert BRAND_NAME not in body
        assert EDITORIAL_URL not in body
        assert body.count("\n\n") == 2, body
        assert body.split()[0].lower() not in {"телефон", "экран", "смартфон"}

    draws = {fallback_post()[0] for _ in range(80)}
    assert len(draws) >= 6, len(draws)
    for _ in range(20):
        body, tag = fallback_post()
        assert tag in CONCEPT_KEYWORDS
        assert body.endswith(":")
        assert body.rsplit("\n\n", 1)[-1] in BRIDGE_PHRASES
        assert _normalized_text(body) and not any(
            _normalized_text(phrase) in _normalized_text(body) for phrase in CLICHE_PHRASES
        )
        final = finalize_post(body)
        assert final.endswith(EDITORIAL_URL)
        assert final.count(BRAND_NAME) == 1
        assert len(final) <= MAX_POST_CHARS, len(final)

    only_tag = "rain on window"
    _, chosen_tag = fallback_post(
        rng=random.Random(2),
        avoid_tags=[tag for tag in CONCEPT_KEYWORDS if tag != only_tag],
    )
    assert chosen_tag == only_tag, chosen_tag

    writer = EditorialWriter(deepseek=RaisingModel())
    writer.openai_key = ""  # the audit must never call a real model
    copies = [writer.write() for _ in range(20)]
    assert all(copy.source == "fallback" for copy in copies)
    assert all(copy.opening == "" for copy in copies)
    assert all(BRAND_NAME not in copy.text for copy in copies)
    assert all(copy.text.endswith(":") for copy in copies)
    assert all(finalize_post(copy.text).endswith(EDITORIAL_URL) for copy in copies)
    assert len({copy.text for copy in copies}) >= 5


def check_poster(tmp: Path, image_path: Path) -> None:
    db = GrowthDB(tmp / "test.db")
    db.init()
    client = FakeClient(image_path)
    writer = FakeWriter("dark window", "object")
    telegram = FakeTelegram()
    poster = PixabayPoster(
        db=db,
        telegram=telegram,
        client=client,
        writer=writer,
        media_dir=tmp,
    )
    preview = poster.preview()
    assert preview["keyword"] == "dark window"
    assert preview["image_tag"] == "dark window"
    assert preview["opening"] == "object"
    assert client.calls[0] == "dark window", client.calls
    assert preview["text"].endswith(EDITORIAL_URL)
    assert preview["text"].count(BRAND_NAME) == 1
    assert f"\n\n{BRAND_NAME}\n{EDITORIAL_URL}" in preview["text"]
    assert preview["generation"].quality["ok"] is True
    assert db.get_meta("pixabay_recent_tags") == "dark window"
    assert db.get_meta("pixabay_recent_openings") == "object"

    result = poster.admin_test()
    assert result["media_message_id"] == 101
    assert "dark window" in writer.seen_avoid
    assert "object" in writer.seen_openings
    assert telegram.media and telegram.media[0]["caption"].endswith(EDITORIAL_URL)
    assert telegram.media[0]["caption"].count(BRAND_NAME) == 1
    assert len(telegram.media[0]["caption"]) <= MAX_POST_CHARS
    assert telegram.messages and "Pixabay v171" in telegram.messages[0]["text"]

    draft = poster.create_draft("21:30")
    assert draft["reason"] == "draft_pending", draft
    assert db.review_slot_exists("21:30") is True
    assert len(telegram.media[-1]["caption"]) <= MAX_POST_CHARS


def check_channel_poster(tmp: Path, image_path: Path) -> None:
    db = GrowthDB(tmp / "integration.db")
    db.init()
    client = FakeClient(image_path)
    telegram = FakeTelegram()
    pixabay = PixabayPoster(
        db=db,
        telegram=telegram,
        client=client,
        writer=FakeWriter("rain on window", "weather"),
        media_dir=tmp,
    )
    poster = ChannelPoster(db, telegram=telegram, deepseek=None, dry_run=False)
    poster._pixabay_poster = pixabay
    assert poster._pixabay_ready() is True

    preview = poster.preview_generated()
    assert preview["keyword"] == "rain on window"
    assert preview["image_tag"] == "rain on window"
    assert preview["opening"] == "weather"
    assert client.calls[0] == "rain on window", client.calls
    rendered = format_preview_generated(1, preview)
    assert "rain on window" in rendered
    assert "largeImageURL" in rendered
    assert "Начало:" in rendered
    assert "Символов:" in rendered

    result = poster.admin_test()
    assert result["media_message_id"] == 101
    assert result["keyword"] == "rain on window"

    draft = poster._publish_generated("22:00")
    assert draft["reason"] == "draft_pending", draft
    assert db.review_slot_exists("22:00") is True


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ys-pixabay-check-") as temp:
        tmp = Path(temp)
        image_path = tmp / "sample.jpg"
        image_path.write_bytes(make_image_bytes())
        check_editorial_contract()
        check_openings()
        check_tags()
        check_client(tmp)
        check_clean_post()
        check_fallbacks()
        check_poster(tmp, image_path)
        check_channel_poster(tmp, image_path)
    print(
        "PIXABAY_CHECK_OK keywords=9 version=171 fallbacks=12 openings=4 "
        "bridges=3 max_chars=800"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
