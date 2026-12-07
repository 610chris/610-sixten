/**
 * 推移型 v2 の動きの計算（React なし・全900フレームを読み込み時に一度だけ計算）。
 * 仕様: out/5_動きとデザイン仕様.md D-1〜D-5
 *  - 日付 index u はフレームに対して線形（止まらない）
 *  - 各選手の値は日次値を monotone cubic（Fritsch–Carlson）で補間
 *  - 順位は補間後の値で毎フレーム並べ直し（0.02点のヒステリシス）
 *  - 表示位置は順位（目標）への臨界減衰ばね（ω=11）
 *  - 棒のスケールは1位の値へ臨界減衰（ω=6）で追従
 */
import raceData from "./race-data-v2.json";

type P = { en: string; ja: string | null; team: string; v: number[]; q: number[] };
const DATA = raceData as unknown as { dates: string[]; players: Record<string, P> };

export const SIM = {
  fps: 30,
  totalFrames: 900,
  startHoldEnd: 15,
  raceEnd: 750,
  holdEnd: 840,
  rows: 10,
  /** 圏外の置き場（10=表のすぐ下。入る行と出る行が同じ1スロット分だけ動く） */
  outSlot: 10,
  /** 入れ替え1回の移動フレーム数（d3 方式: 固定時間で前の位置→新しい順位へ） */
  moveFrames: 10,
  /** 順位を並べ直す間隔（フレーム）。d3 のキーフレームと同じ考え方で、同じ時刻の入れ替えをまとめる */
  rankEvery: 10,
  /** 表の中（2スロット以上上）から圏外へ落ちる行だけ: 移動フレーム数（フェードアウトしながら・他の行の後ろを通る） */
  dropFrames: 20,
  scaleOmega: 6,
  hysteresis: 0.1,
  scaleHeadroom: 1.08,
  growFrames: 18,
  growStagger: 3,
  photoMinRun: 20,
  photoFade: 24,
} as const;

export const DATES = DATA.dates;
const NDAY = DATES.length;
const PIDS = Object.keys(DATA.players);
export const PLAYERS = DATA.players;

/** フレーム → 日付 index（連続値） */
export const uAt = (f: number) => {
  if (f <= SIM.startHoldEnd) return 0;
  if (f >= SIM.raceEnd) return NDAY - 1;
  return ((f - SIM.startHoldEnd) / (SIM.raceEnd - SIM.startHoldEnd)) * (NDAY - 1);
};

/** Fritsch–Carlson の接線 */
const fcTangents = (y: number[]) => {
  const n = y.length;
  const d = new Array(n - 1).fill(0).map((_, i) => y[i + 1] - y[i]);
  const m = new Array(n).fill(0);
  m[0] = d[0];
  m[n - 1] = d[n - 2];
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) {
      m[i] = 0;
      m[i + 1] = 0;
      continue;
    }
    const a = m[i] / d[i];
    const b = m[i + 1] / d[i];
    const s = a * a + b * b;
    if (s > 9) {
      const t = 3 / Math.sqrt(s);
      m[i] = t * a * d[i];
      m[i + 1] = t * b * d[i];
    }
  }
  return m;
};
const TAN: Record<string, number[]> = {};
for (const pid of PIDS) TAN[pid] = fcTangents(DATA.players[pid].v);

export const valueAt = (pid: string, u: number) => {
  const y = DATA.players[pid].v;
  const m = TAN[pid];
  const i = Math.min(NDAY - 2, Math.floor(u));
  const t = u - i;
  const t2 = t * t;
  const t3 = t2 * t;
  return (
    (2 * t3 - 3 * t2 + 1) * y[i] +
    (t3 - 2 * t2 + t) * m[i] +
    (-2 * t3 + 3 * t2) * y[i + 1] +
    (t3 - t2) * m[i + 1]
  );
};

/** 臨界減衰ばね（dt の厳密解） */
const springStep = (pos: number, vel: number, target: number, w: number, dt: number) => {
  const d = pos - target;
  const e = Math.exp(-w * dt);
  const k = vel + w * d;
  return { pos: target + (d + k * dt) * e, vel: (vel - k * w * dt) * e };
};

/** op=カードの不透明度（圏外へ落ちる行だけ 1→0）／z=重なり順（大きい方が前。落ちる行は一番後ろ） */
export type RowFrame = { pid: string; pos: number; value: number; rank: number; op: number; z: number };
export type SimFrame = {
  u: number;
  dateIdx: number;
  rows: RowFrame[]; // pos < 10.2 の行だけ（描画対象）
  scale: number;
  leader: string;
};

const dt = 1 / SIM.fps;
const pos: Record<string, number> = {};
/** 移動中の補間: 始点 p0・始点の速度 v0（スロット/フレーム）・行き先 T・開始フレーム f0 */
type Tw = { p0: number; v0: number; T: number; f0: number; D: number; drop: boolean; o0: number };
const tw: Record<string, Tw> = {};
// smootherstep（加速度0から出て加速度0で止まる）と、始点速度を引き継ぐ5次の項
const S5 = (x: number) => x * x * x * (x * (6 * x - 15) + 10);
const dS5 = (x: number) => 30 * x * x * (x - 1) * (x - 1);
const H5 = (x: number) => x - 6 * x ** 3 + 8 * x ** 4 - 3 * x ** 5;
const dH5 = (x: number) => 1 - 18 * x ** 2 + 32 * x ** 3 - 15 * x ** 4;
/** 入れ替えの ease-in-out（RACE_EASE: 5=quint, 3=cubic, s=smootherstep） */
const EASE: string = "5";
const ease = (x: number) => {
  if (EASE === "s") return S5(x);
  const n = Number(EASE);
  return x < 0.5 ? 2 ** (n - 1) * x ** n : 1 - (-2 * x + 2) ** n / 2;
};
const twEval = (t: Tw, f: number) => {
  const D = t.D;
  const x = Math.min(1, (f - t.f0) / D);
  if (x >= 1) return { p: t.T, v: 0 };
  return {
    p: t.p0 + t.v0 * D * H5(x) + (t.T - t.p0) * ease(x),
    v: t.v0 * dH5(x) + ((t.T - t.p0) * dS5(x)) / D,
  };
};
/** 不透明度: 落ちる行は前半〜2/3 で 1→0（smootherstep）。それ以外は始点の不透明度から 1 へ戻す */
const twOp = (t: Tw, f: number) => {
  const x = Math.min(1, Math.max(0, (f - t.f0) / t.D));
  if (t.drop) return t.o0 * (1 - S5(Math.min(1, x * 1.5)));
  return t.o0 + (1 - t.o0) * S5(x);
};
let order: string[] = [];
let scale = 0;
let scaleVel = 0;
/** 全選手×全フレームの pos（点検用） */
export const POS_LOG: Record<string, Float32Array> = {};
for (const pid of PIDS) POS_LOG[pid] = new Float32Array(SIM.totalFrames);
export const FRAMES: SimFrame[] = [];

for (let f = 0; f < SIM.totalFrames; f++) {
  const u = uAt(f);
  const dateIdx = Math.round(u);
  const V: Record<string, number> = {};
  for (const pid of PIDS) V[pid] = valueAt(pid, u);
  const qual = new Set(PIDS.filter((pid) => DATA.players[pid].q[dateIdx] === 1));

  // 前フレームの順番を保ち、0.02点を超えて上回った時だけ入れ替える
  if (f === 0) {
    order = [...qual].sort((a, b) => V[b] - V[a] || (a < b ? -1 : 1));
  } else if ((f - SIM.startHoldEnd) % SIM.rankEvery === 0 || f < SIM.startHoldEnd || f === SIM.raceEnd) {
    const kept = order.filter((p) => qual.has(p));
    const added = [...qual].filter((p) => !order.includes(p)).sort((a, b) => V[b] - V[a]);
    // 新しく規定に入った選手は値の位置に差し込む
    for (const p of added) {
      let k = kept.findIndex((x) => V[x] < V[p]);
      if (k < 0) k = kept.length;
      kept.splice(k, 0, p);
    }
    order = kept;
    let swapped = true;
    while (swapped) {
      swapped = false;
      for (let i = 0; i < order.length - 1; i++) {
        // 最終日（raceEnd 以降）はヒステリシスなしで正しい順位にそろえる
        if (V[order[i + 1]] > V[order[i]] + (f >= SIM.raceEnd ? 1e-9 : SIM.hysteresis)) {
          [order[i], order[i + 1]] = [order[i + 1], order[i]];
          swapped = true;
        }
      }
    }
  }
  const rankOf: Record<string, number> = {};
  order.forEach((p, i) => (rankOf[p] = i));

  const rows: RowFrame[] = [];
  for (const pid of PIDS) {
    const r = rankOf[pid];
    const T = r !== undefined && r < SIM.rows ? r : SIM.outSlot;
    if (f === 0) {
      tw[pid] = { p0: T, v0: 0, T, f0: -SIM.moveFrames, D: SIM.moveFrames, drop: false, o0: 1 };
    } else if (tw[pid].T !== T) {
      // 行き先が変わったら、前フレームの位置と速度から新しい行き先へ（位置・速度とも連続）
      const now = twEval(tw[pid], f - 1);
      const o0 = twOp(tw[pid], f - 1);
      // 表の中（行き先より2スロット以上上）から圏外へ落ちる時だけ、ゆっくり・薄く・後ろを通す
      const drop = T === SIM.outSlot && T - now.p > 1.5;
      tw[pid] = { p0: now.p, v0: 0, T, f0: f - 1, D: drop ? SIM.dropFrames : SIM.moveFrames, drop, o0 };
    }
    pos[pid] = twEval(tw[pid], f).p;
    if (pos[pid] < SIM.rows + 0.2) {
      const t = tw[pid];
      const op = twOp(t, f);
      rows.push({ pid, pos: pos[pid], value: V[pid], rank: r ?? -1, op, z: t.drop && f - t.f0 < t.D ? V[pid] - 1000 : V[pid] });
    }
    POS_LOG[pid][f] = pos[pid];
  }

  const target = V[order[0]];
  if (f === 0) scale = target;
  else {
    const s = springStep(scale, scaleVel, target, SIM.scaleOmega, dt);
    scale = s.pos;
    scaleVel = s.vel;
  }
  // 棒が右端からはみ出さない下限（工程32）: 累計テーマは値の伸びが速く、ばねの追従が遅れて1位の棒と数字が画面の外へ出たため。
  // ばね自体（scale/scaleVel）は変えず、表示に使う値だけ「表にいる最大の値 ÷ 余白」より小さくしない。得点（平均）では効かない
  const maxShown = rows.reduce((m, r) => Math.max(m, r.value), 0);
  FRAMES.push({ u, dateIdx, rows, scale: Math.max(scale, maxShown / SIM.scaleHeadroom), leader: order[0] });
}
/** 1位の写真の切替: 新1位が20フレーム以上続いた時だけ。切替は24フレームのクロスフェード */
export type PhotoCut = { pid: string | null; start: number }; // start = フェード開始フレーム
export const PHOTO_CUTS: PhotoCut[] = (() => {
  const cuts: PhotoCut[] = [];
  let runPid = FRAMES[0].leader;
  let runStart = 0;
  let shown: string | null = null;
  for (let f = 0; f <= FRAMES.length; f++) {
    const l = f < FRAMES.length ? FRAMES[f].leader : null;
    if (l !== runPid || f === FRAMES.length) {
      runPid = l!;
      runStart = f;
    }
    if (f < FRAMES.length && f - runStart + 1 === SIM.photoMinRun && runPid !== shown) {
      // 最初の1位が始めから20フレーム続くなら0フレーム目から表示
      cuts.push({ pid: runPid, start: runStart === 0 ? -SIM.photoFade : f });
      shown = runPid;
    }
  }
  return cuts;
})();
