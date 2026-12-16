import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';

export const tokens = JSON.parse(fs.readFileSync(new URL('./tokens.json', import.meta.url)));
const exec = (cmd,args,options={}) => execFileSync(cmd,args,{maxBuffer:16*1024*1024,stdio:['ignore','pipe','pipe'],...options});
const check = (ok,message) => {if(!ok)throw Error(message)};
const escape = s => String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const sha = p=>createHash('sha256').update(fs.readFileSync(p)).digest('hex');
const brandToken=tokens.typography.brand;
export const brandBytes=Buffer.from(fs.readFileSync(new URL(brandToken.asset,import.meta.url),'utf8').trim(),'base64');
check(createHash('sha256').update(brandBytes).digest('hex')===brandToken.sha256,'Фирменный блок отсутствует или изменён');
check(brandBytes.readUInt32BE(16)===brandToken.width&&brandBytes.readUInt32BE(20)===brandToken.height,'Неверные размеры фирменного блока');
const brandData='data:image/png;base64,'+brandBytes.toString('base64');
const brandOn=(spec,preset,mode)=>mode==='brand'||(mode==='post'&&preset.type!=='none'&&(spec.show_brand??spec.purpose==='ad'));
const brandWidth=(spec,mode)=>spec.brand_width??(mode==='brand'&&spec.brand_size!==undefined?Math.max(brandToken.reel_width_min,Math.min(brandToken.reel_width_max,Math.round(brandToken.reel_width*spec.brand_size/58))):mode==='brand'?brandToken.reel_width:brandToken.post_width);
const brandColor=(spec,preset,mode)=>((mode==='post'&&preset.layout==='paper')||(spec.brand_tone??spec.tone??'light')==='dark')?brandToken.dark_color:brandToken.color;
const probe = p=>JSON.parse(exec('ffprobe',['-v','error','-show_streams','-show_format','-of','json',p]));
const file = p=>{check(typeof p==='string'&&fs.existsSync(p)&&fs.statSync(p).isFile(),'Локальный файл не найден: '+p);return path.resolve(p)};
const mediaData = p=>{ const ext=path.extname(p).toLowerCase(); const mime={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp'}[ext];check(mime,'Фото: PNG/JPEG/WebP');return 'data:'+mime+';base64,'+fs.readFileSync(p).toString('base64'); };
const safe = s => typeof s==='string' && s.trim().length>0;
const anchors=['top-left','center','bottom-left','bottom-center'];
const familyName = {'serif':'YS Cormorant Italic','sans-regular':'YS Manrope Regular','sans-bold':'YS Manrope Bold'};
function overlayOptions(spec,preset,mode){
  const profileId=spec.typography_profile??preset.typography;
  const profile=tokens.typography.profiles[profileId]??tokens.typography.profiles['editorial-serif'];
  return {profileId,profile,
    tone:mode==='brand'?(spec.brand_tone??spec.tone??'light'):(spec.tone??'light'),
    shade:mode==='brand'?(spec.brand_shade??spec.shade??.18):(spec.shade??.18),
    anchor:mode==='brand'?'bottom-center':(spec.title_anchor??preset.anchor),
    titleY:mode==='brand'?(spec.brand_y??brandToken.reel_y):spec.title_y,
    titleSize:spec.title_size??(preset.layout==='paper'?96:profile.title_size??118),
    subtitleSize:spec.subtitle_size??profile.subtitle_size??38,
    brandWidth:brandWidth(spec,mode),brandColor:brandColor(spec,preset,mode)};
}
export function validate(spec){
  check(spec&&['post','reel'].includes(spec.kind),'kind: post или reel');
  const preset=tokens[spec.kind==='post'?'posts':'reels'].find(p=>p.id===spec.template);
  check(preset,'Неизвестный шаблон');
  check(['organic','ad'].includes(spec.purpose),'purpose: organic или ad');
  check(spec.new_interface_capture===false && spec.interface_mode==='not_shown','Только материалы без показа/новой записи интерфейса');
  check(safe(spec.brand_connection),'Нужна конкретная связь с продуктом');
  check(Array.isArray(spec.assets)&&spec.assets.length===(preset.photos??preset.seconds.length),'Количество исходников не соответствует шаблону');
  for(const a of spec.assets){
    file(a.path);check(safe(a.source_ref)&&safe(a.license)&&safe(a.author)&&safe(a.checked_at),'У каждого исходника нужны сведения об авторе, источнике, разрешении и проверке');
    if(a.focus!==undefined)check(Array.isArray(a.focus)&&a.focus.length===2&&a.focus.every(x=>Number.isFinite(x)&&x>=0&&x<=1),'focus: [x,y] от 0 до 1');
  }
  const title=spec.title??''; const subtitle=spec.subtitle??'';
  check(typeof title==='string'&&title.length<=100&&typeof subtitle==='string'&&subtitle.length<=110,'Короткий заголовок (до 100) и подзаголовок (до 110)');
  check(preset.type!=='none'||!title&&!subtitle,'Текст не предусмотрен в этом шаблоне');
  check(!subtitle||title,'Подзаголовок без заголовка запрещён');
  if(spec.kind==='post'&&spec.purpose==='ad')check(preset.type!=='none'&&title,'Рекламный пост требует титра и видимого бренда');
  if(spec.kind==='post'&&preset.type==='none')check(spec.show_brand!==true,'Этот шаблон полностью без текста');
  if(spec.purpose==='ad')check(spec.show_brand!==false,'Бренд обязателен');
  check(spec.tone===undefined||['light','dark'].includes(spec.tone),'tone: light/dark');
  check(spec.shade===undefined||(Number.isFinite(spec.shade)&&spec.shade>=0&&spec.shade<=0.6),'shade: 0–0.6');
  check(spec.title_anchor===undefined||anchors.includes(spec.title_anchor),'title_anchor: допустимый якорь');
  const profileId=spec.typography_profile??preset.typography;
  check(Object.hasOwn(tokens.typography.profiles,profileId),'Неизвестный типографический профиль');
  check(preset.type==='none'?profileId==='none':profileId!=='none','Профиль должен соответствовать текстовому/чистому каркасу');
  check(spec.title_size===undefined||(Number.isFinite(spec.title_size)&&spec.title_size>=44&&spec.title_size<=140),'title_size: 44–140 px');
  check(spec.subtitle_size===undefined||(Number.isFinite(spec.subtitle_size)&&spec.subtitle_size>=32&&spec.subtitle_size<=50),'subtitle_size: 32–50 px');
  check(spec.title_y===undefined||(Number.isFinite(spec.title_y)&&spec.title_y>=0.08&&spec.title_y<=0.82),'title_y: доля высоты 0.08–0.82');
  check(spec.brand_width===undefined||(Number.isFinite(spec.brand_width)&&spec.brand_width>=brandToken[spec.kind+'_width_min']&&spec.brand_width<=brandToken[spec.kind+'_width_max']),'brand_width: допустимая ширина фирменного блока');
  check(spec.brand_align===undefined||['title-end','center','left'].includes(spec.brand_align),'brand_align: title-end, center, left');
  check(spec.brand_tone===undefined||['light','dark'].includes(spec.brand_tone),'brand_tone: light/dark');
  check(spec.kind==='reel'||spec.brand_y===undefined,'brand_y только для финального кадра Reels');
  if(spec.kind==='reel'){
    check(spec.brand_y===undefined||(Number.isFinite(spec.brand_y)&&spec.brand_y*tokens.reel.height>=tokens.reel.safeTop&&spec.brand_y*tokens.reel.height+brandWidth(spec,'brand')*brandToken.height/brandToken.width<=tokens.reel.height-tokens.reel.safeBottom),'brand_y: фирменный блок должен быть в безопасной зоне');
    check(spec.brand_tone===undefined||['light','dark'].includes(spec.brand_tone),'brand_tone: light/dark');
    check(spec.brand_shade===undefined||(Number.isFinite(spec.brand_shade)&&spec.brand_shade>=0&&spec.brand_shade<=0.6),'brand_shade: 0–0.6');
    check(spec.brand_size===undefined||(Number.isFinite(spec.brand_size)&&spec.brand_size>=36&&spec.brand_size<=64),'brand_size: 36–64 px');
    const maxEnd=preset.seconds.reduce((a,b)=>a+b)-3;
    check(spec.title_end===undefined||(safe(spec.title)&&Number.isFinite(spec.title_end)&&spec.title_end>(spec.title_start??0)&&spec.title_end<=maxEnd),'title_end: после начала титра, до финального бренда');
    for(const a of spec.assets)check(a.start===undefined||(Number.isFinite(a.start)&&a.start>=0),'start должен быть >= 0');
    check(spec.show_brand!==false,'Бренд обязателен в Reels');
    if(spec.title)check(Number.isFinite(spec.title_start??0)&&(spec.title_start??0)>=0&&(spec.title_start??0)<preset.seconds.reduce((a,b)=>a+b)-3,'Некорректное время титра');
  }
  return preset;
}
function doc(spec,preset,mode='post'){
  const post=mode==='post'; const dim=post?tokens.post:tokens.reel;
  const opts=overlayOptions(spec,preset,mode);const dark=opts.tone==='dark';const fg=dark?tokens.palette.graphite:tokens.palette.milk;
  const shade=opts.shade;const paper=post&&preset.layout==='paper';
  const serif=opts.profile.title_family==='serif', weight=opts.profile.title_family==='sans-bold'?700:400;
  const photos=post?spec.assets.map((a,i)=>`<img class="photo p${i+1}" src="${mediaData(file(a.path))}" style="object-position:${(a.focus?.[0]??0.5)*100}% ${(a.focus?.[1]??0.5)*100}%">`).join(''):'';
  const brand=brandOn(spec,preset,mode);
  const showTitle=mode!=='brand'&&preset.type!=='none'&&spec.title;
  const copy=(showTitle||brand)?`<div class="copy ${mode==='brand'?'brandonly':opts.anchor}" ${opts.titleY!==undefined?`style="top:${opts.titleY*100}%;bottom:auto;justify-content:flex-start"`:''}><div class="copy-inner">${showTitle?`<div class="headline">${escape(spec.title)}</div>`:''}${showTitle&&spec.subtitle?`<div class="sub">${escape(spec.subtitle)}</div>`:''}${brand?`<div class="brand" role="img" aria-label="${tokens.brand}" style="width:${opts.brandWidth}px;height:${opts.brandWidth*brandToken.height/brandToken.width}px;margin-top:${showTitle?34:0}px;margin-left:${mode==='brand'||spec.brand_align==='center'?'auto':spec.brand_align==='left'?'0':'auto'};margin-right:${mode==='brand'||spec.brand_align==='center'?'auto':'0'};background:${opts.brandColor};mask:url('${brandData}') center/100% 100% no-repeat"></div>`:''}</div></div>`:'';
  const x=post?90:92,r=post?90:180,t=post?100:220,b=post?100:420;
  const direction=mode!=='brand'&&opts.anchor.startsWith('top')?'to top':'to bottom';
  // For split layouts the agent must choose a suitable focal point and verify the final composition.
  return `<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>
*{box-sizing:border-box}html,body{margin:0;width:${dim.width}px;height:${dim.height}px;overflow:hidden;background:transparent}
.page{width:100%;height:100%;position:relative;overflow:hidden;background:${post?tokens.palette.graphite:'transparent'};color:${paper?tokens.palette.graphite:fg};font-family:Manrope,sans-serif}
.photo{width:100%;height:100%;position:absolute;object-fit:cover;inset:0}
.paper{background:${tokens.palette.milk}}.paper .photo{height:910px}.paper .copy{top:955px;bottom:60px}
.diptych .photo{width:50%;height:100%}.diptych .p2{left:50%}.stack .p1{height:57%}.stack .p2{top:57%;height:43%}
.inset .p2{width:36%;height:31%;top:9%;left:55%;border:3px solid ${tokens.palette.milk}}
.triptych .photo{height:33.3334%}.triptych .p2{top:33.3333%}.triptych .p3{top:66.6666%}
.shade{position:absolute;inset:0;background:linear-gradient(${direction},transparent 40%,${dark?'rgba(244,240,231,':'rgba(0,0,0,'}${shade}));pointer-events:none}
.shade.top{transform:rotate(180deg)}
.copy{position:absolute;left:${x}px;right:${r}px;top:${t}px;bottom:${b}px;display:flex;justify-content:flex-start;flex-direction:column;gap:18px;text-align:left}
.copy.bottom-left,.copy.bottom-center,.copy.brandonly{justify-content:flex-end}.copy.center{justify-content:center;text-align:center}.copy.bottom-center,.copy.brandonly{text-align:center}
.copy-inner{width:max-content;max-width:100%;min-width:0;overflow-wrap:break-word}.copy.center .copy-inner,.copy.bottom-center .copy-inner,.copy.brandonly .copy-inner{align-self:center}.headline{font-family:${serif?'Cormorant Garamond':'Manrope'},serif;font-style:${serif?'italic':'normal'};font-weight:${weight};font-size:${opts.titleSize}px;line-height:${opts.profile.title_line??1.05};white-space:pre-wrap}
.sub{margin-top:${opts.profile.subtitle_gap??17}px;font-size:${opts.subtitleSize}px;font-weight:${opts.profile.subtitle_family==='sans-bold'?700:400};line-height:1.25;white-space:pre-wrap;text-align:${opts.profile.subtitle_align==='title-end'?'right':'inherit'}}.brand{display:block;flex-shrink:0}
</style></head><body><main class="page ${post?preset.layout:''}" data-document-role="page">${photos}${!paper&&(showTitle||brand)&&shade>0?`<div class="shade"></div>`:''}${copy}</main></body></html>`;
}
// Canvas is the authoritative rasterizer; HTML is a portable editable composition preview.
async function canvasPage(spec,preset,mode,output){
  const require=createRequire(import.meta.url);
  let canvas;try{canvas=require('@napi-rs/canvas')}catch{throw Error('Установите @napi-rs/canvas (см. README)')}
  const {createCanvas,loadImage,GlobalFonts}=canvas;
  const font=(family,style)=>exec('fc-match',['-f','%{file}',family+':style='+style+':lang=ru']).toString();
  GlobalFonts.registerFromPath(font('Manrope','Regular'),'YS Manrope Regular');
  GlobalFonts.registerFromPath(font('Manrope','Bold'),'YS Manrope Bold');
  GlobalFonts.registerFromPath(font('Cormorant Garamond','Italic'),'YS Cormorant Italic');
  const post=mode==='post',w=1080,h=post?1350:1920,paper=post&&preset.layout==='paper';
  const c=createCanvas(w,h),ctx=c.getContext('2d');
  if(post){ctx.fillStyle=paper?tokens.palette.milk:tokens.palette.graphite;ctx.fillRect(0,0,w,h)}
  const boxes={full:[[0,0,w,h]],paper:[[0,0,w,910]],diptych:[[0,0,w/2,h],[w/2,0,w/2,h]],stack:[[0,0,w,h*.57],[0,h*.57,w,h*.43]],inset:[[0,0,w,h],[w*.55,h*.09,w*.36,h*.31]],triptych:[[0,0,w,h/3],[0,h/3,w,h/3],[0,h*2/3,w,h/3]]};
  if(post)for(let i=0;i<spec.assets.length;i++){
    const a=spec.assets[i],img=await loadImage(file(a.path)),[x,y,bw,bh]=boxes[preset.layout][i];
    const scale=Math.max(bw/img.width,bh/img.height),sw=bw/scale,sh=bh/scale;
    const [fx,fy]=a.focus??[.5,.5];
    ctx.drawImage(img,(img.width-sw)*fx,(img.height-sh)*fy,sw,sh,x,y,bw,bh);
    if(preset.layout==='inset'&&i===1){ctx.strokeStyle=tokens.palette.milk;ctx.lineWidth=3;ctx.strokeRect(x,y,bw,bh)}
  }
  const brand=brandOn(spec,preset,mode);
  const title=mode!=='brand'&&preset.type!=='none'&&spec.title;
  if(brand||title){
    const opts=overlayOptions(spec,preset,mode),dark=opts.tone==='dark',shade=opts.shade;
    const anchor=opts.anchor;
    if(!paper&&shade>0){
      const top=anchor.startsWith('top'),g=ctx.createLinearGradient(0,top?h:0,0,top?0:h);
      const rgb=dark?'244,240,231':'0,0,0';g.addColorStop(0,'rgba('+rgb+',0)');g.addColorStop(.4,'rgba('+rgb+',0)');g.addColorStop(1,'rgba('+rgb+','+shade+')');ctx.fillStyle=g;ctx.fillRect(0,0,w,h);
    }
    const x=post?90:92,right=post?90:180,t=paper?955:post?100:220,b=paper?60:post?100:420,max=w-x-right;
    const center=anchor==='center'||anchor==='bottom-center';
    ctx.fillStyle=paper||dark?tokens.palette.graphite:tokens.palette.milk;
    ctx.textBaseline='alphabetic';
    function wrap(text,fontSize,family,lineHeight,margin=0){
      ctx.font=fontSize+'px "'+family+'"';
      const lines=[];
      for(const part of text.split('\n')){
        let line='';
        for(const word of part.split(/\s+/)){
          const next=line?line+' '+word:word;
          if(ctx.measureText(next).width>max&&line){lines.push(line);line=word}
          else line=next;
          check(ctx.measureText(line).width<=max,'Слово не помещается: сократите титр');
        }
        lines.push(line);
      }
      return {lines,fontSize,family,lineHeight,margin};
    }
    const blocks=[];
    if(title){
      const size=opts.titleSize;
      blocks.push({...wrap(title,size,familyName[opts.profile.title_family],size*opts.profile.title_line),role:'title'});
      if(spec.subtitle)blocks.push({...wrap(spec.subtitle,opts.subtitleSize,familyName[opts.profile.subtitle_family],opts.subtitleSize*1.25,opts.profile.subtitle_gap),role:'subtitle'});
    }
    if(brand){const img=await loadImage(brandBytes),width=opts.brandWidth,height=width*img.height/img.width;blocks.push({role:'brand',img,width,height,lines:[''],lineHeight:height,margin:title?34:0});}
    const total=blocks.reduce((n,j)=>n+j.margin+j.lines.length*j.lineHeight,0);
    check(total<=h-t-b,'Переполнение текста; сократите титр');
    let y=opts.titleY!==undefined?h*opts.titleY:anchor==='center'?t+(h-t-b-total)/2:anchor.startsWith('bottom')?h-b-total:t;
    check(y>=t&&y+total<=h-b+0.01,'Титр выходит за безопасные поля');
    const head=blocks.find(j=>j.role==='title');
    let titleEdge=x;
    if(head){ctx.font=head.fontSize+'px "'+head.family+'"';const widest=Math.max(...head.lines.map(l=>ctx.measureText(l).width));titleEdge=center?x+(max+widest)/2:x+widest}
    for(const block of blocks){
      y+=block.margin;if(block.role==='brand'){
        const align=spec.brand_align??(mode==='brand'?'center':head?'title-end':center?'center':'left');
        const xx=align==='title-end'&&head?Math.max(x,Math.min(x+max-block.width,titleEdge-block.width)):align==='left'?x:x+(max-block.width)/2;
        if(opts.brandColor===brandToken.color){ctx.drawImage(block.img,xx,y,block.width,block.height)}else{
          // Recolour the original alpha mask directly: source-in can silently
          // yield a transparent canvas in this rasterizer.
          const tint=createCanvas(brandToken.width,brandToken.height),tc=tint.getContext('2d');
          tc.drawImage(block.img,0,0);const mask=tc.getImageData(0,0,tint.width,tint.height);
          const [r,g,b]=opts.brandColor.match(/[0-9a-f]{2}/gi).map(v=>parseInt(v,16));
          let solid=0;
          for(let i=0;i<mask.data.length;i+=4){if(mask.data[i+3]>127)solid++;mask.data[i]=r;mask.data[i+1]=g;mask.data[i+2]=b}
          check(solid>10000,'Пустая альфа-маска фирменного блока');
          tc.putImageData(mask,0,0);
          const actual=tc.getImageData(0,0,tint.width,tint.height);
          let visible=0;for(let i=0;i<actual.data.length;i+=4){if(actual.data[i+3]>127&&Math.abs(actual.data[i]-r)<3&&Math.abs(actual.data[i+1]-g)<3&&Math.abs(actual.data[i+2]-b)<3)visible++}
          check(visible===solid,'Графитовый фирменный блок повреждён при отрисовке');
          // Load the encoded tinted PNG as an image, avoiding the canvas-to-canvas
          // drawing path that can lose pixels.
          const colored=await loadImage(tint.toBuffer('image/png'));
          ctx.drawImage(colored,xx,y,block.width,block.height)
        }
        y+=block.height;continue;
      }ctx.font=block.fontSize+'px "'+block.family+'"';
      for(const line of block.lines){
        const m=ctx.measureText(line);const xx=block.role==='subtitle'&&opts.profile.subtitle_align==='title-end'?Math.max(x,Math.min(x+max-m.width,titleEdge-m.width)):center?x+(max-m.width)/2:x;
        ctx.fillText(line,xx,y+block.fontSize*.85);y+=block.lineHeight;
      }
    }
  }
  fs.writeFileSync(output,c.toBuffer('image/png'));
}
// Verify the actual encoded final frames, not only the presence of a source PNG.
export async function checkBrandPixels(video,overlay,color,duration){
  const {createCanvas,loadImage}=createRequire(import.meta.url)('@napi-rs/canvas');
  const img=await loadImage(overlay),c=createCanvas(img.width,img.height),ctx=c.getContext('2d');ctx.drawImage(img,0,0);
  const d=ctx.getImageData(0,0,c.width,c.height).data,[r,g,b]=color.match(/[0-9a-f]{2}/gi).map(v=>parseInt(v,16));
  const points=[];let minX=c.width,maxX=0,minY=c.height,maxY=0;
  for(let y=0;y<c.height;y++)for(let x=0;x<c.width;x++){
    const i=(y*c.width+x)*4;
    if(d[i+3]>=245&&Math.abs(d[i]-r)<=12&&Math.abs(d[i+1]-g)<=12&&Math.abs(d[i+2]-b)<=12){
      points.push([x,y]);minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);
    }
  }
  check(points.length>=500,'Логотип не отрисован в PNG');
  const x=minX&~1,y=minY&~1,w=(maxX-x+2)&~1,h=(maxY-y+2)&~1,bytes=w*h*3;
  const raw=exec('ffmpeg',['-v','error','-ss',String(duration-3),'-i',video,'-vf','crop='+w+':'+h+':'+x+':'+y,'-frames:v','90','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],{maxBuffer:32*1024*1024});
  check(raw.length===90*bytes,'Не все 90 финальных кадров доступны для проверки');
  const offsets=points.filter((_,i)=>i%3===0).map(([px,py])=>((py-y)*w+px-x)*3);
  let minMatch=1;
  for(let f=0;f<90;f++){
    const start=f*bytes;let match=0;
    for(const off of offsets){const i=start+off;if(Math.abs(raw[i]-r)<=45&&Math.abs(raw[i+1]-g)<=45&&Math.abs(raw[i+2]-b)<=45)match++}
    minMatch=Math.min(minMatch,match/offsets.length);
  }
  check(minMatch>=.65,'Фирменный блок не проявился на всех 90 последних кадрах: '+minMatch.toFixed(3));
  return {frames:90,min_match:Number(minMatch.toFixed(3)),sampled_mask_pixels:offsets.length};
}
export async function render(spec,outputDir){
  const preset=validate(spec);const out=path.resolve(outputDir);fs.mkdirSync(out,{recursive:true});
  check(fs.readdirSync(out).length===0,'Выходная папка должна быть пустой (не перезаписываем материалы)');
  for(const font of Object.values(tokens.fonts)){const got=exec('fc-match',['-f','%{family}',font+':lang=ru']).toString();check(got.split(',').includes(font),'Не установлен шрифт '+font)}
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'ys-design-'));
  let result,brandPixelCheck=null;
  try{
    if(spec.kind==='post'){
      const html=doc(spec,preset);fs.writeFileSync(path.join(out,'layout.html'),html);
      result=path.join(out,'post.png');await canvasPage(spec,preset,"post",result);
      const d=fs.readFileSync(result);check(d.readUInt32BE(16)===1080&&d.readUInt32BE(20)===1350,'Неверный размер PNG');
    }else{
      const duration=preset.seconds.reduce((a,b)=>a+b);
      const parts=[];
      for(let i=0;i<spec.assets.length;i++){
        const a=spec.assets[i],p=file(a.path),info=probe(p),v=info.streams.find(s=>s.codec_type==='video');
        const start=a.start??0,len=preset.seconds[i];check(v&&Number.isFinite(Number(v.duration??info.format.duration))&&Number(v.duration??info.format.duration)>=start+len-0.03,'Исходник короче плана или не видео: '+p);
        // Require a real video stream, not a still image disguised as a long plan.
        check(Number(v.nb_frames??Math.round(Number(v.duration??info.format.duration)*30))>1,'Нужен движущийся видеоматериал');
        const f=a.focus??[0.5,0.5];const part=path.join(tmp,'part'+i+'.mp4');
        const vf=`scale=1080:1920:force_original_aspect_ratio=increase:force_divisible_by=2,crop=1080:1920:(iw-ow)*${f[0]}:(ih-oh)*${f[1]},setsar=1,fps=30,format=yuv420p`;
        exec('ffmpeg',['-v','error','-y','-ss',String(start),'-i',p,'-t',String(len),'-map','0:v:0','-an','-vf',vf,'-c:v','libx264','-threads','2','-preset','ultrafast','-crf','18',part]);parts.push(part);
      }
      fs.writeFileSync(path.join(tmp,'concat.txt'),parts.map(p=>"file '"+p+"'").join('\n'));
      const combined=path.join(tmp,'combined.mp4');
      exec('ffmpeg',['-v','error','-f','concat','-safe','0','-i',path.join(tmp,'concat.txt'),'-c','copy',combined]);
      const brandHtml=doc(spec,preset,'brand');fs.writeFileSync(path.join(out,'brand.html'),brandHtml);
      const brandPng=path.join(tmp,'brand.png');await canvasPage(spec,preset,"brand",brandPng);
      const args=['-v','error','-y','-i',combined,'-loop','1','-framerate','30','-i',brandPng];
      let filter=`[0:v][1:v]overlay=shortest=1:enable='gte(t,${duration-3})'[br]`;
      let finalMap='[br]';
      if(spec.title){
        const titleHtml=doc(spec,preset,'title');fs.writeFileSync(path.join(out,'title.html'),titleHtml);const tp=path.join(tmp,'title.png');await canvasPage(spec,preset,"title",tp);args.push('-loop','1','-framerate','30','-i',tp);
        const s=spec.title_start??0,e=spec.title_end??Math.min(duration-3,s+4);
        filter+=`;[br][2:v]overlay=shortest=1:enable='gte(t,${s})*lt(t,${e})'[out]`; finalMap='[out]';
      }
      result=path.join(out,'reel.mp4');
      exec('ffmpeg',[...args,'-filter_complex_threads','1','-filter_complex',filter,'-map',finalMap,'-an','-t',String(duration),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-movflags','+faststart',result]);
      const p=probe(result),v=p.streams.find(s=>s.codec_type==='video');
      check(v.width===1080&&v.height===1920&&v.codec_name==='h264'&&v.avg_frame_rate==='30/1'&&!p.streams.some(s=>s.codec_type==='audio')&&Math.abs(Number(p.format.duration)-duration)<0.11,'Экспорт не соответствует видеоформату');
      exec('ffmpeg',['-v','error','-xerror','-i',result,'-f','null','-']);
      brandPixelCheck=await checkBrandPixels(result,brandPng,brandColor(spec,preset,'brand'),duration);
    }
    const evidence={version:tokens.version,brand_pixel_check:brandPixelCheck,brand_lockup:brandOn(spec,preset,spec.kind==='reel'?'brand':'post')?{sha256:brandToken.sha256,width:brandWidth(spec,spec.kind==='reel'?'brand':'post'),color:brandColor(spec,preset,spec.kind==='reel'?'brand':'post')}:null,kind:spec.kind,template:preset.id,typography_profile:spec.typography_profile??preset.typography,media:path.basename(result),sha256:sha(result),technical_export:'pass',art_review:'unknown',publication_authorized:false,fixture:spec.fixture===true,brand_connection:spec.brand_connection,assets:spec.assets.map(a=>({...a,sha256:sha(file(a.path))}))};
    fs.writeFileSync(path.join(out,'spec.json'),JSON.stringify(spec,null,2)+'\n');fs.writeFileSync(path.join(out,'evidence.json'),JSON.stringify(evidence,null,2)+'\n');return evidence;
  }finally{fs.rmSync(tmp,{recursive:true,force:true})}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  const [, , command, input, output]=process.argv;
  try{if(command==='list'){console.log(JSON.stringify({typography:tokens.typography,posts:tokens.posts,reels:tokens.reels},null,2))}else{check(command==='render'&&input&&output,'node render.mjs list | render spec.json output-dir');const spec=JSON.parse(fs.readFileSync(input));for(const a of spec.assets??[])a.path=path.resolve(path.dirname(input),a.path);console.log(JSON.stringify(await render(spec,output),null,2));}}catch(err){console.error(err.message);process.exitCode=1}
}
