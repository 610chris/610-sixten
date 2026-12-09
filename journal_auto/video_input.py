#!/usr/bin/env python3
"""ig_queue.json の記事1本 → 縦型ニュース動画の入力JSON＋背景画像（1080x1920）

2026-09-14 クリス指示「背景には該当する選手の画像を使って欲しいかな！」「俺は1つも動きたくない。
完全自動で記事が作られる形がいいんだ」で設置。video_build.py から呼ばれる（単体でも動く）。

    python3 journal_auto/video_input.py 137

出力:
    journal_video/input/auto/<slug>.json
    journal_video/public/assets/journal/auto/<NNN>-bg.jpg

背景は次の順で探し、取れた時点で止める（item["subject"] = 記事の主役の選手名・英語）。2026-10-05 に組み替え:
    ⓞ manual_bg/<NNN>.jpg（手で置いた背景）
    Ⓚ KICKS の靴記事: ネタ元の靴画像（Sneaker News は WP API・Hypebeast/Nice Kicks は og:image）
       → ブランド公式（品番/カラーが一致する時だけ）。上段に靴全体＋下は同じ写真のぼかし（kicks_layout）。
       品番入りの発売記事は選手写真に落とさない
    Ⓛ 写真ライブラリ（チーム公式IG優先・ESPN由来は移籍前の写真があるので後回し）
    Ⓔ ESPN の選手関連記事の写真（写真説明に姓が入っている＝本人・SOURCE_MAX_AGE 日以内）
    ⓢ ネタ元記事のメイン画像（記事ページの外部リンク＝ネタ元。ESPN は公開APIで原寸を引く）
    ① hero_sources.json の記事ヒーロー原寸（権利フリー＝CC/PD/CC0 の写真は除く）
    どれも取れなければ NoPhoto を投げ、video_build.py が status に no_photo と記録して動画を作らない。
2026-10-05 クリス指示「リールに関しては権利持ってるから画像権利フリーの画像なんか使ってほしくない」で、
Commons(CC) 検索・汎用フォールバック・ヒーローぼかし・メディアデーの Commons 新着検索は build() から外した
（関数は残っているが呼ばない）。以下の段落の旧経路の説明は経緯として残す。

ⓢ は 2026-09-29 クリス指示「IG投稿は写真権利に関しては大きくリーグに許容されているから、もっと画像
いいのにしてよ！」→ 取得元の選択「元記事の写真」で先頭に置いた。IGリールの話で、サイト記事の写真ルール
（PROMPT_CLOUD.md §1b）とは別。次のものは主役と合わない写真になるので使わない:
    - 記事の日付より SOURCE_MAX_AGE 日以上前の写真（ESPN は画像URLの /photo/<年>/<月日>/ で判定）
    - 複数の記事が同じネタ元を指している（ESPN のまとめページ等＝写真が特定の選手の物ではない）
NBA.com の公式ヘッドショット（顔写真を黒地に合成する経路）は同日「あの種類の画像は2度と、このIGリールに
使うな」で削除した。戻さない。

メディアデーの記事（見出し・要約・要点に「メディアデー」を含む）は、ⓢ の次に subject で Commons を
直近 FRESH_DAYS 日の撮影に絞って探す（2026-09-29 クリス指示「メディアデーで、新ユニフォーム姿が
あったりする！それをこのメディアデーのIGリール投稿ではどんどんその新しい画像を使ってほしい！」）。

Ⓛ NBA写真ライブラリ（各チーム公式IGの写真・Mac 側で集めて Release「photolib」に置いたもの。
索引は journal_auto/photolib_index.json＝~/.claude/scripts/nba_photo_library/publish_photolib.py が生成）
を subject の選手名で引く（2026-09-30 設置）。
    - メディアデー記事: ⓞ の次・ⓢ より前（チーム公式の新ユニフォーム姿を最優先で使う）
    - それ以外の記事: ⓢ の次（ネタ元の写真が取れない時の代替）
同じ写真が続かないよう、video_build.py が video_status.json の経路（"library <key> …"）から使用回数を数えて
渡し、使った回数の少ない写真 → 主役1人だけの写真 → （メディアデー記事なら）メディアデーの写真 → 撮影日が新しい順に選ぶ。

BGM は型ごとに BGM の曲を必ず入れる（2026-09-29 クリス指示「このIGリールBGMがない！れkは大問題だわ！！」）。
曲ファイルが journal_video/public/ に無いときは例外で止める＝BGMなしの動画は書き出さない。
"""

import io, json, math, os, re, sys, unicodedata, urllib.parse, urllib.request
from collections import Counter
from html import unescape
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pick_commons_photo import (  # noqa: E402
    UA, blur_ng, blur_score, detect_face, eligible, fetch, rank_key, search,
)
from make_video_fallbacks import FALLBACKS, OUT_DIR as FALLBACK_DIR  # noqa: E402
from PIL import Image, ImageFilter, ImageOps  # noqa: E402

ROOT = os.path.dirname(HERE)
VIDEO = os.path.join(ROOT, "journal_video")
QUEUE = os.path.join(HERE, "ig_queue.json")
SOURCES = os.path.join(HERE, "hero_sources.json")
LIBRARY = os.environ.get("PHOTOLIB_INDEX") or os.path.join(HERE, "photolib_index.json")  # 環境変数は手元の見本作り用
LIBRARY_MEDIADAY_EVENTS = {"メディアデー", "メディアデー期間"}
KICKS_LIBRARY_TEAMS = {"SKICKS"}  # 靴写真のアカウント（選手記事では後回し・KICKS 記事は route_kicks_library が引く）
# NBA.com の選手顔写真（headshot）は背景に使わない（2026-09-29 クリス「あの種類の画像は2度と使うな」）
HEADSHOT = re.compile(r"cdn\.nba\.com/headshots|/headshots/", re.I)
W, H = 1080, 1920
# 2026-10-26 クリス指示「怪我のニュースだよ。舐めてんの」「ニュースの内容によって BGM なんて雰囲気変えなきゃいけねえだろ」。
# 重いニュース（怪我・欠場・訃報・不祥事）は明るいBGMで作らない。静かな曲 audio/bgm_serious.mp3（Artlist: Musical Mandalas - Ion Fields の冒頭35秒）を使う
HEAVY = re.compile(r"怪我|ケガ|負傷|故障|欠場|離脱|手術|骨折|捻挫|肉離れ|断裂|靭帯|脳震盪|ストレッチャー|途中退場|全治|"
                   r"重傷|脱臼|絶望|退場|"
                   r"死去|逝去|訃報|亡くな|追悼|逮捕|起訴|捜査|処分|出場停止|罰金|暴行|事故|病気|闘病")
BGM_SERIOUS = "audio/bgm_serious.mp3"
# 同日「手術」「欠場」の判定見直し: 本文まで見ると得点・契約記事が本文の1語（「断裂から復帰した〜」）で重い扱いになり、
# 「手術から完全復帰」のような前向きな見出しも止めていた。判定は見出しだけで行い、
# 「〜から」（手術から・負傷から）や復帰・出場へ・前進・問題なし があれば前向きとして外す。
# ただし 絶望・欠場・退場・無期限 などが同じ見出しにあれば重いまま（「無期限離脱も施設には復帰へ」は重い）。
RECOVER_FROM = re.compile(r"(?:怪我|ケガ|負傷|故障|離脱|手術|骨折|捻挫|肉離れ|断裂|ACL|アキレス腱)から")
RECOVER = re.compile(r"復帰|出場へ|出場可能|前進|問題なし|完治|回復")
STILL_HEAVY = re.compile(r"絶望|欠場|退場|無期限|離脱|延期|見送|再発|悪化|再評価|重傷|死去|逝去|訃報|逮捕|起訴|処分")


def heavy_news(headline):
    """重いニュースなら当たった語を返す（前向きな見出し・重い語なしは None）。"""
    m = HEAVY.search(headline)
    if not m:
        return None
    if RECOVER_FROM.search(headline) or RECOVER.search(headline):
        rest = RECOVER_FROM.sub("", headline)
        if not STILL_HEAVY.search(rest):
            return None
    return m.group(0)
# 同日「ルカ・ドンチッチの52点のやつ、なんで文字入ってるや画像使ってんの」。リーグの各国版・メディア系の
# アカウントは写真に見出し文字を焼き込んだ加工画像が多いので、ライブラリから使わない（Mac 側の OCR で
# text=false と確かめた写真だけは使う）
OVERLAY_ACCOUNTS = re.compile(r"^(nba\w*|slam\w*|bleacherreport|houseofhighlights|espn\w*|@)", re.I)
# 同日「ジェレン・ブラウンソンのやつとか、ミカル・ブリッジズだぞ」。IGのタグは写真の隅の人にも付くので、
# 背景の中心にする一番大きい顔が記事の主役本人か、ESPN の選手顔写真と照合して確かめる（顔写真は照合に
# 使うだけで背景には出さない）。本人と確認できない写真は使わない
SFACE = os.path.join(HERE, "models", "face_recognition_sface_2021dec.onnx")
SFACE_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"
FACE_TH = 0.363          # SFace 推奨のコサイン類似度（~/.claude/scripts/nba_photo_library/reclassify.py と同じ）
SUBJECT = []             # build() が記事の主役の名前を入れる。空なら照合しない（KICKS の靴写真など）
# 得点型の写真版だけ build() が入れる（score_photo_face.fit を包んだ関数）。写真の切り出しを「スコア・スタッツ・ロゴが
# 顔にかぶらない位置」に置き直す。置けない写真は不採用＝候補の次の写真へ進む（2026-12-06 クリス「もしそのプレイ映像がない
# 場合は多分画像、その試合の画像に写真になってくると思うし、…その時に顔に被らないようにするのがルールです。」）
PHOTO_FIT = None
# 得点型の写真版だけ build() が入れる（score_photo_pick.windows の結果）。入っている間は、写真を
# 「その試合（無理なら直近の試合）で、本人が自分のチームのユニフォームでプレーしている写真」に限る（工程37b・2026-12-07）。
# クリス「選手の画像がやっぱ古いかったりとか関係なかったりとかする。できればその試合の画像とかが出回るから、
# そういうのから作ってほしい」。条件の中身は score_photo_pick.py の冒頭。
SCORE_PICK = None
# チーム公式の写真にも「76 First 1/2 Snaps PRESENTED BY parx」のような焼き込み文字がある（同日 645 マクシー）。
# Mac 側（publish_photolib.py）が全写真を OCR して索引の "ocr" に [x, y, w, h, 文字]（写真に対する比率）を載せる。
# 切り抜いた範囲の上下の端にある文字・見出し風のフレーズ（2語以上で大きめ）があれば使わない。
# ユニフォームの胸の文字・背番号は画面の中ほどにあるので当たらない
OVERLAY_EDGE = 0.10      # 切り抜き後の上下この割合に文字があれば焼き込みとみなす
OVERLAY_PHRASE_H = 0.016  # 2語以上のフレーズはこの高さ（写真比）以上なら場所を問わず焼き込みとみなす
FACE_Y = 0.30            # 顔の中心を仕上がりの上から何割に置くか
MIN_CROP_H = 1600        # ②④: 縦に切る高さ（元画像px）の下限。これ未満は拡大で眠くなる
MIN_CROP_H_HERO = 1200   # ①: 記事と同じ写真は多少粗くても優先する
MIN_FACE = 0.065         # 顔の高さ÷切り抜く高さの下限。選手が遠くに小さく写っている写真は、
                         # 一番大きい顔が観客になって観客のアップになる（2026-09-29 296・302 で発生）
MAX_TRY = 8
GENERIC = re.compile(r"^イメージ|本文とは直接関係")
MEDIADAY = re.compile(r"メディアデー|[Mm]edia [Dd]ay")
FRESH_DAYS = 14          # メディアデー記事で「新しい写真」とみなす日数
SOURCE_MAX_AGE = 200     # ⓢ: 記事の日付からこれ以上前の写真は使わない（前シーズン終盤より前＝移籍前の恐れ）
MIN_CROP_H_SOURCE = 1000 # ⓢ: ネタ元の写真は記事の主役が確実に写っているので多少粗くても使う
# 自動では主役の写真に届かない記事だけ、写真を名指しする（記事番号 → (画像URL, クレジット[, 横位置])）。
# ネタ元がまとめページで Commons にも使える写真が無い記事や、ネタ元の写真に主役が写っていない記事用。
# 画像URLは journal_auto/ からの相対パスでもよい（手で作った背景用）。
# 横位置(0〜1)は主役の顔の横位置。複数人が写る写真で、顔検出が別人を拾うのを防ぐ。
PHOTO_OVERRIDES = {
    "295": ("https://a.espncdn.com/photo/2026/0928/r1723110.jpg", "AP Photo/Chris Szagola", 0.54),
    "296": ("https://a.espncdn.com/photo/2023/0928/r1230782.jpg", "Troy Wayrynen/USA TODAY Sports", 0.5),
    # 298 は靴の記事なので、ネタ元（Sneaker News）の靴のアップを文字に隠れない上半分に置いた合成画像を使う
    "298": ("manual_bg/298.jpg", "Sneaker News", 0.5),
    "299": ("https://a.espncdn.com/photo/2025/0616/r1507331.jpg", "John Fisher/Getty Images"),
    "300": ("https://a.espncdn.com/photo/2024/1218/r1429531.jpg", "Mark Blinch/NBAE via Getty Images", 0.44),
    "302": ("https://a.espncdn.com/photo/2025/0209/r1449466.jpg", "Michael Reaves/Getty Images", 0.22),
    "306": ("https://a.espncdn.com/photo/2026/0430/r1651520.jpg", "Jesse D. Garrabrant/NBAE via Getty Images", 0.53),
    "307": ("https://a.espncdn.com/photo/2026/0204/r1610377.jpg", "Daniel Dunn-Imagn Images"),
    "308": ("https://a.espncdn.com/photo/2025/1004/r1555269.jpg", "Denis Poroy/Imagn Images"),
    # 414 河村: photolib の Release がアセット上限1000件で頭打ちになり、9/24以降の河村の写真が索引に無い。
    # ライブラリの @laclippers 10/8 投稿（練習・単独）を直接置く
    "414": ("manual_bg/414.jpg", "laclippers (Instagram)", 0.5),
}
# ニュース型の見出し・本文の改行位置を記事ごとに指定する（記事番号 → {"headline": str, "body": [str]}）。
# 画面幅で機械的に折り返すと単語の途中で切れるので、意味の切れ目に "\n" を入れた文字で置き換える。
# 見出しは 68px で1行13字・58px で1行16字まで（theme.ts headlineFontSize）、本文は40pxで1行22字までを目安にする。
TEXT_OVERRIDES = {
    "297": {"headline": "カニングハムに\n「もっと良いバージョン」\n—— ピストンズHC保証",
            "body": ["ビッカースタッフHC\n「彼は自分から引っ張っている」",
                     "昨季23.9得点9.9アシスト、東地区最多TOは課題",
                     "初シグネチャーNikeシューズは今季後半デビュー"]},
    "298": {"headline": "SGA、未発売の\nV.A.A. x AF1 Lowを\nメディアデーで披露"},
    "299": {"headline": "バックス、\nトレント・Jr.契約の\nNBA調査に進展なし",
            "body": ["エデンス共同オーナー、\n開示できる進展はないと説明",
                     "今オフの契約にキャップ規定違反の疑い",
                     "リーグに全面協力していると強調"]},
    "300": {"headline": "ニックス、タウンズに続き\nハートの延長交渉も難航"},
    "301": {"headline": "エドワーズ\n「もう運ばなくていい」\nボール加入でSG回帰"},
    "302": {"headline": "バトラー\n「僕の数値は驚異的」\n—— ACL手術から8カ月"},
    "303": {"headline": "デイビス\n「シーズン終了後に決める」\n—— ウィザーズ残留は\n開幕後に持ち越し"},
    "306": {"headline": "エンビード\n「このチームには\n本気で興奮している」"},
}
SITE_JOURNAL = os.path.join(ROOT, "site", "journal")

# ───────── 本文（ニュース型）を記事本文から組み立てる ─────────
# 2026-10-04 クリス指示「本文の中もちょっと気持ち悪くて、本文に句読点が全くないから
# それは気持ち悪いし、もうちょっと文章長くてもいいかな。12行ぐらい、内容深掘っても
# いいんじゃないかな」。
# それまで動画の本文は item["points"]（IGキャプション用の要点3行・体言止めで句読点なし）
# だった。points を伸ばすとキャプションとカルーセルまで巻き込むので、動画の本文だけ
# 記事ページの本文から作る。順序は原文のまま上から積む（記事がリード→詳細の順なので話が繋がる）。
ARTICLE_P = re.compile(r"<p([^>]*)>(.*?)</p>", re.S)
# 本文として使う段落。属性なし＝本文、class="lead"＝リード。
# style付き（動画の案内文）・class="footer-about"（媒体紹介）は本文ではない。
BODY_P_ATTR = ("", 'class="lead"')
# 「出典:」の段落から下は本文ではない（出典・動画の案内・フッター）
BODY_END = re.compile(r"^出典[:：]")
# カッコの内側の句点では文を切らない（「本気で興奮している。すごく楽しみだ」と語った。）
QUOTE_OPEN = "「『（(〈《【［"
QUOTE_CLOSE = "」』）)〉》】］"
# 重複とみなす文字bigramの重なり（短い文のこの割合が長い文に入っていたら同じ内容）。
# リードは記事全体の要約なので、短い記事だと本文の段落が同じことを繰り返す。
# 実測で決めた値: 落としたいペア（「発売は2026年のホリデー…」×「品番は…発売は2026年の
# ホリデー…」）が0.61、残したいペア（同じ主語で別の内容）が0.33以下だったので間を取る
DUP_RATIO = 0.55
# 行数の見積り。本文28pxのとき1行は SAFE_WIDTH(940) ÷ 28 ≒ 33.5em 入る。
# 厳密な折り返しは journal_video/src/body.ts（layoutBody）がやるので、
# ここは「何文まで載せるか」を決めるための粗い見積りでよい。
BODY_LINE_EM = 33.5
# 2026-10-05 クリス指示「初期値の1.5倍ぐらいでいいと思ったんだけど、3倍ぐらいになっちゃってる」。
# 初期値（points 3行）は直近60本の中央値で約55em、12行版は約312em（5.7倍）だった。
# 量は行数でなく文字幅(em)で決める＝1.5倍の約85em（本文40pxで3〜4行）。
BODY_TARGET_EM = 85
BODY_MAX_EM = 100       # 次の1文を足して超えるなら、その文は載せない
_BODY_GLYPH = None


def body_em(text):
    """本文の太さ（wght500）での文字幅(em)。font_metrics.py の実測テーブルを引く"""
    global _BODY_GLYPH
    if _BODY_GLYPH is None:
        import font_metrics
        _BODY_GLYPH = font_metrics.measure()[500]
    return sum(_BODY_GLYPH.get(c, 1.0) for c in text)


def body_lines(text):
    """その文が本文で占める行数（1行に収まらなければ折り返される）"""
    return max(1, math.ceil(body_em(text) / BODY_LINE_EM))


def sentences_of(text):
    """段落を文に割る。句点で切るが、カッコの内側の句点では切らない"""
    out, buf, depth = [], "", 0
    for ch in text:
        buf += ch
        if ch in QUOTE_OPEN:
            depth += 1
        elif ch in QUOTE_CLOSE:
            depth = max(0, depth - 1)
        elif ch == "。" and depth == 0:
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return [t for t in out if t]


def bigrams(text):
    """文字の2連続の集合。言い回しの違いを無視して内容の重なりを見るのに使う"""
    t = re.sub(r"[^0-9A-Za-zぁ-んァ-ヶ一-龥ー]", "", text)
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


def says_same(text, chosen):
    """すでに採った文と同じ内容か（短い側の DUP_RATIO 以上が重なっていたら同じ）"""
    a = bigrams(text)
    for c in chosen:
        b = bigrams(c)
        small, big = (a, b) if len(a) <= len(b) else (b, a)
        if small and len(small & big) / len(small) >= DUP_RATIO:
            return True
    return False


# 2026-10-10 クリス指示「コービー・ブライアントって文字があったときに、カタカナで入れた後に英語をカッコでつけてると
# 思うけど、その英語のカッコ付けはいらないからなしで」。記事本文は初出に「コービー・ブライアント(Kobe Bryant)」と
# 原語を添える書き方なので、リールに出す文字からだけ外す（記事ページはそのまま）。日本語の直後の、中身が
# 英字だけのカッコが対象。「(品番IZ4686-216)」「(3PT)」のように日本語・数字で始まるカッコは残す。
EN_PAREN = re.compile(r"(?<=[ぁ-んァ-ヶー・一-龥」』”])\s*[（(][A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9 .,'’&\-/]*[)）]")


def drop_en_paren(text):
    """「コービー・ブライアント(Kobe Bryant)」→「コービー・ブライアント」"""
    return EN_PAREN.sub("", text)


def plain(frag):
    """段落の中身（HTML）→ 画面に出る文字"""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", frag))).strip()


def article_body(aid):
    """記事ページの本文から句読点のある文を上から約12行ぶん積む。取れなければ []"""
    page = next((f for f in os.listdir(SITE_JOURNAL)
                 if f.startswith(f"{aid}-") and f.endswith(".html")), None)
    if not page:
        return []
    doc = open(os.path.join(SITE_JOURNAL, page), encoding="utf-8").read()
    sentences = []
    for m in ARTICLE_P.finditer(doc):
        text = drop_en_paren(plain(m.group(2)))
        if not text:
            continue
        if BODY_END.match(text):
            break
        if m.group(1).strip() not in BODY_P_ATTR:
            continue
        sentences += sentences_of(text)
    # 2026-12-06 クリス指示（リール DgivfNPsNbT・記事1311）:「怪我の状況を伝えたって怪我何だったのか分かんない」。
    # 「〇〇記者が△△の負傷状況を伝えた。」のように事実の中身が無い文は、ほかに文があれば載せない。
    # 怪我の記事で、載せる文に部位・診断名が1つも無い時は、記事の後ろにある「部位・診断名を含む文」を探して足す
    # （reel_gate.py と同じ判定語。載せる文が無ければ reel_gate.check がリールを止める）。
    import reel_gate
    if len(sentences) > 1:
        kept = [t for t in sentences if not reel_gate.is_empty_sentence(t)]
        sentences = kept or sentences
    body, em = [], 0
    for t in sentences:
        if says_same(t, body):
            continue
        n = body_em(t)
        if body and em + n > BODY_MAX_EM:
            break
        body.append(t)
        em += n
        if em >= BODY_TARGET_EM:
            break
    head, pts = "", []
    try:
        it = find_item(aid)
        head, pts = it["headline"], it.get("points") or []
    except SystemExit:
        pass
    # 2026-12-06 クリス指示「ESPN がランキングを発表しただけで、そこに何の中身もない」。ESPN の順位・選出・パワーランキング
    # 記事は、ページ本文に順位と名前があるのにリールの先頭1文が「ESPNは◯日、…を公開した。」だけになっていた。
    # 「発表／公開／選出／伝えた」が主役で、見出し＋本文に名前の並び・順位・数字が足りない時は、その文を主役にせず、
    # 記事の後ろの文（無ければ要点）から「順位・名前・数字」のある文に差し替える。無ければ reel_gate が止める。
    if body and reel_gate.is_announce_sentence(body[0]) and not reel_gate.is_concrete(head + "".join(body)):
        cands = [t for t in sentences[1:] if not reel_gate.is_announce_sentence(t)]
        cands += [re.sub(r"[。]*$", "。", drop_en_paren(p)) for p in pts]
        cands.sort(key=lambda t: -(reel_gate.concrete_items(t)[0] > 0 or reel_gate.concrete_items(t)[2] > 0))
        picked, em2 = [], 0
        for t in cands:
            r, n, f = reel_gate.concrete_items(t)
            if n < 1 and r < 1 and f < 1:
                continue
            if says_same(t, picked) or body_em(t) > BODY_MAX_EM:
                continue
            if picked and em2 + body_em(t) > BODY_MAX_EM:
                continue
            picked.append(t)
            em2 += body_em(t)
            if em2 >= BODY_TARGET_EM:
                break
        if picked and reel_gate.is_concrete(head + "".join(picked)):
            body = picked
    if reel_gate.is_injury(head, body) and not reel_gate.PART.search(head + "".join(body)):
        for t in sentences:
            if t in body or not reel_gate.PART.search(drop_en_paren(t)):
                continue
            if body_em(t) <= BODY_MAX_EM:
                # 先頭の1文（誰が・いつ）は残し、部位・診断名の文を2文目に入れる
                body = body[:1] + [t]
                break
    return body

NOT_SOURCE = re.compile(r"fonts\.(googleapis|gstatic)\.com|sixten\.jp|instagram\.com/sixten|"
                        r"creativecommons\.org|wikimedia\.org|wikipedia\.org")
ESPN_ID = re.compile(r"espn\.com/.*/id/(\d+)")
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130 Safari/537.36")
# 型 → BGM（journal_video/public/ からの相対パス）。無い型は "news" を使う
BGM = {"news": "audio/bgm_news.mp3", "quote": "audio/bgm_quote.mp3",
       "score": "audio/bgm_score.mp3", "ranking": "audio/bgm_ranking.mp3"}


def log(msg):
    print(msg, flush=True)


def find_item(aid):
    for it in json.load(open(QUEUE, encoding="utf-8"))["items"]:
        if it["id"] == aid:
            return it
    raise SystemExit(f"ig_queue.json に {aid} が無い")


_FACE = {}


def _face_models():
    if "det" not in _FACE:
        import cv2
        from pick_commons_photo import YUNET
        if not os.path.exists(SFACE):
            os.makedirs(os.path.dirname(SFACE), exist_ok=True)
            with open(SFACE, "wb") as f:
                f.write(http_get(SFACE_URL, 120))
        _FACE["det"] = cv2.FaceDetectorYN.create(YUNET, "", (320, 320), 0.8, 0.3, 5000)
        _FACE["rec"] = cv2.FaceRecognizerSF.create(SFACE, "")
    return _FACE["det"], _FACE["rec"]


def _face_feats(im):
    """PIL → [(顔の幅px, 特徴量)] 大きい順"""
    import cv2, numpy as np
    det, rec = _face_models()
    s = min(1.0, 1600 / max(im.size))
    if s < 1.0:
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    arr = np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])
    det.setInputSize((arr.shape[1], arr.shape[0]))
    _, rows = det.detect(arr)
    out = []
    for r in rows if rows is not None else []:
        if r[2] < 40:
            continue
        f = rec.feature(rec.alignCrop(arr, r)).flatten().astype("float32")
        out.append((float(r[2]), f / (float(np.linalg.norm(f)) + 1e-9)))
    return sorted(out, key=lambda t: -t[0])


def ref_feat(name):
    """選手名 → ESPN 選手顔写真の特徴量（照合専用・画像は保存しない）。取れなければ None"""
    key = "ref:" + norm_name(name)
    if key not in _FACE:
        _FACE[key] = None
        try:
            pid = espn_athlete_id(name)
            if pid:
                data = http_get(f"https://a.espncdn.com/i/headshots/nba/players/full/{pid}.png", 30)
                im = Image.open(io.BytesIO(data))
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    bg = Image.new("RGB", im.size, "white")
                    bg.paste(im, mask=im.split()[3])
                    im = bg
                fs = _face_feats(im)
                _FACE[key] = fs[0][1] if fs else None
        except Exception as e:
            log(f"    照合用の顔写真が取れない {name}: {e}")
    return _FACE[key]


def subject_check(im, names):
    """写真の一番大きい顔が names の誰かと一致するか → (OK?, 説明)"""
    try:
        fs = _face_feats(im)
        if not fs:
            return False, "本人確認: 顔なし"
        refs = [(n, ref_feat(n)) for n in split_names(names)[:3]]
        refs = [(n, r) for n, r in refs if r is not None]
        if not refs:
            return False, "本人確認: 照合用の顔写真なし"
        n, sim = max(((n, float(fs[0][1] @ r)) for n, r in refs), key=lambda t: t[1])
        return sim >= FACE_TH, f"本人確認 {n} {sim:.2f}"
    except Exception as e:
        return False, f"本人確認できない: {e}"


def subject_refs():
    return [(n, ref_feat(n)) for n in split_names(SUBJECT)[:3]]


def subject_on_main(fitted, info):
    """置き直した仕上がりで、よけた主役の顔（info の main_face_out）が本人照合で本人か → (OK?, 説明)"""
    try:
        import score_photo_face as spf
        box, n, sim = spf.identify_main(fitted, subject_refs())
        if box is None:
            return False, f"本人確認: {n}"
        mo = info.get("main_face_out")
        if mo and not spf.is_same_face(box, spf.main_out_box(mo)):
            return False, f"本人確認: 本人（{n} {sim:.2f}）がよけた顔と別の所にいる"
        return True, f"本人確認 {n} {sim:.2f}"
    except Exception as e:
        return False, f"本人確認できない: {e}"


def overlay_text(ocr, box):
    """ocr: 索引の [[x, y, w, h, 文字], ...]（写真比）・box: 切り抜き範囲（写真比 x0, y0, x1, y1）→ 焼き込み文字 or None"""
    x0, y0, x1, y1 = box
    for x, y, w, h, t in ocr:
        if x + w <= x0 or x >= x1 or y + h <= y0 or y >= y1:
            continue
        cy = (y + h / 2 - y0) / (y1 - y0)
        words = re.findall(r"[A-Za-z]{2,}", t)
        if cy < OVERLAY_EDGE or cy > 1 - OVERLAY_EDGE or (len(words) >= 2 and h >= OVERLAY_PHRASE_H):
            return t
    return None


def portrait_from(data, min_crop_h, focus_x=None, face_y=FACE_Y, face_max=None, ocr=None):
    """写真を顔基準で 9:16 に切る。条件を満たさなければ (None, 理由)。
    focus_x を渡すと、横の中心はその位置に固定する（顔検出は縦位置にだけ使う）。
    face_y: 顔の中心を仕上がりの上から何割に置くか。
    face_max: 切り抜いた結果、顔がこれより下になる（写真の端で寄せきれない）・顔が取れない写真は不採用"""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    sw, sh = im.size
    ch = min(sh, sw * 16 / 9)
    cw = ch * 9 / 16
    if ch < min_crop_h:
        return None, f"切り抜き高さ{ch:.0f}px<{min_crop_h}"
    face = detect_face(im, with_size=True)
    if focus_x is not None:
        fx = focus_x * sw
        fy = face[1] * sh if face and abs(face[0] - focus_x) < 0.1 else face_y * sh
        # 複数人の全身写真（メディアデーの撮影風景など）は人が小さく、見出しが体に重なる（362）。
        # 顔が MIN_FACE に届くまで寄る。ただし min_crop_h より粗くしない・横は元の4割より狭くしない（隣の人を切らない）
        if face and abs(face[0] - focus_x) < 0.1 and face[2] * sh / ch < MIN_FACE:
            ch = max(min(ch, face[2] * sh / MIN_FACE), min_crop_h, min(ch, sw * 0.4 * 16 / 9))
            cw = ch * 9 / 16
    elif not face:
        return None, "顔が検出できない"
    elif face[2] * sh / ch < MIN_FACE:
        return None, f"顔が小さい（{face[2] * sh / ch:.3f}<{MIN_FACE}）"
    else:
        fx, fy = face[0] * sw, face[1] * sh
    x = min(max(fx - cw / 2, 0), sw - cw)
    y = min(max(fy - face_y * ch, 0), sh - ch)
    if face_max is not None:
        if not face or (focus_x is not None and abs(face[0] - focus_x) >= 0.1):
            return None, "顔の位置が取れない"
        if (fy - y) / ch > face_max:
            return None, f"顔を上に寄せきれない（上から{(fy - y) / ch * 100:.0f}%）"
    if ocr:
        t = overlay_text(ocr, (x / sw, y / sh, (x + cw) / sw, (y + ch) / sh))
        if t:
            return None, f"文字入り「{t}」"
    out = im.crop((round(x), round(y), round(x + cw), round(y + ch))).resize((W, H), Image.LANCZOS)
    if SUBJECT:
        ok, why = subject_check(out, SUBJECT)
        if not ok:
            return None, why
    if PHOTO_FIT:
        fitted, info = PHOTO_FIT(im, focus_x)
        if fitted is None:
            return None, info
        fx0, fy0, fcw, fch = info["crop"]
        if ocr:
            t = overlay_text(ocr, (fx0 / sw, fy0 / sh, (fx0 + fcw) / sw, (fy0 + fch) / sh))
            if t:
                return None, f"顔よけの切り出しに文字入り「{t}」"
        if SUBJECT:
            ok, why = subject_on_main(fitted, info)  # 置き直した後も、よけた顔が主役本人か
            if not ok:
                return None, f"顔よけの切り出しで{why}"
        return fitted, f"元{sw}x{sh}→顔よけ切り抜き{fcw:.0f}x{fch:.0f}（拡大{info['zoom_vs_widest']}倍）"
    return out, f"元{sw}x{sh}→切り抜き{cw:.0f}x{ch:.0f}（顔 上から{(fy - y) / ch * 100:.0f}%）"


def route_hero_source(item):
    if GENERIC.search(item.get("photo_credit", "")):
        return None
    try:
        src = json.load(open(SOURCES, encoding="utf-8")).get(item["id"])
    except (FileNotFoundError, ValueError):
        src = None
    if not src:
        return None
    try:
        img, how = portrait_from(fetch(src["url"]), MIN_CROP_H_HERO)
    except Exception as e:
        log(f"  ① 取得失敗: {e}")
        return None
    if img is None:
        log(f"  ① 不採用: {how}")
        return None
    return img, src["credit"], f"hero_source {how}"


def route_commons(names, years, days=None):
    since = datetime.now(timezone.utc) - timedelta(days=days or 365 * years) if (days or years) else None
    span = f"直近{days}日" if days else ("直近%d年" % years if years else "年代不問")
    for name in names:
        last = name.split()[-1].lower()
        try:
            cands = search(f'"{name}"', 50)
        except Exception as e:
            log(f"  Commons 検索失敗 {name}: {e}")
            continue
        cands = [c for c in cands if eligible(c, since) and last in c["title"].lower()
                 and min(c["height"], c["width"] * 16 / 9) >= MIN_CROP_H]
        cands.sort(key=rank_key, reverse=True)
        log(f"  Commons「{name}」{span}: 候補{len(cands)}")
        for c in cands[:MAX_TRY]:
            try:
                data = fetch(c["url"])
            except Exception as e:
                log(f"    取得失敗 {c['title'][:50]}: {e}")
                continue
            ng = blur_ng(blur_score(data))
            if ng:
                log(f"    ボケNG({ng}) {c['title'][:50]}")
                continue
            img, how = portrait_from(data, MIN_CROP_H)
            if img is None:
                log(f"    不採用({how}) {c['title'][:50]}")
                continue
            credit = f"撮影: {c['artist'] or '不明'} / {c['license']}, via Wikimedia Commons"
            return img, credit, f"commons {c['title']} {c['taken']} {how}"
    return None


def source_url(aid):
    """記事ページ site/journal/NNN-*.html の外部リンク（フォント・自サイト・クレジット以外）＝ネタ元"""
    page = next((f for f in os.listdir(SITE_JOURNAL) if f.startswith(f"{aid}-") and f.endswith(".html")), None)
    if not page:
        return None
    html = open(os.path.join(SITE_JOURNAL, page), encoding="utf-8").read()
    for u in re.findall(r'href="(https?://[^"]+)"', html):
        if not NOT_SOURCE.search(u):
            return u
    return None


def source_key(url):
    """ESPN は URL の末尾（slug）が変わっても記事IDが同じなら同じページ"""
    m = ESPN_ID.search(url or "")
    return f"espn:{m.group(1)}" if m else url


def shared_sources(aid, url):
    """同じネタ元を指している別の記事の番号（まとめページ判定用）"""
    same, key = [], source_key(url)
    for f in os.listdir(SITE_JOURNAL):
        m = re.match(r"(\d{3})-.*\.html$", f)
        if m and m.group(1) != aid and source_key(source_url(m.group(1))) == key:
            same.append(m.group(1))
    return same


def read_url(url, timeout=60):
    """索引の url が手元のパス（PHOTOLIB_INDEX で見本を作る時）ならファイルを読む"""
    if os.path.isabs(url) and os.path.exists(url):
        return open(url, "rb").read()
    return http_get(url, timeout)


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def source_image(url):
    """ネタ元URL → (画像URL, クレジット, 撮影日 or None)。取れなければ None"""
    m = ESPN_ID.search(url)
    if m:
        # espn.com の記事ページはボット判定で空（202）が返るので公開ニュースAPIを使う
        d = json.loads(http_get(f"https://now.core.api.espn.com/v1/sports/news/{m.group(1)}"))
        imgs = (d.get("headlines") or [{}])[0].get("images") or []
        im = next((i for i in imgs if i.get("type") == "header"), imgs[0] if imgs else None)
        if not im or not im.get("url"):
            return None
        # r1723110_600x400_3-2.jpg → r1723110.jpg（原寸）
        full = re.sub(r"_\d+x\d+(_[\d-]+)?(\.jpg)$", r"\2", im["url"])
        dm = re.search(r"/photo/(\d{4})/(\d{2})(\d{2})/", full)
        taken = datetime(int(dm[1]), int(dm[2]), int(dm[3]), tzinfo=timezone.utc) if dm else None
        return full, im.get("credit") or "ESPN", taken
    html = http_get(url).decode("utf-8", "replace")
    og = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html) or \
        re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', html)
    if not og:
        return None
    host = urllib.parse.urlparse(url).netloc.replace("www.", "")
    return og.group(1), host, None


def route_source(item):
    aid = item["id"]
    url = source_url(aid)
    if not url:
        log("  ⓢ ネタ元リンクが記事に無い")
        return None
    same = shared_sources(aid, url)
    if same:
        log(f"  ⓢ 不採用: 同じネタ元を {' '.join(same)} も指している（まとめページ）{url}")
        return None
    try:
        got = source_image(url)
        if not got:
            log(f"  ⓢ ネタ元に画像が無い: {url}")
            return None
        img_url, credit, taken = got
        if taken and item.get("date"):
            art = datetime.fromisoformat(item["date"][:10]).replace(tzinfo=timezone.utc)
            if (art - taken).days >= SOURCE_MAX_AGE:
                log(f"  ⓢ 不採用: 写真が古い（{taken:%Y-%m-%d}・記事 {item['date'][:10]}）{img_url}")
                return None
        img, how = portrait_from(http_get(img_url, 60), MIN_CROP_H_SOURCE)
    except Exception as e:
        log(f"  ⓢ 取得失敗 {url}: {e}")
        return None
    if img is None:
        log(f"  ⓢ 不採用: {how} {img_url}")
        return None
    return img, f"写真: {credit}", f"source {img_url} {how}"


def is_mediaday(item):
    text = " ".join([item.get("headline", ""), item.get("excerpt", "")] + list(item.get("points") or []))
    return bool(MEDIADAY.search(text))


def route_fresh(names):
    """メディアデー記事: 新ユニフォーム姿が写っている見込みの高い、撮影が新しい Commons 写真だけを探す"""
    log(f"  メディアデー記事: Commons で直近{FRESH_DAYS}日の新しい写真を探す")
    got = route_commons(names, 0, days=FRESH_DAYS)
    if got:
        img, credit, route = got
        return img, credit, f"mediaday_fresh {route}"
    log("  新しい写真なし → 従来の順で探す")
    return None


def norm_name(s):
    """選手名の照合用（アクセント・大文字小文字・記号を落とす: Jokić → nikolajokic）"""
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def split_names(names):
    """subject は ["A|B"] のように1要素に複数名が入っていることがある"""
    return [p.strip() for n in names or [] for p in n.split("|") if p.strip()]


def library_used(status, exclude_aid=None):
    """video_status.json → ライブラリ写真の key ごとの使用回数（作り直す記事自身の分は数えない）"""
    used = Counter()
    for aid, st in (status or {}).items():
        route = st.get("route") or ""
        if aid != exclude_aid and route.startswith("library "):
            used[route.split()[1]] += 1
        m = re.search(r" player=(\S+)$", route)  # KICKS 記事の背景に敷いた着用選手の写真
        if aid != exclude_aid and m:
            used[m.group(1)] += 1
    return used


def group_focus_x(data):
    """複数人の写真: 大きい顔（最大の顔の半分以上の幅）全員の横位置の中央（0〜1）。取れなければ None。
    detect_face は一番大きい顔しか返さないので、2ショットで主役が端にいると主役が切れる（Curry×Lendeborg で発生）"""
    try:
        import cv2, numpy as np
        from pick_commons_photo import YUNET, FACE_SCORE, FACE_LONG
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        s = min(1.0, FACE_LONG / max(im.size))
        if s < 1.0:
            im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        arr = np.ascontiguousarray(np.asarray(im)[:, :, ::-1])
        det = cv2.FaceDetectorYN.create(YUNET, "", (arr.shape[1], arr.shape[0]), score_threshold=FACE_SCORE)
        _, faces = det.detect(arr)
    except Exception:
        return None
    if faces is None or len(faces) < 2:
        return None
    big = max(f[2] for f in faces)
    xs = [(f[0] + f[2] / 2) / arr.shape[1] for f in faces if f[2] >= big * 0.5]
    return (min(xs) + max(xs)) / 2 if len(xs) >= 2 else None


def route_library(names, item, used=None, face_y=FACE_Y, face_max=None):
    """NBA写真ライブラリ（チーム公式IG）から記事の選手の写真を選び、顔基準で縦に切る"""
    try:
        lib = json.load(open(LIBRARY, encoding="utf-8")).get("items") or []
    except (FileNotFoundError, ValueError):
        log("  Ⓛ ライブラリ索引が無い")
        return None
    used = used or Counter()
    mediaday = is_mediaday(item)
    want = [norm_name(n) for n in split_names(names)]
    best = {}  # key → (候補の並び順キー, 写真)
    skipped = Counter()
    for e in lib:
        if HEADSHOT.search(e.get("url", "")) or HEADSHOT.search(e.get("source_url", "")):
            continue
        tier = None
        if SCORE_PICK:
            import score_photo_pick as spk
            try:
                tier = spk.tier_of(datetime.fromisoformat(e.get("date", "")[:10]).date(), SCORE_PICK)
            except ValueError:
                tier = None
            if tier is None:
                continue
        if e.get("text") or (OVERLAY_ACCOUNTS.search(e.get("credit") or "") and e.get("text") is not False):
            continue
        if "ocr" not in e and e.get("team") not in KICKS_LIBRARY_TEAMS:
            continue  # 文字の有無を確かめていない写真は使わない
        ps = {norm_name(p) for p in e.get("players") or []}
        rank = next((i for i, n in enumerate(want) if n in ps), None)
        if rank is None:
            continue
        # 未使用 → 記事の主役順 → 使った回数が少ない → 1人だけの写真 → メディアデー記事ならメディアデーの写真 → 新しい順
        # （主役の写真が使い切りなら、記事に出てくる2人目以降の未使用の写真を先に使う）
        n_used = used.get(e["key"], 0)
        # @nba（リーグ公式）の投稿は写真に大きな文字を載せた加工画像が多いので、チーム公式の後に回す
        # ESPN 由来（espn-*）は日付が「記事の日付」で、写真は移籍前のことがある（362 クリッパーズ記事に
        # レイカーズ時代の八村が出た）。使い回しになってもチーム公式IGの写真を先にする。
        order = (tier or 0, e.get("team") in KICKS_LIBRARY_TEAMS, e["key"].startswith("espn-"), n_used > 0, rank, n_used, len(ps) > 1, (e.get("credit") or "").startswith("nba "),
                 mediaday and e.get("event") not in LIBRARY_MEDIADAY_EVENTS,
                 -int(re.sub(r"\D", "", e.get("date", "")) or 0))
        best[e["key"]] = (order, e)
    cands = [e for _, e in sorted(best.values(), key=lambda t: t[0])]
    log(f"  Ⓛ ライブラリ「{' / '.join(split_names(names))}」: 候補{len(cands)}")
    if SCORE_PICK:
        import score_photo_pick as spk
        ok = []
        for e in cands:
            why = spk.meta_ng(e, SCORE_PICK)
            if why:
                log(f"    不採用（その試合の写真の条件: {why}）{e['key']}")
            else:
                ok.append(e)
        cands = ok
    for e in cands[:MAX_TRY]:
        try:
            data = read_url(e["url"])
            if SCORE_PICK:
                why, rec = spk.image_ng(spk.load(data), SCORE_PICK, e.get("ocr"), e.get("ps"))
                if why:
                    log(f"    不採用（その試合の写真の条件: {why}）{e['key']} {rec}")
                    continue
            # 複数人の写真は顔の並びの中央で切る（一番大きい顔＝主役とは限らない）
            fx = group_focus_x(data) if len(e.get("players") or []) > 1 else None
            img, how = portrait_from(data, MIN_CROP_H_SOURCE, fx, face_y, face_max, e.get("ocr"))
        except Exception as ex:
            log(f"    取得失敗 {e['key']}: {ex}")
            continue
        if img is None:
            log(f"    不採用({how}) {e['key']}")
            continue
        tag = ""
        if SCORE_PICK:
            t = spk.tier_of(datetime.fromisoformat(e["date"][:10]).date(), SCORE_PICK)
            tag = f" [{SCORE_PICK['windows'][t][3]}・投稿 {e.get('source_url', '')}]"
        return img, f"写真: {e['credit']}", f"library {e['key']} {e.get('event', '')} {e.get('date', '')} {how}{tag}"
    return None


ESPN_PHOTO_DATE = re.compile(r"/photo/(\d{4})/(\d{2})(\d{2})/")


def espn_athlete_id(name):
    d = json.loads(http_get("https://site.web.api.espn.com/apis/common/v3/search?query="
                            + urllib.parse.quote(name) + "&type=player&limit=5"))
    return next((it["id"] for it in d.get("items") or []
                 if it.get("league") == "nba" and norm_name(it.get("displayName")) == norm_name(name)), None)


def espn_scores():
    """Mac 側（photo_score.py）が写真索引に前もって書いた ESPN 写真の点数 {url: ps}。無ければ {}"""
    try:
        return json.load(open(LIBRARY, encoding="utf-8")).get("espn_scores") or {}
    except (FileNotFoundError, ValueError):
        return {}


def espn_candidates(name, item):
    """ESPN の選手関連記事（得点型はその試合のページも）の写真のうち、写真説明に姓があり日付が条件に合うもの
    → (候補 {元サイズの url: (撮影日, credit)} の並べた list, 取れた/取れないのログ用の文字)。
    Mac 側の photo_score.py が同じ候補に前もって点数を付けるため、route_espn_athlete から切り出した"""
    art = datetime.fromisoformat((item.get("date") or datetime.now().isoformat())[:10]).replace(tzinfo=timezone.utc)
    pid = espn_athlete_id(name)
    if not pid:
        return None
    try:
        news = json.loads(http_get(f"https://now.core.api.espn.com/v1/sports/news?athletes={pid}&limit=50"))
    except Exception as e:
        if not SCORE_PICK:
            raise
        log(f"  Ⓔ 取得失敗 {name}: {e}")
        news = {}  # 得点型は選手のニュースが取れなくても、その試合のページの写真は見る
    last = name.split()[-1].lower()
    cands = {}
    heads = list(news.get("headlines") or [])
    if SCORE_PICK and SCORE_PICK.get("event"):
        import score_photo_pick as spk
        try:  # その試合の ESPN ページに載っている写真も候補にする
            heads.append({"images": spk.game_summary_images(SCORE_PICK["event"])})
        except Exception as e:
            log(f"  Ⓔ 試合ページの写真が取れない: {e}")
    for h in heads:
        for im in h.get("images") or []:
            url, cap = im.get("url") or "", (im.get("caption") or "").lower()
            if SCORE_PICK:  # 写真説明が空で name/alt に選手名だけ入っていることが多い
                cap = " ".join(str(im.get(k) or "") for k in ("caption", "name", "alt")).lower()
            dm = ESPN_PHOTO_DATE.search(url)
            if not dm or last not in cap:
                continue
            taken = datetime(int(dm[1]), int(dm[2]), int(dm[3]), tzinfo=timezone.utc)
            if (art - taken).days >= SOURCE_MAX_AGE:
                continue
            if SCORE_PICK:
                import score_photo_pick as spk
                # ESPN の写真URLの日付は載せた日（米国）。その試合〜翌々日（無ければ直近の試合）の写真だけ
                if spk.tier_of(taken.date(), SCORE_PICK) is None:
                    continue
            full = re.sub(r"_\d+x\d+(_[\d-]+)?(\.jpg)$", r"\2", url)
            cands[full] = (taken, im.get("credit") or "ESPN")
    key = (lambda t: (-__import__("score_photo_pick").tier_of(t[1][0].date(), SCORE_PICK), t[1][0])) if SCORE_PICK \
        else (lambda t: t[1][0])
    return sorted(cands.items(), key=key, reverse=True)[:MAX_TRY]


def route_espn_athlete(names, item):
    """Ⓔ ESPN の選手関連記事の写真から、写真説明に選手の姓が入っている写真（＝本人が写っている）を新しい順に使う。
    2026-10-05 クリス指示「八村君のゲームだったら…彼の写真…いろんなところで出回ってんのに
    フリーの画像を入れちゃうってことはもうほぼナンセンス」で設置。古い写真（移籍前の恐れ）は使わない"""
    eps = espn_scores() if SCORE_PICK else {}
    for name in split_names(names)[:2]:
        try:
            cands = espn_candidates(name, item)
        except Exception as e:
            log(f"  Ⓔ 取得失敗 {name}: {e}")
            continue
        if cands is None:
            log(f"  Ⓔ ESPN に選手が見つからない: {name}")
            continue
        log(f"  Ⓔ ESPN「{name}」: 写真説明に名前があり直近{SOURCE_MAX_AGE}日の写真 {len(cands)}枚")
        for full, (taken, credit) in cands:
            try:
                data = http_get(full, 60)
                if SCORE_PICK:
                    import score_photo_pick as spk
                    why, rec = spk.image_ng(spk.load(data), SCORE_PICK, None, eps.get(full))
                    if why:
                        log(f"    不採用（その試合の写真の条件: {why}）{full} {rec}")
                        continue
                img, how = portrait_from(data, MIN_CROP_H_SOURCE)
            except Exception as e:
                log(f"    取得失敗 {full}: {e}")
                continue
            if img is None:
                log(f"    不採用({how}) {full}")
                continue
            return img, f"写真: {credit}", f"espn_athlete {full} {taken:%Y-%m-%d} {how}"
    return None


# ── KICKS（スニーカー記事）: その靴そのものの画像を上段に全体表示する ──
# 2026-10-05 クリス指示「何より靴のデザインが載ってない画像としてもうそれはありえない…
# フリーなんか使わないでほしい絶対に探してきてほしいその対象となるシューズを」。
# 切り抜かず（靴が切れない）に上段の箱へ収め、残りは同じ写真をぼかして暗くしたもので埋める。
# 文字（見出し・本文）は下寄せなので、上段の箱とは重ならない。
KICKS_BOX = (150, 930)     # 靴を置く上段の箱（上端y, 下端y）
KICKS_MIN_W = 700          # これより小さい画像は粗いので使わない
# 2026-10-06 クリス指示「KICKS 記事の背景を、その靴を履いている選手の写真にする」。
# 記事の subject（LeBron 24 → LeBron James 等）の写真がライブラリにあれば、ぼかしの代わりに全面に敷く。
# 顔を上に寄せ（KICKS_PLAYER_FACE_Y）、靴はその下の箱（KICKS_PLAYER_BOX）へ＝顔・靴・文字が重ならない。
# 靴の画像が無い時に選手写真だけで出すことはしない（靴のデザインが載っていないのは不可）。
KICKS_PLAYER_FACE_Y = 0.12
KICKS_PLAYER_FACE_MAX = 0.18  # 写真の端で顔をここより上に寄せきれない写真は使わない（靴で顔が隠れる）
KICKS_PLAYER_BOX = (480, 930)
KICKS_PLAYER_DIM = 0.6     # 選手写真の明るさ（靴と文字を立たせる）
SKU = re.compile(r"品番\s*([A-Z0-9]{2,}-[A-Z0-9]{3})")
KICKS_HOSTS = {"sneakernews.com": "Sneaker News", "nicekicks.com": "Nice Kicks", "hypebeast.com": "Hypebeast",
               "sneakerfiles.com": "Sneaker Files", "kicksonfire.com": "KicksOnFire", "complex.com": "Complex",
               "solecollector.com": "Sole Collector", "highsnobiety.com": "Highsnobiety"}


def is_shoe_release(item):
    """新作・復刻など「特定の靴」の記事か（品番が書いてある）。契約・着用ニュースは選手の写真でよい"""
    return bool(SKU.search(" ".join([item.get("headline", ""), item.get("excerpt", "")])))


def kicks_layout(data, player_bg=None):
    """player_bg: 着用選手の縦写真（W x H・顔が上寄り）。あれば暗くして全面に敷き、靴は下の箱へ"""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if im.width < KICKS_MIN_W:
        return None, f"画像が小さい（幅{im.width}px<{KICKS_MIN_W}）"
    if player_bg is not None:
        top, bottom = KICKS_PLAYER_BOX
        bg = Image.eval(player_bg, lambda v: int(v * KICKS_PLAYER_DIM))
    else:
        top, bottom = KICKS_BOX
        bg = ImageOps.fit(im, (W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(45))
        bg = Image.eval(bg, lambda v: int(v * 0.55))
    s = min(W / im.width, (bottom - top) / im.height)
    fg = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, top + (bottom - top - fg.height) // 2))
    return bg, f"元{im.width}x{im.height}→上段{fg.width}x{fg.height}"


def kicks_source_image(url):
    """ネタ元のメイン画像（＝記事の靴）。Sneaker News は Cloudflare でページが読めないので WordPress の公開APIで引く"""
    from pick_product_photo import fetch_page
    host = urllib.parse.urlparse(url).netloc.replace("www.", "")
    if host == "sneakernews.com":
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        body, _ = fetch_page(f"https://sneakernews.com/wp-json/wp/v2/posts?slug={slug}"
                             "&_fields=jetpack_featured_media_url")
        posts = json.loads(body or "[]")
        img = posts[0].get("jetpack_featured_media_url") if posts else None
    else:
        html, _ = fetch_page(url)
        og = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html) or \
            re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', html)
        img = unescape(og.group(1)) if og else None
    return (img, KICKS_HOSTS.get(host, host)) if img else None


def kicks_official(item, tmp):
    """ブランド公式の商品画像（pick_product_photo.py）。品番かカラー名が記事と一致した時だけ使う"""
    import subprocess
    head = item.get("headline", "")
    model = re.match(r"[A-Za-z0-9 .'&×x/+-]+", head)
    color = re.search(r"「([^」]+)」", head)
    terms = [t.strip() for t in [model.group(0) if model else "", color.group(1) if color else ""] if t.strip()]
    if not terms:
        return None, "モデル名が見出しから取れない"
    sku = SKU.search(" ".join([head, item.get("excerpt", "")]))
    cmd = [sys.executable, os.path.join(HERE, "pick_product_photo.py"), *terms, "--out", tmp]
    if sku:
        cmd += ["--sku", sku.group(1)]
    if os.path.exists(tmp):
        os.remove(tmp)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not os.path.exists(tmp):
        return None, f"公式画像なし（exit {r.returncode}）{terms}"
    if "別カラー" in r.stdout or "品番未指定。" in r.stdout:
        return None, f"公式画像が記事と同じカラーと確認できない {terms}"
    label = re.search(r"CREDIT: 画像: ([^(（]+)", r.stdout)
    return open(tmp, "rb").read(), (label.group(1).strip() if label else "ブランド公式")


def kicks_player(item, used=None):
    """着用選手（記事の subject）の写真をライブラリから縦に切って返す。(img, クレジット, key) か None"""
    names = [s for s in item.get("subject") or [] if s.strip()]
    if not names:
        return None
    got = route_library(names, item, used, face_y=KICKS_PLAYER_FACE_Y, face_max=KICKS_PLAYER_FACE_MAX)
    if not got:
        log(f"  Ⓚ 着用選手の写真がライブラリに無い: {' / '.join(names)}（ぼかし背景にする）")
        return None
    img, credit, route = got
    return img, re.sub(r"^写真[:：]\s*", "", credit), route.split()[1]


def kicks_credit(shoe, player):
    return f"写真: {shoe} / {player[1]}" if player else f"写真: {shoe}"


def kicks_route(route, player):
    return f"{route} player={player[2]}" if player else route


def route_kicks(item, used=None):
    player = kicks_player(item, used)
    pbg = player[0] if player else None
    url = source_url(item["id"])
    if url and not shared_sources(item["id"], url):
        try:
            got = kicks_source_image(url)
            if got:
                from pick_product_photo import fetch as curl_fetch
                img, how = kicks_layout(curl_fetch(got[0], 60), pbg)
                if img is not None:
                    return img, kicks_credit(got[1], player), kicks_route(f"kicks_source {got[0]} {how}", player)
                log(f"  Ⓚ ネタ元の画像 不採用: {how} {got[0]}")
            else:
                log(f"  Ⓚ ネタ元に画像が無い: {url}")
        except Exception as e:
            log(f"  Ⓚ ネタ元 取得失敗 {url}: {e}")
    try:
        data, credit = kicks_official(item, os.path.join("/tmp", f"kicks-{item['id']}-official.jpg"))
    except Exception as e:
        data, credit = None, f"失敗: {e}"
    if data is not None:
        img, how = kicks_layout(data, pbg)
        if img is not None:
            return img, kicks_credit(credit, player), kicks_route(f"kicks_official {how}", player)
        log(f"  Ⓚ ブランド公式 不採用: {how}")
    else:
        log(f"  Ⓚ ブランド公式 {credit}")
    return route_kicks_library(item, player)


KICKS_STOP = {"nike", "jordan", "air", "adidas", "new", "balance", "puma", "the", "x", "×", "and", "&", "low", "mid", "high", "og"}


def kicks_words(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in KICKS_STOP]


def route_kicks_library(item, player=None):
    """Ⓚ SLAM KICKS（@slamkicks）の写真から、キャプションに記事の靴のモデル名（とカラー名）が全部入っている写真を使う。
    品番つきの新作記事でカラー名が見出しにある時は、カラー名まで一致した写真だけ（別カラーを出さない）"""
    try:
        lib = json.load(open(LIBRARY, encoding="utf-8")).get("items") or []
    except (FileNotFoundError, ValueError):
        return None
    head = item.get("headline", "")
    model = re.match(r"[A-Za-z0-9 .'&×x/+-]+", head)
    color = re.search(r"「([^」]+)」", head)
    mw = kicks_words(model.group(0)) if model else []
    cw = kicks_words(color.group(1)) if color else []
    if not mw:
        log("  Ⓚ SLAM KICKS: モデル名が見出しから取れない")
        return None
    need_color = bool(cw) and is_shoe_release(item)
    cands = []
    for e in lib:
        if e.get("team") not in KICKS_LIBRARY_TEAMS or not e.get("caption"):
            continue
        cap = set(re.findall(r"[a-z0-9]+", e["caption"].lower()))
        if not all(w in cap for w in mw):
            continue
        hit_color = bool(cw) and all(w in cap for w in cw)
        if need_color and not hit_color:
            continue
        cands.append(((not hit_color, -int(re.sub(r"\D", "", e.get("date", "")) or 0)), e))
    log(f"  Ⓚ SLAM KICKS「{' '.join(mw)}{' / ' + ' '.join(cw) if cw else ''}」: 候補{len(cands)}")
    for _, e in sorted(cands, key=lambda t: t[0])[:MAX_TRY]:
        try:
            img, how = kicks_layout(http_get(e["url"], 60), player[0] if player else None)
        except Exception as ex:
            log(f"    取得失敗 {e['key']}: {ex}")
            continue
        if img is not None:
            return (img, kicks_credit(e.get('credit') or 'SLAM KICKS', player),
                    kicks_route(f"kicks_library {e['key']} {e.get('date', '')} {how}", player))
        log(f"    不採用({how}) {e['key']}")
    return None


FREE_PHOTO = re.compile(r"Wikimedia|Commons|CC0|CC BY|Unsplash|Pexels|Flickr|パブリックドメイン", re.I)


class NoPhoto(Exception):
    """権利フリー以外で記事に合う写真が見つからない（＝フリー画像で出さず、動画は作らない）"""


class HeavyNews(NoPhoto):
    """重いニュースで静かなBGMが無い。NoPhoto と同じく記録して飛ばす（投稿しない）"""


def route_generic_fallback(item):
    """記事が汎用イメージ写真を使っている（＝記事専用のヒーローが無い）場合。

    記事と同じ写真の縦版をフル画面で敷く。記事側は横長（1600x900）をそのまま使うので
    `journal-NNN-hero.jpg` が作られず、⑤が空振りして真っ黒になっていた（2026-09-20 に64本中16本）。
    どの写真かは記事の `photo_credit` の撮影者名で一意に決まる。
    """
    want = video_credit(item.get("photo_credit", ""))
    key = next((k for k, v in FALLBACKS.items() if v["credit"] == want), None)
    if key is None:
        key = sorted(FALLBACKS)[int(item["id"]) % len(FALLBACKS)]
        log(f"  ⑥ 記事の写真を特定できないので {key} を使う: {want or '（クレジットなし）'}")
    path = os.path.join(FALLBACK_DIR, f"{key}.jpg")
    if not os.path.exists(path):
        log(f"  ⑥ 縦版が無い（make_video_fallbacks.py を実行）: {path}")
        return None
    # 写真は記事のクレジットで決まる＝選べないので、絵が完全に同じ動画が続かないよう
    # 記事番号で切り出し窓を左/中/右にずらす（常備画像は画面より 360px 横に広い・拡大なし）
    im = Image.open(path).convert("RGB")
    pan = (0.0, 0.5, 1.0)[int(item["id"]) % 3]
    x = round((im.width - W) * pan)
    img = im.crop((x, 0, x + W, H)) if im.width > W else im.resize((W, H), Image.LANCZOS)
    return img, FALLBACKS[key]["credit"], f"fallback {key} pan={pan}"


def route_hero_blur(item):
    hero = os.path.join(ROOT, "site", "assets", f"journal-{item['id']}-hero.jpg")
    if not os.path.exists(hero):
        return None
    im = Image.open(hero).convert("RGB")
    bg = ImageOps.fit(im, (W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(40))
    bg = Image.eval(bg, lambda v: int(v * 0.6))
    fg = im.resize((W, round(im.height * W / im.width)), Image.LANCZOS)
    bg.paste(fg, (0, 300))
    credit = GENERIC.sub("", item.get("photo_credit", "")).lstrip("（）)。 ")
    credit = re.sub(r"^[^。]*（本文とは直接関係ありません）。", "", credit)
    return bg, credit, "hero_blur"


def video_credit(credit):
    """記事の写真クレジット「アンソニー・エドワーズ。撮影: 〜」から被写体名を落として動画用に短くする"""
    m = re.search(r"(撮影|画像|写真)[:：].*$", credit or "")
    return m.group(0) if m else (credit or "")


# item["video"] の型ごとの必須キーと行数上限（journal_video/src/props.ts と揃える）
TEMPLATES = {
    "score": {"required": ("player", "points"), "lists": {"stats": 5}},
    "quote": {"required": ("quote", "speaker"), "lists": {"quote": 8}},
    "ranking": {"required": ("title", "rows"), "lists": {"rows": 10}},
}
TEMPLATE_KEYS = {
    "score": ("player", "opponent", "points", "unit", "stats", "label"),
    "quote": ("quote", "speaker", "speakerNote", "label"),
    "ranking": ("title", "subtitle", "rows", "total", "label"),
}


def template_props(video):
    """item["video"] → 新しい型の props。使えなければ (None, 理由)。自動なので止めずにニュース型へ戻す"""
    if not video:
        return None, "video 指定なし"
    t = video.get("template")
    spec = TEMPLATES.get(t)
    if not spec:
        return None, f"未知の template: {t}"
    for k in spec["required"]:
        if video.get(k) in (None, "", []):
            return None, f"{t}: {k} が空"
    for k, cap in spec["lists"].items():
        v = video.get(k, [])
        if not isinstance(v, list) or len(v) > cap:
            return None, f"{t}: {k} は最大{cap}行の配列"
    if t == "score" and not isinstance(video["points"], (int, float)):
        return None, "score: points が数値でない"
    if t == "ranking" and not all(isinstance(r, dict) and r.get("name") and r.get("value")
                                  for r in video["rows"]):
        return None, "ranking: rows の各行に name と value が要る"
    props = {"template": t}
    props.update({k: video[k] for k in TEMPLATE_KEYS[t] if k in video})
    return props, t


def route_override(aid):
    if aid not in PHOTO_OVERRIDES:
        return None
    img_url, credit, *focus = PHOTO_OVERRIDES[aid]
    try:
        data = http_get(img_url, 60) if img_url.startswith("http") else open(os.path.join(os.path.dirname(os.path.abspath(__file__)), img_url), "rb").read()
        img, how = portrait_from(data, MIN_CROP_H_SOURCE, *focus)
    except Exception as e:
        log(f"  ⓞ 取得失敗 {img_url}: {e}")
        return None
    if img is None:
        log(f"  ⓞ 不採用: {how} {img_url}")
        return None
    return img, f"写真: {credit}", f"override {img_url} {how}"


# ---------------- 得点の型 V2（試合映像が背景・2026-12-06 クリス選択「案1 全自動」） ----------------
# Mac の score_clip.py が作った記録（score_clips/<id>.json・ok=true）がある記事だけ V2（template "score2"）で作る。
# 無い・不合格の記事は従来の写真版（クリス選択「取れない日＝今の写真版で出す」）。
# 値は正本 journal_video/スコアリール_ルール.md と確定5本の props（BGM・ティック・ロゴ・高さ70）に合わせる。
SCORE_CLIPS = os.environ.get("SCORE_CLIPS_DIR") or os.path.join(HERE, "score_clips")   # 検証用に置き場所を変えられる


def route_photo(aid, item, names, kicks, used):
    """写真の経路（順番は従来のまま）。"""
    got = route_override(aid)
    if SCORE_PICK:
        # 得点型の写真版: その試合の写真が日付で確かめられる経路だけ（ライブラリ＝投稿日・ESPN＝写真URLの日付）。
        # ネタ元・ヒーローの写真は撮影日が分からないので使わない
        return got or (route_library(names, item, used) if names else None) or \
            (route_espn_athlete(names, item) if names else None)
    if not got and kicks:
        got = route_kicks(item, used)
    if not got and not (kicks and is_shoe_release(item)):
        if names:
            got = route_library(names, item, used) or route_espn_athlete(names, item)
        got = got or route_source(item)
        if not got and not FREE_PHOTO.search(item.get("photo_credit", "")):
            got = route_hero_source(item)
    return got


# クレジットの文字は写真が決まるまで分からないので、置き方を決める時は画面の幅いっぱいの仮の文字で測る（広い側＝安全側）。
# 写真が決まったら本当のクレジットで測り直して確かめる（photo_face_verify）
FACE_FIT_CREDIT = "写真: " + "W" * 120


# ---------------- 写真版も得点の型 V2（ScoreVideoV2）で出す ----------------
# 2026-12-07 クリス（写真版 v6 を見て）「ただサイズとか音とかはダメだよ」＋メイン追加指示「正本 R1〜R20 全部に合わせる」。
# 写真版は旧テンプレ ScoreVideo（文字が小さい・BGM bgm_score・ティックなし・ロゴ小）で出ていた。
# 文字・影・暗転・音・ロゴ・タイミングは確定5本と同じ ScoreVideoV2（テンプレは変えない＝正本 R19）で描き、
# 背景は「顔よけで置いた写真」を旧 ScoreVideo と同じ Ken Burns（1.00→1.06）で動かした映像にする（写真の選び方・置き方は変えない）。
# 値は正本 journal_video/スコアリール_ルール.md と確定5本の props（BGM・ティック・ロゴ・高さ70）。wt_v2 の score2 と同じ値。
SCORE_V2_BGM = "audio/kings_rising.mp3"          # R20（確定5本と同じファイル）
SCORE_V2_TICK = "audio/count_tick_v13c.wav"      # R17（音色 C・countHit は入れない）
SCORE_V2_LOGO = "assets/610journal-logo-white.png"  # R13（本番の白ロゴ 2650x600）
SCORE_V2_LOGO_RATIO = round(2650 / 600, 4)


SCORE_CLIP_TAG = "score-clips"   # score_clip.py REL_TAG と同じ


def _release_get(asset, dest, tag=SCORE_CLIP_TAG):
    """Release の添付ファイルを gh で取る（Actions は GH_TOKEN・手元は gh のログイン）。取れたら True"""
    import subprocess
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        r = subprocess.run(["gh", "release", "download", tag, "-p", asset, "-O", dest, "--clobber"],
                           capture_output=True, text=True, timeout=180, cwd=ROOT)
    except Exception:  # noqa: BLE001
        return False
    return r.returncode == 0 and os.path.exists(dest)


def route_clip(item):
    """score_clips/<id>.json（ok=true）→ (public 相対の clip, コマ数, 記録)。使えなければ None"""
    if (item.get("video") or {}).get("template") != "score":
        return None
    p = os.path.join(SCORE_CLIPS, f"{item['id']}.json")
    if not os.path.exists(p) and not os.environ.get("SCORE_CLIPS_DIR"):
        _release_get(f"{item['id']}.json", p)   # Mac の score_clip.py --publish が置いた記録（#36d）
    if not os.path.exists(p):
        log("  V2: 試合映像の記録なし → 写真版")
        return None
    rec = json.load(open(p, encoding="utf-8"))
    if not rec.get("ok"):
        log(f"  V2: 試合映像が使えない（{rec.get('why', '')[:120]}）→ 写真版")
        return None
    rel = f"video/auto/{item['id']}.mp4"
    dest = os.path.join(VIDEO, "public", rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    src = rec.get("clip", "")
    try:
        if rec.get("clip_release"):
            cr = rec["clip_release"]
            if not _release_get(cr["asset"], dest, cr.get("tag", SCORE_CLIP_TAG)):
                raise RuntimeError(f"Release {cr} を取れない")
        elif src.startswith("http"):
            with open(dest, "wb") as f:
                f.write(http_get(src, 120))
        elif os.path.exists(src):
            import shutil
            shutil.copyfile(src, dest)
        else:
            log(f"  V2: clip の実体が無い（{src}）→ 写真版")
            return None
    except Exception as e:
        log(f"  V2: clip を取れない（{e}）→ 写真版")
        return None
    return rel, int(rec["checks"]["frames"]), rec


def score_v2_props(item, rel, frames, rec):
    v = item["video"]
    label = v.get("label")
    if not label:
        d = datetime.fromisoformat(rec["game"]["date_et"])
        label = f"{d:%b}".upper() + f" {d.day}, {d.year}"  # 確定5本と同じ形（例 NOV 29, 2026）
    return {
        "template": "score2",
        "label": label,
        "player": v["player"],
        "opponent": v.get("opponent"),
        "points": v["points"],
        "unit": v.get("unit", "PTS"),
        "stats": v.get("stats", []),
        "video": rel,
        "faces": {"width": 1080, "height": 1920, "frames": []},
        "durationInFrames": frames,          # R19: 尺は背景映像に合わせる
        "countTick": SCORE_V2_TICK,
        "brandTag": {"type": "logo", "src": SCORE_V2_LOGO, "heightPx": 70},
        "logoRatio": SCORE_V2_LOGO_RATIO,
        "overlayOnly": False,
        "bgm": SCORE_V2_BGM,
    }


def score_photo_frames(n_stats):
    """写真版の尺（コマ）。写真にはハイライトの長さが無いので、旧 ScoreVideo と同じ尺
    （timeline.ts computeScoreDuration＝ロゴが出きってから OUTRO_HOLD 3秒）を durationInFrames に入れる（R19）。"""
    import subprocess
    js = ('import {computeScoreDuration, sec} from "./src/timeline"; '
          f'console.log(sec(computeScoreDuration({int(n_stats)})))')
    out = subprocess.run(["npx", "tsx", "-e", js], cwd=VIDEO, check=True, capture_output=True, text=True)
    return int(out.stdout.strip().splitlines()[-1])


def score_photo_label(video, pick):
    """ラベル: ig_queue の label があればそれ、無ければ試合日（確定5本・score2 と同じ形 例 NOV 29, 2026）"""
    if video.get("label"):
        return video["label"]
    d = (pick or {}).get("game")
    if not d:
        return None
    return f"{d:%b}".upper() + f" {d.day}, {d.year}"


def score_photo_props(video, pick, video_rel=None):
    """得点型の写真版の書き出し props（template score2）。video_rel は背景映像（public 相対）。"""
    stats = video.get("stats", [])
    props = {
        "template": "score2",
        "player": video["player"],
        "opponent": video.get("opponent"),
        "points": video["points"],
        "unit": video.get("unit", "PTS"),
        "stats": stats,
        "video": video_rel or "video/auto/_mask_black.mp4",
        "faces": {"width": 1080, "height": 1920, "frames": []},
        "durationInFrames": score_photo_frames(len(stats)),
        "countTick": SCORE_V2_TICK,
        "brandTag": {"type": "logo", "src": SCORE_V2_LOGO, "heightPx": 70},
        "logoRatio": SCORE_V2_LOGO_RATIO,
        "overlayOnly": False,
        "bgm": SCORE_V2_BGM,
    }
    label = score_photo_label(video, pick)
    if label:
        props["label"] = label
    return props


def photo_face_setup(video, pick=None):
    """得点型なら、文字の範囲（全コマ）を測って PHOTO_FIT を入れる。得点型でなければ None。
    文字は書き出しと同じ ScoreVideoV2（score_photo_props）で測る。"""
    props, _ = template_props(video)
    if not props or props.get("template") != "score":
        return None
    import score_photo_face as spf
    v2 = score_photo_props(video, pick)
    masks = spf.dilate(spf.text_masks(v2))
    union = masks.any(axis=0)
    st = {"spf": spf, "union": union, "fits": {}, "v2": v2}

    def _fit(im, focus_x=None):
        main = None
        if SUBJECT:
            # 文字をよけるのは本人照合で本人と判定された主役の顔だけ。特定できない写真は使わない
            # （2026-12-07 メイン判断: どれが本人か分からないままでは顔をよけたと言えない）
            main, n, sim = spf.identify_main(im, subject_refs(), spf.detect_faces(im))
            if main is None:
                return None, f"本人照合で主役の顔が特定できない（{n}）"
        out, info = spf.fit(im, union, focus_x=focus_x, main=main)
        if out is not None and main is not None:
            info["subject_match"] = f"{n} {sim:.2f}"
        if out is not None:
            st["fits"][id(out)] = (out, info)
        return out, info

    globals()["PHOTO_FIT"] = _fit
    log(f"  写真版の顔よけ: 文字の範囲を {masks.shape[0]}コマぶん測った")
    return st


def photo_face_finish(got, st):
    """portrait_from を通らない経路（ネタ元の写真など）の写真は、仕上がり画像そのものを元にして置き直す。"""
    img, credit, route = got
    if id(img) in st["fits"]:
        st["chosen"] = st["fits"][id(img)]
        return got
    main = None
    if SUBJECT:
        main, n, _ = st["spf"].identify_main(img, subject_refs(), st["spf"].detect_faces(img))
        if main is None:
            raise NoPhoto(f"写真版: 本人照合で主役の顔が特定できない（{n}）")
    out, info = st["spf"].fit(img, st["union"], main=main)
    if out is None:
        raise NoPhoto(f"写真版: 顔をよけて置けない（{info}）")
    if SUBJECT:
        ok, why = subject_on_main(out, info)
        if not ok:
            raise NoPhoto(f"写真版: 顔よけの切り出しで{why}")
    st["chosen"] = (out, info)
    return out, credit, route + " ＋顔よけ置き直し"


def photo_face_verify(props, st):
    """本当の props（クレジット込み）で全コマの文字の範囲を測り直し、顔の範囲との重なりを数える。1コマでもあれば作らない。"""
    spf = st["spf"]
    out, info = st["chosen"]
    masks = spf.dilate(spf.text_masks(props))
    a = spf.overlap_per_frame(masks, info["faces_src"], info["crop"])
    main_out = spf.main_out_box(info["main_face_out"]) if info.get("protect") == "main_only" else None
    b, _ = spf.overlap_on_output(masks, out, main_out)
    bad_a, bad_b = sum(1 for v in a if v), sum(1 for v in b if v)
    log(f"  顔よけの確認: 全{len(a)}コマ 重なりコマ 元写真の顔={bad_a} 仕上がりで検出し直した顔={bad_b}")
    if bad_a or bad_b:
        raise NoPhoto(f"写真版: 顔と文字が重なるコマがある（{bad_a}/{bad_b}コマ）")
    return {"frames": len(a), "overlap_frames": 0, "crop": info["crop"],
            "zoom_vs_widest": info["zoom_vs_widest"], "faces": len(info["faces_src"]),
            "protect": info.get("protect"), "main_face_out": info.get("main_face_out"),
            "subject_match": info.get("subject_match"), "layout": info.get("layout", "crop"),
            "upscale": info.get("upscale"), "photo_rect_px": info.get("photo_rect_px"),
            "margins_px": info.get("margins_px"), "main_face_out_w_px": info.get("main_face_out_w_px")}


def build(aid, used=None, photo_only=False):
    """used: ライブラリ写真の key → 使用回数（video_build.py が library_used() で渡す）
    photo_only: 得点の型 V2 を使わず写真版で作る（V2 の書き出しが機械チェックで落ちた時の作り直し）"""
    aid = str(aid).zfill(3)
    item = find_item(aid)
    names = [s for s in item.get("subject") or [] if s.strip()]
    mediaday = bool(names) and is_mediaday(item)
    log(f"[{aid}] {item['headline']} subject={names or 'なし'}")
    # 2026-10-05 クリス指示で順を変更:「リールに関しては権利持ってるから画像権利フリーの画像なんか使ってほしくない」。
    # 選手記事は ライブラリ（選手タグ付き）→ ESPN の本人写真 → ネタ元 の順（ネタ元の写真は主役が写っているとは
    # 限らない＝362で八村が写っていない写真になった）。KICKS の靴記事は靴そのものの画像だけ。
    # Commons(CC)・汎用フォールバック・CCのヒーロー/ぼかしは使わない。何も取れなければ動画を作らない（NoPhoto）。
    heavy = heavy_news(item.get("headline", ""))
    if heavy and not os.path.exists(os.path.join(VIDEO, "public", BGM_SERIOUS)):
        raise HeavyNews(f"重いニュース（{heavy}）。静かなBGM {BGM_SERIOUS} が無いので作らない")
    if heavy:
        log(f"  重いニュース（{heavy}）→ 静かなBGM {BGM_SERIOUS}")
    kicks = item.get("category") == "KICKS"
    SUBJECT[:] = [] if kicks else names
    clip = None if (photo_only or heavy) else route_clip(item)
    if clip:
        rel, frames, rec = clip
        props = score_v2_props(item, rel, frames, rec)
        props.update({"_article": item["url"], "_route": f"clip {rec['source']['url']}",
                      "_source": rec["source"], "_game": rec["game"]})
        json_path = os.path.join(VIDEO, "input", "auto", f"{item['slug']}.json")
        os.makedirs(os.path.dirname(json_path), exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(props, f, ensure_ascii=False, indent=2)
            f.write("\n")
        log(f"  型: score2（試合映像）\n  背景: {rel}（{frames}コマ）\n  映像: {rec['source']['channel']} {rec['source']['url']}")
        return {"json": json_path, "route": props["_route"], "credit": "", "slug": item["slug"],
                "template": "score2"}
    is_score = (template_props(item.get("video"))[0] or {}).get("template") == "score"
    pick = None
    if is_score and names and not kicks:
        import score_photo_pick as spk
        try:
            pick = spk.windows(split_names(names)[0], datetime.fromisoformat(item["date"][:10]).date())
        except Exception as e:
            pick = None
            log(f"  試合の日が取れない: {e}")
        if not pick:
            globals()["PHOTO_FIT"] = None
            raise NoPhoto("写真版: その試合の日が分からない（ESPN の所属・日程が取れない）ので写真を選べない")
        globals()["SCORE_PICK"] = pick
        log(f"  写真版の写真の条件: 本人のチーム {pick['team']}・" + " / ".join(
            f"{w[3]}（投稿 {w[1]}〜{w[2]}）" for w in pick["windows"]))
    # 文字の範囲はラベル（試合日）込みで測るので、試合が決まってから測る（以前は試合を決める前に測っていた）
    face_fit = photo_face_setup(item.get("video"), pick)
    try:
        got = route_photo(aid, item, names, kicks, used)
    finally:
        globals()["PHOTO_FIT"] = None
        globals()["SCORE_PICK"] = None
    if got and face_fit:
        got = photo_face_finish(got, face_fit)
    if not got:
        raise NoPhoto("権利フリー以外の、記事に合う写真が見つからない（フリー画像では作らない）")
    img, credit, route = got
    credit = video_credit(credit)

    bg_rel = f"assets/journal/auto/{aid}-bg.jpg"
    bg_path = os.path.join(VIDEO, "public", bg_rel)
    os.makedirs(os.path.dirname(bg_path), exist_ok=True)
    img.save(bg_path, "JPEG", quality=90, optimize=True)

    props, why = template_props(item.get("video"))
    if props and face_fit:
        # 得点型の写真版は ScoreVideoV2（score2）で出す。背景は置いた写真を Ken Burns で動かした映像
        vid_rel = f"video/auto/{aid}-photo.mp4"
        props = dict(face_fit["v2"], video=vid_rel, credit=credit)
        face_fit["spf"].photo_video(bg_path, os.path.join(VIDEO, "public", vid_rel), props["durationInFrames"])
        props["_photo_bg"] = bg_rel
    elif props:
        props.update({"background": {"type": "image", "src": bg_rel}, "credit": credit})
    else:
        if item.get("video"):
            log(f"  video 指定を使わずニュース型にする（{why}）")
        body = article_body(aid)
        if body:
            log(f"  本文: 記事本文から{len(body)}文（約{sum(body_em(t) for t in body):.0f}em）")
        else:
            body = [drop_en_paren(p) for p in item.get("points") or [] if p.strip()] \
                or [drop_en_paren(item.get("excerpt", ""))[:80]]
            log("  本文: 記事ページの本文が取れないので points を使う")
        props = {
            "label": "NEWS",  # ニュース型は記事のカテゴリ（NBA/KICKS 等）に関係なく NEWS と出す
            "headline": drop_en_paren(item["headline"]),
            "body": body,
            "background": {"type": "image", "src": bg_rel},
            "credit": credit,
        }
        props.update(TEXT_OVERRIDES.get(aid, {}))
    bgm = BGM_SERIOUS if heavy else props.get("bgm") or BGM.get(props.get("template", "news"), BGM["news"])
    if not os.path.exists(os.path.join(VIDEO, "public", bgm)):
        raise RuntimeError(f"BGM が無い（BGMなしでは書き出さない）: journal_video/public/{bgm}")
    props.update({"bgm": bgm, "_article": item["url"], "_route": route})
    if face_fit:
        props["_face_check"] = photo_face_verify(props, face_fit)
    json_path = os.path.join(VIDEO, "input", "auto", f"{item['slug']}.json")
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(props, f, ensure_ascii=False, indent=2)
        f.write("\n")
    template = props.get("template", "news")
    log(f"  型: {template}\n  背景: {route.split()[0]} → {bg_rel}\n  経路詳細: {route}\n  クレジット: {credit or '（なし）'}")
    return {"json": json_path, "route": route, "credit": credit, "slug": item["slug"],
            "template": template}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("使い方: video_input.py NNN [NNN ...]")
    for a in sys.argv[1:]:
        build(a)
