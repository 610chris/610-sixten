/**
 * v5: 棒の色＝所属チームの色（クリス「線の色をチームカラー」）。
 * 出典: ESPN API（site.api.espn.com/apis/site/v2/sports/basketball/nba/teams の team.color / alternateColor、2026-12-07 取得）。
 * 各チーム公式ブランドガイドとの照合は未確認（15_作成メモ.md）。
 * 使う色: メインが暗いカード(#0a0a0a)に対してコントラスト3:1以上ならメイン、届かなければ2色目、どちらも届かなければ白。
 */
export const TEAM_COLORS: Record<string, { main: string; alt: string; bar: string }> = {
  ATL: { main: "#c8102e", alt: "#fdb927", bar: "#c8102e" }, // Atlanta Hawks・メイン
  BKN: { main: "#000000", alt: "#ffffff", bar: "#ffffff" }, // Brooklyn Nets・2色目
  BOS: { main: "#008348", alt: "#ffffff", bar: "#008348" }, // Boston Celtics・メイン
  CHA: { main: "#008ca8", alt: "#1d1060", bar: "#008ca8" }, // Charlotte Hornets・メイン
  CHI: { main: "#ce1141", alt: "#000000", bar: "#ce1141" }, // Chicago Bulls・メイン
  CLE: { main: "#860038", alt: "#bc945c", bar: "#bc945c" }, // Cleveland Cavaliers・2色目
  DAL: { main: "#0064b1", alt: "#bbc4ca", bar: "#0064b1" }, // Dallas Mavericks・メイン
  DEN: { main: "#0e2240", alt: "#fec524", bar: "#fec524" }, // Denver Nuggets・2色目
  DET: { main: "#1d428a", alt: "#c8102e", bar: "#c8102e" }, // Detroit Pistons・2色目
  GS: { main: "#fdb927", alt: "#1d428a", bar: "#fdb927" }, // Golden State Warriors・メイン
  HOU: { main: "#ce0e2d", alt: "#000000", bar: "#ce0e2d" }, // Houston Rockets・メイン
  IND: { main: "#0c2340", alt: "#ffd520", bar: "#ffd520" }, // Indiana Pacers・2色目
  LAC: { main: "#12173f", alt: "#c8102e", bar: "#c8102e" }, // LA Clippers・2色目
  LAL: { main: "#552583", alt: "#fdb927", bar: "#fdb927" }, // Los Angeles Lakers・2色目
  MEM: { main: "#5d76a9", alt: "#12173f", bar: "#5d76a9" }, // Memphis Grizzlies・メイン
  MIA: { main: "#98002e", alt: "#000000", bar: "#d0143f" }, // Miami Heat・メインを明るくした赤（メイン2.24:1→3.63:1・2色目が黒のため）
  MIL: { main: "#00471b", alt: "#eee1c6", bar: "#eee1c6" }, // Milwaukee Bucks・2色目
  MIN: { main: "#266092", alt: "#79bc43", bar: "#79bc43" }, // Minnesota Timberwolves・2色目
  NO: { main: "#0a2240", alt: "#b4975a", bar: "#b4975a" }, // New Orleans Pelicans・2色目
  NY: { main: "#1d428a", alt: "#f58426", bar: "#f58426" }, // New York Knicks・2色目
  OKC: { main: "#007ac1", alt: "#ef3b24", bar: "#007ac1" }, // Oklahoma City Thunder・メイン
  ORL: { main: "#0150b5", alt: "#9ca0a3", bar: "#9ca0a3" }, // Orlando Magic・2色目
  PHI: { main: "#1d428a", alt: "#e01234", bar: "#e01234" }, // Philadelphia 76ers・2色目
  PHX: { main: "#29127a", alt: "#e56020", bar: "#e56020" }, // Phoenix Suns・2色目
  POR: { main: "#e03a3e", alt: "#000000", bar: "#e03a3e" }, // Portland Trail Blazers・メイン
  SA: { main: "#000000", alt: "#c4ced4", bar: "#c4ced4" }, // San Antonio Spurs・2色目
  SAC: { main: "#5a2d81", alt: "#6a7a82", bar: "#6a7a82" }, // Sacramento Kings・2色目
  TOR: { main: "#d91244", alt: "#000000", bar: "#d91244" }, // Toronto Raptors・メイン
  UTAH: { main: "#4e008e", alt: "#79a3dc", bar: "#79a3dc" }, // Utah Jazz・2色目
  WSH: { main: "#e31837", alt: "#002b5c", bar: "#e31837" }, // Washington Wizards・メイン
};
