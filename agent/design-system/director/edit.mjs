import fs from 'node:fs';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
const FPS=30, W=1080,H=1920;
const fail=(ok,msg)=>{if(!ok)throw new Error(msg)};
const str=x=>typeof x==='string'&&x.trim().length>0;
const int=(x,min,max)=>Number.isInteger(x)&&x>=min&&x<=max;
const num=(x,min,max)=>Number.isFinite(x)&&x>=min&&x<=max;
const run=(cmd,args)=>execFileSync(cmd,args,{stdio:['ignore','pipe','pipe'],maxBuffer:32*1024*1024}).toString();
const ff=(...args)=>run('ffmpeg',['-nostdin','-v','error','-xerror','-filter_threads','2','-filter_complex_threads','2',...args]);
const probe=p=>JSON.parse(run('ffprobe',['-v','error','-show_streams','-show_format','-of','json',p]));
const sha=p=>createHash('sha256').update(fs.readFileSync(p)).digest('hex');
const sec=n=>String(n/FPS);
const resolved=(base,p)=>{fail(str(p),'Missing local path');const f=path.resolve(base,p);fail(fs.statSync(f).isFile(),'Not a local file: '+p);return f};
const source=(a,base,kind)=>{
  fail(a&&['source_ref','license','author','checked_at'].every(k=>str(a[k])),'Missing source attribution');
  fail(a.free===true,'Only verified free sources');
  fail(kind!=='video'||a.real_camera===true,'Real camera footage required');
  const file=resolved(base,a.path), p=probe(file);
  const s=p.streams.find(s=>s.codec_type===kind);
  fail(s,'Missing '+kind+' stream');
  return {file,stream:s,duration:Number(s.duration??p.format.duration),sha256:sha(file)};
};
export function validate(spec,base=process.cwd()){
  fail(spec?.version===1&&spec.mode==='internal_demo','Only internal_demo is enabled; new lockup awaits approval');
  fail(spec.brand==='Твое пространство'&&spec.new_interface_capture===false&&spec.interface_mode==='not_shown','Brand/interface restriction');
  fail(['statement','initial_state','final_state','metaphor'].every(k=>str(spec[k])),'Missing artistic intent');
  fail(Array.isArray(spec.shots)&&int(spec.shots.length,2,24),'2–24 shots required');
  let cursor=0;
  const shots=spec.shots.map((a,i)=>{
    fail(int(a.start_frame,0,108000)&&int(a.frames,15,1800)&&str(a.function),'Invalid shot trim or function '+i);
    fail(i===0||(['cut','match','association'].includes(a.cut)&&str(a.cut_reason)),'Motivated edit required '+i);
    const focus=a.focus??[.5,.5];fail(Array.isArray(focus)&&focus.length===2&&focus.every(x=>num(x,0,1)),'Invalid focus');
    const g={brightness:0,contrast:1,saturation:1,gamma:1,...a.grade};
    fail(Object.keys(g).every(k=>['brightness','contrast','saturation','gamma'].includes(k))&&num(g.brightness,-.12,.12)&&num(g.contrast,.75,1.25)&&num(g.saturation,.5,1.25)&&num(g.gamma,.75,1.25),'Unsafe grade');
    const src=source(a,base,'video');
    fail(Number.isFinite(src.duration)&&(a.start_frame+a.frames)/FPS<=src.duration+.001,'Shot exceeds source duration');
    const out={...a,focus,grade:g,src,out_start:cursor};cursor+=a.frames;return out;
  });
  fail(int(cursor,90,1800),'Timeline must be 3–60 seconds');
  const overlays=(spec.overlays??[]).map(a=>{
    fail(int(a.start_frame,0,cursor-1)&&int(a.end_frame,a.start_frame+1,cursor),'Invalid overlay window');
    const file=resolved(base,a.path),p=probe(file).streams[0];
    fail(p.codec_name==='png'&&p.width===W&&p.height===H&&/rgba|argb|bgra|ya/.test(p.pix_fmt),'Overlay must be transparent full-canvas PNG');
    return {...a,file,sha256:sha(file)};
  });
  fail(overlays.length<=12,'Too many overlays');
  fail(Array.isArray(spec.audio??[])&&(spec.audio??[]).length===0&&spec.experimental_audio!==true,'Added audio and music prohibited; this director exports silent videos');
  const audio=(spec.audio??[]).map(a=>{
    fail(spec.experimental_audio===true,'Audio disabled by default; internal demo only');
    fail(int(a.start_frame,0,cursor-1)&&int(a.source_start_frame,0,108000)&&int(a.frames,1,cursor-a.start_frame)&&num(a.gain,0,1),'Invalid audio track');
    fail(int(a.fade_in??0,0,a.frames)&&int(a.fade_out??0,0,a.frames)&&(a.fade_in??0)+(a.fade_out??0)<=a.frames,'Invalid audio fades');
    const src=source(a,base,'audio');
    fail(Number.isFinite(src.duration)&&(a.source_start_frame+a.frames)/FPS<=src.duration+.001,'Audio exceeds source duration');
    return {...a,src};
  });
  return {shots,overlays,audio,frames:cursor};
}
export function render(spec,base,out){
  const plan=validate(spec,base);
  out=path.resolve(out);fs.mkdirSync(out,{recursive:false}); // refuse overwrite; output is fresh
  try{
    const segments=plan.shots.map((a,i)=>{
      const f=path.join(out,'shot-'+i+'.mp4'),g=a.grade;
      ff('-ss',sec(a.start_frame),'-i',a.src.file,'-map','0:v:0','-an','-vf',
        `scale=${W}:${H}:force_original_aspect_ratio=increase:force_divisible_by=2,crop=${W}:${H}:(iw-ow)*${a.focus[0]}:(ih-oh)*${a.focus[1]},setsar=1,fps=30,eq=brightness=${g.brightness}:contrast=${g.contrast}:saturation=${g.saturation}:gamma=${g.gamma},format=yuv420p`,
        '-frames:v',String(a.frames),'-c:v','libx264','-threads','2','-preset','fast','-crf','17',f);
      fail(Number(probe(f).streams[0].nb_frames)===a.frames,'Short shot '+i);return f;
    });
    const manifest=path.join(out,'concat.txt');
    fs.writeFileSync(manifest,segments.map((_,i)=>"file 'shot-"+i+".mp4'").join('\n'));
    const args=['-f','concat','-safe','1','-i',manifest], filters=[];
    let tail='[0:v]';
    for(const [i,a] of plan.overlays.entries()){
      args.push('-loop','1','-framerate','30','-i',a.file);
      const next='[v'+i+']';
      filters.push(`${tail}[${1+i}:v]overlay=0:0:enable='gte(n,${a.start_frame})*lt(n,${a.end_frame})':shortest=1${next}`);tail=next;
    }
    const audioLabels=[];
    for(const [i,a] of plan.audio.entries()){
      args.push('-i',a.src.file);
      const label='[a'+i+']';audioLabels.push(label);
      const delay=Math.round(a.start_frame/FPS*48000);
      filters.push(`[${1+plan.overlays.length+i}:a:0]atrim=start=${sec(a.source_start_frame)}:duration=${sec(a.frames)},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,volume=${a.gain},${a.fade_in?`afade=t=in:st=0:d=${sec(a.fade_in)},`:''}${a.fade_out?`afade=t=out:st=${sec(a.frames-a.fade_out)}:d=${sec(a.fade_out)},`:''}adelay=${delay}S:all=1,apad,atrim=duration=${sec(plan.frames)}${label}`);
    }
    if(audioLabels.length)filters.push(audioLabels.join('')+`amix=inputs=${audioLabels.length}:normalize=0:duration=longest,alimiter=limit=0.95:latency=1[audio]`);
    if(filters.length)args.push('-filter_complex',filters.join(';'));
    args.push('-map',plan.overlays.length?tail:'0:v:0');
    if(audioLabels.length)args.push('-map','[audio]','-c:a','aac','-b:a','192k');else args.push('-an');
    const tmp=path.join(out,'candidate.mp4');
    args.push('-frames:v',String(plan.frames),'-t',sec(plan.frames),'-c:v','libx264','-threads','2','-preset','fast','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',tmp);
    ff(...args);
    const p=probe(tmp),v=p.streams.find(s=>s.codec_type==='video');
    fail(v?.codec_name==='h264'&&v.width===W&&v.height===H&&v.r_frame_rate==='30/1'&&Number(v.nb_frames)===plan.frames&&v.pix_fmt==='yuv420p','Output video validation failed');
    fail(p.streams.filter(s=>s.codec_type==='audio').length===(plan.audio.length?1:0),'Output audio validation failed');
    ff('-i',tmp,'-f','null','-');
    const output=path.join(out,'reel.mp4');
    const evidence={brand:spec.brand,technical_status:'pass',art_review:'unknown',publication_ready:false,frames:plan.frames,seconds:plan.frames/FPS,sha256:sha(tmp),timeline:plan.shots.map(({src,...a})=>({...a,source_sha256:src.sha256})),overlays:plan.overlays.map(({file,...a})=>a),audio:plan.audio.map(({src,...a})=>({...a,source_sha256:src.sha256})),intent:{statement:spec.statement,initial_state:spec.initial_state,final_state:spec.final_state,metaphor:spec.metaphor}};
    fs.writeFileSync(path.join(out,'evidence.json'),JSON.stringify(evidence,null,2));fs.writeFileSync(path.join(out,'spec.json'),JSON.stringify(spec,null,2));
    fs.renameSync(tmp,output);
    for(const f of [...segments,manifest])fs.unlinkSync(f);
    return evidence;
  }catch(e){fs.writeFileSync(path.join(out,'FAILED.txt'),String(e));throw e}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  try{const [spec,out]=process.argv.slice(2);fail(spec&&out,'Usage: node edit.mjs spec.json new-output-directory');console.log(JSON.stringify(render(JSON.parse(fs.readFileSync(spec,'utf8')),path.dirname(path.resolve(spec)),out),null,2))}catch(e){console.error(e.message);process.exitCode=1}
}
