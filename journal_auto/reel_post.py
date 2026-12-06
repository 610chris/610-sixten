#!/usr/bin/env python3
"""縦型ニュース動画（video_build.py が作った mp4）→ @sixten に IG リールとして自動投稿

GitHub Actions（.github/workflows/video-build.yml）が動画を書き出した直後に同じジョブで叩く。
承認なしの全自動・リールだけ（2026-09-29 クリス指定。カルーセル＋承認制の ig_post.py から切り替え）。

    1. Release の動画URLを video_url で渡す（IG が取りに来る）
       302＋octet-stream でも FINISHED まで通ることを 2026-09-29 に実測。
       ⚠️Instagram Login の API は upload_type=resumable（直接アップロード）を受け付けない（400 video_url is required）
    2. コンテナの status_code が FINISHED になるまで待つ
    3. /me/media_publish で公開 → video_status.json（Release 添付）に reel_media_id を書く
    4. 同じ動画を全画面ストーリーとしても公開 → story_media_id（2026-11-05〜・KICKS は対象外）
       得点型（video.template=score）は share_to_feed=false＝グリッドに載せずリールタブだけ

投稿しないもの:
    - JST 3:00〜6:59 に走ったぶん（深夜のニュースは朝7時にまとめて投稿する。--ignore-quiet で解除）
    - POST_FROM より前に書き出された動画（切り替え前の過去動画を一斉に流さない）
    - キューで state=skipped の記事（ig_queue.py skip 134 で止められる）
    - 投稿済み（reel_media_id あり）・3回失敗したもの
    - 実験で今は出さないもの（ig_experiments.hold・2026-12-07〜）
        T1 ニュース型の B 群: JST 21:00〜23:59 以外の実行では待つ（失敗にしない。21時台の schedule で出す）
        T3 得点型を出さない週: t3_skipped を付けて以後も出さない（失敗にしない・溜めて後から出さない）
      記事番号を指定した実行・--test は実験の振り分けを通さない（手で出す時はそのまま出る）

    python3 journal_auto/reel_post.py              # 未投稿を最大 MAX_PER_RUN 本
    python3 journal_auto/reel_post.py 309          # 記事番号を指定（POST_FROM の判定は外す）
    python3 journal_auto/reel_post.py 309 --test   # アップロードして FINISHED まで確かめるだけ（公開しない）
    python3 journal_auto/reel_post.py --ignore-quiet  # 静音時間(3:00〜7:00)でも投稿する

トークンは環境変数 IG_ACCESS_TOKEN（Actions は Secret IG_TOKEN）。無ければ
~/.claude/state/ig_token.txt の IG_ACCESS_TOKEN= 行。Secret は Mac の
~/.claude/scripts/ig_token_secret_sync.py が毎日入れ直す（延長自体は reels_sync.py が毎朝やっている）。
"""

import argparse, json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from collections import Counter
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ig_queue as Q  # noqa: E402
import video_build as VB  # noqa: E402
import reel_gate  # noqa: E402
try:  # キャプションの A/B 実験（growth/ig/experiments.json）。読めなくても投稿は続ける
    import ig_experiments  # noqa: E402
except Exception:
    ig_experiments = None

API = "https://graph.instagram.com/v23.0"
TOKEN_FILE = os.path.expanduser("~/.claude/state/ig_token.txt")

POST_FROM = "2026-09-29T12:50:00+09:00"   # リール自動投稿の稼働開始。これより前の動画は投稿しない
# 投稿しない時間帯（JST）。2026-10-02 クリス指示「夜中にニュースが起きる場合、朝一に投稿をしてほしくて、
# 夜中の3時から朝7時までに起きたやつは全部朝7時に投稿っていうような形をとってほしい」。
# この時間に動画ができても投稿せず（失敗にもしない）、7:00 の schedule 実行でまとめて流す。
QUIET_FROM, QUIET_TO = 3, 7
MAX_PER_RUN = 6
MAX_ATTEMPTS = 3
BETWEEN_POSTS = 60      # 秒。まとめて書き出された日に連投にならないように
POLL_INTERVAL = 10
POLL_LIMIT = 60         # 最大10分待つ
THUMB_BEFORE_END = 0.6  # 秒。サムネにするコマ（終わりのこれだけ前）
# カテゴリ別の本数配分（24時間あたりの上限）。growth/ig/report.py が観察実験の判定後に自動で書く。
# 2026-10-06 クリス指示「KICKS・PR系の投稿本数の配分を見直す（エンゲージの観察実験の結果が出てから）」
# →「これから自分で続けて言いたくないから…言わずとも成立するようにして」。ファイルが無い・上限 null なら今まで通り全部出す。
# 2026-10-10 クリス指示「スニーカーに関するニュースはシックステンジャーナルの方のインスタで上げるのはやめて、
# Kicks Yeetっていう多分俺のインスタがあるはずで、それで上げてってほしくて、シックステンを共同投稿で入れといてほしい。
# それで作り直してほしい。作り直してから今後そっちで上げてってほしい」。
# KICKS の記事は @sixten では出さず、Kicks Yeet（@kick_yeet・2026-10-10 クリス回答）のトークン（環境変数 IG_ACCESS_TOKEN_KICKS／Actions は Secret
# IG_TOKEN_KICKS／Mac は ig_token.txt の IG_KICKS_ACCESS_TOKEN= 行）で投稿し、@sixten を共同投稿者に招待する。
# トークンが無い間は保留（@sixten にも出さない・失敗にも数えない）。@sixten に出済みの KICKS も
# kicks_media_id が無ければ Kicks Yeet で出し直す（＝作り直し）。
KICKS_CAT = "KICKS"
KICKS_COLLAB = ["sixten"]
# 2026-11-05 クリス指示「610のインスタを更新したら…それをストーリーにシェアしてほしい。…画面いっぱいいっぱいのシェアを
# やってほしい」「得点、スコアのやつに関して…グリッドから削除してほしい」。
# ・ストーリー: @sixten にリールを出したら、同じ縦型動画（1080x1920）をそのまま STORIES として出す＝全画面。
#   API にはリールを「ストーリーにシェア（埋め込み）」する機能が無いので、動画そのものを載せる形。
#   STORY_FROM より前に出たリールは対象外（過去分を一斉に流さない）。ストーリーの失敗はリールの成否に影響させない。
# ・得点型（video.template == "score"）は share_to_feed=false で出す＝リールタブだけに出て、プロフィールのグリッドには載らない。
#   投稿後にグリッドから外す API は無い（公式リファレンス「Updating … not supported」）ので、投稿時点で外しておく。
STORY_FROM = "2026-11-05T00:00:00+09:00"
NO_GRID_TEMPLATES = ("score",)
MIX_FILE = os.path.join(HERE, "growth", "ig", "mix.json")
MIX_DROP_H = 48         # 上限で待たされたまま、書き出しからこれだけ過ぎたニュースは出さない（古いニュースを後から流さない）


def mix_caps():
    try:
        m = json.load(open(MIX_FILE, encoding="utf-8"))
        return m.get("daily_cap") or {}, m.get("no_person_cap")
    except Exception:
        return {}, None


def apply_mix(todo, items, status, limit):
    """上限を超える分は今回は出さない（次の実行に回す）。MIX_DROP_H を過ぎたら mix_dropped にして以後出さない"""
    caps, np_cap = mix_caps()
    if not caps and np_cap is None:
        return todo[:limit], False
    now = datetime.now(VB.JST)
    recent = [a for a, st in status.items() if a in items and st.get("reel_posted_at")
              and datetime.fromisoformat(st["reel_posted_at"]) >= now - timedelta(hours=24)]
    cnt = Counter(items[a].get("category") for a in recent)
    npc = sum(1 for a in recent if not items[a].get("subject"))
    keep, dropped = [], False
    for aid in todo:
        if len(keep) >= limit:
            break
        it = items[aid]
        cat, noperson = it.get("category"), not it.get("subject")
        cap = caps.get(cat)
        if (cap is not None and cnt[cat] >= cap) or (np_cap is not None and noperson and npc >= np_cap):
            if now - datetime.fromisoformat(status[aid]["built_at"]) > timedelta(hours=MIX_DROP_H):
                status[aid]["mix_dropped"] = f"{now:%Y-%m-%d %H:%M} 配分の上限（mix.json）で{MIX_DROP_H}時間出せず見送り"
                dropped = True
                print(f"[mix] {aid} 見送り（{cat}・{MIX_DROP_H}時間たっても上限のまま）")
            else:
                print(f"[mix] {aid} 保留（{cat}・24時間の上限に到達）")
            continue
        keep.append(aid)
        cnt[cat] += 1
        npc += noperson
    return keep, dropped


def token(env="IG_ACCESS_TOKEN", key="IG_ACCESS_TOKEN="):
    t = os.environ.get(env, "").strip()
    if t:
        return t
    if os.path.exists(TOKEN_FILE):
        for line in open(TOKEN_FILE, encoding="utf-8"):
            if line.startswith(key):
                return line.split("=", 1)[1].strip()
    return ""


def call(path, params, method="GET", tok=None):
    body = urllib.parse.urlencode(dict(params, access_token=tok)).encode()
    if method == "GET":
        req = urllib.request.Request(f"{API}/{path}?{body.decode()}")
    else:
        req = urllib.request.Request(f"{API}/{path}", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"IG API {e.code}: {e.read().decode(errors='replace')[:500]}") from None


def wait_finished(container_id, tok):
    for _ in range(POLL_LIMIT):
        r = call(container_id, {"fields": "status_code,status"}, tok=tok)
        code = r.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"コンテナが {code}: {r.get('status')}")
        time.sleep(POLL_INTERVAL)
    raise RuntimeError(f"FINISHED にならないままタイムアウト（{POLL_LIMIT * POLL_INTERVAL}秒）")


def reel_caption(item, credit):
    """投稿直前に ig_queue.build_caption で組み直す（キューに入った時点の古い書式を出さない）。

    「写真:」は動画の背景写真のクレジットに差し替える。背景は記事ヒーローと別の写真
    （Commons 等）になることが多く、CC BY の表示義務は動画に実際に使った写真に対して負う。
    クレジットが無い（記事ヒーロー流用）時は記事のまま。--caption で手書きした記事だけはそのまま使う。
    """
    if item.get("caption_manual") and item.get("caption"):
        return item["caption"]
    return Q.build_caption(dict(item, photo_credit=credit or item.get("photo_credit", "")))


def thumb_offset_ms(url):
    """サムネ（カバー）にするコマ＝終わりの THUMB_BEFORE_END 秒前（文字が全部出そろった画面）。

    2026-09-29 クリス指定「サムネが、この今送った状態になるように」。確認用の一覧も同じ時刻で切り出している。
    長さが測れない時は None（IG の既定＝先頭付近のコマになる）。
    """
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", url], capture_output=True, text=True, timeout=60).stdout
        return max(0, int((float(out.strip()) - THUMB_BEFORE_END) * 1000))
    except Exception as e:
        print(f"    WARN: 動画の長さが測れずサムネ指定なし: {e}", file=sys.stderr)
        return None


def post_one(item, st, tok, test=False, collab=None):
    if not st["url"].startswith("http"):
        raise RuntimeError(f"動画が Release に上がっていない: {st['url']}")
    caption = reel_caption(item, st.get("credit", ""))
    if ig_experiments:
        caption, arms = ig_experiments.apply(caption, item, datetime.now(VB.JST), st)
        if arms:
            st["exp_arms"] = arms   # どのアームで出したか（video_status.json に残る）
    caption = Q.cap_hashtags(caption)   # ハッシュタグは全SNSで5個まで（手書きキャプションも含めて最後に保証）
    in_grid = (item.get("video") or {}).get("template") not in NO_GRID_TEMPLATES
    params = {"media_type": "REELS", "video_url": st["url"],
              "caption": caption,
              "share_to_feed": "true" if in_grid else "false"}
    if not in_grid:
        print("    得点型なのでグリッドに載せない（share_to_feed=false・リールタブだけ）")
    if collab:
        params["collaborators"] = json.dumps(collab)
    off = thumb_offset_ms(st["url"])
    if off is not None:
        params["thumb_offset"] = str(off)
        print(f"    サムネ = {off / 1000:.1f}秒目")
    cid = call("me/media", params, "POST", tok)["id"]
    print(f"    container {cid} → FINISHED 待ち")
    wait_finished(cid, tok)
    if test:
        print("    --test なので公開しない（コンテナは24時間で自動で消える）")
        return None
    return call("me/media_publish", {"creation_id": cid}, "POST", tok)["id"]


def post_story(st, tok, test=False):
    """リールと同じ縦型動画を全画面のストーリーとして出す（9:16 なので切れ・余白なし）"""
    cid = call("me/media", {"media_type": "STORIES", "video_url": st["url"]}, "POST", tok)["id"]
    print(f"    story container {cid} → FINISHED 待ち")
    wait_finished(cid, tok)
    if test:
        print("    --test なのでストーリーも公開しない")
        return None
    return call("me/media_publish", {"creation_id": cid}, "POST", tok)["id"]


def story_one(aid, st, status, tok):
    """@sixten のリールを出した直後に呼ぶ。失敗は story_error に残し、次の実行で拾い直す（最大 MAX_ATTEMPTS 回）"""
    try:
        sid = post_story(st, tok)
    except Exception as e:
        st["story_attempts"] = st.get("story_attempts", 0) + 1
        st["story_error"] = str(e)[:500]
        VB.save_status(status, True)
        print(f"  ✗ ストーリー失敗（リールは出ている）: {e}", file=sys.stderr)
        return False
    st["story_media_id"] = sid
    st["story_posted_at"] = datetime.now(VB.JST).isoformat(timespec="seconds")
    st.pop("story_error", None)
    VB.save_status(status, True)
    print(f"  ✓ ストーリーに出した story_media_id={sid}")
    return True


def story_pending(status, items):
    """リールは出たのにストーリーがまだ（失敗・取りこぼし）のもの。STORY_FROM 以降に出たリールだけ"""
    start = datetime.fromisoformat(STORY_FROM)
    out = []
    for aid, st in sorted(status.items()):
        it = items.get(aid)
        if (not it or it.get("category") == KICKS_CAT or not st.get("reel_media_id")
                or st.get("story_media_id") or st.get("story_attempts", 0) >= MAX_ATTEMPTS
                or not st.get("reel_posted_at")
                or datetime.fromisoformat(st["reel_posted_at"]) < start):
            continue
        out.append(aid)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--test", action="store_true", help="公開せず FINISHED まで確かめる")
    ap.add_argument("--max", type=int, default=MAX_PER_RUN)
    ap.add_argument("--ignore-quiet", action="store_true",
                    help=f"{QUIET_FROM}:00〜{QUIET_TO}:00 でも投稿する（{QUIET_TO}:00 の取りこぼし回収用）")
    args = ap.parse_args()

    if not (args.ids or args.test or args.ignore_quiet) and QUIET_FROM <= datetime.now(VB.JST).hour < QUIET_TO:
        print(f"今は {QUIET_FROM}:00〜{QUIET_TO}:00 の静音時間なので投稿しない（{QUIET_TO}:00 にまとめて投稿する）")
        return

    tok = token()
    if not tok:
        print("IG トークンが無いのでリール投稿は飛ばす（Secret IG_TOKEN を確認）")
        return
    ktok = token("IG_ACCESS_TOKEN_KICKS", "IG_KICKS_ACCESS_TOKEN=")
    status = VB.load_status(True)
    items = {it["id"]: it for it in json.load(open(VB.video_input.QUEUE, encoding="utf-8"))["items"]}
    want = {str(i).zfill(3) for i in args.ids}
    start = datetime.fromisoformat(POST_FROM)

    todo, kicks_todo = [], []
    exp_dirty = False
    for aid, st in sorted(status.items()):
        it = items.get(aid)
        if not it or it.get("state") == "skipped" or st.get("no_photo") or \
                ((st.get("mix_dropped") or st.get("t3_skipped")) and not want):
            continue
        if not st.get("reel_media_id") and not reel_gate.check(it, items=list(items.values()))[0]:
            continue   # 中身のない怪我・欠場記事（reel_gate.py）。未投稿ならここで止める
        if it.get("category") == KICKS_CAT:
            # KICKS は Kicks Yeet 側の投稿状況（kicks_media_id）で判定する。下の mix 配分（@sixten 用）は通さない
            if not ktok:
                if not want or aid in want:
                    st_note = "（@sixten 出済み・作り直し待ち）" if st.get("reel_media_id") else ""
                    print(f"[kicks] {aid} 保留{st_note}: Kicks Yeet のトークン（Secret IG_TOKEN_KICKS）が無い")
                continue
            if want and aid not in want:
                continue
            if st.get("kicks_media_id") or st.get("kicks_attempts", 0) >= MAX_ATTEMPTS:
                continue
            if not want and datetime.fromisoformat(st["built_at"]) < start:
                continue
            kicks_todo.append(aid)
            continue
        if want:
            if aid in want and (args.test or not st.get("reel_media_id")):
                todo.append(aid)
            continue
        if st.get("reel_media_id") or st.get("reel_attempts", 0) >= MAX_ATTEMPTS:
            continue
        if datetime.fromisoformat(st["built_at"]) < start:
            continue
        if not args.test and ig_experiments:
            why, msg = ig_experiments.hold(it, st, datetime.now(VB.JST))
            if why == "t3_skip":
                st["t3_skipped"] = f"{datetime.now(VB.JST):%Y-%m-%d %H:%M} {msg}"
                st["exp_arms"] = dict(st.get("exp_arms") or {}, **{ig_experiments.T3_ID: "B"})
                exp_dirty = True
                print(f"[T3] {aid} 見送り（{msg}・失敗には数えない）")
                continue
            if why == "t1_wait":
                print(f"[T1] {aid} 保留（{msg}）")
                continue
        todo.append(aid)
    if exp_dirty:
        VB.save_status(status, True)
    if want or args.test:
        todo = todo[: args.max]
    else:
        todo, dropped = apply_mix(todo, items, status, args.max)
        if dropped:
            VB.save_status(status, True)
    kicks_todo = kicks_todo[: args.max]
    failed = 0
    # 前回までにストーリーだけ出せなかったリールを拾い直す（記事指定・--test の時はしない）
    if not (want or args.test):
        for aid in story_pending(status, items)[: args.max]:
            print(f"[story] {aid} {items[aid]['headline']}（ストーリーの出し直し）")
            if not story_one(aid, status[aid], status, tok):
                failed += 1
    if not todo and not kicks_todo:
        print("投稿するリールはない")
        if failed:
            sys.exit(1)
        return

    jobs = [(a, False) for a in todo] + [(a, True) for a in kicks_todo]
    for n, (aid, kicks) in enumerate(jobs):
        if n:
            time.sleep(BETWEEN_POSTS)
        st = status[aid]
        print(f"[{'kicks' if kicks else 'reel'}] {aid} {items[aid]['headline']}")
        try:
            media_id = post_one(items[aid], st, ktok if kicks else tok, args.test,
                                KICKS_COLLAB if kicks else None)
        except Exception as e:
            failed += 1
            print(f"  ✗ 失敗: {e}", file=sys.stderr)
            if not args.test:
                pre = "kicks" if kicks else "reel"
                st[f"{pre}_attempts"] = st.get(f"{pre}_attempts", 0) + 1
                st[f"{pre}_error"] = str(e)[:500]
                VB.save_status(status, True)
            continue
        if args.test:
            if not kicks:
                try:
                    post_story(st, tok, test=True)
                    print("  ✓ テスト通過（リール＋ストーリー）")
                except Exception as e:
                    failed += 1
                    print(f"  ✗ ストーリーのテスト失敗: {e}", file=sys.stderr)
            else:
                print("  ✓ テスト通過")
            continue
        pre = "kicks" if kicks else "reel"
        st[f"{pre}_media_id"] = media_id
        st[f"{pre}_posted_at"] = datetime.now(VB.JST).isoformat(timespec="seconds")
        st.pop(f"{pre}_error", None)
        VB.save_status(status, True)
        print(f"  ✓ 投稿した ig_media_id={media_id}")
        if not kicks:   # @sixten のリールは全部、同じ動画を全画面ストーリーにも出す
            if not story_one(aid, st, status, tok):
                failed += 1
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
