"""RuStore static renderer using the existing studio Playwright stack.
Requires five authentic, reviewed screenshots in the supplied input directory.
No network generation, Telegram delivery or automatic public release.
"""
import argparse,json,html
from pathlib import Path
from playwright.sync_api import sync_playwright
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
SPEC=json.loads((ROOT/'creative_studio/RUSTORE_VISUAL_03.json').read_text())
CSS="""*{box-sizing:border-box}body{margin:0;width:1080px;height:1920px;overflow:hidden;position:relative;font-family:M,sans-serif} @font-face{font-family:M;src:url(sans.ttf)} @font-face{font-family:S;src:url(serif.ttf)} h1{position:absolute;margin:0;font:400 105px/1.02 S,serif;letter-spacing:-3px} .brand{position:absolute;letter-spacing:5px;font-size:23px;z-index:3}.phone{position:absolute;overflow:hidden;border:12px solid #202320;border-radius:65px;box-shadow:0 38px 80px #0005;z-index:2}.phone img{width:100%;height:100%;object-fit:contain;background:#151815}.bg{position:absolute;inset:0;background-size:cover;background-position:center}.c0{background:#eee9de;color:#222a23}.c0 h1{left:76px;top:245px;width:600px}.c0 .phone{width:540px;height:1170px;right:40px;bottom:100px}.c0 .brand{left:80px;top:90px}.c1{color:#fff}.c1 .bg{filter:brightness(.48)}.c1 h1{left:90px;top:170px;width:900px}.c1 .phone{width:480px;height:1040px;left:90px;bottom:130px}.c1 .brand{right:70px;bottom:65px}.c2{background:#c6d1cc;color:#172a27}.c2 .bg{inset:0 0 54% 0}.c2 .phone{width:460px;height:996px;right:75px;top:420px}.c2 h1{left:70px;bottom:100px;width:930px}.c2 .brand{left:70px;top:70px;color:white}.c3{background:#a49b89;color:#fff}.c3 .bg{filter:brightness(.65)}.c3 .phone{width:540px;height:1170px;left:280px;top:460px;transform:rotate(-11deg)}.c3 h1{left:75px;top:135px;width:950px}.c3 .brand{left:80px;bottom:70px}.c4{background:#e4e5d8;color:#23352a}.c4 .bg{inset:640px 0 0}.c4 h1{left:70px;top:180px;font-size:145px;width:960px}.c4 .phone{width:340px;height:736px;right:80px;bottom:110px}.c4 .brand{left:75px;top:75px}"""
TITLES=['Пространство<br>для себя','Останься<br>в моменте','Мир становится<br>тише','У каждого<br>свой путь','Время<br>для себя']
def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
    import shutil
    a.output.mkdir(parents=True,exist_ok=True)
    for name,src in [('sans.ttf','Manrope-Light.ttf'),('serif.ttf','CormorantGaramond-Regular.ttf')]:
        shutil.copyfile(ROOT/'assets/fonts'/src,a.output/name)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':1080,'height':1920},device_scale_factor=1)
        for i,card in enumerate(SPEC['cards']):
            src=a.input/(card['id']+'.jpg')
            with Image.open(src) as im:
                if im.height/im.width<1.5: raise ValueError('Expected portrait screenshot: '+str(src))
                im.verify()
            target=a.output/(card['id']+'-source.jpg');shutil.copyfile(src,target)
            bg='' if i==0 else '<div class="bg" style="background-image:url('+target.name+')"></div>'
            doc='<!doctype html><meta charset=utf-8><style>'+CSS+'</style><body class="c'+str(i)+'">'+bg+'<div class="brand">YOURSANCTUARY</div><h1>'+TITLES[i]+'</h1><div class="phone"><img src="'+target.name+'"></div>'
            f=a.output/(card['id']+'.html');f.write_text(doc,encoding='utf-8')
            page.goto(f.resolve().as_uri());page.evaluate("async()=>{await document.fonts.ready;await document.querySelector('img').decode()}")
            out=a.output/(card['id']+'.jpg');page.screenshot(path=str(out),type='jpeg',quality=94)
            with Image.open(out) as im:
                if im.size!=(1080,1920) or out.stat().st_size>5000000:raise ValueError('QC failed')
        browser.close()
    print('Technical QC passed; reference and artistic review still required.')
if __name__=='__main__':main()
