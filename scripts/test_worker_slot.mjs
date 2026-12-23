import assert from "node:assert/strict";import worker,{slotGames,validUploadSlot,queueStatus} from "../worker.mjs";
const slot=Date.parse("2026-12-22T12:00:00Z")/1000;
assert.equal(validUploadSlot(slot,slot-3600),true);assert.equal(validUploadSlot(slot,slot),false);
assert.deepEqual(slotGames(slot*1000),["overwatch"]);
for(const [date,on] of [["2026-12-16",true],["2026-12-23",false],["2026-12-30",true],["2027-01-06",false],["2027-01-13",true]]){
 assert.equal(slotGames(Date.parse(date+"T12:00:00Z")).includes("pubg"),on);
}
assert.equal(queueStatus({status:"pending",scheduled_at:slot-86400},slot),"stale_conflict");
assert.equal(queueStatus({status:"sent",scheduled_at:slot-86400},slot),"sent");
assert.equal(queueStatus({status:"pending",scheduled_at:slot},slot),"already_queued");
assert.equal(queueStatus({status:"uncertain",scheduled_at:slot},slot),"stale_conflict");
let hit=0;const env={SCHEDULED_DELIVERY_ENABLED:"true",COUPON_DELIVERY_ENABLED:"true",DB:{prepare(){hit++;throw Error("unexpected DB")}}};
await worker.scheduled({cron:"*/5 * * * *",scheduledTime:slot*1000},env);assert.equal(hit,0);
await worker.scheduled({cron:"0 12 * * *",scheduledTime:slot*1000},env);assert.equal(hit,0);
console.log("worker slot tests passed");
