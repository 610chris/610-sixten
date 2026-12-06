#!/usr/bin/env python3
"""610 JOURNAL → Instagram 投稿キュー（テキスト側）

記事が1本公開されるたびに、IG投稿1本分のテキスト（見出し・要点3行・キャプション・出典）を
`journal_auto/ig_queue.json` に積む。画像は `ig_card.py`、投稿は `ig_post.py` が担当する。

    state の流れ:
        pending ──(クリスが承認)──> approved ──(ig_post.py)──> posted
            └────(見送り)────> skipped

記事HTMLから機械的に取れるもの（カテゴリ・日付・URL・ヒーロー画像・写真クレジット）は
自分で読む。クラウドルーチンが書くのは「人間が書いた方がいいもの」＝見出し・要点3行・
キャプションだけでよい。省略されても記事のOGPから埋めるので落ちない。

使い方:
    python3 journal_auto/ig_queue.py add 134 \
        --headline "adidas AE3「Cold Blooded」9月18日発売" \
        --points "3代目シグネチャーの新色" "品番KH8537" "adidas.comと一部取扱店"
    python3 journal_auto/ig_queue.py list [--state pending]
    python3 journal_auto/ig_queue.py approve 134 135
    python3 journal_auto/ig_queue.py skip 134
    python3 journal_auto/ig_queue.py reset 134      # 承認/見送りを取り消して未承認に戻す
    python3 journal_auto/ig_queue.py show 134
"""

import argparse
import glob
import html
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUEUE = os.path.join(ROOT, "journal_auto", "ig_queue.json")
JOURNAL_DIR = os.path.join(ROOT, "site", "journal")
ASSETS_DIR = os.path.join(ROOT, "site", "assets")
SITE = "https://sixten.jp"

# ハッシュタグは全SNSで5個まで（#PR込み・クリスのルール）。2026-12-06 に 8個（KICKS は9個）→ 5個へ。
# 残し方: 共通3（#sixten＝ブランド・#バスケ＝日本語の総称・#basketball＝英語の総称）＋カテゴリの話題2。
# 落としたもの: #610（数字だけで他の話題と混ざる）・#バスケットボール（#バスケと同じ意味）・
# #nba（#NBA の表記違い）・#bleague・#kicks・#sneakers（日本語の話題タグを優先）。
# 根拠と集計は journal_auto/growth/ig/experiments.json の hashtags_2026-12-06。
MAX_HASHTAGS = 5
TAGS_BASE = ["#sixten", "#バスケ", "#basketball"]
TAGS_BY_CAT = {
    "NBA": ["#NBA", "#バスケ好きと繋がりたい"],
    "JAPAN": ["#Bリーグ", "#日本バスケ"],
    "KICKS": ["#バッシュ", "#スニーカー"],
    "CULTURE": ["#バスケカルチャー", "#hoops"],
    "REPORT": ["#hoops"],
}
_HASHTAG_RE = re.compile(r"(?<![\w&])#[^\s#]+")


def hashtags_for(category):
    """キャプション末尾のタグ（重複なし・必ず MAX_HASHTAGS 個以内）"""
    return list(dict.fromkeys(TAGS_BASE + TAGS_BY_CAT.get(category or "", [])))[:MAX_HASHTAGS]


def cap_hashtags(text, limit=MAX_HASHTAGS):
    """キャプション全体のハッシュタグを先頭から limit 個までに切る（手書きキャプション・実験の差し込みも含めて保証）。

    limit 個目より後のタグは消し、タグだけだった行が空になったら行ごと落とす。上限内なら何も変えない。
    """
    if len(_HASHTAG_RE.findall(text)) <= limit:
        return text
    seen = 0
    out = []
    for line in text.split("\n"):
        had_tag = bool(_HASHTAG_RE.search(line))

        def keep(m):
            nonlocal seen
            seen += 1
            return m.group(0) if seen <= limit else ""
        new = _HASHTAG_RE.sub(keep, line)
        if had_tag:
            new = re.sub(r"[ 　]{2,}", " ", new).rstrip()
            if not new.strip():
                continue
        out.append(new)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


# ---------------------------------------------------------------- 記事HTML読み

def article_path(article_id):
    aid = str(article_id).zfill(3)
    hits = sorted(glob.glob(os.path.join(JOURNAL_DIR, f"{aid}-*.html")))
    return hits[0] if hits else None


def _meta(text, prop):
    for attr in ("property", "name"):
        m = re.search(rf'<meta\s+{attr}="{re.escape(prop)}"\s+content="(.*?)"\s*/?>', text, re.S)
        if m:
            return html.unescape(m.group(1)).strip()
    return ""


def article_meta(article_id):
    """記事HTMLから機械的に取れるものを全部読む"""
    path = article_path(article_id)
    if not path:
        raise SystemExit(f"記事HTMLが見つからない: {str(article_id).zfill(3)}-*.html")
    text = open(path, encoding="utf-8").read()

    canonical = ""
    m = re.search(r'<link\s+rel="canonical"\s+href="(.*?)"', text)
    if m:
        canonical = html.unescape(m.group(1)).strip()

    # 写真クレジットは本文1つ目の figcaption から取る（CC BY-SA の表示義務をここで担保）
    credit = ""
    m = re.search(r"<figcaption>(.*?)</figcaption>", text, re.S)
    if m:
        credit = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
        credit = re.sub(r"^画像[:：]\s*", "", credit)

    slug = os.path.basename(path)[:-5]
    hero = os.path.join(ASSETS_DIR, f"journal-{str(article_id).zfill(3)}-hero.jpg")
    return {
        "slug": slug,
        "title": _meta(text, "og:title"),
        "excerpt": _meta(text, "og:description"),
        "category": _meta(text, "article:section") or "NBA",
        "date": _meta(text, "article:published_time") or datetime.now(JST).strftime("%Y-%m-%d"),
        "url": canonical or f"{SITE}/journal/{slug}.html",
        "photo_credit": credit,
        "hero_path": hero if os.path.exists(hero) else "",
    }


# ---------------------------------------------------------------- キュー入出力

def load():
    if not os.path.exists(QUEUE):
        return {"updated": "", "items": []}
    with open(QUEUE, encoding="utf-8") as f:
        return json.load(f)


def save(data):
    data["updated"] = datetime.now(JST).isoformat(timespec="seconds")
    tmp = QUEUE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, QUEUE)


def find(data, article_id):
    aid = str(article_id).zfill(3)
    for it in data["items"]:
        if it["id"] == aid:
            return it
    return None


# ---------------------------------------------------------------- キャプション

IG_HANDLE = "@sixten"

# 問いかけをルーチンが書かなかった時の既定（カテゴリ別）。記事固有の問いの方が
# コメントは付くので、PROMPT_CLOUD.md §3b でルーチンに --question を書かせるのが本線
DEFAULT_QUESTION = {
    "NBA": "みんなはこのニュース、どう見る？",
    "JAPAN": "みんなはこのニュース、どう見る？",
    "KICKS": "これ、買う？見送る？",
    "CULTURE": "みんなはどう思う？",
    "REPORT": "みんなはどう思う？",
}


def build_caption(item):
    """IGリールのキャプション（2026-09-29 クリス指定: コメントを引き出す → @sixten をフォロー → 詳しくは記事）

        見出し（1行目が引き。IGは2行目以降を「続きを読む」で畳む）
        要点3行
        💬 問いかけ 👇コメントで教えて
        👉 @sixten をフォロー
        📰 詳しくは記事で（プロフィールのリンク）
        出典・写真クレジット
        ハッシュタグ

    問いかけは item["question"]（ルーチンが記事ごとに書く）→ 無ければカテゴリ別の既定。
    ケガ・訃報・事件など重いニュースは item["no_question"]=True で問いかけ自体を出さない。
    IGは本文中のURLがリンクにならないので記事への導線は「プロフィールのリンク」に寄せる。
    写真クレジットは CC BY-SA の表示義務なので必ず入れる（消さないこと）。
    """
    lines = [item["headline"], ""]
    if item.get("points"):
        lines += ["・" + p for p in item["points"]] + [""]
    elif item.get("excerpt"):
        lines += [item["excerpt"], ""]
    if not item.get("no_question"):
        q = (item.get("question") or "").strip() or DEFAULT_QUESTION.get(item.get("category", ""), "みんなはどう思う？")
        lines += [f"💬 {q}", "👇 コメントで教えて！", ""]
    lines.append(f"👉 最新のバスケニュースは {IG_HANDLE} をフォローしてチェック")
    lines.append("📰 詳しくは記事で → プロフィールのリンクから「610バスケットボールジャーナル」へ")
    lines.append("")
    if item.get("source"):
        lines.append(f"出典: {item['source']}")
    credit = item.get("photo_credit") or ""
    if credit:
        lines.append(credit if credit.startswith(("写真", "撮影")) else f"写真: {credit}")
    lines.append("")
    lines.append(" ".join(hashtags_for(item.get("category"))))
    return cap_hashtags("\n".join(lines))


VIDEO_TEMPLATES = ("score", "quote", "ranking")


def parse_video(raw):
    """--video のJSONを読む。壊れていたらここで止める（ルーチンがその場で気づけるように）"""
    if not raw:
        return None
    try:
        v = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"--video がJSONとして読めない: {e}")
    if not isinstance(v, dict) or v.get("template") not in VIDEO_TEMPLATES:
        raise SystemExit(f"--video の template は {' / '.join(VIDEO_TEMPLATES)} のどれか")
    return v


# ---------------------------------------------------------------- コマンド

def _gate(item, items):
    """reel_gate.check。ゲート自体が壊れていても記事の積み込みは止めない（通す）"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import reel_gate
        return reel_gate.check(item, items=items)
    except Exception as e:  # noqa: BLE001
        print(f"[gate] 判定に失敗したので通す: {e}")
        return True, []


def cmd_add(args):
    data = load()
    aid = str(args.id).zfill(3)
    meta = article_meta(aid)
    item = {
        "id": aid,
        "slug": meta["slug"],
        "category": args.category or meta["category"],
        "date": (args.date or meta["date"])[:10],
        "headline": args.headline or meta["title"],
        "excerpt": meta["excerpt"],
        "points": [p.strip() for p in (args.points or []) if p.strip()][:3],
        "source": args.source or "",
        "photo_credit": args.photo_credit or meta["photo_credit"],
        "url": meta["url"],
        "hero_path": meta["hero_path"],
        # 動画(video_input.py)の背景写真を探す検索語。記事の主役の選手名（英語）
        "subject": [s.strip() for s in (args.subject or []) if s.strip()],
        # リールのコメント誘導（build_caption 参照）
        "question": (args.question or "").strip(),
        "no_question": bool(args.no_question),
        "caption_manual": bool(args.caption),
        # 縦型動画の型（score / quote / ranking）と中身。無ければニュース型（video_input.py）
        "video": parse_video(args.video),
        "images": [],
        "state": "pending",
        "created": datetime.now(JST).isoformat(timespec="seconds"),
        "posted_at": None,
        "ig_media_id": None,
        "error": None,
    }
    item["caption"] = cap_hashtags(args.caption) if args.caption else build_caption(item)

    # 中身のない怪我・欠場記事はリールにしない（reel_gate.py・2026-12-06）。記事は公開のまま、キューだけ skipped にする。
    # 続報で記事を直して add し直した時に通れば、gate 理由の skipped は自動で pending に戻る。
    gate_ok, gate_why = _gate(item, data["items"])
    if not gate_ok:
        item["state"] = "skipped"
        item["error"] = "gate: " + " / ".join(gate_why)
        print(f"[gate] {aid} はリールにしない: {item['error']}")

    old = find(data, aid)
    if old:
        if old["state"] == "posted":
            print(f"[skip] {aid} は投稿済みなので触らない")
            return
        item["state"] = old["state"]
        if not gate_ok:
            item["state"] = "skipped" if old["state"] != "posted" else old["state"]
        elif old["state"] == "skipped" and str(old.get("error") or "").startswith("gate:"):
            item["state"] = "pending"   # 以前 gate で止めたが、直して通った
        item["images"] = old["images"]
        if not item["subject"]:
            item["subject"] = old.get("subject", [])
        if not item["question"] and not item["no_question"]:
            item["question"] = old.get("question", "")
            item["no_question"] = old.get("no_question", False)
            item["caption"] = cap_hashtags(args.caption) if args.caption else build_caption(item)
        if not item["video"]:
            item["video"] = old.get("video")
        data["items"] = [item if x["id"] == aid else x for x in data["items"]]
        print(f"[update] {aid} {item['headline']}")
    else:
        data["items"].append(item)
        print(f"[add] {aid} {item['headline']}")
    save(data)


def cmd_list(args):
    items = [i for i in load()["items"] if not args.state or i["state"] == args.state]
    if not items:
        print("（該当なし）")
        return
    for it in items:
        img = f"{len(it['images'])}枚" if it["images"] else "画像なし"
        print(f"{it['id']}  {it['state']:<8} {it['category']:<7} {img:<6} {it['headline']}")


def cmd_show(args):
    it = find(load(), args.id)
    if not it:
        raise SystemExit(f"キューに {args.id} が無い")
    print(json.dumps(it, ensure_ascii=False, indent=2))


def _set_state(ids, state):
    data = load()
    for i in ids:
        it = find(data, i)
        if not it:
            print(f"[!] キューに {i} が無い")
            continue
        if it["state"] == "posted":
            print(f"[skip] {it['id']} は投稿済み")
            continue
        it["state"] = state
        print(f"[{state}] {it['id']} {it['headline']}")
    save(data)


def cmd_approve(args):
    _set_state(args.ids, "approved")


def cmd_skip(args):
    _set_state(args.ids, "skipped")


def cmd_reset(args):
    """承認・見送り・失敗を取り消して pending（＝未承認）に戻す。

    承認を間違えた時と、動作確認で一時的に approve した時の戻し口。posted は触らない。
    """
    _set_state(args.ids, "pending")


def main():
    ap = argparse.ArgumentParser(description="610 JOURNAL → IG 投稿キュー")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="記事をキューに積む")
    a.add_argument("id")
    a.add_argument("--headline", help="IG用の短い見出し（省略時はog:title）")
    a.add_argument("--points", nargs="*", help="要点3行（2枚目のカードに載る）")
    a.add_argument("--caption", help="キャプション全文（省略時は自動生成・普段は使わない）")
    a.add_argument("--question", help="コメントを引き出す問いかけ（記事ごと。省略時はカテゴリ別の既定）")
    a.add_argument("--no-question", dest="no_question", action="store_true",
                   help="問いかけを出さない（ケガ・訃報・事件など重いニュース）")
    a.add_argument("--source", help="出典（例: Nice Kicks / Shams Charania（ESPN））")
    a.add_argument("--photo-credit", dest="photo_credit", help="省略時は記事のfigcaptionから")
    a.add_argument("--subject", nargs="*",
                   help="記事の主役の選手名（英語・複数可）。縦型動画の背景写真の検索に使う")
    a.add_argument("--video", help='縦型動画の型と中身のJSON 例: \'{"template":"score","player":"...","points":33}\'')
    a.add_argument("--category")
    a.add_argument("--date")
    a.set_defaults(func=cmd_add)

    l = sub.add_parser("list", help="キュー一覧")
    l.add_argument("--state", choices=["pending", "approved", "posted", "skipped", "failed"])
    l.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="1件の中身をJSONで見る")
    s.add_argument("id")
    s.set_defaults(func=cmd_show)

    av = sub.add_parser("approve", help="承認（これをしないと投稿されない）")
    av.add_argument("ids", nargs="+")
    av.set_defaults(func=cmd_approve)

    sk = sub.add_parser("skip", help="見送り")
    sk.add_argument("ids", nargs="+")
    sk.set_defaults(func=cmd_skip)

    rs = sub.add_parser("reset", help="承認/見送り/失敗を取り消して未承認(pending)に戻す")
    rs.add_argument("ids", nargs="+")
    rs.set_defaults(func=cmd_reset)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
