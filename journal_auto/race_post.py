"""推移リールの IG 投稿（キャプションを組む・投稿する）。

投稿の手順は reel_post.py と同じ（me/media REELS → FINISHED 待ち → media_publish → そのリールをシェア待ちに積む）。
reel_post.post_one はキュー（記事）の item を要求するので使わず、関数（token / call / wait_finished /
thumb_offset_ms / mark_share_pending）だけ借りる。呼ぶのは race_reel.py だけ（スイッチ RACE_POST が許した時）。
キャプションの書式は ig_queue.build_caption と同じ並び（見出し→要点3行→💬問いかけ→👉フォロー→写真→タグ。出典の行は入れない＝クリス指示）。
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TAGS = ["#sixten", "#バスケ", "#basketball", "#NBA", "#バスケ好きと繋がりたい"]  # ig_queue の NBA と同じ・5個


def md(iso):
    _, m, d = iso.split("-")
    return f"{int(m)}/{int(d)}"


def facts(data, meta):
    """データから機械的に出せる事実だけ: 1位・1位と2位の差・この1週間で順位を一番上げた選手"""
    P, dates = data["players"], data["dates"]
    last = len(dates) - 1

    def ranking(di):
        q = [pid for pid, p in P.items() if p["q"][di]]
        return sorted(q, key=lambda x: -P[x]["v"][di])

    name = lambda pid: P[pid]["ja"] or P[pid]["en"]
    now = ranking(last)
    out = {"leader": name(now[0]), "leader_value": P[now[0]]["v"][last], "gap": P[now[0]]["v"][last] - P[now[1]]["v"][last],
           "second": name(now[1])}
    # 1週間前（最終日の7日前以前で一番新しい日）
    import datetime
    t = datetime.date.fromisoformat(dates[last]) - datetime.timedelta(days=7)
    wi = max((i for i, d in enumerate(dates) if datetime.date.fromisoformat(d) <= t), default=None)
    if wi is not None:
        before = {pid: i for i, pid in enumerate(ranking(wi))}
        ups = [(before[pid] - i, pid, i) for i, pid in enumerate(now[:10]) if pid in before and before[pid] - i > 0]
        if ups:
            up, pid, i = max(ups, key=lambda t: (t[0], -t[2]))
            out["riser"] = {"name": name(pid), "from": before[pid] + 1, "to": i + 1}
    return out


def caption(data, meta, photo_credits):
    f = facts(data, meta)
    d = md(meta["data_through"])
    th = meta["theme"]
    num = lambda v: f"{v:.{th['decimals']}f}" if th["decimals"] else f"{int(round(v))}"  # 累計は同数用の端数を落とす
    lines = [f"【{th['caption_title']}】{d}時点の1位は{f['leader']}（{num(f['leader_value'])}{th['unit']}）", ""]
    gap = num(f["gap"])
    pts = [f"・1位{f['leader']}、2位{f['second']}との差は{gap}{th['unit']}" if float(gap) > 0
           else f"・1位{f['leader']}と2位{f['second']}は同じ{num(f['leader_value'])}{th['unit']}"]
    if f.get("riser"):
        r = f["riser"]
        pts.append(f"・この1週間で一番順位を上げたのは{r['name']}（{r['from']}位→{r['to']}位）")
    pts.append(f"・{meta['season']}シーズン開幕{md(meta['opening'])}からの{th['caption_note']}")
    lines += pts + [""]
    lines += [f"💬 {th['question']}", "👇 コメントで教えて！", ""]
    lines.append("👉 最新のバスケニュースは @sixten をフォローしてチェック")
    lines.append("")
    if photo_credits:
        lines.append("写真: " + "／".join(photo_credits))
    lines.append("")
    lines.append(" ".join(TAGS))
    return "\n".join(lines)


def post(url, cap, share_to_feed=True, share=True):
    """リールを公開 → (reel_media_id, reel_permalink)。share=True なら呼び出し側がシェア待ちに積む。
    同じ動画を別アップでストーリーにはしない（リールのままシェア・2026-12-18）。トークンが無ければ RuntimeError"""
    import ig_queue as Q
    import reel_post as RP
    tok = RP.token()
    if not tok:
        raise RuntimeError("IG トークンが無いので投稿しない")
    params = {"media_type": "REELS", "video_url": url, "caption": Q.cap_hashtags(cap),
              "share_to_feed": "true" if share_to_feed else "false"}
    off = RP.thumb_offset_ms(url)
    if off is not None:
        params["thumb_offset"] = str(off)
    cid = RP.call("me/media", params, "POST", tok)["id"]
    RP.wait_finished(cid, tok)
    rid = RP.call("me/media_publish", {"creation_id": cid}, "POST", tok)["id"]
    permalink = ""
    if share:
        try:
            permalink = RP.call(rid, {"fields": "permalink"}, tok=tok).get("permalink", "")
        except Exception as e:  # noqa: BLE001  リールは出ているので止めない
            print(f"  WARN: permalink が取れなかった: {e}", file=sys.stderr)
    return rid, permalink
