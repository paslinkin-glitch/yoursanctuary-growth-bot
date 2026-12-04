"""Render-only integration test. No Telegram client, no publication, no paid inference."""
import base64
import io
import json
from pathlib import Path
from PIL import Image
from config import env
from brand_overlay import load_approved_logo
from creative_studio.live_product_capture import capture
from creative_studio.studio_mockup import candidate, licensed_asset, render

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"studio-preview-v4"

def main():
    if env("GITHUB_REF_NAME")!="main" or env("YS_ACTIONS_ZERO_COST")!="true":
        raise RuntimeError("Internal main run with zero-cost gate required")
    OUT.mkdir(parents=True,exist_ok=True)
    frames=capture(OUT,"ru")
    print("CAPTURE_QC",json.dumps([{k:v for k,v in f.items() if k!="path"} for f in frames],ensure_ascii=False),flush=True)
    if any(f["obsolete_counter"] for f in frames):
        raise RuntimeError("Visible obsolete /60 counter on current PWA")
    manifest=env("YS_STUDIO_DEVICE_MANIFEST")
    asset=licensed_asset(manifest) if manifest else candidate()
    print("DEVICE_QC",asset[0].size,asset[2],json.dumps(asset[3],ensure_ascii=False),flush=True)
    report=render(frames,OUT/"photo.jpg","Войти в тишину","ru",load_approved_logo(),asset)
    (OUT/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print("INTERNAL_PREVIEW_COMPLETE",flush=True)
    for name in ("entry.png","player.png","photo.jpg"):
        with Image.open(OUT/name) as im:
            im.thumbnail((720,900));buf=io.BytesIO();im.convert("RGB").save(buf,format="JPEG",quality=78)
            data=base64.b64encode(buf.getvalue()).decode()
            for i in range(0,len(data),3000):
                print("QC_IMAGE",name,i//3000,data[i:i+3000],flush=True)
if __name__=="__main__": main()
