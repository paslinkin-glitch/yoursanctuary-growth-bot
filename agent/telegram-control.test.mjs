import test from "node:test";
import assert from "node:assert/strict";
import {handleOwnerControl} from "./telegram-control.mjs";
const fixture=()=>{let state={paused:1,date:0,id:0};return {state,db:{prepare(sql){assert.match(sql,/UPDATE agent_control/);return {bind(p,date,id){return {async first(){if(date<state.date||date===state.date&&id<=state.id)return null;Object.assign(state,{paused:p,date,id});return {paused:p}}}}}}}}};
const call=(raw,date,id,db)=>handleOwnerControl(raw,{message:{date},update_id:id},db,text=>({text}),data=>data);
test("Telegram resume, stop and replay guard",async()=>{const {state,db}=fixture();assert.match((await call("/resume",100,10,db)).text,/Разрешение/);assert.equal(state.paused,0);assert.match((await call("Стоп",101,11,db)).text,/на паузе/);assert.equal(state.paused,1);assert.deepEqual(await call("/resume",100,10,db),{ok:true});assert.equal(state.paused,1);assert.equal(await call("создай изображение",102,12,db),null);});
test("invalid metadata cannot change pause",async()=>{const {state,db}=fixture();assert.deepEqual(await call("/resume",null,10,db),{ok:true});assert.equal(state.paused,1);});
