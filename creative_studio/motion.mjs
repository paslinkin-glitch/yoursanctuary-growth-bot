import * as THREE from '/three/three.module.js';

const width = 1080;
const height = 1920;
const canvas = document.querySelector('#frame');
const ctx = canvas.getContext('2d', { alpha: false });
const renderer = new THREE.WebGLRenderer({ antialias: false, preserveDrawingBuffer: true });
renderer.setSize(width, height, false);
renderer.debug.onShaderError = (gl, program, vertex, fragment) => {
  throw new Error(gl.getShaderInfoLog(vertex) || gl.getShaderInfoLog(fragment) || gl.getProgramInfoLog(program));
};

const loader = new THREE.TextureLoader();
const [plate, logo, direction] = await Promise.all([
  loader.loadAsync('/plate.jpg'),
  loader.loadAsync('/logo.png'),
  fetch('/direction.json').then(response => response.json()),
  document.fonts.load('205px Cormorant'),
  document.fonts.load('33px Manrope'),
]);
const imageAspect = plate.image.width / plate.image.height;
const frameAspect = width / height;
const cover = new THREE.Vector2(Math.min(1, frameAspect / imageAspect), Math.min(1, imageAspect / frameAspect));
const scene = new THREE.Scene();
const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 2);
camera.position.z = 1;
const shader = new THREE.ShaderMaterial({
  uniforms: {
    plate: { value: plate },
    cover: { value: cover },
    focal: { value: new THREE.Vector2(direction.light_x, 1 - direction.light_y) },
    time: { value: 0 },
    water: { value: direction.id === "waterline" ? 1 : 0 },
  },
  vertexShader: `
    varying vec2 uvFrame;
    void main() {
      uvFrame = uv;
      gl_Position = vec4(position.xy, 0., 1.);
    }
  `,
  fragmentShader: `
    uniform sampler2D plate;
    uniform vec2 cover, focal;
    uniform float time, water;
    varying vec2 uvFrame;

    float sourceLuma(vec3 c) { return dot(c, vec3(.2126, .7152, .0722)); }
    float random(vec2 p) { return fract(sin(dot(p, vec2(127.1,311.7))) * 43758.5453); }

    void main() {
      vec2 uv = uvFrame;
      float opening = smoothstep(0., 2.8, time);
      float closeup = 1. - smoothstep(.85, 2.2, time);
      float detail = smoothstep(4.1, 5.4, time) * (1. - smoothstep(6.65, 7.65, time));
      float pass = smoothstep(.05, .85, time);
      vec2 target = focal - .5;
      vec2 drift = vec2(.022, -.018) + .035 * target;
      // A close detail opens into the entire scene; a second move approaches the reflection.
      float zoom = 1.08 + .06 * opening + .67 * closeup + .34 * detail;
      vec2 center = mix(vec2(.5,.5),vec2(.57,.59),closeup);
      center = mix(center,vec2(.54,.42),detail);
      vec2 base = center + (uv - .5) * cover / zoom + cover * drift * opening;
      // Local surface movement, not a global photograph wobble.
      float reflection = water * smoothstep(.24,.32,base.y) * (1. - smoothstep(.56,.62,base.y));
      vec2 ripple = vec2(sin(base.y*160. - time*3.2)*.007 + sin(base.y*59. + time*1.8)*.003, sin(base.x*22. + time*1.4)*.002);
      vec3 far = texture2D(plate, base + reflection * ripple * cover).rgb;
      vec3 near = texture2D(plate, base + cover * vec2(.018, -.009) * opening).rgb;
      float edge = max(smoothstep(.12,.47,abs(uv.x-.5)), 1. - smoothstep(.02,.3,uv.y));
      float shadowMask = (1. - smoothstep(.12, .31, sourceLuma(near))) * edge;
      vec3 color = mix(far, near, shadowMask * .85);
      vec2 p = uv - focal;
      float axis = p.x + p.y * .46 - .06 * sin(time * .24);
      float cone = exp(-abs(axis) * 7.) * exp(-length(p * vec2(.85, .44)) * 3.);
      float ray = (exp(-abs(axis-.028)*52.) + .48*exp(-abs(axis+.073)*34.)) * .35;
      float haze = .72 + .28 * sin(19.*uv.y + 8.*uv.x - time*.65) * sin(7.*uv.y + time*.3);
      // A motivated shaft of light crosses the scene in the first second.
      float sweep = exp(-abs(axis - mix(-.28,.045,pass))*11.) * exp(-length(p*vec2(.7,.36))*2.);
      color += vec3(.30,.22,.115) * (cone * haze + cone * ray) * (.45 + .55 * opening);
      color += vec3(.16,.105,.045) * sweep * (1.-smoothstep(.85,2.6,time));
      float mist = sin(uv.x*8. + uv.y*21. - time*.8) * sin(uv.x*17. - uv.y*8. + time*.4);
      color += vec3(.034,.039,.032) * (.5+.5*mist) * cone * (1.-shadowMask);
      color = mix(color * vec3(.87,.93,.98), color * vec3(1.04,1.02,.94), opening);
      float vignette = smoothstep(.16,.71,length((uv-.5)*vec2(.91,1.03)));
      color *= (1. - .49*vignette) * (.82 + .18*smoothstep(0., 1.7, time));
      float lower = 1. - smoothstep(.05, .65, uv.y);
      color *= 1. - .48 * lower;
      color = mix(color, vec3(.044,.063,.054), .57 * smoothstep(7.5,9.8,time));
      color += (random(gl_FragCoord.xy) - .5) * .014;
      gl_FragColor = vec4(color, 1.);
    }
  `,
});
scene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), shader));

const ease = (start, end, t) => {
  const p = Math.max(0, Math.min(1, (t - start) / (end - start)));
  return p * p * (3 - 2 * p);
};
const dust = Array.from({ length: 32 }, (_, i) => {
  const fract = number => number - Math.floor(number);
  return [fract(i * .618), fract(i * .754 + .211), .6 + fract(i * .447) * 2.2];
});

function trackedText(value, x, y, spacing) {
  let position = x;
  for (const glyph of value) {
    ctx.fillText(glyph, position, y);
    position += ctx.measureText(glyph).width + spacing;
  }
}

window.drawFrame = frame => {
  const t = frame / 30;
  shader.uniforms.time.value = t;
  renderer.render(scene, camera);
  ctx.drawImage(renderer.domElement, 0, 0);

  ctx.fillStyle = '#f3d69d';
  for (const [x, y, r] of dust) {
    const at = (y + 1 - .014 * t) % 1;
    const across = x + .022 * Math.sin(y * 17 + t * .43);
    const distance = Math.abs(across - direction.light_x + (1 - at - direction.light_y) * .42);
    ctx.globalAlpha = .38 * (1 - ease(.04, .23, distance)) * ease(.2, 3.1, t) * (1 - ease(7, 9, t));
    ctx.beginPath();
    ctx.ellipse(across * width, at * height, r, r * .76, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;

  const appear = ease(1.0, 2.55, t);
  const leave = ease(4.0, 5.2, t);
  if (appear > 0 && leave < 1) {
    const left = 114;
    const top = 975;
    const reveal = 800 * appear;
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(left - 30, top);
    ctx.lineTo(left - 30 + reveal, top);
    ctx.lineTo(left + 70 + reveal, top + 285);
    ctx.lineTo(left - 30, top + 285);
    ctx.closePath();
    ctx.clip();
    // An editorial wipe closes the title as the camera approaches its reflection.
    ctx.beginPath();
    ctx.rect(left - 30 + 850 * leave, top, 900, 300);
    ctx.clip();
    ctx.globalAlpha = 1;
    ctx.fillStyle = '#f8efdb';
    ctx.shadowColor = '#08110d';
    ctx.shadowBlur = 25;
    ctx.font = '205px Cormorant';
    const title = 'СВЕТ';
    let x = left;
    for (const [index, glyph] of Array.from(title).entries()) {
      const settle = 1 - ease(1.0 + index * .16, 2.55, t);
      ctx.fillText(glyph, x, 1230 + settle * 60 - leave * 34);
      x += ctx.measureText(glyph).width + 7;
    }
    ctx.restore();

    ctx.globalAlpha = 1;
  }

  const signature = ease(7.7, 8.65, t);
  if (signature > 0) {
    const scale = Math.min(94 / logo.image.width, 84 / logo.image.height);
    const logoWidth = logo.image.width * scale;
    const logoHeight = logo.image.height * scale;
    ctx.font = "43px Manrope";
    const labelWidth = ctx.measureText("YOURSANCTUARY").width + 3.2 * 13;
    const x = (width - (logoWidth + 25 + labelWidth)) / 2;
    const y = 1230 + 20 * (1 - signature);
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 1150, width, 60 + 110 * signature);
    ctx.clip();
    ctx.globalAlpha = signature;
    ctx.fillStyle = '#f8efdb';
    ctx.drawImage(logo.image, x, y - 39, logoWidth, logoHeight);
    ctx.font = '43px Manrope';
    trackedText('YOURSANCTUARY', x + logoWidth + 25, y + 3, 3.2);
    ctx.restore();
  }
  return canvas.toDataURL('image/jpeg', .94).split(',')[1];
};
