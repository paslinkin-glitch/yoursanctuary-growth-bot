# Video engine — $0 production

Pipeline: approved ChatGPT brief → provider router → one cloud generation →
FFmpeg finish → FFprobe QC → private Telegram delivery.

## Entry points

| Command | Effect |
| --- | --- |
| `python -m creative_studio.production preflight` | Checks every adapter. No claim, no generation. |
| `python -m creative_studio.production produce` | Claims the Moscow day once and produces the film. |
| `python -m creative_studio.production photo` | One free FLUX.1-schnell photograph, separate daily claim. |
| `python -m creative_studio.production selftest` | FFmpeg finish + QC on a synthetic fixture, no delivery. |
| `python -m creative_studio.production recover <reason>` | Clears one proven pre-generation rejection (once per day). |
| `.github/workflows/creative-video-production.yml` | Cloud runner for all modes (manual or daily 09:00 / 13:00 MSK). |

## State machine

`choosing → submitting → submitted → generated → delivery_claimed → delivered`

* `media_claim:<day>:video` is written to `state/growth.db` and pushed to `main`
  **before** the generation request leaves the runner.
* `submitting` with no task id after a restart is treated as `ambiguous`: no
  second request, no provider switch, the day stays spent.
* Failover is allowed only on `Rejected` codes (401/403/404/422, ZeroGPU quota,
  contract change). `Ambiguous` codes (timeout, 429, 5xx, unknown) stop the chain.

## Providers

Video chain:

1. `hf_zerogpu_ltx23` — Lightricks LTX-2.3 on the free personal ZeroGPU quota.
2. `agnes_free` — Agnes free tier, price page must still show $0.
3. `zhipu_cogvideox_flash` — CogVideoX-Flash on a verified free account.
4. `novai` — free daily allowance, contract must be verified.
5. `byteplus_seedance` — trial credits only: disabled at $0.
6. `runware` — paid: structurally disabled at $0.

Photo chain: `hf_zerogpu_flux` — FLUX.1-schnell on the same free personal ZeroGPU quota (`/infer`).

The full contract lives in `video_providers.json`.

## Secrets and variables

| Name | Kind | Meaning |
| --- | --- | --- |
| `HF_TOKEN` | secret | Free personal Hugging Face token with ZeroGPU quota visibility. |
| `YS_ACTIONS_ZERO_COST` | variable | `true` after the Actions free-minute check. |
| `YS_AGNES_ZERO_SPEND_VERIFIED_DATE` | variable | Moscow date of the $0 account check. |
| `YS_ZHIPU_ZERO_SPEND_VERIFIED_DATE` | variable | Moscow date of the $0 account check. |
| `YS_NOVAI_CONTRACT_VERIFIED_DATE` | variable | Moscow date of the API contract check. |

`TG_BOT_TOKEN` and `TG_ADMIN_CHAT_ID` are already present and reused.

## Output contract

1080×1920, 30 fps, H.264 high, `yuv420p`, AAC 48 kHz stereo, `+faststart`,
10 s, ≤ 50 MB, title in Manrope 300, original v65 logo, SHA-256 in the report.
`reports/media/<day>/<brief>.json` holds numbers, statuses and codes only.
The MP4 is uploaded as a 2-day run artifact and delivered to the private admin chat.
