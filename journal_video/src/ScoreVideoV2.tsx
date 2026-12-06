import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  interpolate,
  OffthreadVideo,
  Sequence,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { EASE, fadeSlideIn, progressIn } from "./animation";
import { Bgm } from "./components/Bgm";
import {
  BRAND_TAG,
  COLORS,
  CONTENT_WIDTH,
  DEFAULT_BRAND_TAG,
  FONT_FAMILY,
  LABEL,
  MARGIN_X,
  SCORE,
  VIDEO,
} from "./theme";
import { BRAND_TAG_IN, LABEL_IN, SCORE_IN, scoreBrandTagStart, sec } from "./timeline";
import { normalizeBrandTag, type BrandTagSpec } from "./types";

/**
 * 得点の型 V2（試合映像を背景にする版）。v3fix（2026-12-06 クリス指示で作り直し）。
 * 背景 = その試合の見せ場映像（縦 1080x1920・30fps）。
 *
 * - 文字の場所・並びは元の ScoreVideo.tsx と同じ（theme.ts の LABEL・SCORE・BRAND_TAG の値をそのまま使う）:
 *     上 8% にラベル → 上 24% から中央揃えで 選手名・下線・対戦相手・得点・スタッツ（1行ずつ）→ 下 12% にロゴ
 *   映像ごとに場所を動かす仕組み（顔をよける自動配置）は使わない。全本で同じ座標。
 * - 出るタイミングは元の ScoreVideo.tsx と同じ（v7: 2026-12-06 クリス「そもそもスコアを表示させるタイミングを変えろなんて言った覚えはない」）:
 *   timeline.ts の LABEL_IN（ラベル）・SCORE_IN（選手名→下線→対戦相手→数え上げ＋ふくらみ→スタッツ）・
 *   scoreBrandTagStart＋BRAND_TAG_IN（ロゴ）を 0 秒基準でそのまま使う。独自の秒・ずらし（scoreStartSec）は持たない。
 *   画面全体の薄い暗転は元の Overlay と同じく 1 コマ目から入っている（濃さは V2 の値のまま）。
 * - 出典（credit）は出さない（props にあっても無視）。
 * - 読みやすさは文字の強い影＋画面全体の薄い暗転で出す（箱・帯・角丸・グラデの下敷きは使わない）。
 * - ロゴは白の単色透過PNGを影付きで置くだけ（元の BrandTag の白い箱は使わない）。
 * - faces / keepouts は配置には使わない（尺の算出と機械チェック用に受け取るだけ）。
 * 変更前の版は 案件 out/v3fix/ScoreVideoV2_before_v3fix.tsx.bak・out/v5fix/ScoreVideoV2_before_v5fix.tsx.bak。
 */

export type FaceBox = { x: number; y: number; w: number; h: number };
export type FacesData = {
  width: number;
  height: number;
  frames: { frame: number; faces: FaceBox[] }[];
};
/** 隠してはいけない所（from〜to コマの間だけ有効） */
export type Keepout = FaceBox & { from: number; to: number; what?: string };
/** スタッツ1項目。文字列 "6 REB" でも {value:"6",label:"REB"} でもよい */
export type StatSpec = string | { value: string | number; label: string };

export type ScoreVideoV2Props = {
  label?: string;
  player: string;
  opponent?: string;
  points: number;
  unit?: string;
  /** 3つまで（4つ目以降は出さない） */
  stats: StatSpec[];
  /** public/ 配下の縦動画（1080x1920・30fps） */
  video: string;
  faces: FacesData;
  keepouts?: Keepout[];
  brandTag?: BrandTagSpec;
  /** ロゴ画像の 幅÷高さ（例 1906/448=4.254）。未指定なら 610 JOURNAL ロゴの値 */
  logoRatio?: number;
  bgm?: string;
  /** 受け取るが表示しない（2026-12-06 クリス指示「出典載せなくていい」） */
  credit?: string;
  /** 尺（コマ数）。未指定なら faces の frames 数 */
  durationInFrames?: number;
  /** 機械チェック用: 映像を出さず黒背景に文字だけ描く */
  overlayOnly?: boolean;
  /** v11: 得点の数え上げ中に鳴らすティック音（public/ 配下。無ければ鳴らさない） */
  countTick?: string;
  /** v11: 数字が止まる所で鳴らす決めの一発（public/ 配下。無ければ鳴らさない） */
  countHit?: string;
  /** 旧版の props。受け取るが使わない（下敷きは出さない・影は常に強い） */
  glowAlpha?: number;
  strongSmallShadow?: boolean;
};

/* ---------------- 見た目（V2 専用の値。theme.ts は触らない） ---------------- */

/**
 * 文字の影（v4: 2026-12-06 白ユニ・白いバックボードの上でも読ませるため強化）。
 * 箱・帯・下敷きは使わず、文字の形に沿った影だけで作る:
 *  ① 細い黒の縁取り（16方向にずらした硬い影 = 文字の外側にだけ出る線。字の太さ・大きさは変えない）
 *  ② 文字のすぐ周りの濃い影（ぼかし小を重ねる）
 *  ③ 近い影・広い影（従来の4重）
 */
/*
 * v10（2026-12-06 クリス指示「こんなに影が濃いのはやだ。もっと広げて薄くしてほしい」への再対応）:
 * v8 は縁取り8枚＋近い影3枚＋広い影4枚＝15枚の重ねで、1枚ずつ薄くしても合計で濃いままだった。
 * 縁取りと近い影はやめ、「広く薄い」影2枚だけにする。
 */
const SHADOW_A1 = 0.35;
const SHADOW_A2 = 0.2;
/** 文字の大きさに合わせた影（px が大きいほど広く） */
const textShadowFor = (px: number): string =>
  `0 0 ${px * 12}px rgba(0,0,0,${SHADOW_A1}), 0 4px ${px * 24}px rgba(0,0,0,${SHADOW_A2})`;
/** 大会名・vs.行・ロゴ文字（34〜42px） */
const SHADOW_SMALL = textShadowFor(2.5);
/** 選手名・スタッツ・単位（40〜92px） */
const SHADOW = textShadowFor(3);
/** 得点の数字（300px） */
const SHADOW_POINTS = textShadowFor(5);
/** 下線（白い棒）の影: 広く薄い2枚 */
const BAR_SHADOW = `0 0 36px rgba(0,0,0,${SHADOW_A1}), 0 4px 72px rgba(0,0,0,${SHADOW_A2})`;
/** ロゴ: 広く薄い2枚（箱は敷かない） */
const LOGO_SHADOW = `drop-shadow(0 0 24px rgba(0,0,0,${SHADOW_A1})) drop-shadow(0 4px 48px rgba(0,0,0,${SHADOW_A2}))`;
const LOGO_DEFAULT_RATIO = 1906 / 448;
/** 映像全体の薄い暗転（全コマ一定。箱・帯ではなく画面全体） */
const DIM = 0.3;
/**
 * v11（2026-12-06 クリス「得点以外が小さすぎるからもう少し大きくしよう！」）:
 * 得点の数字以外の文字（ラベル・選手名・対戦相手・単位・スタッツ・ロゴ文字）を 1.25 倍。
 * 得点の数字（SCORE.points）・位置の基準（topRatio・bottomRatio・余白）・影の値は変えない。
 */
/**
 * v12（2026-12-06 クリス「サイズも今の1.5ばいで」）: v11 の 1.25 倍のさらに 1.5 倍＝元の 1.875 倍。得点の数字は変えない。
 */
/**
 * v14（2026-12-06 クリス「ただフォントサイズデカくなりすぎだから少し小さくしろ」・音 C を選んだ直後に p1 v13C を見て）:
 * 1.875 → 1.6 倍。得点の数字・位置の基準・影・タイミングは変えない（得点より上の部品の持ち上げ量は scoreLift が自動で追従）。
 */
/**
 * v15（2026-12-06 クリス「あとフォントデカすぎる。全体的に大きくするな。それをやる前に戻せ」・p1 v14 を見て）:
 * 1.6 → 1.25 倍（v11 と同じ大きさ）に戻す。得点の数字・位置の基準・影・タイミングは変えない。
 */
const TEXT_SCALE = 1.25;
const tx = (px: number): number => Math.round(px * TEXT_SCALE);
/**
 * v16（2026-12-06 クリス「いや いい感じ！ただ得点以外のスタッツを今の1.5倍のサイズにして！」・p1 v15 を見て）:
 * 得点の下のスタッツ行（例 7 REB・8 AST）だけ v15 の 1.5 倍。TEXT_SCALE（ラベル・選手名・対戦相手・PTS）は 1.25 のまま。
 */
const STAT_SCALE = 1.5;
const PLAYER_MAX = tx(SCORE.player.max);
/** 下限は v11 のまま（元 56px × 1.25）。長い名前は横幅に収まる大きさで止める（下限を上げると横幅からはみ出すため） */
const PLAYER_MIN = Math.round(SCORE.player.min * 1.25);
/** 選手名の行の高さ（最大サイズ × 1.1）。全本で同じ */
const PLAYER_ROW_H = Math.round(PLAYER_MAX * 1.1);
/**
 * v12（2026-12-06 クリス「場所は元のところに戻せ」）: 得点の数字の位置は元の ScoreVideo・v10 と同じに固定する。
 * 文字を大きくして増えた高さ（選手名の行・対戦相手の行）は、得点より上の部品を上へ持ち上げて逃がす。
 * V10_ROW_H = 元の選手名の行（92px × 1.1）。OPP_LINE = 対戦相手の行の高さ／文字サイズ（line-height: normal の実測値）。
 */
const V10_ROW_H = Math.round(SCORE.player.max * 1.1);
const OPP_LINE = 1.32;
const scoreLift = (hasOpponent: boolean): number =>
  PLAYER_ROW_H -
  V10_ROW_H +
  (hasOpponent ? Math.round((tx(SCORE.opponent.fontSize) - SCORE.opponent.fontSize) * OPP_LINE) : 0);
/** ラベルは1行で横幅に収める（長い大会名は収まる大きさまでで止める）。字間 0.3em 込みの見積もり */
const labelFontSize = (label: string): number => {
  const ls = parseFloat(LABEL.letterSpacing);
  const w = [...label].reduce((sum, ch) => sum + charW(ch) + ls, ls);
  return Math.min(tx(LABEL.fontSize), Math.floor(CONTENT_WIDTH / Math.max(1, w)));
};
/**
 * v11 カウント音（2026-12-06 クリス「カウントの音入るはずじゃなかったっけ？」→「足す（数え上げ中に音＋止まる所で決めの音）」「ただ薄くたして」）。
 * 鳴らす時刻は数え上げ（timeline.ts の SCORE_IN.count）そのもの: 表示の数字が変わったコマでティック（最短2コマ間隔）、
 * 数え終わり（count.start + count.duration）で決めの一発。音量は BGM より 10〜12dB 下（測定値は案件 out/maker_v11.md）。
 */
const TICK_VOLUME = 0.15;
const HIT_VOLUME = 0.1;
const TICK_MIN_GAP = 2;
/** 大文字の英字は全角換算(0.55)より広いので、実際の幅に近い見積もりで1行に収める */
const charW = (ch: string): number => {
  if (/[0-9]/.test(ch)) return 0.6;
  if (/[A-Z]/.test(ch)) return 0.74;
  if (/[a-z]/.test(ch)) return 0.58;
  if (ch === " ") return 0.28;
  if (/[ -~]/.test(ch)) return 0.42;
  return 1.0;
};
const playerFontSize = (player: string): number => {
  const w = [...player].reduce((sum, ch) => sum + charW(ch) + 0.02, 0);
  return Math.max(
    PLAYER_MIN,
    Math.min(PLAYER_MAX, Math.floor(CONTENT_WIDTH / Math.max(1, w))),
  );
};

const statLine = (s: StatSpec): string =>
  typeof s === "string" ? s.trim() : `${s.value} ${s.label}`.trim();

export const ScoreVideoV2: React.FC<ScoreVideoV2Props> = ({
  label,
  player,
  opponent,
  points,
  unit = "PTS",
  stats,
  video,
  brandTag = DEFAULT_BRAND_TAG,
  logoRatio,
  bgm,
  countTick,
  countHit,
  overlayOnly = false,
}) => {
  const frame = useCurrentFrame();
  const lines = stats.map(statLine);
  const statFontSize = Math.round(
    tx(lines.length >= 4 ? SCORE.stats.fontSizeMany : SCORE.stats.fontSize) * STAT_SCALE,
  );
  // v16: 1.5倍で5行（SCORE_MAX_STATS）だと5行目が610ロゴ（y1621〜）にかかるため、5行の時だけ行の間隔を 1.6→1.4 に詰める
  const statLineHeight = lines.length >= 5 ? 1.4 : SCORE.stats.lineHeight;
  // タイミングは元の ScoreVideo.tsx と同じ（timeline.ts の値をそのまま使う）
  const { count, pop: popIn } = SCORE_IN;
  const counted = Math.round(points * progressIn(frame, count.start, count.duration));
  const popEnd = count.start + count.duration;
  const pop = interpolate(
    frame,
    [sec(popEnd), sec(popEnd + popIn.duration / 2), sec(popEnd + popIn.duration)],
    [1, popIn.scale, 1],
    { easing: EASE, extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  // 数え上げで表示の数字が変わるコマ（ティックを鳴らす所）。最短 TICK_MIN_GAP コマ空ける
  const tickFrames: number[] = [];
  {
    let prev = 0;
    for (let f = sec(count.start); f < sec(popEnd); f++) {
      const v = Math.round(points * progressIn(f, count.start, count.duration));
      const last = tickFrames[tickFrames.length - 1];
      if (v !== prev && (last === undefined || f - last >= TICK_MIN_GAP)) tickFrames.push(f);
      prev = v;
    }
  }
  const underline = progressIn(frame, SCORE_IN.underline.start, SCORE_IN.underline.duration);
  // 元の BrandTag: startSec からワイプ → 開ききって contentDelay 後に中身がフェード（白い箱は使わないので中身のフェードだけ）
  const brandStart = scoreBrandTagStart(lines.length);
  const brandOpacity = progressIn(
    frame,
    brandStart + BRAND_TAG_IN.wipeDuration + BRAND_TAG_IN.contentDelay,
    BRAND_TAG_IN.contentFadeDuration,
  );
  // 元の Overlay と同じく 1 コマ目から暗い（濃さは V2 の値）
  const dim = DIM;
  const tag = normalizeBrandTag(brandTag);
  const logoH = tag.kind === "logo" ? tag.heightPx ?? BRAND_TAG.logoHeight : BRAND_TAG.logoHeight;
  const logoW = Math.round(logoH * (logoRatio ?? LOGO_DEFAULT_RATIO));

  return (
    <AbsoluteFill
      style={{ backgroundColor: COLORS.black, fontFamily: FONT_FAMILY.sans, color: COLORS.white }}
    >
      {overlayOnly ? null : (
        <>
          <OffthreadVideo src={staticFile(video)} muted />
          <AbsoluteFill style={{ backgroundColor: COLORS.overlay, opacity: dim }} />
        </>
      )}

      {/* ラベル（元の Label と同じ位置・書体） */}
      {label ? (
        <div
          style={{
            position: "absolute",
            top: VIDEO.height * LABEL.topRatio,
            left: MARGIN_X,
            right: MARGIN_X,
            textAlign: "center",
            fontFamily: FONT_FAMILY.serif,
            fontSize: labelFontSize(label),
            fontWeight: LABEL.fontWeight,
            letterSpacing: LABEL.letterSpacing,
            color: COLORS.accent ?? LABEL.color,
            textIndent: LABEL.letterSpacing,
            whiteSpace: "pre-wrap",
            textShadow: SHADOW_SMALL,
            ...fadeSlideIn(frame, LABEL_IN),
          }}
        >
          {label}
        </div>
      ) : null}

      {/* 選手名〜スタッツ（元の ScoreVideo と同じ位置・並び・大きさ） */}
      <div
        style={{
          position: "absolute",
          top: VIDEO.height * SCORE.topRatio - scoreLift(Boolean(opponent)),
          left: MARGIN_X,
          right: MARGIN_X,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          textAlign: "center",
          textShadow: SHADOW,
        }}
      >
        <div
          style={{
            // 選手名は必ず1行。行の高さは最大サイズの分で固定し、名前の長さで下の得点の位置が動かないようにする
            height: PLAYER_ROW_H,
            display: "flex",
            alignItems: "center",
            fontSize: playerFontSize(player),
            fontWeight: SCORE.player.fontWeight,
            letterSpacing: SCORE.player.letterSpacing,
            lineHeight: 1.1,
            whiteSpace: "nowrap",
            ...fadeSlideIn(frame, SCORE_IN.player),
          }}
        >
          {player}
        </div>

        <div
          style={{
            marginTop: SCORE.underline.marginTop,
            width: SCORE.underline.width,
            height: SCORE.underline.height,
            backgroundColor: COLORS.white,
            boxShadow: BAR_SHADOW,
            // 元と同じく中央から左右へ伸びる
            transform: `scaleX(${underline.toFixed(4)})`,
          }}
        />

        {opponent ? (
          <div
            style={{
              marginTop: SCORE.opponent.marginTop,
              fontFamily: FONT_FAMILY.serif,
              fontSize: tx(SCORE.opponent.fontSize),
              fontWeight: SCORE.opponent.fontWeight,
              letterSpacing: SCORE.opponent.letterSpacing,
              textIndent: SCORE.opponent.letterSpacing,
              textShadow: SHADOW_SMALL,
              ...fadeSlideIn(frame, SCORE_IN.opponent),
            }}
          >
            {opponent}
          </div>
        ) : null}

        <div
          style={{
            marginTop: SCORE.points.marginTop,
            display: "flex",
            alignItems: "baseline",
            justifyContent: "center",
            gap: SCORE.unit.gap,
            transform: `scale(${pop.toFixed(4)})`,
            opacity: progressIn(frame, count.start, 0.3),
          }}
        >
          <span
            style={{
              fontSize: SCORE.points.fontSize,
              fontWeight: SCORE.points.fontWeight,
              lineHeight: 1,
              fontVariantNumeric: "tabular-nums",
              letterSpacing: "-0.02em",
              textShadow: SHADOW_POINTS,
            }}
          >
            {counted}
          </span>
          <span
            style={{
              fontSize: tx(SCORE.unit.fontSize),
              fontWeight: SCORE.unit.fontWeight,
              letterSpacing: SCORE.unit.letterSpacing,
              lineHeight: 1,
            }}
          >
            {unit}
          </span>
        </div>

        <div style={{ marginTop: SCORE.stats.marginTop }}>
          {lines.map((line, index) => (
            <div
              key={`${index}-${line}`}
              style={{
                fontSize: statFontSize,
                fontWeight: SCORE.stats.fontWeight,
                lineHeight: statLineHeight,
                letterSpacing: "0.04em",
                ...fadeSlideIn(frame, {
                  start: SCORE_IN.stats.start + SCORE_IN.stats.stagger * index,
                  duration: SCORE_IN.stats.duration,
                  slideY: SCORE_IN.stats.slideY,
                }),
              }}
            >
              {line}
            </div>
          ))}
        </div>
      </div>

      {/* ロゴ（元の BrandTag と同じ 下12%・中央。白い箱は敷かず影だけ） */}
      {tag.kind === "logo" ? (
        <Img
          src={staticFile(tag.src)}
          style={{
            position: "absolute",
            bottom: VIDEO.height * BRAND_TAG.bottomRatio,
            left: (VIDEO.width - logoW) / 2,
            width: logoW,
            height: logoH,
            filter: LOGO_SHADOW,
            opacity: brandOpacity,
          }}
        />
      ) : (
        <div
          style={{
            position: "absolute",
            bottom: VIDEO.height * BRAND_TAG.bottomRatio,
            left: MARGIN_X,
            right: MARGIN_X,
            textAlign: "center",
            fontSize: tx(BRAND_TAG.fontSize),
            fontWeight: BRAND_TAG.fontWeight,
            letterSpacing: BRAND_TAG.letterSpacing,
            textTransform: "uppercase",
            textShadow: SHADOW_SMALL,
            opacity: brandOpacity,
          }}
        >
          {tag.text}
        </div>
      )}

      {bgm && !overlayOnly ? <Bgm src={bgm} /> : null}
      {countTick && !overlayOnly
        ? tickFrames.map((f) => (
            <Sequence key={`tick-${f}`} from={f} durationInFrames={3} layout="none">
              <Audio src={staticFile(countTick)} volume={TICK_VOLUME} />
            </Sequence>
          ))
        : null}
      {countHit && !overlayOnly ? (
        <Sequence from={sec(popEnd)} durationInFrames={sec(0.6)} layout="none">
          <Audio src={staticFile(countHit)} volume={HIT_VOLUME} />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};

/** Studio 用のサンプル（顔データなし）。本番は --props で JSON を渡す */
export const scoreV2Sample: ScoreVideoV2Props = {
  label: "EMIRATES NBA CUP QF",
  player: "VICTOR WEMBANYAMA",
  opponent: "vs. MAVERICKS",
  points: 40,
  unit: "PTS",
  stats: ["6 REB", "2 BLK", "2 AST"],
  video: "video/clip.mp4",
  faces: { width: VIDEO.width, height: VIDEO.height, frames: [] },
};

/** 尺 = durationInFrames（あれば）→ 背景映像のコマ数（faces の frames 数）→ 12 秒 */
export const scoreV2Duration = (props: ScoreVideoV2Props): number =>
  props.durationInFrames ??
  (props.faces.frames.length > 0 ? props.faces.frames.length : sec(12));
