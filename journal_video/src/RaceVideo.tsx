import React from "react";
import { AbsoluteFill, Audio, Easing, Img, interpolate, Sequence, staticFile, useCurrentFrame } from "remotion";
import { Bgm } from "./components/Bgm";
import { Label } from "./components/Label";
import { Overlay } from "./components/Overlay";
import { Scrim } from "./components/Scrim";
import { DIM, FONT_FAMILY } from "./theme";
import { TEAM_COLORS } from "./team-colors";

/** v5: 暗転を軽く（v4 は DIM.ranking 0.55→0.65） */
const DIM_V5 = { from: 0.35, to: 0.42 };
/** v5: スクリムを見出し帯（上〜y≒520）と出典帯（下〜y≒1340）だけに絞る */
const SCRIM_V5 = {
  top: "linear-gradient(to bottom, rgba(0,0,0,0.55) 0%, rgba(0,0,0,0.35) 14%, rgba(0,0,0,0) 27%)",
  bottom: "linear-gradient(to top, rgba(0,0,0,0.6) 0%, rgba(0,0,0,0.45) 18%, rgba(0,0,0,0) 30%)",
};
/** v6: 棒に少しだけ影（カードを外したので写真の上で棒を浮かせる） */
const BAR_SHADOW_V6 = "0 4px 14px rgba(0,0,0,0.55)"; // v6b: 縮小でも見えるよう一段強く（v6 は 0 3px 10px 0.4）
/** v6b: 後ろの行を薄くする範囲を広げる（v6 は hide 30 / show 60px。60〜78px でも前の棒と名前が重なって薄く残った） */
const BACKFADE_V6B = { hide: 56, show: 84, floor: 0.5 }; // v6c: 消さずに下限0.5で薄く残す（v6b は下限0）
/** v6: カードが無くなった分、行の文字（順位・名前・略称・数字）の影だけ少し強める（v5 は表全体に 0 2px 10px 0.75 のみ） */
const ROW_TEXT_SHADOW_V6 = "0 1px 3px rgba(0,0,0,0.6), 0 2px 10px rgba(0,0,0,0.8)";
import { DATES, FRAMES, PHOTO_CUTS, PLAYERS, SIM } from "./race-sim";
// 毎朝 journal_auto/race_data.py（日付・シーズン）と race_photos.py（背景写真）が上書きする
import raceMeta from "./race-meta.json";
import racePhotos from "./race-photos.json";

/**
 * 推移型（得点ランキングのバーチャートレース）v2。
 * 仕様: 案件 out/5_動きとデザイン仕様.md（D章）。動きの計算は race-sim.ts。
 * 0〜0.5秒 冒頭 / 0.5〜25秒 日付を線形に進める / 25〜28秒 最終順位 / 28〜30秒 締め
 */

export const RACE = {
  durationSec: 30,
  rows: 10,
  tableTop: 590,
  rowPitch: 86,
  cardX: 139,
  cardW: 876,
  cardH: 78,
  /** 表のクリップ枠の下端と、その上のなじませ幅 */
  clipBottom: 1456,
  clipFade: 14,
  barH: 26,
  /** 1位の棒＋数字の右端が x≈1000 に来る幅（順位数字の左端 x≈68 と左右の余白をそろえる。v2c は 620） */
  barMaxW: 830,
} as const;

const W = "#FFFFFF";
const SUB = "rgba(255,255,255,0.7)";

/** 写真ごとの置き方（fx,fy は頭の中心の画像内比率・w は画面上の幅px）。race_photos.py が写真ライブラリから選んで書く */
type Photo = { src: string; w: number; ar: number; fx: number; fy: number; credit: string; ax?: number; ay?: number; mode?: string };
const PHOTOS = racePhotos as unknown as Record<string, Photo>;
/** v4: 写真は既存610リールと同じカラー・画面全面。頭を右上の文字の無い所（実測 x≈845〜1048・y≈215〜440、ズーム込み）に置く。
 *  工程26: 頭を置く位置は写真ごと（race_photos.py が文字と重ならない候補から選び ax,ay に書く）。無い時だけこの既定位置。
 *  顔が大きすぎる写真は race_photos.py が「小さめの写真＋同じ写真の拡大ぼかし（暗め）」を1枚に合成して渡す（mode=fit・w=1080） */
const FACE_AT = { x: 925, y: 335 };
const PHOTO_SCALE = 1;
/** 写真が無い選手の切替は飛ばす（直前の写真を出したまま） */
const CUTS = PHOTO_CUTS.filter((c) => c.pid && PHOTOS[PLAYERS[c.pid].en]);
/** 実際に出る写真のクレジットだけ並べる */
const PHOTO_CREDITS = [...new Set(CUTS.map((c) => PHOTOS[PLAYERS[c.pid!].en].credit).filter(Boolean))].join("／");
const META = raceMeta as unknown as { season: string; opening: string; display_start: string };

/** A版の効果音: 行き先の段が上へ変わるフレーム（デモ dump_swaps_v7.ts と同じ数え方）を
 *  6f以内は1回にまとめ・10f以上あけて「ポッ」（race_tick.wav・ピーク -12dBFS で書き出し済み）を鳴らす */
const TICK_FRAMES: number[] = (() => {
  const pids = Object.keys(PLAYERS);
  const slotOf = (f: number) => {
    const m: Record<string, number> = {};
    for (const pid of pids) m[pid] = SIM.outSlot;
    for (const r of FRAMES[f].rows) m[r.pid] = r.rank >= 0 && r.rank < SIM.rows ? r.rank : SIM.outSlot;
    return m;
  };
  const ups: number[] = [];
  let prev = slotOf(0);
  for (let f = 1; f < SIM.totalFrames; f++) {
    const cur = slotOf(f);
    if (pids.some((pid) => cur[pid] < prev[pid] && cur[pid] < SIM.rows)) ups.push(f);
    prev = cur;
  }
  const out: number[] = [];
  for (const f of ups) {
    if (out.length && f - out[out.length - 1] <= 6) continue;
    if (out.length && f - out[out.length - 1] < 10) continue;
    out.push(f);
  }
  return out;
})();
export const RACE_TICKS = TICK_FRAMES;
const TICK_FRAMES_LEN = 4; // Sequence の長さ（音は 110ms ≒ 3.3f）

const fmtDate = (iso: string) => {
  const [, m, d] = iso.split("-").map(Number);
  return `${m}/${d}`;
};

const easeOutCubic = Easing.out(Easing.cubic);
const easeInOut = Easing.inOut(Easing.cubic);
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

/** 冒頭の棒の伸び（1位から3フレームずつ遅らせて18フレームで伸びる） */
const START_SLOT: Record<string, number> = {};
for (const r of FRAMES[0].rows) START_SLOT[r.pid] = Math.min(RACE.rows - 1, Math.round(r.pos));
const growAt = (frame: number, slot: number) =>
  easeOutCubic(
    Math.min(1, Math.max(0, (frame - SIM.growStagger * slot) / SIM.growFrames)),
  );


const Background: React.FC<{ frame: number }> = ({ frame }) => {
  const zoom = 1 + 0.06 * (frame / (SIM.totalFrames - 1));
  // 各写真: 自分のフェード開始から24フレームで 0→1（上に重ねる）。次の写真が出きったら外す
  const layers = CUTS.map((c, i) => {
    const next = CUTS[i + 1];
    const fin = easeInOut(Math.min(1, Math.max(0, (frame - c.start) / SIM.photoFade)));
    const gone = next ? frame >= next.start + SIM.photoFade : false;
    return { c, op: gone ? 0 : fin };
  });
  return (
    <AbsoluteFill style={{ background: "linear-gradient(to bottom, #0b0b0c 0%, #141414 100%)" }}>
      {layers.map(({ c, op }) => {
        if (!c.pid || op <= 0.001) return null;
        const p = PHOTOS[PLAYERS[c.pid].en];
        if (!p) return null;
        const pw = p.w * PHOTO_SCALE;
        const h = pw * p.ar;
        return (
          <Img
            key={`${c.pid}-${c.start}`}
            src={staticFile(p.src)}
            style={{
              position: "absolute",
              width: pw,
              height: h,
              left: (p.ax ?? FACE_AT.x) - p.fx * pw,
              top: (p.ay ?? FACE_AT.y) - p.fy * h,
              opacity: op,
              transform: `scale(${zoom.toFixed(5)})`,
              transformOrigin: `${p.fx * 100}% ${p.fy * 100}%`,
            }}
          />
        );
      })}
      {/* v5（クリス「全体的に暗すぎる」）: 黒の暗転 0.55→0.65 を 0.35→0.42 に。スクリムは見出し帯と出典帯だけに絞った局所版（棒の行は各カード 0.92 の黒で守る） */}
      <Overlay range={DIM_V5} />
      <AbsoluteFill style={{ backgroundImage: SCRIM_V5.top }} />
      <AbsoluteFill style={{ backgroundImage: SCRIM_V5.bottom }} />
    </AbsoluteFill>
  );
};

/** layer: 点検用の書き出しだけで使う（"photo"=写真の層だけ／"text"=写真なしで文字・棒だけ）。本番は既定の "all" */
export const RaceVideo: React.FC<{ layer?: string }> = ({ layer = "all" }) => {
  const frame = useCurrentFrame();
  const fr = FRAMES[Math.min(frame, FRAMES.length - 1)];
  const date = DATES[fr.dateIdx];
  const progress = fr.u / (DATES.length - 1);

  // 締め: 840f から暗転 0→0.6・見出し/日付/期間バーは 1→0.25、順位数字とカード列は 1→0（12f。問いかけ文が出る 853f より前に消えきる）
  const outro = easeInOut(Math.min(1, Math.max(0, (frame - SIM.holdEnd) / 12)));
  const chartOp = 1 - 0.75 * outro;
  const tableOp = (1 - outro) / (1 - 0.75 * outro); // 親の chartOp と掛けて 1 - outro（853fで0）になる
  const q = easeOutCubic(Math.min(1, Math.max(0, (frame - 853) / 12)));
  // ロゴ: 28.6秒(858f)から12fでフェード＋14px上がる
  const logoIn = easeOutCubic(Math.min(1, Math.max(0, (frame - 858) / 12)));

  const rows = [...fr.rows]
    .filter((r) => r.pos < RACE.rows + 0.2)
    .sort((a, b) => a.z - b.z); // 値の大きい方を後に描く＝前面（圏外へ落ちる行は一番後ろ）

  /** v6: カードが無いと入れ替わり中に後ろの行の文字が透けて重なる（文字化けに見える）。
   *  v5 でカードが後ろの行を隠していたのと同じく、前面の行と縦に近づいた後ろの行だけ薄くする。
   *  v6b: 縦のずれ |d| が show 以上=そのまま、hide 以下=0、その間は直線（v6 は 30/60px）。動き（位置・時間）は変えない。 */
  const backFade = (r: (typeof rows)[number]) => {
    let m = 1;
    for (const o of rows) {
      if (o === r || o.z <= r.z || o.op < 0.5) continue;
      const d = Math.abs((o.pos - r.pos) * RACE.rowPitch);
      m = Math.min(m, BACKFADE_V6B.floor + (1 - BACKFADE_V6B.floor) * Math.max(0, Math.min(1, (d - BACKFADE_V6B.hide) / (BACKFADE_V6B.show - BACKFADE_V6B.hide))));
    }
    return m;
  };

  return (
    <AbsoluteFill style={{ backgroundColor: "#0b0b0c", fontFamily: FONT_FAMILY.sans, color: W }}>
      {layer === "text" ? null : <Background frame={frame} />}
      {layer === "photo" ? null : <>
      <Label text="RANKING" />

      <div style={{ opacity: chartOp, textShadow: "0 2px 10px rgba(0,0,0,0.75)" }}>
        {/* 見出し（中央揃え・顔 x≧845 にかからない） */}
        <div style={{ position: "absolute", left: 0, right: 0, top: 236, textAlign: "center", textShadow: "0 2px 12px rgba(0,0,0,0.6)" }}>
          <div style={{ fontSize: 56, fontWeight: 900, lineHeight: 1.1 }}>得点ランキング推移</div>
          <div style={{ marginTop: 14, fontSize: 28, fontWeight: 500, opacity: 0.85 }}>
            {META.season} NBA・1試合平均得点 TOP10
          </div>
        </div>

        {/* 日付（白・Playfair・tabular） */}
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            top: 360,
            height: 120,
            display: "flex",
            justifyContent: "center",
            alignItems: "flex-end",
            textShadow: "0 2px 12px rgba(0,0,0,0.6)",
            gap: 14,
          }}
        >
          <span
            style={{
              fontFamily: FONT_FAMILY.serif,
              fontSize: 112,
              fontWeight: 800,
              lineHeight: 1,
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {fmtDate(date)}
          </span>
          <span style={{ fontSize: 26, fontWeight: 700, color: SUB, paddingBottom: 10 }}>現地</span>
        </div>

        {/* 期間バー（開幕〜12/5 の進行） */}
        <div style={{ position: "absolute", left: 65, top: 500, width: 950, height: 1, background: "rgba(255,255,255,0.25)" }} />
        <div style={{ position: "absolute", left: 65, top: 499.5, width: 950 * progress, height: 2, background: W }} />
        <div style={{ position: "absolute", left: 65 + 950 * progress - 5, top: 495.5, width: 10, height: 10, background: W }} />
        {[
          { t: fmtDate(DATES[0]), left: 65, align: "left" as const },
          { t: fmtDate(DATES[DATES.length - 1]), left: 65 + 950 - 200, align: "right" as const },
        ].map((c) => (
          <div
            key={c.t}
            style={{
              position: "absolute",
              top: 512,
              left: c.left,
              width: 200,
              textAlign: c.align,
              fontFamily: FONT_FAMILY.serif,
              fontSize: 22,
              color: SUB,
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {c.t}
          </div>
        ))}

        {/* 順位の数字（固定・行の下端そろえ） */}
        {Array.from({ length: RACE.rows }).map((_, i) => (
          <div
            key={`rank-${i}`}
            style={{
              position: "absolute",
              left: 65,
              top: RACE.tableTop + i * RACE.rowPitch,
              width: 54,
              height: RACE.cardH,
              display: "flex",
              alignItems: "flex-end",
              fontFamily: FONT_FAMILY.serif,
              fontSize: 44,
              fontWeight: 700,
              lineHeight: 1,
              opacity: tableOp,
              textShadow: ROW_TEXT_SHADOW_V6,
            }}
          >
            {i + 1}
          </div>
        ))}

        {/* 表（クリップ枠。圏外は下からスライド。下端14pxだけマスクでなじませる） */}
        <div
          style={{
            position: "absolute",
            left: 0,
            top: RACE.tableTop,
            width: 1080,
            height: RACE.clipBottom - RACE.tableTop,
            overflow: "hidden",
            opacity: tableOp,
            maskImage: `linear-gradient(to bottom, #000 0px, #000 ${RACE.clipBottom - RACE.tableTop - RACE.clipFade}px, transparent ${RACE.clipBottom - RACE.tableTop}px)`,
            WebkitMaskImage: `linear-gradient(to bottom, #000 0px, #000 ${RACE.clipBottom - RACE.tableTop - RACE.clipFade}px, transparent ${RACE.clipBottom - RACE.tableTop}px)`,
          }}
        >
          {rows.map((r) => {
            const p = PLAYERS[r.pid];
            const startSlot = START_SLOT[r.pid] ?? RACE.rows - 1;
            const g = growAt(frame, startSlot);
            const v = r.value * g;
            const barW = (v / (fr.scale * SIM.scaleHeadroom)) * RACE.barMaxW;
            return (
              <div
                key={r.pid}
                style={{
                  position: "absolute",
                  left: RACE.cardX,
                  top: r.pos * RACE.rowPitch,
                  width: RACE.cardW,
                  height: RACE.cardH,
                  // v6: 行ごとの黒いカード（背景・影）は外した（クリス「バーの背景に1つ1つ黒いのいる？」）
                  zIndex: Math.round((r.z + 2000) * 100),
                  textShadow: ROW_TEXT_SHADOW_V6,
                  opacity: r.op * backFade(r),
                  boxSizing: "border-box",
                  paddingLeft: 18,
                  paddingTop: 7,
                }}
              >
                <div style={{ display: "flex", alignItems: "baseline", gap: 12, whiteSpace: "nowrap", lineHeight: 1.15 }}>
                  <span style={{ fontSize: 28, fontWeight: 700 }}>{p.ja ?? p.en}</span>
                  <span style={{ fontSize: 20, fontWeight: 700, letterSpacing: "0.08em", color: SUB }}>{p.team}</span>
                </div>
                <div style={{ position: "absolute", left: 18, bottom: 8, height: 34, display: "flex", alignItems: "center" }}>
                  <div style={{ width: barW, height: RACE.barH, backgroundColor: TEAM_COLORS[p.team]?.bar ?? W, boxShadow: BAR_SHADOW_V6 }} />
                  <span
                    style={{
                      marginLeft: 14,
                      fontSize: 34,
                      fontWeight: 800,
                      lineHeight: 1,
                      fontVariantNumeric: "tabular-nums",
                    }}
                  >
                    {v.toFixed(1)}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 締め: 暗転＋白い短い下線＋問いかけ1行＋ブランドタグ */}
      {frame >= SIM.holdEnd ? (
        <AbsoluteFill style={{ backgroundColor: `rgba(0,0,0,${(0.6 * outro).toFixed(3)})` }}>
          <div
            style={{
              position: "absolute",
              left: 65,
              right: 65,
              top: 960,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              opacity: q,
              transform: `translateY(${interpolate(q, [0, 1], [18, 0])}px)`,
            }}
          >
            <div style={{ width: 180, height: 6, background: W, marginBottom: 26 }} />
            <div style={{ fontSize: 68, fontWeight: 900, lineHeight: 1.3, textAlign: "center" }}>
              ドンチッチを止めるのは誰？
            </div>
          </div>
        </AbsoluteFill>
      ) : null}
      {frame >= SIM.holdEnd ? (
        <Img
          src={staticFile("assets/brand/610_solid_black.png")}
          style={{
            position: "absolute",
            top: 1240,
            height: 56,
            width: "auto",
            left: "50%",
            // 箱・帯の下敷きなし。黒の切り抜きを白単色にして暗い背景へ直接置く
            filter: "brightness(0) invert(1) drop-shadow(0 2px 8px rgba(0,0,0,0.5))",
            opacity: logoIn,
            transform: `translateX(-50%) translateY(${interpolate(logoIn, [0, 1], [14, 0])}px)`,
          }}
        />
      ) : null}

      {/* 出典・注記（4行・最下部・下端 y≒1572） */}
      <div
        style={{
          position: "absolute",
          left: 65,
          right: 65,
          bottom: 1920 - 1572,
          textAlign: "center",
          fontSize: 19,
          fontWeight: 500,
          lineHeight: 1.45,
          color: SUB,
          textShadow: "0 1px 6px rgba(0,0,0,0.8)",
        }}
      >
        <div>データ: ESPN（各試合のボックススコアを集計）開幕{fmtDate(META.opening)}からの累計・現地</div>
        <div>規定: 3試合以上かつチーム試合数の70%以上に出場した選手</div>
        <div>表示: 全チームが3試合を終えた{fmtDate(META.display_start)}から</div>
        {PHOTO_CREDITS ? <div>写真: {PHOTO_CREDITS}</div> : null}
      </div>

      </>}
      <Bgm src="audio/bgm_race.mp3" />
      {TICK_FRAMES.map((f) => (
        <Sequence key={`tick-${f}`} from={f} durationInFrames={TICK_FRAMES_LEN} layout="none">
          <Audio src={staticFile("audio/race_tick.wav")} />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
