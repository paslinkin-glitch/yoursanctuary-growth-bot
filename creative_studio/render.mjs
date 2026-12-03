import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { composeScore } from './score.mjs';

const [directory] = process.argv.slice(2);
if (!directory) throw new Error('Render directory required');
const out = resolve(directory);
const files = new Map([
  ['/', [join(import.meta.dirname, 'frame.html'), 'text/html']],
  ['/motion.mjs', [join(import.meta.dirname, 'motion.mjs'), 'text/javascript']],
  ['/three/three.module.js', [join(import.meta.dirname, 'node_modules/three/build/three.module.js'), 'text/javascript']],
  ['/three/three.core.js', [join(import.meta.dirname, 'node_modules/three/build/three.core.js'), 'text/javascript']],
  ['/logo.png', [join(out, 'logo.png'), 'image/png']],
  ['/plate.jpg', [join(out, 'plate.jpg'), 'image/jpeg']],
  ['/direction.json', [join(out, 'direction.json'), 'application/json']],
  ['/serif.ttf', [resolve('assets/fonts/CormorantGaramond-Regular.ttf'), 'font/ttf']],
  ['/sans.ttf', [resolve('assets/fonts/Manrope.ttf'), 'font/ttf']],
]);

const assets = new Map(await Promise.all(Array.from(files, async ([url, [path, type]]) =>
  [url, { data: await readFile(path), type }])));
const server = createServer((request, response) => {
  const asset = assets.get(request.url);
  if (!asset) return response.writeHead(404).end();
  response.writeHead(200, { 'Content-Type': asset.type }).end(asset.data);
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
let browser;
let encoder;
let encoded;
try {
  const wav = join(out, 'score.wav');
  await composeScore(wav);
  browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--use-angle=swiftshader'],
  });
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  page.on('pageerror', error => console.error('Browser render error:', error.message));
  page.on('console', message => { if (message.type() === 'error') console.error(message.text()); });
  await page.goto('http://127.0.0.1:' + server.address().port);
  await page.waitForFunction(() => typeof window.drawFrame === 'function', { timeout: 15000 });
  encoder = spawn('ffmpeg', [
    '-hide_banner', '-loglevel', 'error', '-y', '-f', 'image2pipe', '-framerate', '30',
    '-c:v', 'mjpeg', '-i', 'pipe:0', '-i', wav, '-map', '0:v:0', '-map', '1:a:0',
    '-t', '10', '-vf', 'scale=in_range=pc:out_range=tv,format=yuv420p', '-color_range', 'tv', '-c:v', 'libx264', '-preset', 'fast', '-crf', '21', '-maxrate', '9M', '-bufsize', '18M', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '192k', '-af', 'loudnorm=I=-17:TP=-1.5:LRA=8', '-ar', '48000',
    '-movflags', '+faststart', join(out, 'LIGHT.mp4'),
  ], { stdio: ['pipe', 'ignore', 'inherit'] });
  encoded = once(encoder, 'close');
  encoder.stdin.on('error', error => console.error('Encoder input:', error.code));
  for (let frame = 0; frame < 300; frame++) {
    const jpeg = await page.evaluate(frame => window.drawFrame(frame), frame);
    if (encoder.exitCode !== null || encoder.stdin.destroyed) throw new Error('FFmpeg stopped before 300 frames');
    if (!encoder.stdin.write(Buffer.from(jpeg, 'base64'))) {
      await Promise.race([once(encoder.stdin, 'drain'), encoded.then(() => {
        throw new Error('FFmpeg stopped while receiving frames');
      })]);
    }
    if (frame % 60 === 59) console.log('Frames rendered:', frame + 1);
  }
  encoder.stdin.end();
  const [code] = await encoded;
  if (code !== 0) throw new Error('FFmpeg encoding failed: ' + code);
} finally {
  if (encoder && encoder.exitCode === null) encoder.kill();
  await browser?.close();
  server.close();
}
