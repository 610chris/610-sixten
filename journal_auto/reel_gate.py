#!/usr/bin/env python3
"""中身のない怪我・欠場記事をリールにしないための機械ゲート（2026-12-06）

クリス指示（2026-12-06）「610のリールで、こういうような内容の記事が結構定期的にあるんだけど、これって別に
何の内容もないよね。怪我の状況中身ないし、何の話なのこれはみたいな。…こういう記事が出ないように修正して」
問題のリール DgivfNPsNbT = 記事1311「カワイ・レナード、12月中の復帰に一歩前進」。
画面に出た本文は「…カワイ・レナードの負傷状況を伝えた。」の1文だけで、何の怪我か・どれくらいかが画面にも
キャプションにも無かった。

判定（誤爆を避けるため、怪我記事だけを対象にする）:
  怪我記事 = 見出し・要約・要点に 負傷/怪我/離脱/欠場/断裂/骨折/捻挫/肉離れ/損傷/腫れ/故障/手術 などがある
  → 画面に出る文字（見出し＋リール本文）に「部位・診断名」が無ければ止める
  → 見出し・要点・リール本文のどこにも「期間・見込み・欠場の範囲」が無ければ止める
  怪我記事でなくても、リール本文が「〇〇記者が△△を伝えた。」だけで事実が1つも無ければ止める

使い方:
    python3 journal_auto/reel_gate.py 1311 1042      # 記事番号で判定
    python3 journal_auto/reel_gate.py --scan 2026-10-01   # キュー全体の判定一覧（試験用）
ig_queue.py add / video_build.py / reel_post.py から check() が呼ばれる。止まった記事は
state=skipped（理由は item["error"] の "gate: …"）。続報で中身が揃ったら、記事を直して ig_queue.py add し直せば
自動で pending に戻る。
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SITE_JOURNAL = os.path.join(ROOT, "site", "journal")
QUEUE = os.path.join(HERE, "ig_queue.json")

# 怪我記事の判定語（「復帰」だけでは怪我記事にしない＝クリスティーの古巣復帰などを巻き込まない）
# 見出しにこれがあれば怪我記事（「リハビリ」「診断」だけでは怪我記事にしない）
INJURY = re.compile(
    r"怪我|ケガ|負傷|故障|欠場|離脱|断裂|骨折|捻挫|肉離れ|損傷|腫れ|打撲|痛め|手術|"
    r"脳震盪|ストレッチャー|途中退場|今季絶望|全休|病気|体調不良")
# 見出しに怪我語が無くても、リードの先頭が「怪我の状況を伝えた」型なら怪我記事（記事1311・1099）
INJURY_STATUS = re.compile(r"(?:負傷|怪我|ケガ|故障|コンディション|状態|容体)(?:の)?(?:状況|状態|具合|情報)?を(?:伝え|報じ|明らかに|語)")
# 部位が無くても「何の怪我か」が診断名で伝わる重い語（この時は期間の有無までは求めない）
SERIOUS = re.compile(r"断裂|骨折|手術|ACL|脳震盪|靭帯|靱帯|アキレス|半月板|今季絶望")
# 部位・診断名（何の怪我か）。「負傷状況」のような総称は含めない
PART = re.compile(
    r"膝|脚|足首|(?<![不満])足(?![りら])|ハムストリング|ふくらはぎ|アキレス|ACL|MCL|PCL|LCL|靭帯|靱帯|半月板|腱|肩|手首|"
    r"(?:左|右)手|指|拇指|母趾|趾|腰|背中|背部|腹斜筋|腹部|股関節|鼠径|太もも|大腿|臀|ヒール|かかと|踵|頸椎|首|脳震盪|"
    r"顔面|鼻|肋|肘|骨折|捻挫|肉離れ|打撲|断裂|腫れ|足底|筋膜|ジョーンズ|疲労|座骨神経|坐骨神経|"
    r"病気|体調不良|インフルエンザ|風邪|感染|ウイルス|脇腹")
# 期間・見込み・欠場の範囲（どれくらいか）
OUTLOOK = re.compile(
    r"\d+\s*(?:[〜~\-–]\s*\d+\s*)?(?:週間|週|カ月|か月|ヶ月|日間|日後|試合|戦)|[0-9一二三四五六七八九十]+\s*(?:週|カ月)|"
    r"数週間|数カ月|数日|今季絶望|今季全休|全休|シーズン.{0,4}(?:絶望|欠場|全休)|無期限|未定|再評価|経過|"
    r"復帰(?:目標|予定|へ|する|見込み|戦|は)|出場(?:可能|へ|可否|見込み)|欠場(?:へ|する|見込み|が続く|を発表)|"
    r"(?:戦|試合|キャンプ|練習|開幕|オープナー)を?欠場|(?:戦|試合)欠場|見込み|見通し|最低|少なくとも|目標|"
    r"day-to-day|questionable|probable|大事を取|出場せず|退場|手術へ|手術を受け|手術から|診断|MRI|問題なし|問題ない|"
    r"復帰|初出場|実戦|前進")
# 「〇〇記者が△△を伝えた」だけの文（事実の中身が無い）
META = re.compile(r"(?:伝えた|報じた|語った|明かした|明らかにした|述べた|言及した|コメントした)。?$")


# ---- 2026-12-06 追加: 「〇〇が発表した／伝えた／選出した」型で、画面に具体（順位・名前の並び・数字）が無い記事 ----
# クリス指示「ESPN が発表したランキングとかニュースの記事あったけど、それも別に中身ないじゃん。ESPN がランキングを
# 発表しただけで、そこに何の中身もない。なんであんなものが上がってんのか分かんない」。
# 実物: ESPN の NBA Rank／パワーランキング／「注目の10人」型の記事は記事ページ本文に順位と理由があるのに、
# リールの本文は先頭1文「ESPNは◯日、…を公開した。」だけで、順位も名前も画面に出ていなかった（267・334・473・805・1125 ほか）。
ANNOUNCE_END = re.compile(
    r"(?:発表|公開|掲載|選出|公表|表明|報じ|伝え|明らかに|格付け|ランク付け|解説|紹介)"
    r"(?:した|している|しました|しており|し)?[」』）)]*。?$")
HEAD_ANNOUNCE = re.compile(
    r"(?:発表|公開|選出|公表|表明|報じる|伝える)(?:へ|した|か)?$|ESPNが選|が選ぶ|ESPNが(?:発表|公開|格付け)")
_DATE = re.compile(r"(?:現地時間)?\d+月\d+日(?:[（(][^）)]*[）)])?|\d+日[（(]現地時間[）)]|\d+日(?=、)|現地時間|\d{4}-\d{2}|\d{4}年")
RANK_TOKEN = re.compile(r"\d+位|首位|トップ\d+|最下位|\d+番目")
FIG_TOKEN = re.compile(r"\d+(?:\.\d+)?(?:得点|点|アシスト|リバウンド|勝|敗|%|％|億|万|ドル|ユーロ|試合|年|本|倍|ポイント|週間|カ月|クラブ|球団)")
KANA = re.compile(r"[ァ-ヶー]{3,}(?:・[ァ-ヶー]{2,})*")
KANA_STOP = {"ランキング", "パワーランキング", "フューチャー", "プレビュー", "ヘッドコーチ", "カンファレンス", "シーズン",
             "オールスター", "ゲーム", "ウィークエンド", "ポッドキャスト", "インタビュー", "メディアデー", "チーム", "グループ",
             "ルーキー", "ベテラン", "ファン", "リーグ", "ニュース", "ガード", "センター", "フォワード", "コーチ", "ユニフォーム",
             "ネットレーティング", "トレード", "アシスタント", "コート", "デザイン", "プロジェクト", "コメント"}


def concrete_items(text):
    """画面の文字に含まれる具体: (順位語の数, 名前らしいカタカナの種類数, 数字つき事実の数)"""
    t = _DATE.sub("", _strip_en(text))
    ranks = len(RANK_TOKEN.findall(t))
    names = {k for k in KANA.findall(t) if k not in KANA_STOP and not k.endswith("ランキング")}
    figs = len(FIG_TOKEN.findall(t))
    # 日本人名（漢字）: 「須田侑太郎選手」「大野HC」のように肩書き付きの漢字名
    names |= set(re.findall(r"[一-龥々]{2,5}(?=選手|氏|HC|ヘッドコーチ|監督|コーチ|キャプテン|代表)", t))
    return ranks, len(names), figs


def is_concrete(text):
    """名前が3種類以上、または 名前2種類＋（順位か数字つき事実）が1つ以上（順位だけ・数字だけでは具体と見なさない）"""
    r, n, f = concrete_items(text)
    return n >= 3 or (n >= 2 and (f >= 1 or r >= 1))


# 型の内訳を数えるための語（判定には使わない・2026-12-06 全ルート一般化）
MEDIA_SUBJ = re.compile(r"ESPN|記者|ランキング|ランク|格付け|選出|選ぶ|選んだ|プレビュー|診断|採点|トップ\d+|ベスト\d+|番組")


def is_announce_sentence(t):
    """文が「ESPNが△△を発表／公開／選出／伝えた」で終わる（メディアが発表した事実そのものが主役）"""
    return bool(ANNOUNCE_END.search(t.strip()))


# 水増しの定型句（「今後の動向に注目」型）。記事本文の文のうち、これを含む文の文字数の割合
FILLER = re.compile(r"今後の(?:動向|展開|行方)|引き続き|注目したい|注目が集まる|注目される|見守り|期待したい|追っていく|目が離せない|どう動くか|どうなるか")
FILLER_MAX = 0.35


def filler_ratio(aid):
    """記事ページ本文（出典・フッター除く）のうち、水増し定型句を含む文が占める文字の割合"""
    path = _article_path(aid)
    if not path:
        return 0.0
    doc = open(path, encoding="utf-8").read()
    ps = [_plain(m) for m in re.findall(r"<p[^>]*>(.*?)</p>", doc, re.S)]
    ps = [p for p in ps if p and not p.startswith("出典") and "610バスケットボールジャーナル" not in p]
    sents = [x for p in ps for x in re.split(r"(?<=。)", p) if x.strip()]
    tot = sum(len(x) for x in sents)
    return sum(len(x) for x in sents if FILLER.search(x)) / tot if tot else 0.0


def _article_path(aid):
    aid = str(aid).zfill(3)
    if not os.path.isdir(SITE_JOURNAL):
        return ""
    for f in os.listdir(SITE_JOURNAL):
        if f.startswith(aid + "-") and f.endswith(".html"):
            return os.path.join(SITE_JOURNAL, f)
    return ""


def _plain(frag):
    from html import unescape
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", frag))).strip()


def _reel_body(aid):
    """リールの画面に出る本文。video_input.article_body と同じ物（取れなければ簡易版）。"""
    try:
        sys.path.insert(0, HERE)
        import video_input
        return video_input.article_body(str(aid).zfill(3))
    except Exception:
        pass
    path = _article_path(aid)
    if not path:
        return []
    doc = open(path, encoding="utf-8").read()
    out = []
    for m in re.finditer(r"<p([^>]*)>(.*?)</p>", doc, re.S):
        t = _plain(m.group(2))
        if re.match(r"^出典[:：]", t):
            break
        if m.group(1).strip() not in ("", 'class="lead"') or not t:
            continue
        out += [s for s in re.split(r"(?<=。)", t) if s.strip()]
        if sum(len(s) for s in out) > 60:
            break
    return out


def _strip_en(t):
    """（Kawhi Leonard）のような英語のカッコを除く（判定語の誤検出防止）"""
    return re.sub(r"[（(][A-Za-z][^)）]*[)）]", "", t)


def is_injury(head, body):
    """怪我記事か。見出しに怪我語、または リード先頭が「負傷状況を伝えた」型"""
    if INJURY.search(head):
        return True
    return bool(body) and bool(INJURY_STATUS.search(body[0]))


def is_empty_sentence(t):
    """「〇〇記者が△△の負傷状況を伝えた。」のように、事実（部位・数字・期間）が1つも無い文"""
    t = re.sub(r"現地時間\d+月\d+日", "", _strip_en(t))
    return bool(META.search(t.strip())) and not PART.search(t) and not re.search(r"\d", t) and len(t) < 70


# 同じ選手の怪我の続報を短い間に何本もリールにしない（「あと1週間離脱」「経過観察続く」の繰り返しになる）。
# 直近 REPEAT_DAYS 日にその選手の怪我記事が REPEAT_MAX 本以上ある時、節目（手術・診断・復帰・今季絶望など）の
# 見出しでなければ止める。記事そのものは公開してよい（止めるのはリールだけ）。
STATUS_HEAD = re.compile(r"復帰|練習|経過|前進|回復|再開|合流|プロセス")
REPEAT_DAYS = 21
REPEAT_MAX = 2
MILESTONE = re.compile(r"手術|断裂|骨折|診断|判明|今季絶望|全休|復帰戦|初出場|実戦復帰|復帰へ.*(?:決定|発表)|復帰(?:した|を果た)|"
                       r"\d+(?:試合|日|週間|カ月)ぶり|引退|トレード|契約")


def _days(a, b):
    from datetime import date
    y1, m1, d1 = (int(x) for x in a[:10].split("-"))
    y2, m2, d2 = (int(x) for x in b[:10].split("-"))
    return (date(y1, m1, d1) - date(y2, m2, d2)).days


def repeated_injury_updates(item, items):
    """直近の同じ選手の怪我記事の id 一覧（自分より前・REPEAT_DAYS 日以内）"""
    subj = {s.lower() for s in item.get("subject") or []}
    if not subj:
        return []
    out = []
    for it in items:
        if it["id"] == item["id"] or not (subj & {s.lower() for s in it.get("subject") or []}):
            continue
        if it["id"] >= item["id"] and len(it["id"]) == len(item["id"]):
            continue
        d = _days(item["date"], it["date"])
        if 0 <= d < REPEAT_DAYS and (INJURY.search(it.get("headline", "")) or (STATUS_HEAD.search(it.get("headline", "")) and INJURY.search(it.get("excerpt", "")))):
            out.append(it["id"])
    return out


def check(item, body=None, items=None):
    """item = ig_queue の項目。戻り値 (ok, [理由...])。"""
    head = _strip_en(item.get("headline", ""))
    points = [_strip_en(p) for p in item.get("points") or []]
    excerpt = _strip_en(item.get("excerpt", ""))
    if body is None:
        body = _reel_body(item["id"])
    body = [_strip_en(b) for b in body]
    body_txt = "".join(body)
    screen = head + body_txt                       # 画面に出る文字
    caption = head + "".join(points)               # キャプションに出る文字
    reasons = []

    if item.get("category") == "KICKS" or (item.get("video") or {}).get("template") in ("score", "quote", "ranking"):
        return True, []   # 靴・得点・名言・ランキングは別の型（中身は数字・発言そのもの）

    # 怪我記事の判定は「画面に出る文字」だけで行う（要約・要点の1語で他の記事を巻き込まない）。
    # 本文は先頭2文まで（リードに出てこない怪我語は記事の主題ではない）
    injury = is_injury(head, body) or bool(INJURY_STATUS.search(excerpt))
    if injury:
        if not PART.search(screen):
            reasons.append("怪我の部位・診断名が画面（見出し＋リール本文）に無い")
        elif not PART.search(caption) and not PART.search(excerpt):
            reasons.append("怪我の部位・診断名がキャプションに無い")
        if not SERIOUS.search(head + body_txt) and not OUTLOOK.search(screen + caption):
            reasons.append("離脱期間・復帰見込み・欠場の範囲が見出し・要点・リール本文のどこにも無い")
        if not MILESTONE.search(head):
            prev = repeated_injury_updates(item, items if items is not None else _load_queue())
            if len(prev) >= REPEAT_MAX:
                reasons.append(f"同じ選手の怪我の続報が直近{REPEAT_DAYS}日で{len(prev)}本続いていて、見出しに節目（手術・診断・復帰など）が無い（{' '.join(prev)}）")
    # 怪我に限らず: リール本文が「〜を伝えた。」だけで、数字も固有の事実も無い
    if body and len(body) == 1 and is_empty_sentence(body[0]):
        reasons.append("リール本文が「〇〇が△△を伝えた」の1文だけで、何が起きたか（事実）が画面に無い")
    # 「発表した／公開した／選出した／伝えた」が主役の見出し・リードで、画面に順位・名前の並び・数字が無い
    if body and (HEAD_ANNOUNCE.search(head) or is_announce_sentence(body[0])) and not is_concrete(screen):
        r, n, f = concrete_items(screen)
        reasons.append(f"見出し・リードが「発表／公開／選出／伝えた」型で、画面に具体（順位{r}・名前{n}種・数字{f}）が足りない")
    if item.get("id") and filler_ratio(item["id"]) >= FILLER_MAX:
        reasons.append(f"本文の{filler_ratio(item['id']):.0%}が「今後の動向に注目」型の水増し文")
    if not body_txt:
        pass  # 本文が取れない時は points から作られる。ここでは止めない
    return (not reasons), reasons


def _load_queue():
    return json.load(open(QUEUE, encoding="utf-8"))["items"]


def main():
    args = sys.argv[1:]
    items = _load_queue()
    if args and args[0] == "--scan":
        since = args[1] if len(args) > 1 else "2026-09-01"
        n_stop = 0
        for it in items:
            if it["date"] < since:
                continue
            ok, why = check(it)
            if not ok:
                n_stop += 1
                print(f"STOP {it['id']} {it['date']} {it['headline']}\n     - " + "\n     - ".join(why))
        print(f"-- {n_stop} 本が止まる（{since} 以降）")
        return
    ids = {str(a).zfill(3) for a in args}
    for it in items:
        if it["id"] in ids:
            ok, why = check(it)
            print(("PASS " if ok else "STOP ") + it["id"] + " " + it["headline"] + ("" if ok else "\n     - " + "\n     - ".join(why)))


if __name__ == "__main__":
    main()
