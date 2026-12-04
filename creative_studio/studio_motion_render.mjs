import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { composeScore } from './score.mjs';

const out=resolve(process.argv[2]||'state/studio-motion-v4');
const root=import.meta.dirname;
const map=new Map([
 ['/',[join(root,'studio_motion.html'),'text/html']],
 ['/motion.mjs',[join(root,'studio_motion_scene.mjs'),'text/javascript']],
 ['/three/three.module.js',[join(root,'node_modules/three/build/three.module.js'),'text/javascript']],
 ['/three/three.core.js',[join(root,'node_modules/three/build/three.core.js'),'text/javascript']],
 ...['device.png','aperture.png','entry.png','logo.png','meta.json','sans.ttf','serif.ttf'].map(n=>['/assets/'+n,[join(out,n),n.endsWith('.png')?'image/png':n.endsWith('.ttf')?'font/ttf':'application/json']])
]);
const server=createServer(async(req,res)=>{
 let item=map.get(req.url);
 if(!item&&/^\/frames\/(screen|a|b)\/\d{4}\.jpg$/.test(req.url))item=[join(out,req.url.slice(1)),'image/jpeg'];
 if(!item){res.writeHead(404).end();return;}
 try{const data=await readFile(item[0]);res.writeHead(200,{'Content-Type':item[1],'Cache-Control':'no-store'}).end(data)}catch{res.writeHead(404).end()}
});
server.listen(0,'127.0.0.1');await once(server,'listening');
let browser,encoder,finished;
try{
 await composeScore(join(out,'score.wav'));
 browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,headless:true,args:['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
 const page=await browser.newPage({viewport:{width:1080,height:1920},deviceScaleFactor:1});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:'+server.address().port,{waitUntil:'load'});
 await page.waitForFunction(()=>window.motionReady===true,{timeout:25000});
 encoder=spawn('ffmpeg',['-v','error','-y','-f','image2pipe','-framerate','30','-c:v','mjpeg','-i','pipe:0','-i',join(out,'score.wav'),'-map','0:v:0','-map','1:a:0','-t','10','-vf','scale=in_range=pc:out_range=tv,format=yuv420p','-c:v','libx264','-preset','fast','-crf','19','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-af','loudnorm=I=-17:TP=-1.5:LRA=8','-movflags','+faststart',join(out,'motion.mp4')],{stdio:['pipe','ignore','inherit']});
 finished=once(encoder,'close');encoder.stdin.on('error',e=>console.error('Encoder:',e.code));
 for(let i=0;i<300;i++){
   await page.evaluate(i=>window.drawFrame(i),i);
   if(errors.length)throw Error(errors.join('; '));
   const jpg=await page.screenshot({type:'jpeg',quality:94});
   if(encoder.exitCode!==null||encoder.stdin.destroyed)throw Error('Encoder stopped');
   if(!encoder.stdin.write(jpg))await Promise.race([once(encoder.stdin,'drain'),finished.then(()=>{throw Error('Encoder stopped')})]);
   if(i%60===59)console.log('MOTION_FRAMES',i+1);
 }
 encoder.stdin.end();const [code]=await finished;if(code!==0)throw Error('Encoding failed '+code);
}finally{
 if(encoder&&encoder.exitCode===null)encoder.kill();
 await browser?.close();server.close();
}
