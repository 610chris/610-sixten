/**
 * 推移リール（RaceVideo）を書き出す。入力 JSON は無く、src/race-data-v2.json・race-meta.json・race-photos.json を
 * Composition が静的 import する（journal_auto/race_reel.py が先に書く）。
 *   npx tsx scripts/render_race.ts [out.mp4]   既定 out/race-pts.mp4
 * 画質はデモ（案件 20261206_610リール参考分析 v7A）と同じ h264 crf18・音声 aac。
 */
import path from "node:path";
import fs from "node:fs";
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";

const ROOT = path.resolve(__dirname, "..");
/** 点検用: RACE_LAYER=photo（写真の層だけ）／text（文字・棒だけ）。本番の流れ（race_reel.py）は設定しない */
const PROPS: Record<string, string> = process.env.RACE_LAYER ? { layer: process.env.RACE_LAYER } : {};

const main = async () => {
  const outPath = path.resolve(process.argv[2] ?? path.join(ROOT, "out", "race-pts.mp4"));
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  const t0 = Date.now();
  const serveUrl = await bundle({ entryPoint: path.join(ROOT, "src", "index.ts"), onProgress: () => undefined });
  const composition = await selectComposition({ serveUrl, id: "RaceVideo", inputProps: PROPS });
  let last = -1;
  await renderMedia({
    composition,
    serveUrl,
    codec: "h264",
    crf: 18,
    audioCodec: "aac",
    outputLocation: outPath,
    inputProps: PROPS,
    imageFormat: "jpeg",
    concurrency: Number(process.env.RACE_CONCURRENCY || 4),
    overwrite: true,
    onProgress: ({ progress }) => {
      const pct = Math.floor(progress * 100);
      if (pct >= last + 10) {
        last = pct;
        process.stdout.write(`  RaceVideo ${pct}%\r`);
      }
    },
  });
  console.log(`書き出し ${path.relative(process.cwd(), outPath)}（${composition.durationInFrames}フレーム・${((Date.now() - t0) / 1000).toFixed(0)}秒）`);
};

main().catch((err: unknown) => {
  console.error(err instanceof Error ? err.message : err);
  process.exit(1);
});
