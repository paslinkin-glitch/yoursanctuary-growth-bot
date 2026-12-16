import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {execFileSync} from 'node:child_process';
import {tokens,validate,render,brandBytes} from './render.mjs';

const dir=fs.mkdtempSync(path.join(os.tmpdir(),'ys-ds-test-'));
const real=(process.argv.includes('--full')||process.argv.includes('--smoke'));
const full=process.argv.includes('--full');
const f=(name)=>path.join(dir,name);
const ff=(...args)=>execFileSync('ffmpeg',['-v','error','-y',...args],{stdio:'pipe'});
try{
  const png=f('fixture.png'),mp4=f('fixture.mp4');
  // Deliberately synthetic geometry, not an approved creative or licensed stock file.
  ff('-f','lavfi','-i','color=c=0x56675C:s=1080x1350', '-vf','drawbox=x=0:y=0:w=540:h=650:color=0xA2A697:t=fill,drawbox=x=540:y=650:w=540:h=700:color=0x38433D:t=fill','-frames:v','1','-threads','1',png);
  if(real)ff('-f','lavfi','-i','testsrc2=size=360x640:rate=30','-t','16','-c:v','libx264','-threads','2','-preset','ultrafast',mp4);
  else fs.writeFileSync(mp4,'synthetic validation only');
  function spec(kind,p){return {kind,template:p.id,purpose:'organic',new_interface_capture:false,interface_mode:'not_shown',brand_connection:'ТЕСТ — проверка макета, не редакционная публикация',fixture:true,title:p.type==='none'?'':'Между мирами',tone:'light',assets:Array.from({length:p.photos??p.seconds.length},()=>({path:kind==='post'?png:mp4,source_ref:'synthetic fixture',license:'synthetic test',author:'test',checked_at:'2026-12-16'}))}}
  for(const [kind,list] of [['post',tokens.posts],['reel',tokens.reels]]){
    assert.equal(list.length,10);
    assert.equal(new Set(list.map(p=>p.id)).size,10);
    for(const p of list){const s=spec(kind,p);assert.equal(validate(s),p);}
  }
  for(const p of tokens.reels){const len=p.seconds.reduce((a,b)=>a+b);assert.ok(len>=8&&len<=18);}
  const valid=spec('post',tokens.posts[1]);
  assert.throws(()=>validate({...valid,new_interface_capture:true}));
  assert.throws(()=>validate({...valid,interface_mode:'owner_provided_existing'}));
  assert.throws(()=>validate({...valid,assets:[]}));
  assert.throws(()=>validate({...valid,assets:[{path:png}]}));
  assert.throws(()=>validate({...valid,brand_connection:''}));
  assert.throws(()=>validate({...valid,title:'x'.repeat(101)}));
  assert.throws(()=>validate({...valid,purpose:'ad',show_brand:false}));
  assert.throws(()=>validate({...valid,assets:[{...valid.assets[0],focus:[-1,2]}]}));
  assert.throws(()=>validate({...valid,template:'missing'}));
  const reel=spec('reel',tokens.reels[1]);
  assert.equal(validate({...reel,title_anchor:'bottom-left',title_size:114,title_end:5,brand_tone:'light',brand_shade:.35,brand_size:58}),tokens.reels[1]);
  for(const bad of [{title_anchor:'outside'},{title_size:20},{brand_size:80},{brand_tone:'red'},{brand_shade:1},{title_end:0},{title_end:10}])assert.throws(()=>validate({...reel,...bad}));
  for(const p of [...tokens.posts,...tokens.reels])assert.ok(Object.hasOwn(tokens.typography.profiles,p.typography));
  assert.equal(validate({...valid,typography_profile:'editorial-bold',title_y:.5,subtitle_size:38}),tokens.posts[1]);
  for(const bad of [{typography_profile:'unknown'},{typography_profile:'none'},{title_y:-.2},{subtitle_size:20},{title_size:25}])assert.throws(()=>validate({...valid,...bad}));
  assert.throws(()=>validate({...spec('post',tokens.posts[0]),typography_profile:'editorial-serif'}));
  assert.equal(brandBytes.readUInt32BE(16),1244);assert.equal(brandBytes.readUInt32BE(20),116);
  assert.equal(tokens.typography.brand.wordmark,'Bodoni Moda Bold');
  assert.throws(()=>validate({...valid,brand_width:100}));assert.throws(()=>validate({...valid,brand_width:900}));
  assert.throws(()=>validate({...reel,brand_y:.9}));assert.throws(()=>validate({...reel,brand_y:.05}));
  assert.throws(()=>validate({...valid,brand_align:'invalid'}));assert.throws(()=>validate({...valid,brand_tone:'red'}));
  assert.equal(validate({...reel,brand_width:650,brand_y:.60}),tokens.reels[1]);
  console.log('PASS: 20 presets, 28 negative validation cases, adaptive type and lockup controls');
  if(real){
    const posts=full?tokens.posts:[tokens.posts[0],tokens.posts[1],tokens.posts[5]];
    const reels=full?tokens.reels:[tokens.reels[0],tokens.reels[1],tokens.reels[2]];
    for(const [kind,list] of [['post',posts],['reel',reels]])for(const p of list){
      const artwork=spec(kind,p);
      if(kind==='post'&&p.type!=='none')Object.assign(artwork,{purpose:'ad',show_brand:true});
      if(kind==='reel'&&p.id==='quiet-detail')Object.assign(artwork,{brand_tone:'dark',brand_shade:0,brand_y:.174});
      if(kind==='reel'&&p.id==='threshold')Object.assign(artwork,{title_anchor:'bottom-left',title_size:114,title_end:5,brand_tone:'light',brand_shade:.35,brand_size:58});
      if(kind==='post'&&p.id==='threshold')Object.assign(artwork,{typography_profile:'editorial-serif',title_y:.51,subtitle:'Ещё несколько шагов',subtitle_size:38});
      const ev=await render(artwork,f(kind+'-'+p.id));
      assert.equal(ev.technical_export,'pass');assert.equal(ev.art_review,'unknown');
      if(kind==='reel'){assert.equal(ev.brand_pixel_check.frames,90);assert.ok(ev.brand_pixel_check.min_match>=.65)}
      assert.equal(ev.fixture,true);assert.equal(ev.publication_authorized,false);
      if(kind==='reel'||p.type!=='none'){assert.equal(ev.brand_lockup.sha256,tokens.typography.brand.sha256);assert.ok(ev.brand_lockup.width>=360);if(p.layout==='paper')assert.equal(ev.brand_lockup.color,tokens.palette.graphite)}else assert.equal(ev.brand_lockup,null);
      console.log('PASS: actual '+kind+' '+p.id);
    }
    const organic={...valid,purpose:'organic',show_brand:false};
    const oe=await render(organic,f('organic-no-brand'));assert.equal(oe.brand_lockup,null);
    const withBrand=await render({...organic,show_brand:true},f('organic-with-brand'));assert.equal(withBrand.brand_lockup.sha256,tokens.typography.brand.sha256);
    assert.notEqual(oe.sha256,withBrand.sha256);
    console.log('PASS: organic post opt-in brand; no watermark by default');
  }
}finally{fs.rmSync(dir,{recursive:true,force:true})}
