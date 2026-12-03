"""Read-only provider connectivity checks; never create a generation or reveal secrets."""
import json
import os
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

opener = build_opener(NoRedirect())
def get(url, token=None):
    headers = {"Accept": "application/json", "User-Agent": "YOURSANCTUARY-readonly-preflight/1"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with opener.open(Request(url, headers=headers, method="GET"), timeout=20) as r:
            status = r.status
            raw = r.read(2_000_000)
            try:
                return status, json.loads(raw)
            except ValueError:
                return status, None
    except HTTPError as e:
        return e.code, None
    except Exception:
        return "NETWORK_ERROR", None

def emit(provider, **fields):
    print(json.dumps({"provider": provider, **fields}, ensure_ascii=False, sort_keys=True), flush=True)

def models(provider, secret, url, model):
    token = os.environ.get(secret, "").strip()
    if not token:
        emit(provider, secret_present=False, status="MISSING_KEY")
        return
    status, data = get(url, token)
    anon = None
    ids = []
    if status == 200 and isinstance(data, dict):
        rows = data.get("data", data.get("models", []))
        if isinstance(rows, list):
            ids = [r.get("id", r.get("model")) for r in rows if isinstance(r, dict)]
        anon, _ = get(url)
    # A public model list is not evidence of authenticated entitlement.
    auth = "VERIFIED" if status == 200 and anon in (401,403) else (
        "REJECTED" if status in (401,403) else "UNVERIFIED")
    emit(provider, secret_present=True, http=status, anonymous_http=anon,
         authentication=auth, requested_model_listed=model in ids,
         production_ready=False)

def hf():
    token = os.environ.get("HF_TOKEN", "").strip()
    if not token:
        emit("huggingface", secret_present=False, status="MISSING_KEY")
        return
    auth, account = get("https://huggingface.co/api/whoami-v2", token)
    quota_status, quota = get("https://huggingface.co/api/spaces/zero-gpu/quota", token)
    account = account if isinstance(account, dict) else {}
    quota = quota if isinstance(quota, dict) else {}
    numeric = {k:v for k,v in quota.items() if k in ("remaining","base","used") and type(v) in (int,float)}
    free_personal = account.get("type") == "user" and account.get("isPro") is False
    emit("huggingface", auth_http=auth, free_personal=free_personal,
         quota_http=quota_status, quota=numeric,
         quota_verified=quota_status == 200 and "remaining" in numeric)

if __name__ == "__main__":
    hf()
    models("agnes", "AGNES_API_TOKEN", "https://apihub.agnes-ai.com/v1/models", "agnes-video-2.5-flash")
    models("novai", "NOVAI_API_TOKEN", "https://aiapi-pro.com/v1/models", "cogvideox-flash")
    # Z.AI international token stays on its own official API host.
    # No credential is sent to the mainland BigModel endpoint.
    models("z_ai_international", "Z_AI_API", "https://api.z.ai/api/paas/v4/models", "cogvideox-flash")
    emit("policy", generation_requests=0, paid_requests=0, media_accessed=False)
