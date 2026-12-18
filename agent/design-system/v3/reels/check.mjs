import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
const read=p=>JSON.parse(readFileSync(new URL(p,import.meta.url),'utf8'))
const items=read('index.json')
assert.equal(new Set(items.map(i=>i.id)).size,12)
assert.equal(items.length,12)
for(const i of items){
const t=read(i.file)
assert(t.id===i.id && t.advisory_only===true && t.mode===i.mode)
assert([37,50,62].includes(t.text_position_hint))
for(const b of t.beats)assert(b.cue && b.query)
for(const k of ['join','look','alt','test','title_hint','arc'])assert(t[k])
for(const seq of [t.beats.map(b=>b.seconds_hint),t.compact_seconds_hint]){
const n=seq.reduce((a,b)=>a+b,0)
assert(n>=8&&n<=12&&seq.every(x=>x>0)&&seq.length>=2&&seq.length<=8)
}}
console.log('12 cards, 24 example timelines OK. Library data only, no media verdict.')
