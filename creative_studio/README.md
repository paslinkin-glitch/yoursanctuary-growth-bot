# Creative Studio · LIGHT

The workflows for future formats are described in [Studio architecture](ARCHITECTURE.md).

LIGHT is a ten-second vertical film with a single natural location. FLUX generates three portrait plates. Gemma ranks the actual plates and locates the light source. Three.js animates the foreground, depth, haze and the light through the scene. A moving mask reveals the Russian title before the original logo appears. The original stereo score follows the light. FFmpeg encodes the Reels MP4.

## Run LIGHT

Use the **Creative Studio · LIGHT** workflow on `main`. The run uses the existing Cloudflare and Telegram repository secrets. Set `YS_VERIFIED_WORKERS_FREE_DATE` to the current UTC date only after verifying that the account identified by `CLOUDFLARE_ACCOUNT_ID` uses Workers Free. Confirm the GitHub Actions included usage covers the run and artifacts, or verify a hard $0 overage limit before selecting the dispatch checkbox. The workflow uses a standard Linux runner and retains run artifacts for two days. With Workers Free, Cloudflare rejects inference when the daily free allowance is exhausted.

The film uses three FLUX 2 calls and up to three Gemma calls. Requests have a time limit and aren't retried. When the first render fails visual review, the studio renders the next ranked image once. A confirmed delivery records `LIGHT_TELEGRAM_MESSAGE_ID` in the job log and `telegram_message_id` in the artifact report. If the delivery step loses its connection, check the private conversation before starting the workflow again. Telegram has no send idempotency key.

The report includes the selected image, technical checks, visual review of the contact sheet and video SHA-256. Review stills and play the MP4 with sound to verify the final edit. The workflow targets only the configured private administrator conversation.

For local testing with no external calls, put `plate.jpg`, the approved `logo.png` and a `direction.json` with normalized `light_x` and `light_y` in a local render directory. Install dependencies with `npm ci --prefix creative_studio` and `npm exec --prefix creative_studio -- playwright-core install --with-deps chromium --only-shell`. Save Manrope from [Google Fonts](https://github.com/google/fonts/tree/main/ofl/manrope) as `assets/fonts/Manrope.ttf`. Run `node creative_studio/render.mjs DIR` and then `python -m creative_studio.light verify DIR/LIGHT.mp4`.

## Editorial product / Slow Luxury Tech — private pilot

The existing photo generator routes explicitly marked product briefs (`slide_text.format=product` or `reference.format=product`) to the new 1080×1350 compositor. All other editorial stories keep their existing renderer. The product compositor requires actual live captures and the original verified logo. It uses a third-party iPhone 16 Pro Max PNG from Mobile FIRST, with the screen aperture computed from actual transparency.

Offline motion preview (requires installed FFmpeg/ffprobe, Pillow and existing approved brand assets):

    python -m creative_studio.editorial_product SOURCE.mp4 OUTPUT.mp4 --rights-verified --height 1920
    python -m creative_studio.editorial_product SOURCE.mp4 OUTPUT-feed.mp4 --rights-verified --height 1350

Use a genuine portrait PWA video with at least six seconds of usable motion. The rights flag must only be supplied after checking footage and audio permissions. No external generation or paid APIs. Source audio is retained if present; no synthetic substitute. The pilot uses a flat licensed device PNG for its reveal and straight cuts; it is not a 3D device model and does not yet implement an animated title mask. Motion runs locally and never sends or publishes automatically. The private preview must pass both technical and human visual review. Existing prompt approval and delivery workflows remain unchanged. This is an opt-in implementation, not a claim of completed production integration or a verified Telegram delivery.

### Device asset
Source and license: https://www.webmobilefirst.com/mockups/apple-iphone-16-pro-max-2024/ . Free standard PNG (388×800); commercial use of composed visuals permitted, standalone redistribution prohibited. Download at render time only; do not commit the original PNG. Fail closed on unavailable source or invalid alpha/geometry. Do not upscale the free frame beyond native dimensions. Figma Community asset could not be verified. This third-party representation is not an official Apple asset or endorsement. A visual test of the actual downloaded PNG and both render paths is still required. No cost increase authorized.
