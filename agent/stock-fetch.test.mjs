import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {stockURL,probeStock,downloadStock} from './stock-fetch.mjs';
const photo='https://images.pexels.com/photos/123/example.jpeg';
const video='https://www.pexels.com/download/video/123/';
const videoCDN='https://videos.pexels.com/video-files/123/example.mp4';
const jpeg=Buffer.from([255,216,255,224,0,1,2,3,4,5,6,7]);
const mp4=Buffer.from([0,0,0,20,102,116,121,112,105,115,111,109]);
const respond=(bytes,mime='image/jpeg',status=200)=>new Response(bytes,{status,headers:{'Content-Type':mime,'Content-Length':String(bytes.length)}});
test('specific HTTPS providers only; no links to arbitrary hosts or credentials',()=>{assert.equal(stockURL(photo,'image').hostname,'images.pexels.com');assert.equal(stockURL(video,'video').hostname,'www.pexels.com');for(const bad of ['http://images.pexels.com/photos/123/example.jpeg','https://images.pexels.com.evil.test/photos/123/example.jpeg','https://user@images.pexels.com/photos/123/example.jpeg',photo+'?token=123','https://127.0.0.1/source.jpg','https://images.pexels.com/other.jpg'])assert.throws(()=>stockURL(bad,'image'));assert.throws(()=>stockURL(photo,'video'));});
test('public official video redirect and real file header; no private auth',async()=>{let n=0;const fetchImpl=async(u,o)=>{assert.equal(o.credentials,'omit');assert.equal(o.redirect,'manual');assert.equal(o.headers.Range,'bytes=0-65535');n++;return n===1?new Response(null,{status:302,headers:{location:videoCDN}}):respond(mp4,'video/mp4',206);};assert.deepEqual(await probeStock(video,'video',{fetchImpl}),{status:206,host:'videos.pexels.com',mime:'video/mp4',signature_verified:true,probe_only:true});});
test('redirect to unapproved destination is rejected before contacting it',async()=>{let n=0;await assert.rejects(probeStock(video,'video',{fetchImpl:async()=>{n++;return new Response(null,{status:302,headers:{location:'https://example.org/file.mp4'}});}}),/Unsupported/);assert.equal(n,1);});
test('HTTP denial, HTML response and fake file all fail closed',async()=>{await assert.rejects(probeStock(photo,'image',{fetchImpl:async()=>respond(jpeg,'image/jpeg',403)}),/HTTP 403/);await assert.rejects(probeStock(photo,'image',{fetchImpl:async()=>respond(jpeg,'text/html')}),/MIME/);await assert.rejects(probeStock(photo,'image',{fetchImpl:async()=>respond(Buffer.from('not an image'))}),/signature/);});
test('download hashes exact full file; refuses partial response, invalid signature and overwrite',async()=>{const dir=await mkdtemp(join(process.cwd(),'.stock-test-'));const dest=join(dir,'fixture.jpg');try{const r=await downloadStock(photo,'image',dest,{fetchImpl:async()=>respond(jpeg)});assert.equal(r.sha256,createHash('sha256').update(jpeg).digest('hex'));assert.deepEqual(await readFile(dest),jpeg);await assert.rejects(downloadStock(photo,'image',dest,{fetchImpl:async()=>respond(jpeg)}),/EEXIST/);assert.deepEqual(await readFile(dest),jpeg);await assert.rejects(downloadStock(photo,'image',join(dir,'partial.jpg'),{fetchImpl:async()=>respond(jpeg,'image/jpeg',206)}),/HTTP 206/);const invalid=join(dir,'invalid.jpg');await assert.rejects(downloadStock(photo,'image',invalid,{fetchImpl:async()=>respond(Buffer.from('not an image'))}),/signature/);await assert.rejects(readFile(invalid),/ENOENT/);}finally{await rm(dir,{recursive:true,force:true});}});

test('oversized 4K download fails before writing anything',async()=>{const dir=await mkdtemp(join(process.cwd(),'.stock-test-'));const dest=join(dir,'large.mp4');try{await assert.rejects(downloadStock(videoCDN,'video',dest,{fetchImpl:async()=>new Response(mp4,{status:200,headers:{'Content-Type':'video/mp4','Content-Length':'342950930'}})}),/size exceeds limit/);await assert.rejects(readFile(dest),/ENOENT/);}finally{await rm(dir,{recursive:true,force:true});}});

test('dareful.com and www.nps.gov video URLs are permitted and spoofed hosts rejected',()=>{
  assert.equal(stockURL('https://dareful.com/wp-content/uploads/calm-waves.mp4','video').hostname,'dareful.com');
  assert.equal(stockURL('https://cdn.dareful.com/videos/mist.mp4','video').hostname,'cdn.dareful.com');
  assert.equal(stockURL('https://www.nps.gov/yose/learn/photosmultimedia/sample.mp4','video').hostname,'www.nps.gov');
  assert.throws(()=>stockURL('https://dareful.com.evil.test/video.mp4','video'));
  assert.throws(()=>stockURL('https://www.nps.gov/yose/photo.jpg','video'));
  assert.throws(()=>stockURL('https://dareful.com/wp-content/uploads/calm-waves.mp4','image'));
});
