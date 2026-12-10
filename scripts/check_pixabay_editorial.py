"""Offline self-check for the Pixabay v169 editorial path.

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
    CONCEPT_KEYWORDS,
    EDITORIAL_URL,
    EDITORIAL_VERSION,
    FALLBACK_POSTS,
    MAX_POST_CHARS,
    PR_DIRECTOR_PROMPT,
    TOPIC_HINTS,
    EditorialCopy,
    EditorialWriter,
    PixabayClient,
    PixabayError,
    PixabayImage,
    PixabayPoster,
    clean_generated_post,
    clean_post,
    extract_image_tag,
    fallback_post,
    resolve_image_tag,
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
        tag = keyword or "abstract shadow"
        return PixabayImage(
            keyword=tag,
            image_id=self._next_id,
            page_url=f"https://pixabay.com/photos/{self._next_id}/",
            image_url=f"https://cdn.pixabay.com/photo/{self._next_id}.jpg",
            width=1600,
            height=2000,
            author="editorial",
            tags="abstract, shadow, art",
            local_path=str(self.image_path),
        )


class FakeWriter:
    def __init__(self, tag: str = "abstract shadow"):
        self.tag = tag
        self.seen_avoid: List[str] = []

    def write(self, hint: str = "", avoid_tags=()) -> EditorialCopy:
        self.seen_avoid = list(avoid_tags)
        return EditorialCopy(
            text=(
                "Телефон снова светится. Ещё одно уведомление, ещё одно решение.\n\n"
                "День заканчивается, а голова всё ещё работает. Знакомо?\n\n"
                "YOURSANCTUARY — это пауза на несколько минут. Одно видео, один жест, "
                "без ленты и без выбора.\n\n"
                "https://yoursanctuary.ru"
            ),
            source="deepseek",
            image_tag=self.tag,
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
                "tags": "architecture, minimal, building, shadow",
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
                "tags": "abstract, shadow, art, light",
            },
        ],
    }


def check_editorial_contract() -> None:
    assert EDITORIAL_VERSION == "169"
    assert MAX_POST_CHARS == 800
    assert list(CONCEPT_KEYWORDS) == [
        "minimalist architecture",
        "dark tunnel",
        "abstract shadow",
        "surrealism art",
        "monochrome portrait",
        "sculpture dark",
        "minimalist interior",
        "cinematic noir",
    ]
    assert "PR-директор YOURSANCTUARY" in PR_DIRECTOR_PROMPT
    assert "Quiet Luxury" in PR_DIRECTOR_PROMPT
    assert "3–4 коротких абзаца" in PR_DIRECTOR_PROMPT
    assert "1–2 предложения" in PR_DIRECTOR_PROMPT
    assert "не больше 700 символов" in PR_DIRECTOR_PROMPT
    assert "[image: <тег>]" in PR_DIRECTOR_PROMPT
    assert "https://yoursanctuary.ru" in PR_DIRECTOR_PROMPT
    assert len(TOPIC_HINTS) >= 10
    assert len(set(TOPIC_HINTS)) == len(TOPIC_HINTS)
    rng = random.Random(7)
    for _ in range(40):
        assert PixabayClient.choose_keyword(rng) in CONCEPT_KEYWORDS


def check_tags() -> None:
    raw = "Первый абзац.\n\nВторой абзац.\n\n[image: minimalist interior]\n\nhttps://yoursanctuary.ru"
    body, tag = extract_image_tag(raw)
    assert tag == "minimalist interior"
    assert "[image" not in body
    assert "minimalist interior" not in body
    assert resolve_image_tag("empty room") == "minimalist interior"
    assert resolve_image_tag("SHADOW") == "abstract shadow"
    assert resolve_image_tag("statue") == "sculpture dark"
    assert resolve_image_tag("cat") in CONCEPT_KEYWORDS
    inferred = resolve_image_tag("banana", "В пустой комнате становится тихо.")
    assert inferred == "minimalist interior", inferred
    random_tag = resolve_image_tag("banana", "Сегодня хорошая погода.")
    assert random_tag in CONCEPT_KEYWORDS


def check_client(tmp: Path) -> None:
    client = PixabayClient(api_key="test", session=FakeSession(make_payload(), make_image_bytes()))
    hits = client.search("abstract shadow")
    assert len(hits) == 3
    assert client.is_conceptual(hits[0]) is True
    assert client.is_conceptual(hits[1]) is False
    selected = client.select("abstract shadow", rng=random.Random(1))
    assert selected.image_id in {111, 333}, selected
    assert selected.image_url.endswith(".jpg")
    downloaded = client.download(selected, media_dir=tmp)
    assert Path(downloaded.local_path).exists()
    assert downloaded.local_path.endswith(".jpg")
    assert downloaded.image_id == selected.image_id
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
        "Телефон снова светится. Ещё одно уведомление.\n\n"
        "День заканчивается, а голова всё ещё работает.\n\n"
        "YOURSANCTUARY — пауза на несколько минут.\n\n"
        "[image: cinematic noir]\n\n"
        "https://example.com #тень 🙂"
    )
    cleaned, tag = clean_generated_post(raw)
    assert tag == "cinematic noir"
    assert cleaned.endswith(EDITORIAL_URL), cleaned
    assert "example.com" not in cleaned
    assert "🙂" not in cleaned
    assert "[image" not in cleaned
    assert cleaned.count("\n\n") == 3, cleaned
    assert len(cleaned) <= MAX_POST_CHARS

    assert clean_post("Подпишись на курс и успей купить") == ""
    assert clean_post("Встреча с Тенью — это путь Юнга и Данте.") == ""

    two_blocks = (
        "Телефон лежит на столе. Уведомления всё ещё идут.\n\n"
        "Можно закрыть вкладки. Дальше короткое кино идёт само."
    )
    split_cleaned = clean_post(two_blocks)
    assert split_cleaned.count("\n\n") == 3, split_cleaned
    assert len(split_cleaned) <= MAX_POST_CHARS

    long_raw = "\n\n".join(
        ["Очень длинный абзац о телефоне и шуме, который не заканчивается. " * 8] * 4
    )
    long_cleaned = clean_post(long_raw)
    assert long_cleaned.endswith(EDITORIAL_URL)
    assert len(long_cleaned) <= MAX_POST_CHARS, len(long_cleaned)

    unbroken = "\n\n".join(["слово " * 90] * 3)
    unbroken_cleaned = clean_post(unbroken)
    assert unbroken_cleaned.endswith(EDITORIAL_URL)
    assert len(unbroken_cleaned) <= MAX_POST_CHARS, len(unbroken_cleaned)


def check_fallbacks() -> None:
    assert len(FALLBACK_POSTS) == 12
    assert len({text for _, text in FALLBACK_POSTS}) == 12
    for tag, text in FALLBACK_POSTS:
        assert tag in CONCEPT_KEYWORDS, tag
        assert text.endswith(EDITORIAL_URL), text
        assert text.count("\n\n") == 3, text
        assert len(text) <= MAX_POST_CHARS, len(text)

    draws = {fallback_post()[0] for _ in range(80)}
    assert len(draws) >= 6, len(draws)

    only_tag = "surrealism art"
    _, chosen_tag = fallback_post(
        rng=random.Random(2),
        avoid_tags=[tag for tag in CONCEPT_KEYWORDS if tag != only_tag],
    )
    assert chosen_tag == only_tag, chosen_tag

    writer = EditorialWriter(deepseek=RaisingModel())
    writer.openai_key = ""  # the audit must never call a real model
    copies = [writer.write() for _ in range(20)]
    assert all(copy.source == "fallback" for copy in copies)
    assert all(copy.text.endswith(EDITORIAL_URL) for copy in copies)
    assert all(copy.image_tag in CONCEPT_KEYWORDS for copy in copies)
    assert len({copy.text for copy in copies}) >= 5


def check_poster(tmp: Path, image_path: Path) -> None:
    db = GrowthDB(tmp / "test.db")
    db.init()
    client = FakeClient(image_path)
    writer = FakeWriter("abstract shadow")
    telegram = FakeTelegram()
    poster = PixabayPoster(
        db=db,
        telegram=telegram,
        client=client,
        writer=writer,
        media_dir=tmp,
    )
    preview = poster.preview()
    assert preview["keyword"] == "abstract shadow"
    assert preview["image_tag"] == "abstract shadow"
    assert client.calls[0] == "abstract shadow", client.calls
    assert db.get_meta("pixabay_recent_tags") == "abstract shadow"
    assert preview["generation"].engine == "pixabay:largeImageURL"
    assert preview["bilingual"].ru_text.endswith(EDITORIAL_URL)
    assert preview["generation"].quality["ok"] is True

    result = poster.admin_test()
    assert result["media_message_id"] == 101
    assert result["keyword"] == "abstract shadow"
    assert "abstract shadow" in writer.seen_avoid, writer.seen_avoid
    assert telegram.media and telegram.media[0]["caption"].endswith(EDITORIAL_URL)
    assert len(telegram.media[0]["caption"]) <= MAX_POST_CHARS
    assert telegram.messages and "Pixabay v169" in telegram.messages[0]["text"]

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
        writer=FakeWriter("cinematic noir"),
        media_dir=tmp,
    )
    poster = ChannelPoster(db, telegram=telegram, deepseek=None, dry_run=False)
    poster._pixabay_poster = pixabay
    assert poster._pixabay_ready() is True

    preview = poster.preview_generated()
    assert preview["keyword"] == "cinematic noir"
    assert preview["image_tag"] == "cinematic noir"
    assert client.calls[0] == "cinematic noir", client.calls
    rendered = format_preview_generated(1, preview)
    assert "cinematic noir" in rendered
    assert "largeImageURL" in rendered
    assert "Символов:" in rendered

    result = poster.admin_test()
    assert result["media_message_id"] == 101
    assert result["keyword"] == "cinematic noir"

    draft = poster._publish_generated("22:00")
    assert draft["reason"] == "draft_pending"
    assert db.review_slot_exists("22:00") is True


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ys-pixabay-check-") as temp:
        tmp = Path(temp)
        image_path = tmp / "sample.jpg"
        image_path.write_bytes(make_image_bytes())
        check_editorial_contract()
        check_tags()
        check_client(tmp)
        check_clean_post()
        check_fallbacks()
        check_poster(tmp, image_path)
        check_channel_poster(tmp, image_path)
    print(
        "PIXABAY_CHECK_OK keywords=8 version=169 fallbacks=12 max_chars=800"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
