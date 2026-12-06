"""@sixten リールのキャプション実験（growth/ig/experiments.json の status=running だけ効かせる）

reel_post.py が投稿直前のキャプションに apply() をかけ、返ってきたアームを video_status.json の
exp_arms に残す。growth/ig/fetch_ig.py がそれを media_index.json に写し、report.py が判定する。

変えてよいのは CTA の1行だけ（見出し・要点・出典・写真クレジット・ハッシュタグには触らない）。
何か1つでもおかしければ元のキャプションをそのまま返す＝投稿は絶対に止めない。

2026-12 からはキャプションでなく「出すタイミング」の実験も持つ（IG運用計画_20261206 第5章 T1・T3）。
reel_post.py が投稿の前に hold() を呼び、返り値で今回は出さない（待つ／その週は見送る）を決める。
    T1 ig-2026-12-t1-post-time   ニュース型だけ・記事番号のハッシュで半々。B は JST 21:00〜23:59 だけ投稿
                                 （それ以外の時刻に回ってきたら失敗にせず待つ。A は今どおり）
    T3 ig-2026-12-t3-score-weekly 得点型（template=score）を ISO 週の偶数=出す週(A)／奇数=出さない週(B)。
                                 B 週の得点型は t3_skipped を付けて以後も出さない（溜めて後から出さない）
hold() も何かおかしければ (None, "") を返す＝実験のせいで投稿が止まることはない。
"""

import hashlib, json, os
from datetime import date, datetime, timedelta, timezone

EXPERIMENTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "growth", "ig", "experiments.json")

COMMENT_LINE = "👇 コメントで教えて！"
FOLLOW_A = "👉 最新のバスケニュースは @sixten をフォローしてチェック"


JST = timezone(timedelta(hours=9))
T1_ID = "ig-2026-12-t1-post-time"
T3_ID = "ig-2026-12-t3-score-weekly"
T1_WINDOW = (21, 24)    # B 群を出す JST の時（21:00〜23:59）。experiments.json の window_jst で上書きできる


def template_of(item, st=None):
    """実際に書き出した動画の型（video_status の template）→ 無ければキューの video.template → ニュース型"""
    return (st or {}).get("template") or (item.get("video") or {}).get("template") or "news"


def t1_target(item, template):
    """T1 の対象＝@sixten に出すニュース型だけ（score/ranking/quote と Kicks Yeet に出す KICKS は対象外）"""
    return template == "news" and item.get("category") != "KICKS"


def _jst(now):
    now = now or datetime.now(JST)
    return now.astimezone(JST) if now.tzinfo else now


def hold(item, st=None, now=None):
    """投稿の前の振り分け。('t1_wait' | 't3_skip' | None, 説明) を返す。おかしければ (None, "")"""
    try:
        now = _jst(now)
        exps = _running(now.date())
        tpl = template_of(item, st)
        if T3_ID in exps and tpl == "score" and arm_by_week(now.date()) == "B":
            return "t3_skip", f"T3 得点型を出さない週（ISO第{now.isocalendar()[1]}週）"
        e = exps.get(T1_ID)
        if e and t1_target(item, tpl) and arm_by_hash(T1_ID, item.get("id", "")) == "B":
            lo, hi = e.get("window_jst") or T1_WINDOW
            if not lo <= now.hour < hi:
                return "t1_wait", f"T1 B群（{lo}:00〜{hi - 1}:59 に投稿）なので待つ"
        return None, ""
    except Exception:
        return None, ""


def _running(today):
    try:
        exps = json.load(open(EXPERIMENTS, encoding="utf-8")).get("experiments", [])
    except Exception:
        return {}
    out = {}
    for e in exps:
        try:
            if e.get("status") == "running" and \
                    date.fromisoformat(e["started"]) <= today <= date.fromisoformat(e["ends"]):
                out[e["id"]] = e
        except Exception:
            continue
    return out


def arm_by_hash(exp_id, article_id):
    h = hashlib.sha256(f"{exp_id}:{article_id}".encode()).digest()[0]
    return "A" if h % 2 == 0 else "B"


def arm_by_week(day):
    return "A" if day.isocalendar()[1] % 2 == 0 else "B"


def apply(caption, item, now=None, st=None):
    """(新しいキャプション, {実験ID: アーム}) を返す。対象外は 'na'。T1/T3 はキャプションを変えずアームだけ記録"""
    try:
        now = _jst(now)
        today = now.date()
        exps = _running(today)
        arms = {}
        tpl = template_of(item, st)
        if T1_ID in exps:
            arms[T1_ID] = arm_by_hash(T1_ID, item.get("id", "")) if t1_target(item, tpl) else "na"
        if T3_ID in exps:
            arms[T3_ID] = arm_by_week(today) if tpl == "score" else "na"
        manual = bool(item.get("caption_manual"))
        lines = caption.split("\n")

        e = exps.get("ig-2026-10-share-cta")
        if e:
            if manual or item.get("no_question") or COMMENT_LINE not in lines:
                arms[e["id"]] = "na"
            else:
                arm = arm_by_hash(e["id"], item.get("id", ""))
                arms[e["id"]] = arm
                if arm == "B":
                    i = lines.index(COMMENT_LINE)
                    lines.insert(i + 1, e["arms"]["B"])

        e = exps.get("ig-2026-10-follow-cta")
        if e:
            if manual or FOLLOW_A not in lines:
                arms[e["id"]] = "na"
            else:
                arm = arm_by_week(today)
                arms[e["id"]] = arm
                if arm == "B":
                    lines[lines.index(FOLLOW_A)] = e["arms"]["B"]
        return "\n".join(lines), arms
    except Exception:
        return caption, {}
