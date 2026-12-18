#!/usr/bin/env python3
"""ハッシュタグ5個・T1（投稿時刻）・T3（得点型1週おき）の試験（2026-12-06）。python3 journal_auto/test_ig_experiments.py

IG には一切つながない。reel_post.main() を、API 呼び出し・Release の読み書き・時計を差し替えて
「その時刻に走ったら何を出し、何を待たせ、何を見送るか」をドライランで確かめる。
"""
import json, os, re, sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ig_queue as Q  # noqa: E402
import ig_experiments as X  # noqa: E402
import reel_post as R  # noqa: E402

JST = X.JST
TAG = re.compile(r"(?<![\w&])#[^\s#]+")
fails = []


def check(name, cond, detail=""):
    print(("OK  " if cond else "NG  ") + name + (f"  {detail}" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=JST)


queue = json.load(open(Q.QUEUE, encoding="utf-8"))["items"]
by_id = {i["id"]: i for i in queue}

# ---------------------------------------------------------------- 1. ハッシュタグ
for cat in ("NBA", "JAPAN", "KICKS", "CULTURE", "REPORT", "", None):
    tags = Q.hashtags_for(cat)
    check(f"タグ {cat!r}: {' '.join(tags)}", len(tags) <= 5 and len(set(tags)) == len(tags))
check("NBA のタグ", Q.hashtags_for("NBA") == ["#sixten", "#バスケ", "#basketball", "#NBA", "#バスケ好きと繋がりたい"])
over = [i["id"] for i in queue if len(TAG.findall(Q.build_caption(i))) > 5]
check(f"キュー全 {len(queue)} 件の build_caption がタグ5個以下", not over, over[:5])
manual = "見出し\n\n本文 #a #b\n\n#c #d #e #f #g #h"
capped = Q.cap_hashtags(manual)
check("手書きキャプション8個 → 5個", len(TAG.findall(capped)) == 5 and capped.endswith("#c #d #e"), repr(capped))
check("上限内は変えない", Q.cap_hashtags("a\n#x #y") == "a\n#x #y")
only_tags = "見出し\n\n#1 #2 #3 #4 #5\n#6 #7"
check("タグだけの行が空になったら行ごと落とす", Q.cap_hashtags(only_tags) == "見出し\n\n#1 #2 #3 #4 #5")

# ---------------------------------------------------------------- 2. 振り分け（hold / apply）
news = [i for i in queue if not i.get("video") and i.get("category") == "NBA"]
arms = [X.arm_by_hash(X.T1_ID, i["id"]) for i in news]
nb = arms.count("B")
check(f"T1 ハッシュの半々（NBAニュース {len(news)} 件中 B {nb}）", 0.4 <= nb / len(news) <= 0.6)
nA = next(i for i in news if X.arm_by_hash(X.T1_ID, i["id"]) == "A")
nB = next(i for i in news if X.arm_by_hash(X.T1_ID, i["id"]) == "B")
sc = next(i for i in queue if (i.get("video") or {}).get("template") == "score")
qt = next((i for i in queue if (i.get("video") or {}).get("template") in ("quote", "ranking")), None)
kk = next((i for i in queue if i.get("category") == "KICKS"), None)
ST_NEWS, ST_SCORE = {"template": "news"}, {"template": "score"}

check("T1 B群は昼は待つ", X.hold(nB, ST_NEWS, at("2026-12-08T12:00"))[0] == "t1_wait")
check("T1 B群は 21:00 に出る", X.hold(nB, ST_NEWS, at("2026-12-08T21:00"))[0] is None)
check("T1 B群は 23:59 に出る", X.hold(nB, ST_NEWS, at("2026-12-08T23:59"))[0] is None)
check("T1 B群は 0:10 は待つ", X.hold(nB, ST_NEWS, at("2026-12-09T00:10"))[0] == "t1_wait")
check("T1 A群は昼でも出る", X.hold(nA, ST_NEWS, at("2026-12-08T12:00"))[0] is None)
check("T1 開始前(12/6)は振り分けない", X.hold(nB, ST_NEWS, at("2026-12-06T12:00"))[0] is None)
check("T1 終了後(12/21)は振り分けない", X.hold(nB, ST_NEWS, at("2026-12-21T12:00"))[0] is None)
check("T1 動画がニュース型に戻った記事も対象（video_status の template を優先）",
      X.template_of(dict(sc), {"template": "news"}) == "news")
if qt:
    check(f"T1 {qt['video']['template']} は対象外", X.hold(qt, {"template": qt["video"]["template"]}, at("2026-12-08T12:00"))[0] is None)
if kk:
    check("T1 KICKS は対象外", not X.t1_target(kk, "news"))

for d, want in (("2026-12-10T12:00", None), ("2026-12-15T12:00", "t3_skip"), ("2026-12-22T12:00", None),
                ("2026-12-29T12:00", "t3_skip"), ("2027-01-03T23:00", "t3_skip"), ("2027-01-05T12:00", None),
                ("2026-12-06T12:00", None)):
    check(f"T3 得点型 {d[:10]}（ISO第{at(d).isocalendar()[1]}週）→ {want}", X.hold(sc, ST_SCORE, at(d))[0] == want)
check("T3 ニュース型には効かない", X.hold(nA, ST_NEWS, at("2026-12-15T12:00"))[0] is None)

cap0 = R.reel_caption(nB, "")
cap1, a1 = X.apply(cap0, nB, at("2026-12-08T21:30"), ST_NEWS)
check("apply: T1/T3 はキャプションを変えない", cap1 == cap0)
check("apply: アームを記録", a1.get(X.T1_ID) == "B" and a1.get(X.T3_ID) == "na", a1)
_, a2 = X.apply(R.reel_caption(sc, ""), sc, at("2026-12-10T12:00"), ST_SCORE)
check("apply: 得点型は T1=na・T3=A", a2.get(X.T1_ID) == "na" and a2.get(X.T3_ID) == "A", a2)

# ---------------------------------------------------------------- 3. reel_post.main() のドライラン
sent = []           # (記事番号 or story, params)
saved = []


def fake_call(path, params, method="GET", tok=None):
    if path == "me/media":
        sent.append(params)
        return {"id": f"c{len(sent)}"}
    if path == "me/media_publish":
        return {"id": f"m{len(sent)}"}
    if params.get("fields") == "permalink":
        return {"permalink": f"https://www.instagram.com/reel/{path}/"}
    raise AssertionError(f"想定外の API 呼び出し {path}")


class Clock(datetime):
    now_value = None

    @classmethod
    def now(cls, tz=None):
        return cls.now_value.astimezone(tz) if tz else cls.now_value.replace(tzinfo=None)


def run(now, argv, status):
    Clock.now_value = now
    sent.clear()
    R.datetime = Clock
    R.call = fake_call
    R.wait_finished = lambda cid, tok: None
    R.thumb_offset_ms = lambda url: None
    R.time.sleep = lambda s: None
    R.token = lambda env="IG_ACCESS_TOKEN", key="": "dummy" if env == "IG_ACCESS_TOKEN" else ""
    R.VB.load_status = lambda *a: status
    R.VB.save_status = lambda st, *a: saved.append(json.dumps(st))
    R.reel_gate.check = lambda *a, **k: (True, [])
    R.mix_caps = lambda: ({}, None)
    sys.argv = ["reel_post.py"] + argv
    try:
        R.main()
    except SystemExit as e:
        if e.code:
            raise
    return [p["caption"] for p in sent if p.get("media_type") == "REELS"], sent[:]


def new_status(built):
    def st(tpl):
        return {"url": "https://example.invalid/v.mp4", "built_at": built, "template": tpl, "credit": ""}
    s = {nA["id"]: st("news"), nB["id"]: st("news"), sc["id"]: st("score")}
    return s


print("\n--- ドライラン ---")
status = new_status("2026-12-08T10:00:00+09:00")
caps, raw = run(at("2026-12-08T12:00"), [], status)
check("12/8 12:00: A群ニュースと得点型だけ出る（B群は待つ）",
      bool(status[nA["id"]].get("reel_media_id")) and bool(status[sc["id"]].get("reel_media_id"))
      and not status[nB["id"]].get("reel_media_id"))
check("12/8 12:00: B群は失敗に数えない", status[nB["id"]].get("reel_attempts", 0) == 0)
check("12/8 12:00: 全キャプションのタグ5個以下", all(len(TAG.findall(c)) <= 5 for c in caps),
      [len(TAG.findall(c)) for c in caps])
score_params = [p for p in raw if p.get("media_type") == "REELS" and p.get("share_to_feed") == "false"]
check("12/8 12:00: 得点型は share_to_feed=false のまま", len(score_params) == 1)
check("12/8 12:00: 同じ動画の別アップ(STORIES)は出さない", not any(p.get("media_type") == "STORIES" for p in raw))
check("12/8 12:00: 公開したリール2本がシェア待ち(pending+permalink)に積まれる",
      sum(1 for s_ in status.values() if s_.get("share_status") == "pending" and s_.get("reel_permalink", "").startswith("https://www.instagram.com/reel/")) == 2)
check("12/8 12:00: exp_arms に T1 を記録", status[nA["id"]].get("exp_arms", {}).get(X.T1_ID) == "A")
print("  例: A群のキャプション末尾 →", caps[0].split("\n")[-1])

run(at("2026-12-08T21:07"), ["--max", "12"], status)
check("12/8 21:07（21時台の schedule）: B群が出る", bool(status[nB["id"]].get("reel_media_id")))
check("B群の exp_arms", status[nB["id"]].get("exp_arms", {}).get(X.T1_ID) == "B")

status = new_status("2026-12-15T04:00:00+09:00")
caps, _ = run(at("2026-12-15T04:30"), [], status)
check("12/15 4:30: 静音時間は何も出さない", not caps and not any(s.get("t3_skipped") for s in status.values()))
caps, _ = run(at("2026-12-15T07:02"), ["--ignore-quiet", "--max", "12"], status)
check("12/15 7:02（朝まとめ）: A群は出る", bool(status[nA["id"]].get("reel_media_id")))
check("12/15 7:02: B群は 21時まで待つ", not status[nB["id"]].get("reel_media_id"))
check("12/15 7:02（第51週=出さない週）: 得点型は出さず t3_skipped",
      not status[sc["id"]].get("reel_media_id") and bool(status[sc["id"]].get("t3_skipped")))
check("得点型の見送りは失敗に数えない", status[sc["id"]].get("reel_attempts", 0) == 0)
check("見送りの記録 exp_arms T3=B", status[sc["id"]].get("exp_arms", {}).get(X.T3_ID) == "B")
run(at("2026-12-15T21:10"), ["--max", "12"], status)
check("12/15 21:10: B群が出る", bool(status[nB["id"]].get("reel_media_id")))
check("12/15 21:10: 見送った得点型は出ない", not status[sc["id"]].get("reel_media_id"))
run(at("2026-12-22T12:00"), [], status)
check("12/22（出す週）になっても見送った得点型は後から出さない", not status[sc["id"]].get("reel_media_id"))

status = new_status("2026-12-15T10:00:00+09:00")
run(at("2026-12-15T12:00"), [sc["id"]], status)
check("記事番号を指定した手動実行は振り分けを通さない（出さない週でも出る）", bool(status[sc["id"]].get("reel_media_id")))

status = new_status("2026-12-21T10:00:00+09:00")
run(at("2026-12-21T12:00"), [], status)
check("T1 終了後(12/21)は B群も昼に出る", bool(status[nB["id"]].get("reel_media_id")))

print(f"\n{'全部OK' if not fails else f'NG {len(fails)} 件: {fails}'}")
sys.exit(1 if fails else 0)
