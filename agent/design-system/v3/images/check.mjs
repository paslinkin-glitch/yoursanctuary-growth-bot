import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const read=p=>JSON.parse(readFileSync(new URL(p,import.meta.url),'utf8'))
const list=read('index.json'),metrics=read('metrics.json'),photo=read('../tokens.json').photo
assert.equal(list.length,12)
assert.equal(new Set(list.map(x=>x.id)).size,12)
assert.equal(list.filter(x=>x.mode==='ad').length,3)
for(const item of list){
 const c=read(item.file),m=metrics.find(x=>x.id===c.id)
 assert(c.id===item.id&&c.mode===item.mode&&c.advisory_only===true)
 assert(c.title&&c.event&&c.frame&&c.vertical&&c.alternative&&c.repair&&c.queries.length===2)
 assert(['left','center','right','top','bottom'].includes(c.crop_anchor))
 assert(c.layout_hints.length===2&&c.layout_hints.every(x=>['upper_left','upper_right','upper_center','middle_left','center','lower_left','lower_right'].includes(x)))
 assert(Object.hasOwn(photo.grades,c.color_grade))
 if(c.mode==='ad')assert(c.subtitle&&c.brand_line==='Твое пространство')
 assert(m.lines.join(' ')===c.title&&m.sub.join(' ')===c.subtitle&&m.lines.length<=2&&m.sub.length<=2)
 assert(m.widths.every(w=>w<=Math.round(photo.width*1080)))
}
console.log('12 photo cards OK')
