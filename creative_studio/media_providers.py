"""Adapters for the zero-spend video chain.

One primary source (Hugging Face ZeroGPU, free personal account) and five
failovers (Agnes, Zhipu CogVideoX-Flash, NovAI, BytePlus Seedance, Runware).
Every adapter is fail-closed: it reports a precise preflight code and refuses to
submit until its own key, contract and zero-spend confirmation are present.

Only the Hugging Face source can run on a free account today; the other five are
kept behind explicit verification gates so an unverified account can never spend
money. Adapters never retry a generation request.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests

from config import env
from creative_studio.media_router import Ambiguous, Health, Rejected

HF_SPACE = "Lightricks/LTX-2-3"
HF_SPACE_SLUG = "lightricks-ltx-2-3"
HF_PARAMS = [
    "input_image",
    "prompt",
    "duration",
    "enhance_prompt",
    "seed",
    "randomize_seed",
    "height",
    "width",
]
HF_MIN_QUOTA_SECONDS = 90
# LTX-2's distilled two-stage pipeline asserts height % 64 == 0 and
# width % 64 == 0. 832x1472 keeps a 0.565 aspect (a 5 px crop to exact 9:16 at
# 1080x1920) and stays above the accepted 720x1280 source floor while using
# 22% fewer pixels than the Space's own 1024x1536 preset.
HF_HEIGHT = 1472
HF_WIDTH = 832
HF_IMAGE_SPACE = "black-forest-labs/FLUX.1-schnell"
HF_IMAGE_SPACE_SLUG = "black-forest-labs-flux-1-schnell"
HF_IMAGE_PARAMS = ["prompt", "seed", "randomize_seed", "width", "height", "num_inference_steps"]
AGNES_BASE = "https://apihub.agnes-ai.com"
AGNES_PRICING = "https://wiki.agnes-ai.com/en/docs/pricing.md"
AGNES_VIDEO = "agnes-video-2.5-flash"
ZHIPU_BASE = "https://open.bigmodel.cn/api/paas/v4"
ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
NOVAI_BASE = env("NOVAI_BASE_URL", "https://api.novai.su/v1")


def _https_host(url: str) -> bool:
    return url.startswith("https://")


def call_json(method: str, url: str, *, headers=None, body=None, timeout=40):
    """One HTTP call, no redirects, no retry. Errors are classified once."""
    if not _https_host(url):
        raise Rejected("INSECURE_URL")
    try:
        response = requests.request(
            method,
            url,
            headers=headers or {},
            json=body,
            timeout=(10, timeout),
            allow_redirects=False,
        )
    except requests.Timeout:
        raise Ambiguous("TIMEOUT") from None
    except requests.RequestException:
        raise Ambiguous("NETWORK") from None

    status = response.status_code
    if status in (401, 403):
        raise Rejected(f"HTTP_{status}")
    if status in (400, 404, 405, 413, 422):
        raise Rejected(f"HTTP_{status}")
    if status == 429:
        raise Ambiguous("HTTP_429")
    if status >= 500:
        raise Ambiguous(f"HTTP_{status}")
    if status not in (200, 201, 202):
        raise Rejected(f"HTTP_{status}")
    try:
        return response.json()
    except ValueError:
        raise Ambiguous("BAD_JSON") from None


def _brief_prompt(brief: dict) -> str:
    return (
        brief["video_prompt_en"].strip()
        + "\nAvoid: "
        + brief["negative_prompt_en"].strip()
    )


class HFZeroGPU:
    """Official LTX-2.3 Space on a free personal ZeroGPU quota."""

    id = "hf_zerogpu_ltx23"
    kind = "video"
    cost_tier = "free"

    def __init__(self) -> None:
        self.token = env("HF_TOKEN")

    def _headers(self) -> dict:
        return {"Authorization": "Bearer " + self.token}

    def preflight(self, day: str) -> Health:
        if not self.token:
            return Health(False, "HF_TOKEN_MISSING")
        if HF_HEIGHT % 64 or HF_WIDTH % 64:
            return Health(False, "HF_RESOLUTION_INVALID")
        try:
            profile = call_json(
                "GET", "https://huggingface.co/api/whoami-v2", headers=self._headers(), timeout=25
            )
        except Rejected as exc:
            return Health(False, "HF_AUTH_" + exc.code)
        except Ambiguous:
            return Health(False, "HF_AUTH_UNAVAILABLE")
        if profile.get("type") != "user":
            return Health(False, "HF_ACCOUNT_NOT_PERSONAL")
        if profile.get("isPro") is True or str(profile.get("plan", "")).lower() in ("pro", "enterprise"):
            return Health(False, "HF_ACCOUNT_NOT_FREE")

        quota_unverified = False
        try:
            quota = call_json(
                "GET",
                "https://huggingface.co/api/spaces/zero-gpu/quota",
                headers=self._headers(),
                timeout=25,
            )
        except Rejected as exc:
            # A valid token without the Billing-read permission cannot read the
            # quota. The Space itself rejects an exhausted quota before the GPU
            # task starts, and that rejection is classified as pre-admission, so
            # production may proceed without this number.
            if exc.code in ("HTTP_401", "HTTP_403"):
                quota = {}
                quota_unverified = True
            else:
                return Health(False, "HF_QUOTA_UNVERIFIED_" + exc.code)
        except Ambiguous:
            return Health(False, "HF_QUOTA_UNAVAILABLE")
        remaining = quota.get("remaining")
        base = quota.get("base")
        if remaining is None and not quota_unverified:
            return Health(False, "HF_QUOTA_INVALID")
        if isinstance(remaining, (int, float)):
            if isinstance(base, (int, float)) and base > 600:
                return Health(False, "HF_QUOTA_NOT_FREE_TIER", quota=int(remaining))
            if remaining < HF_MIN_QUOTA_SECONDS:
                return Health(False, "HF_QUOTA_EXHAUSTED", quota=int(remaining))

        try:
            space = call_json("GET", f"https://huggingface.co/api/spaces/{HF_SPACE}", timeout=25)
        except (Rejected, Ambiguous):
            return Health(False, "HF_SPACE_UNAVAILABLE")
        runtime = space.get("runtime") or {}
        if runtime.get("stage") != "RUNNING":
            return Health(False, "HF_SPACE_NOT_RUNNING")
        hardware = (runtime.get("hardware") or {}).get("current", "")
        if "zero" not in str(hardware):
            return Health(False, "HF_SPACE_NOT_ZEROGPU")

        try:
            info = call_json(
                "GET", f"https://{HF_SPACE_SLUG}.hf.space/gradio_api/info", timeout=30
            )
        except (Rejected, Ambiguous):
            return Health(False, "HF_API_UNAVAILABLE")
        endpoint = (info.get("named_endpoints") or {}).get("/generate_video") or {}
        names = [p.get("parameter_name") for p in endpoint.get("parameters") or []]
        if names != HF_PARAMS:
            return Health(False, "HF_CONTRACT_CHANGED")

        try:
            config = requests.get(
                f"https://{HF_SPACE_SLUG}.hf.space/config",
                timeout=(10, 30),
                allow_redirects=False,
            ).json()
        except (requests.RequestException, ValueError):
            return Health(False, "HF_CONFIG_UNAVAILABLE")
        limits = []
        for component in config.get("components") or []:
            props = component.get("props") or {}
            if "duration" in str(props.get("label", "")).lower():
                limits.append(props.get("maximum"))
        if not any(isinstance(limit, (int, float)) and limit >= 10.0 for limit in limits):
            return Health(False, "HF_DURATION_CAP")

        return Health(
            True,
            "HF_READY",
            detail="HF_QUOTA_UNVERIFIED" if quota_unverified else "",
            quota=int(remaining) if isinstance(remaining, (int, float)) else None,
        )

    def submit(self, brief: dict) -> dict:
        from gradio_client import Client

        try:
            client = Client(
                HF_SPACE,
                token=self.token,
                verbose=False,
                httpx_kwargs={"timeout": 900.0},
            )
            result = client.predict(
                None,
                _brief_prompt(brief),
                10.0,
                False,
                42,
                False,
                HF_HEIGHT,
                HF_WIDTH,
                api_name="/generate_video",
            )
        except Exception as exc:  # noqa: BLE001 - classify once, never retry
            message = str(exc).lower()
            # Only an explicit quota rejection happens before the GPU task.
            # "GPU task aborted" may mean the task was killed mid-render, which
            # is an ambiguous outcome and must never trigger a failover.
            if "quota" in message and ("exceed" in message or "remaining" in message):
                raise Rejected("HF_QUOTA") from None
            if any(
                marker in message
                for marker in ("401", "unauthorized", "invalid token", "invalid user token", "authentication")
            ):
                raise Rejected("HF_AUTH") from None
            raise Ambiguous("HF_" + type(exc).__name__) from None

        value = result[0] if isinstance(result, (tuple, list)) and result else result
        if isinstance(value, dict):
            value = value.get("video") or value.get("path")
        if value is None:
            # The Space converts any internal exception into (None, seed) and a
            # successful render always returns a file path, so this is a
            # definite provider failure with no media to duplicate.
            raise Rejected("HF_EMPTY_RESULT") from None
        if not isinstance(value, str) or not Path(value).is_file():
            raise Ambiguous("HF_NO_FILE")
        size = Path(value).stat().st_size
        if size <= 0 or size > 100_000_000:
            raise Ambiguous("HF_BAD_SIZE")
        return {"state": "generated", "path": value, "task": {"space": HF_SPACE, "bytes": size}}


class AgnesFree:
    """Agnes free-tier adapter. Enabled only after the price page says $0."""

    id = "agnes_free"
    kind = "video"
    cost_tier = "free"

    def __init__(self) -> None:
        self.key = env("AGNES_FREE_API_KEY")

    def preflight(self, day: str) -> Health:
        if not self.key:
            return Health(False, "AGNES_KEY_MISSING")
        if env("YS_AGNES_ZERO_SPEND_VERIFIED_DATE") != day:
            return Health(False, "AGNES_ZERO_SPEND_DATE_MISSING")
        if env("YS_ACTIONS_ZERO_COST") != "true":
            return Health(False, "ACTIONS_COST_NOT_VERIFIED")
        try:
            page = requests.get(AGNES_PRICING, timeout=(10, 20), allow_redirects=False)
        except requests.RequestException:
            return Health(False, "AGNES_PRICING_UNAVAILABLE")
        if page.status_code != 200:
            return Health(False, "AGNES_PRICING_HTTP_" + str(page.status_code))
        from creative_studio.free_media import zero_prices

        if not zero_prices(page.text):
            return Health(False, "AGNES_NOT_FREE")
        return Health(True, "AGNES_READY")

    def submit(self, brief: dict) -> dict:
        body = {
            "model": AGNES_VIDEO,
            "prompt": _brief_prompt(brief),
            "seconds": "10",
            "mode": "text",
            "size": "720P",
            "aspect_ratio": "9:16",
            "n": 1,
        }
        data = call_json(
            "POST",
            AGNES_BASE + "/v1/videos",
            headers={"Authorization": "Bearer " + self.key},
            body=body,
            timeout=60,
        )
        task_id = data.get("video_id")
        if not isinstance(task_id, str) or not task_id:
            raise Ambiguous("AGNES_NO_TASK")
        return {"state": "submitted", "task": {"id": task_id}}

    def poll(self, task: dict) -> dict:
        data = call_json(
            "GET",
            f"{AGNES_BASE}/agnesapi?video_id={task['id']}&model_name={AGNES_VIDEO}",
            headers={"Authorization": "Bearer " + self.key},
            timeout=45,
        )
        status = data.get("status")
        if status == "completed" and data.get("url"):
            return {"state": "generated", "url": data["url"]}
        if status == "failed":
            return {"state": "failed", "code": "AGNES_FAILED"}
        return {"state": "pending"}


class ZhipuFlash:
    """Zhipu CogVideoX-Flash, a published $0 model on a verified free account."""

    id = "zhipu_cogvideox_flash"
    kind = "video"
    cost_tier = "free"

    def __init__(self) -> None:
        self.key = env("ZHIPU_API_KEY")

    def preflight(self, day: str) -> Health:
        if not self.key:
            return Health(False, "ZHIPU_KEY_MISSING")
        if env("YS_ZHIPU_ZERO_SPEND_VERIFIED_DATE") != day:
            return Health(False, "ZHIPU_ZERO_SPEND_DATE_MISSING")
        return Health(True, "ZHIPU_READY")

    def submit(self, brief: dict) -> dict:
        body = {
            "model": "cogvideox-flash",
            "prompt": _brief_prompt(brief),
            "size": "1080x1920",
            "with_audio": False,
            "quality": "quality",
        }
        data = call_json(
            "POST",
            ZHIPU_BASE + "/videos/generations",
            headers={"Authorization": "Bearer " + self.key},
            body=body,
            timeout=60,
        )
        task_id = data.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise Ambiguous("ZHIPU_NO_TASK")
        return {"state": "submitted", "task": {"id": task_id}}

    def poll(self, task: dict) -> dict:
        data = call_json(
            "GET",
            f"{ZHIPU_BASE}/async-result/{task['id']}",
            headers={"Authorization": "Bearer " + self.key},
            timeout=45,
        )
        status = str(data.get("task_status", "")).upper()
        results = data.get("video_result") or []
        if status == "SUCCESS" and results and results[0].get("url"):
            return {"state": "generated", "url": results[0]["url"]}
        if status == "FAIL":
            return {"state": "failed", "code": "ZHIPU_" + str(data.get("task_status"))}
        return {"state": "pending"}


class NovAI:
    """NovAI OpenAI-style video endpoint; contract must be verified each day."""

    id = "novai"
    kind = "video"
    cost_tier = "free"

    def __init__(self) -> None:
        self.key = env("NOVAI_API_KEY")

    def preflight(self, day: str) -> Health:
        if not self.key:
            return Health(False, "NOVAI_KEY_MISSING")
        if env("YS_NOVAI_CONTRACT_VERIFIED_DATE") != day:
            return Health(False, "NOVAI_CONTRACT_UNVERIFIED")
        return Health(True, "NOVAI_READY")

    def submit(self, brief: dict) -> dict:
        body = {
            "model": env("NOVAI_VIDEO_MODEL", "cogvideox-flash"),
            "prompt": _brief_prompt(brief),
            "duration": 10,
            "aspect_ratio": "9:16",
        }
        data = call_json(
            "POST",
            NOVAI_BASE + "/videos/generations",
            headers={"Authorization": "Bearer " + self.key},
            body=body,
            timeout=60,
        )
        task_id = data.get("id") or data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise Ambiguous("NOVAI_NO_TASK")
        return {"state": "submitted", "task": {"id": task_id}}

    def poll(self, task: dict) -> dict:
        data = call_json(
            "GET",
            f"{NOVAI_BASE}/videos/generations/{task['id']}",
            headers={"Authorization": "Bearer " + self.key},
            timeout=45,
        )
        status = str(data.get("status", "")).lower()
        if status in ("succeeded", "completed", "success") and data.get("url"):
            return {"state": "generated", "url": data["url"]}
        if status in ("failed", "error"):
            return {"state": "failed", "code": "NOVAI_FAILED"}
        return {"state": "pending"}


class BytePlusSeedance:
    """Seedance on trial credits. Never selected: trial credit is not a $0 plan."""

    id = "byteplus_seedance"
    kind = "video"
    cost_tier = "trial"

    def preflight(self, day: str) -> Health:
        return Health(False, "TRIAL_CREDIT_NOT_ZERO_COST")

    def submit(self, brief: dict) -> dict:
        raise Rejected("TRIAL_CREDIT_NOT_ZERO_COST")

    def poll(self, task: dict) -> dict:
        return {"state": "failed", "code": "TRIAL_CREDIT_NOT_ZERO_COST"}


class Runware:
    """Paid generation API. Structurally disabled while the budget is $0."""

    id = "runware"
    kind = "video"
    cost_tier = "paid"

    def preflight(self, day: str) -> Health:
        return Health(False, "PAID_PROVIDER_DISABLED")

    def submit(self, brief: dict) -> dict:
        raise Rejected("PAID_PROVIDER_DISABLED")

    def poll(self, task: dict) -> dict:
        return {"state": "failed", "code": "PAID_PROVIDER_DISABLED"}


class HFImage:
    """Official FLUX.1-schnell Space on the same free personal ZeroGPU quota."""

    id = "hf_zerogpu_flux"
    kind = "photo"
    cost_tier = "free"

    def __init__(self) -> None:
        self.token = env("HF_TOKEN")

    def _headers(self) -> dict:
        return {"Authorization": "Bearer " + self.token}

    def preflight(self, day: str) -> Health:
        if not self.token:
            return Health(False, "HF_TOKEN_MISSING")
        try:
            profile = call_json(
                "GET", "https://huggingface.co/api/whoami-v2", headers=self._headers(), timeout=25
            )
        except Rejected as exc:
            return Health(False, "HF_AUTH_" + exc.code)
        except Ambiguous:
            return Health(False, "HF_AUTH_UNAVAILABLE")
        if profile.get("type") != "user":
            return Health(False, "HF_ACCOUNT_NOT_PERSONAL")
        if profile.get("isPro") is True or str(profile.get("plan", "")).lower() in ("pro", "enterprise"):
            return Health(False, "HF_ACCOUNT_NOT_FREE")

        quota_unverified = False
        try:
            quota = call_json(
                "GET",
                "https://huggingface.co/api/spaces/zero-gpu/quota",
                headers=self._headers(),
                timeout=25,
            )
        except Rejected as exc:
            if exc.code in ("HTTP_401", "HTTP_403"):
                quota = {}
                quota_unverified = True
            else:
                return Health(False, "HF_QUOTA_UNVERIFIED_" + exc.code)
        except Ambiguous:
            return Health(False, "HF_QUOTA_UNAVAILABLE")
        remaining = quota.get("remaining")
        if isinstance(remaining, (int, float)) and remaining < 70:
            return Health(False, "HF_QUOTA_EXHAUSTED", quota=int(remaining))
        if remaining is None and not quota_unverified:
            return Health(False, "HF_QUOTA_INVALID")

        try:
            space = call_json(
                "GET", f"https://huggingface.co/api/spaces/{HF_IMAGE_SPACE}", timeout=25
            )
        except (Rejected, Ambiguous):
            return Health(False, "HF_SPACE_UNAVAILABLE")
        runtime = space.get("runtime") or {}
        if runtime.get("stage") != "RUNNING":
            return Health(False, "HF_SPACE_NOT_RUNNING")
        if "zero" not in str((runtime.get("hardware") or {}).get("current", "")):
            return Health(False, "HF_SPACE_NOT_ZEROGPU")

        try:
            info = call_json(
                "GET",
                f"https://{HF_IMAGE_SPACE_SLUG}.hf.space/gradio_api/info",
                timeout=30,
            )
        except (Rejected, Ambiguous):
            return Health(False, "HF_API_UNAVAILABLE")
        endpoint = (info.get("named_endpoints") or {}).get("/infer") or {}
        names = [p.get("parameter_name") for p in endpoint.get("parameters") or []]
        if names != HF_IMAGE_PARAMS:
            return Health(False, "HF_IMAGE_CONTRACT_CHANGED")
        return Health(
            True,
            "HF_IMAGE_READY",
            detail="HF_QUOTA_UNVERIFIED" if quota_unverified else "",
            quota=int(remaining) if isinstance(remaining, (int, float)) else None,
        )

    def submit(self, brief: dict) -> dict:
        from gradio_client import Client

        try:
            client = Client(
                HF_IMAGE_SPACE,
                token=self.token,
                verbose=False,
                httpx_kwargs={"timeout": 600.0},
            )
            result = client.predict(
                brief["photo_prompt_en"].strip(),
                42,
                False,
                864,
                1536,
                4,
                api_name="/infer",
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "quota" in message and ("exceed" in message or "remaining" in message):
                raise Rejected("HF_IMAGE_QUOTA") from None
            if any(marker in message for marker in ("401", "unauthorized", "invalid token")):
                raise Rejected("HF_IMAGE_AUTH") from None
            raise Ambiguous("HF_IMAGE_" + type(exc).__name__) from None

        value = result[0] if isinstance(result, (tuple, list)) and result else result
        if isinstance(value, dict):
            value = value.get("path") or value.get("image")
        if value is None:
            raise Rejected("HF_IMAGE_EMPTY_RESULT") from None
        if not isinstance(value, str) or not Path(value).is_file():
            raise Ambiguous("HF_IMAGE_NO_FILE")
        size = Path(value).stat().st_size
        if size <= 0 or size > 40_000_000:
            raise Ambiguous("HF_IMAGE_BAD_SIZE")
        return {"state": "generated", "path": value, "task": {"space": HF_IMAGE_SPACE, "bytes": size}}


def default_chain() -> list:
    return [HFZeroGPU(), AgnesFree(), ZhipuFlash(), NovAI(), BytePlusSeedance(), Runware()]


def photo_chain() -> list:
    return [HFImage()]


def diagnostics(kind: str = "video") -> list[dict]:
    chain = photo_chain() if kind == "photo" else default_chain()
    rows = []
    for adapter in chain:
        day = time.strftime("%Y-%m-%d")
        try:
            health = adapter.preflight(day)
        except Exception as exc:  # noqa: BLE001
            health = Health(False, "PREFLIGHT_" + type(exc).__name__)
        rows.append(
            {
                "id": adapter.id,
                "cost_tier": adapter.cost_tier,
                "ok": bool(health.ok),
                "code": health.code,
                "quota": health.quota,
            }
        )
    return rows


def self_test() -> None:
    os.environ.pop("HF_TOKEN", None)
    os.environ.pop("AGNES_FREE_API_KEY", None)
    os.environ.pop("ZHIPU_API_KEY", None)
    os.environ.pop("NOVAI_API_KEY", None)
    assert HFZeroGPU().preflight("2026-12-03").code == "HF_TOKEN_MISSING"
    assert HFImage().preflight("2026-12-03").code == "HF_TOKEN_MISSING"
    assert AgnesFree().preflight("2026-12-03").code == "AGNES_KEY_MISSING"
    assert ZhipuFlash().preflight("2026-12-03").code == "ZHIPU_KEY_MISSING"
    assert NovAI().preflight("2026-12-03").code == "NOVAI_KEY_MISSING"
    assert BytePlusSeedance().preflight("2026-12-03").ok is False
    assert Runware().preflight("2026-12-03").ok is False
    chain = default_chain()
    assert [a.id for a in chain][0] == "hf_zerogpu_ltx23"
    assert len(chain) == 6
    print("MEDIA_PROVIDERS_SELF_TEST_OK")


if __name__ == "__main__":
    self_test()
