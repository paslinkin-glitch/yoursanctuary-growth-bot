import { createHash } from 'node:crypto';
import { open, realpath, unlink } from 'node:fs/promises';
import { dirname, resolve, relative, isAbsolute } from 'node:path';
import { pathToFileURL } from 'node:url';

// Transport only. A successful download does not establish rights, originality or art acceptance.
// Use only normal approved execution permissions. Never use this to bypass a denied action.
const limits = { image: 35 * 1024 * 1024, video: 200 * 1024 * 1024 };
const types = { image: ['image/jpeg','image/png','image/webp'], video: ['video/mp4'] };
const assert = (x, message) => { if (!x) throw new Error(message); };
export function stockURL(raw, kind) {
  assert(Object.hasOwn(limits, kind), 'Invalid stock kind');
  const u = new URL(raw);
  assert(u.protocol === 'https:' && !u.username && !u.password && !u.port && !u.hash, 'Only public HTTPS stock URLs are permitted');
  assert(![...u.searchParams.keys()].some(k=>/token|signature|secret|auth|password|api.?key|credential/i.test(k)), 'Credential-bearing URLs are prohibited');
  const host = u.hostname, p = u.pathname;
  const allowed = kind === 'image'
    ? (host === 'images.pexels.com' && /^\/photos\/\d+\/[A-Za-z0-9._-]+\.(?:jpe?g|png|webp)$/i.test(p))
      || (host === 'images.unsplash.com' && /^\/photo-[A-Za-z0-9-]+$/.test(p))
      || (host === 'cdn.pixabay.com' && /^\/photo\/[A-Za-z0-9/_-]+\.(?:jpe?g|png|webp)$/i.test(p))
      || (host === 'pixabay.com' && /^\/get\/[A-Za-z0-9._-]+\.(?:jpe?g|png|webp)$/i.test(p))
      || (host === 'upload.wikimedia.org' && /^\/wikipedia\/commons\/[A-Za-z0-9/%._-]+\.(?:jpe?g|png|webp)$/i.test(p))
    : (host === 'www.pexels.com' && /^\/download\/video\/\d+\/?$/.test(p))
      || (host === 'videos.pexels.com' && /^\/video-files\/\d+\/[A-Za-z0-9._-]+\.mp4$/i.test(p))
      || (host === 'cdn.pixabay.com' && /^\/video\/[A-Za-z0-9/_-]+\.mp4$/i.test(p))
      || (host === 'assets.mixkit.co' && /^\/videos\/[A-Za-z0-9/_-]+\.mp4$/i.test(p))
      || (host === 'cdn.coverr.co' && /^\/videos\/[A-Za-z0-9/_-]+\.mp4$/i.test(p))
      || (host === 'www.vidsplay.com' && /^\/wp-content\/uploads\/[A-Za-z0-9/_-]+\.mp4$/i.test(p))
      || (host === 'upload.wikimedia.org' && /^\/wikipedia\/commons\/[A-Za-z0-9/%._-]+\.(?:mp4|webm)$/i.test(p))
      || ((host === 'dareful.com' || /^[A-Za-z0-9-]+\.dareful\.com$/.test(host)) && /^\/[A-Za-z0-9/_.-]+\.mp4$/i.test(p))
      || (host === 'www.nps.gov' && /^\/[A-Za-z0-9/_.-]+\.mp4$/i.test(p));
  assert(allowed, 'Unsupported official stock host or asset path for kind: ' + host);
  return u;
}
const mediaSignature = (bytes, mime) => {
  const b = Buffer.from(bytes);
  if (mime === 'image/jpeg') return b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff;
  if (mime === 'image/png') return b.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10]));
  if (mime === 'image/webp') return b.toString('ascii',0,4) === 'RIFF' && b.toString('ascii',8,12) === 'WEBP';
  return mime === 'video/mp4' && b.toString('ascii',4,8) === 'ftyp';
};
export async function requestStock(raw, kind, { probe = false, fetchImpl = fetch, signal = AbortSignal.timeout(120000) } = {}) {
  let url = stockURL(raw, kind);
  for (let hop = 0; hop <= 4; hop++) {
    const r = await fetchImpl(url, { method:'GET', redirect:'manual', credentials:'omit', signal, headers: probe ? {Range:'bytes=0-65535'} : {} });
    if ([301,302,303,307,308].includes(r.status)) {
      const loc = r.headers.get('location'); await r.body?.cancel();
      assert(loc && hop < 4, 'Missing or excessive stock redirect');
      url = stockURL(new URL(loc, url).href, kind); continue;
    }
    try {
      assert(probe ? [200,206].includes(r.status) : r.status === 200, 'Stock HTTP '+r.status+' at '+url.hostname);
      const mime = (r.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
      assert(types[kind].includes(mime), 'Unexpected stock MIME: '+mime);
      const length = r.headers.get('content-length');
      if (!probe && length !== null) assert(/^\d+$/.test(length) && Number(length) <= limits[kind], 'Stock size exceeds limit');
      assert(r.body, 'Stock response has no body');
      return {r,url,mime,length};
    } catch (e) { await r.body?.cancel(); throw e; }
  }
  throw new Error('Stock redirect limit');
}
export async function probeStock(raw, kind, opts={}) {
  const {r,url,mime}=await requestStock(raw,kind,{...opts,probe:true});
  const reader=r.body.getReader(); let bytes=Buffer.alloc(0);
  try {
    while(bytes.length<12){const {value,done}=await reader.read();if(done)break; bytes=Buffer.concat([bytes,Buffer.from(value).subarray(0,12-bytes.length)]);}
    assert(bytes.length>=12 && mediaSignature(bytes,mime),'Stock media signature mismatch');
    return {status:r.status,host:url.hostname,mime,signature_verified:true,probe_only:true};
  } finally { await reader.cancel(); }
}
export async function downloadStock(raw, kind, destination, opts={}) {
  assert(typeof destination==='string' && destination.length>0,'Destination required');
  const dest=resolve(destination), root=await realpath(process.cwd()), parent=await realpath(dirname(dest)), rel=relative(root,parent);
  assert(!isAbsolute(rel) && rel!=='..' && !rel.startsWith('../') && !rel.startsWith('..\\'),'Destination must be inside working directory');
  const {r,url,mime,length}=await requestStock(raw,kind,{...opts,probe:false});
  const reader=r.body.getReader();let handle, created=false, completed=false, count=0, head=Buffer.alloc(0);const hash=createHash('sha256');
  try {
    handle=await open(dest,'wx');created=true;
    while(true){const {value,done}=await reader.read();if(done)break;const b=Buffer.from(value);count+=b.length;assert(count<=limits[kind],'Stock size exceeds limit');if(head.length<12)head=Buffer.concat([head,b.subarray(0,12-head.length)]);hash.update(b);await handle.writeFile(b);}
    assert(head.length>=12 && mediaSignature(head,mime),'Stock media signature mismatch');
    if(length!==null)assert(Number(length)===count,'Incomplete stock download');
    await handle.close();handle=null;completed=true;
    return {status:r.status,host:url.hostname,mime,bytes:count,sha256:hash.digest('hex'),destination:dest};
  } finally { await reader.cancel().catch(()=>{});if(handle)await handle.close().catch(()=>{});if(created&&!completed)await unlink(dest).catch(()=>{}); }
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
  try {
    const [mode,kind,url,destination]=process.argv.slice(2);
    assert((mode==='probe' && !destination)||(mode==='download' && destination),'Usage: node agent/stock-fetch.mjs probe KIND URL | download KIND URL PATH');
    console.log(JSON.stringify(mode==='probe'?await probeStock(url,kind):await downloadStock(url,kind,destination)));
  } catch(e){console.error('STOCK_TRANSPORT_BLOCKED:',e.message, e.cause?.code||'');process.exitCode=1;}
}
