import * as THREE from '/three/three.module.js';

const W=1080,H=1920;
const meta=await fetch('/assets/meta.json').then(r=>{if(!r.ok)throw Error('Missing render metadata');return r.json()});
const load=async url=>{const im=new Image();im.src=url;await im.decode();return im};
const [frame,mask,entry]=await Promise.all(['device.png','aperture.png','entry.png'].map(x=>load('/assets/'+x)));
await document.fonts.ready;
await document.querySelector('#finish img').decode();
const renderer=new THREE.WebGLRenderer({canvas:document.querySelector('#stage'),alpha:true,antialias:true,preserveDrawingBuffer:true});
renderer.setSize(W,H,false);renderer.setPixelRatio(1);renderer.setClearColor(0,0);renderer.outputColorSpace=THREE.SRGBColorSpace;
const scene=new THREE.Scene();
const camera=new THREE.OrthographicCamera(-W/2,W/2,H/2,-H/2,1,8000);
camera.position.z=3000;
const clamp=x=>Math.max(0,Math.min(1,x));
const ease=(a,b,t)=>{const x=clamp((t-a)/(b-a));return x*x*(3-2*x)};
const mix=(a,b,t)=>a+(b-a)*t;
const canvas=()=>{const c=document.createElement('canvas');c.width=frame.width;c.height=frame.height;return c};
function fit(ctx,img,x,y,w,h,cover=false){
 const s=(cover?Math.max:Math.min)(w/img.width,h/img.height);
 ctx.drawImage(img,x+(w-img.width*s)/2,y+(h-img.height*s)/2,img.width*s,img.height*s);
}
function makeDevice(order){
 const c=canvas(),ctx=c.getContext('2d');
 const tex=new THREE.CanvasTexture(c);tex.colorSpace=THREE.SRGBColorSpace;
 const mat=new THREE.MeshBasicMaterial({map:tex,transparent:true,depthWrite:false,toneMapped:false});
 const mesh=new THREE.Mesh(new THREE.PlaneGeometry(frame.width/frame.height,1),mat);mesh.renderOrder=order;scene.add(mesh);
 return {mesh,ctx,tex};
}
function devicePaint(d,img){
 const {ctx,tex}=d;const [x,y,right,bottom]=meta.aperture;
 ctx.globalCompositeOperation='source-over';ctx.clearRect(0,0,frame.width,frame.height);
 ctx.fillStyle='#111410';ctx.fillRect(x,y,right-x,bottom-y);
 fit(ctx,img,x,y,right-x,bottom-y);
 ctx.globalCompositeOperation='destination-in';ctx.drawImage(mask,0,0);
 ctx.globalCompositeOperation='source-over';ctx.drawImage(frame,0,0);tex.needsUpdate=true;
}
const hero=makeDevice(3),support=makeDevice(2);
devicePaint(hero,entry);
function shadow(order){
 const c=document.createElement('canvas');c.width=512;c.height=128;const g=c.getContext('2d');
 const radial=g.createRadialGradient(256,64,0,256,64,250);
 radial.addColorStop(0,'rgba(46,38,30,0.52)');radial.addColorStop(.4,'rgba(46,38,30,0.24)');radial.addColorStop(1,'rgba(46,38,30,0)');
 g.save();g.translate(0,32);g.scale(1,.5);g.fillStyle=radial;g.fillRect(0,-64,512,256);g.restore();
 const tex=new THREE.CanvasTexture(c);tex.colorSpace=THREE.SRGBColorSpace;
 const mat=new THREE.MeshBasicMaterial({map:tex,transparent:true,depthWrite:false,toneMapped:false});
 const m=new THREE.Mesh(new THREE.PlaneGeometry(1,1),mat);m.renderOrder=order;scene.add(m);return m;
}
const s1=shadow(0),s2=shadow(1);
const stage=document.querySelector('#stage'),footage=document.querySelector('#footage'),fc=footage.getContext('2d');
const title=document.querySelector('#heading'),span=title.querySelector('span'),kicker=document.querySelector('#kicker'),url=document.querySelector('#url'),finish=document.querySelector('#finish');
const seq=async(name,n)=>load('/frames/'+name+'/'+String(Math.max(0,Math.min(meta.counts[name]-1,Math.floor(n)))).padStart(4,'0')+'.jpg');
const place=(d,x,y,h,ry,rz,opacity)=>{d.mesh.position.set(x,y,0);d.mesh.scale.set(h,h,1);d.mesh.rotation.set(0,ry,rz);d.mesh.material.opacity=opacity;d.mesh.visible=opacity>.001};
const shadowPlace=(s,x,y,w,h,a)=>{s.position.set(x,y,0);s.scale.set(w,h,1);s.material.opacity=a;};
window.drawFrame=async index=>{
 const t=index/30;
 const he=ease(.2,1.9,t),su=ease(1.05,2.55,t),push=ease(4.1,5.55,t),cross=ease(4.7,5.7,t);
 const heading=ease(.05,1.2,t)*(1-ease(4,4.9,t));
 span.style.transform='translateY('+((1-ease(.12,1.35,t))*110)+'%)';
 title.style.opacity=heading;kicker.style.opacity=heading;url.style.opacity=heading;
 document.querySelector('#window').style.transform='translateX('+mix(-26,32,ease(0,6,t))+'px)';
 if(t<5.75){
   const play=await seq('screen',(t-1.05)*30);
   devicePaint(support,play);
   place(hero,mix(-345,-194,he)-push*340,mix(-265,-170,he),mix(1000,1115,he),mix(.26,.12,he),mix(-.2,-.12,he),he*(1-push));
   const h=mix(mix(845,990,su),2160,push);
   place(support,mix(mix(350,236,su),0,push),mix(mix(-175,-42,su),0,push),h,mix(-.22,0,push),mix(.075,0,push),su);
   shadowPlace(s1,-170,-742,530,105,he*(1-push));shadowPlace(s2,230,-552,415,84,su*(1-push));
   renderer.render(scene,camera);
 }
 stage.style.opacity=1-cross;
 footage.style.opacity=cross;
 if(t>=4.7){
   const b=ease(6.45,7.25,t);
   fc.globalAlpha=1;fc.fillStyle='#101510';fc.fillRect(0,0,W,H);
   if(b<1){const a=await seq('a',(t-4.7)*30);fit(fc,a,0,0,W,H,true);}
   if(b>0){const second=await seq('b',(t-6.45)*30);fc.globalAlpha=b;fit(fc,second,0,0,W,H,true);fc.globalAlpha=1;}
 }
 finish.style.opacity=ease(8.12,8.85,t);
};
await window.drawFrame(0);
window.motionReady=true;
