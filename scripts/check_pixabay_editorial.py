"""Offline self-check for the Pixabay v168 editorial path.

Run from the repository root:

    .venv\\Scripts\\python.exe scripts\\check_pixabay_editorial.py

The check never touches Pixabay, Telegram or DeepSeek. It exercises the same
code with deterministic fakes, so it can run in CI before the bot tick.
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
    PR_DIRECTOR_PROMPT,
    EditorialWriter,
    PixabayClient,
    PixabayError,
    PixabayImage,
    PixabayPoster,
    clean_post,
    fallback_text,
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
    def __init__(self, image: PixabayImage):
        self.image = image
        self.available = True
        self.calls = 0

    def fetch_random(self, keyword=None, **kwargs):
        self.calls += 1
        return self.image


class FakeWriter:
    def write(self, keyword: str, image: PixabayImage):
        text = (
            "Тень не приходит извне. Она ждёт там, где мы перестаём выбирать.\n\n"
            "Суета предлагает обойти. Тень предлагает пройти.\n\n"
            "Отказ от иллюзии выбора — это признание: иногда путь один.\n\n"
            "YOURSANCTUARY — цифровое убежище для тех, кто готов идти внутрь.\n\n"
            "https://yoursanctuary.ru"
        )
        return text, "deepseek"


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


def check_keywords() -> None:
    expected = [
        "minimalist architecture",
        "dark tunnel",
        "abstract shadow",
        "surrealism art",
        "monochrome portrait",
        "sculpture dark",
        "minimalist interior",
        "cinematic noir",
    ]
    assert list(CONCEPT_KEYWORDS) == expected, CONCEPT_KEYWORDS
    rng = random.Random(7)
    for _ in range(40):
        assert PixabayClient.choose_keyword(rng) in CONCEPT_KEYWORDS
    assert "PR-директор YOURSANCTUARY" in PR_DIRECTOR_PROMPT
    assert "3-4 абзаца" in PR_DIRECTOR_PROMPT
    assert PR_DIRECTOR_PROMPT.endswith("https://yoursanctuary.ru")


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
        "Первый абзац про Тень.\n\n"
        "Второй абзац про суету.\n\n"
        "Третий абзац про выбор.\n\n"
        "Четвёртый абзац про путь.\n\n"
        "https://example.com #тень 🙂"
    )
    cleaned = clean_post(raw, "abstract shadow")
    assert cleaned.endswith(EDITORIAL_URL), cleaned
    assert "example.com" not in cleaned
    assert "🙂" not in cleaned
    assert cleaned.count("\n\n") == 4, cleaned
    assert clean_post("Подпишись на курс и успей купить", "dark tunnel") == ""
    long_raw = "\n\n".join(["Очень длинный абзац о Тени и пути. " * 12] * 4)
    long_cleaned = clean_post(long_raw, "dark tunnel")
    assert long_cleaned.endswith(EDITORIAL_URL)
    assert len(long_cleaned) <= 1000, len(long_cleaned)
    for keyword in CONCEPT_KEYWORDS:
        text = fallback_text(keyword)
        assert text.endswith(EDITORIAL_URL)
        assert text.count("\n\n") == 4
        assert len(text) <= 1024


def check_poster(tmp: Path, image_path: Path) -> None:
    db = GrowthDB(tmp / "test.db")
    db.init()
    image = PixabayImage(
        keyword="abstract shadow",
        image_id=111,
        page_url="https://pixabay.com/photos/111/",
        image_url="https://cdn.pixabay.com/photo/111.jpg",
        width=1600,
        height=2000,
        author="architect",
        tags="abstract, shadow, art",
        local_path=str(image_path),
    )
    telegram = FakeTelegram()
    poster = PixabayPoster(
        db=db,
        telegram=telegram,
        client=FakeClient(image),
        writer=FakeWriter(),
        media_dir=tmp,
    )
    preview = poster.preview()
    assert preview["keyword"] == "abstract shadow"
    assert preview["generation"].engine == "pixabay:largeImageURL"
    assert preview["bilingual"].ru_text.endswith(EDITORIAL_URL)
    assert preview["generation"].quality["ok"] is True

    result = poster.admin_test()
    assert result["media_message_id"] == 101
    assert result["keyword"] == "abstract shadow"
    assert telegram.media and telegram.media[0]["caption"].endswith(EDITORIAL_URL)
    assert telegram.messages and "Pixabay v168" in telegram.messages[0]["text"]

    draft = poster.create_draft("21:30")
    assert draft["reason"] == "draft_pending", draft
    assert db.review_slot_exists("21:30") is True
    assert db.get_meta("pixabay_used:111") == "1"


def check_channel_poster(tmp: Path, image_path: Path) -> None:
    db = GrowthDB(tmp / "integration.db")
    db.init()
    image = PixabayImage(
        keyword="cinematic noir",
        image_id=444,
        page_url="https://pixabay.com/photos/444/",
        image_url="https://cdn.pixabay.com/photo/444.jpg",
        width=1600,
        height=2000,
        author="director",
        tags="cinematic, noir, film, dark",
        local_path=str(image_path),
    )
    telegram = FakeTelegram()
    pixabay = PixabayPoster(
        db=db,
        telegram=telegram,
        client=FakeClient(image),
        writer=FakeWriter(),
        media_dir=tmp,
    )
    poster = ChannelPoster(db, telegram=telegram, deepseek=None, dry_run=False)
    poster._pixabay_poster = pixabay
    assert poster._pixabay_ready() is True

    preview = poster.preview_generated()
    assert preview["keyword"] == "cinematic noir"
    rendered = format_preview_generated(1, preview)
    assert "cinematic noir" in rendered
    assert "largeImageURL" in rendered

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
        check_keywords()
        check_client(tmp)
        check_clean_post()
        check_poster(tmp, image_path)
        check_channel_poster(tmp, image_path)
    print("PIXABAY_CHECK_OK keywords=8 version=168")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
