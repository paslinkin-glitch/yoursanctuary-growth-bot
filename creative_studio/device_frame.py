"""Licensed third-party iPhone frame, downloaded only for rendering.
Do not redistribute the standalone asset or imply Apple endorsement.
"""
import hashlib
import io
from functools import lru_cache
from PIL import Image, ImageChops, ImageDraw, ImageOps

SOURCE = "https://www.webmobilefirst.com/img/mockups/mockup-apple-iphone-16-pro-max-2024-transparent.png"
LICENSE_PAGE = "https://www.webmobilefirst.com/mockups/apple-iphone-16-pro-max-2024/"
MODEL = "iPhone 16 Pro Max"
SIZE = (388, 800)

def inspect_frame(raw):
    with Image.open(io.BytesIO(raw)) as im:
        if im.format != "PNG" or im.size != SIZE or "A" not in im.getbands():
            raise ValueError("Unexpected device asset")
        frame = im.convert("RGBA")
    alpha = frame.getchannel("A")
    # Identify only the transparent screen aperture, not the exterior.
    mask = alpha.point(lambda p: 0 if p < 128 else 255)
    center = (frame.width // 2, frame.height // 2)
    if mask.getpixel(center) != 0:
        raise ValueError("Device screen is not transparent")
    ImageDraw.floodfill(mask, center, 128)
    aperture = mask.point(lambda p: 255 if p == 128 else 0)
    box = aperture.getbbox()
    if not box or box[0] <= 0 or box[1] <= 0 or box[2] >= frame.width or box[3] >= frame.height:
        raise ValueError("Screen aperture is not enclosed")
    w, h = box[2]-box[0], box[3]-box[1]
    if not (0.85*frame.width <= w < frame.width and 0.85*frame.height <= h < frame.height and 2.0 <= h/w <= 2.3):
        raise ValueError("Unexpected aperture geometry")
    return frame, aperture, box, hashlib.sha256(raw).hexdigest()

@lru_cache(maxsize=1)
def load():
    import requests
    with requests.get(SOURCE, timeout=(10,25), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise RuntimeError("Licensed frame unavailable")
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 1_000_000:
                raise ValueError("Unexpected device asset size")
    return inspect_frame(bytes(raw))

def dimensions(max_width,max_height):
    frame,_,_,_=load()
    scale=min(1,max_width/frame.width,max_height/frame.height)
    return (max(2,round(frame.width*scale/2)*2),max(2,round(frame.height*scale/2)*2))

def scaled(size):
    frame, aperture, _, digest = load()
    frame=frame.resize(size,Image.Resampling.LANCZOS)
    aperture=aperture.resize(size,Image.Resampling.LANCZOS)
    box=aperture.getbbox()
    return frame,aperture,box,digest

def composite(source,max_width,max_height):
    size=dimensions(max_width,max_height)
    frame,aperture,box,digest=scaled(size)
    w,h=box[2]-box[0],box[3]-box[1]
    # Never stretch the real screen; use a black matte if ratios differ.
    img=ImageOps.contain(source.convert("RGB"),(w,h),Image.Resampling.LANCZOS)
    screen=Image.new("RGB",size,"#161715")
    screen.paste(img,(box[0]+(w-img.width)//2,box[1]+(h-img.height)//2))
    layer=screen.convert("RGBA")
    layer.putalpha(aperture)
    layer.alpha_composite(frame)
    return layer,digest

def motion_plate(path,max_width,max_height,paper):
    size=dimensions(max_width,max_height)
    frame, aperture, box, digest=scaled(size)
    # Opaque paper outside the phone, transparent only inside the screen.
    plate=Image.new("RGBA",size,paper)
    plate.putalpha(ImageChops.invert(aperture))
    plate.alpha_composite(frame)
    plate.save(path)
    return size,box,digest
