/**
 * 推移リール: 今のデータ（src/race-data-v2.json）で「背景写真を切り替える1位の選手」と効果音の回数を JSON で出す。
 * race_photos.py が、この順に選手の写真を選ぶ。
 *   npx tsx scripts/race_cuts.ts <out.json>
 */
import * as fs from "fs";
import { FRAMES, PHOTO_CUTS, PLAYERS, SIM } from "../src/race-sim";

const out = process.argv[2];
if (!out) throw new Error("usage: race_cuts.ts <out.json>");
const cuts = PHOTO_CUTS.filter((c) => c.pid).map((c) => ({
  pid: c.pid!,
  en: PLAYERS[c.pid!].en,
  ja: PLAYERS[c.pid!].ja,
  team: PLAYERS[c.pid!].team,
  start: c.start,
}));
const leaderChanges: { f: number; to: string }[] = [];
for (let f = 1; f < SIM.totalFrames; f++)
  if (FRAMES[f].leader !== FRAMES[f - 1].leader) leaderChanges.push({ f, to: PLAYERS[FRAMES[f].leader].en });
fs.writeFileSync(out, JSON.stringify({ cuts, leaderChanges, final_leader: PLAYERS[FRAMES[SIM.totalFrames - 1].leader].en }, null, 1));
console.log(`cuts ${cuts.length}: ${cuts.map((c) => `${c.start}:${c.en}`).join(" / ")}`);
