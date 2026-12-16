export async function handleOwnerControl(raw,update,db,reply,response) {
 const stop=/^(?:\/stop(?:@\w+)?|стоп)$/iu.test(raw),resume=/^(?:\/resume(?:@\w+)?|возобнови)$/iu.test(raw);
 if(!stop&&!resume)return null;
 const date=update.message?.date,id=update.update_id;
 if(!Number.isSafeInteger(date)||date<=0||!Number.isSafeInteger(id))return response({ok:true});
 const o=await db.prepare("UPDATE agent_control SET paused=?,last_event_at=?,last_update_id=? WHERE id=1 AND (last_event_at<? OR (last_event_at=? AND last_update_id<?)) RETURNING paused").bind(stop?1:0,date,id,date,date,id).first();
 if(!o)return response({ok:true});
 return reply(stop?"Агент на паузе. Новые поручения не будут исполняться.":"Разрешение на обработку сохранено. Поручения выполняются при включенном часовом обработчике.");
}
