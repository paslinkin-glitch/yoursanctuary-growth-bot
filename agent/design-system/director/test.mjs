import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {validate,render} from './edit.mjs';
const d=fs.mkdtempSync(path.join(os.tmpdir(),'director-test-'));
const ff=(...a)=>execFileSync('ffmpeg',['-v','error','-y',...a],{stdio:'pipe'});
try{
  ff('-f','lavfi','-i','color=blue:s=360x640:r=30','-t','4','-c:v','libx264','-threads','2',path.join(d,'fixture.mp4'));
  ff('-f','lavfi','-i','color=red@0.4:s=1080x1920,format=rgba','-frames:v','1','-threads','1',path.join(d,'overlay.png'));
  ff('-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','4',path.join(d,'audio.wav'));
  const src={path:'fixture.mp4',source_ref:'synthetic TEST only',license:'test fixture',author:'local test',checked_at:'2026-12-16',free:true,real_camera:true};
  const spec={version:1,mode:'internal_demo',brand:'Твое пространство',new_interface_capture:false,interface_mode:'not_shown',statement:'test',initial_state:'a',final_state:'b',metaphor:'test',shots:[{...src,start_frame:0,frames:40,function:'first'},{...src,start_frame:30,frames:60,function:'second',cut:'match',cut_reason:'test',focus:[.3,.5],grade:{saturation:.8}}],overlays:[{path:'overlay.png',start_frame:15,end_frame:35}]};
  assert.equal(validate(spec,d).frames,100);
  const invalid=[s=>s.mode='release',s=>s.brand='old',s=>s.new_interface_capture=true,s=>s.shots[0].free=false,s=>s.shots[0].real_camera=false,s=>s.shots[0].license='',s=>s.shots[0].frames=999,s=>s.shots[1].cut_reason='',s=>s.shots[1].grade={brightness:1},s=>s.shots[0].focus=[2,0],s=>s.overlays[0].end_frame=101,s=>s.audio=[{}],s=>s.shots[0].path='missing.mp4'];
  for(const change of invalid){const clone=structuredClone(spec);change(clone);assert.throws(()=>validate(clone,d))}
  const e=render(spec,d,path.join(d,'silent'));assert.equal(e.frames,100);assert.equal(e.publication_ready,false);assert.equal(e.art_review,'unknown');
  const pixel=n=>execFileSync('ffmpeg',['-v','error','-i',path.join(d,'silent','reel.mp4'),'-vf',`select=eq(n\\,${n}),crop=2:2:0:0,format=rgb24`,'-frames:v','1','-f','rawvideo','-threads','1','-']);
  const red=n=>pixel(n)[0];assert.ok(red(14)<20&&red(15)>70&&red(34)>70&&red(35)<20,'overlay exact boundaries');
  assert.throws(()=>render(spec,d,path.join(d,'silent')));
  const audio={...src,path:'audio.wav',start_frame:10,source_start_frame:0,frames:80,gain:.3,fade_in:10,fade_out:10};
  const sa={...spec,experimental_audio:true,audio:[audio,{...audio,start_frame:30,frames:60,gain:.2}]};
  const a=render(sa,d,path.join(d,'audio'));assert.equal(a.audio.length,2);
  console.log('PASS: 13 rejection cases, no overwrite, real 100-frame silent and 2-layer audio exports; full decode');
}finally{fs.rmSync(d,{recursive:true,force:true})}
