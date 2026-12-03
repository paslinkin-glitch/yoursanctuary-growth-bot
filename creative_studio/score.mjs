import { writeFile } from 'node:fs/promises';

const rate = 48000;
const samples = rate * 10;
const smooth = (from, to, time) => {
  const x = Math.max(0, Math.min(1, (time - from) / (to - from)));
  return x * x * (3 - 2 * x);
};

// An original score in D, with an opening fifth and upper notes that arrive with the light.
const voices = [
  [73.416, .00, 2.9, 7.8, .45, -.23],
  [110.000, .48, 4.1, 8.3, .32, .20],
  [146.832, 1.30, 4.8, 7.6, .16, -.50],
  [164.814, 2.24, 5.1, 7.4, .13, .60],
  [220.000, 4.05, 6.0, 7.5, .12, -.40],
  [277.183, 5.40, 7.8, 8.7, .09, .48],
];

export async function composeScore(path) {
  const wav = Buffer.alloc(44 + samples * 4);
  wav.write('RIFF', 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(2, 22);
  wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 4, 28);
  wav.writeUInt16LE(4, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36);
  wav.writeUInt32LE(samples * 4, 40);

  let seed = 9237;
  let wind = 0;
  for (let index = 0; index < samples; index++) {
    const time = index / rate;
    seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
    wind = wind * .992 + .008 * (seed / 2147483648 - 1);
    const breath = .17 * wind * smooth(0, 2.6, time);
    let left = breath;
    let right = breath;
    for (const [frequency, start, bloom, release, volume, pan] of voices) {
      const envelope = smooth(start, bloom, time) * (1 - smooth(release, 9.98, time));
      const phase = Math.PI * 2 * frequency * time;
      const drift = .5 * Math.sin(time * .53 + frequency);
      const note = volume * envelope * (Math.sin(phase + drift) +
        .23 * Math.sin(2.003 * phase) + .071 * Math.sin(3.006 * phase - drift));
      left += note * (1 - .48 * pan);
      right += note * (1 + .48 * pan);
    }
    const master = 13000 * smooth(0, 1.3, time) * (1 - smooth(8.6, 9.99, time));
    wav.writeInt16LE(Math.round(left * master), 44 + index * 4);
    wav.writeInt16LE(Math.round(right * master), 46 + index * 4);
  }
  await writeFile(path, wav);
}
