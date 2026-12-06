#!/usr/bin/env python3
"""reel_gate.py の試験（2026-12-06）。python3 journal_auto/test_reel_gate.py
止まるべき物が止まり、まともな物は通ることを、実記事（キューの記事番号）と合成データで確かめる。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reel_gate as g

Q = {i["id"]: i for i in g._load_queue()}
LEAD_1311 = ["ESPNのシャムズ・シャラニア記者は現地時間12月4日、番組「NBA Today」でトロント・ラプターズのカワイ・レナードの負傷状況を伝えた。"]
cases = [
    # (名前, item, body, 期待 ok)
    ("1311 当時のリール画面（事実ゼロの1文）", Q["1311"], LEAD_1311, False),
    ("1099 当時のリール画面（同型）", Q["1099"], ["ESPNのシャムズ・シャラニア記者は現地時間11月20日、番組「NBA Today」でトロント・ラプターズのカワイ・レナードの負傷状況を伝えた。"], False),
    ("1310 左足骨折で10〜12週間", Q["1310"], None, True),
    ("634 レナード初回（左膝の腫れで欠場）", Q["634"], None, True),
    ("1042 レナード3週連続の「あと1週間」", Q["1042"], None, False),
    ("656 手術へ（部位は2文目から拾う）", Q["656"], None, True),
    ("1190 リーブス ヒール負傷から復帰", Q["1190"], None, True),
    ("3本目の続報（節目なし）933", Q["933"], None, False),
    ("合成: 部位も見込みもある新規の怪我", {"id": "9999", "date": "2026-12-06", "headline": "クーパー・フラッグ、左足首を捻挫", "excerpt": "", "points": ["左足首の捻挫", "再検査は2週間後"], "subject": ["Cooper Flagg"], "category": "NBA"},
     ["ダラス・マーベリックスのクーパー・フラッグは現地時間12月5日、試合中に左足首を捻挫し、2週間後に再検査を受ける。"], True),
    ("合成: 部位が無い負傷", {"id": "9999", "date": "2026-12-06", "headline": "クーパー・フラッグ、負傷から回復中", "excerpt": "", "points": ["回復は順調"], "subject": ["Cooper Flagg"], "category": "NBA"},
     ["クーパー・フラッグの負傷状況を伝えた。"], False),
    ("怪我でない普通の記事は通す（契約）", Q["177"], None, True),
    # --- 2026-12-06 ESPN ランキング・特集・発表型 ---
    ("267 当時のリール画面（ESPNがプレビュー記事を掲載した、だけ）", Q["267"], ["ESPNは9月28日(現地時間、メディアデー当日)、今夏にチームを移った選手の中から開幕前に最も目が離せない8人を選ぶプレビュー記事を掲載した。"], False),
    ("334 当時のリール画面（最重圧の監督5人を選ぶ記事を掲載した）", Q["334"], ["ESPNは10月1日（現地時間）、開幕を前に最も重圧を背負うNBA監督5人を選ぶプレビュー記事を掲載した。"], False),
    ("1125 当時のリール画面（候補24人を選出した記事を公開した）", Q["1125"], ["ESPNのベン・ゴリバー記者は現地時間11月23日、NBAオールスターゲームに向けて、現時点で最もふさわしい候補24人を選出した記事を公開した。"], False),
    ("267 今のリール本文（名前の入った文に差し替え）", Q["267"], None, True),
    ("334 今のリール本文（監督名・順位が画面に出る）", Q["334"], None, True),
    ("220 NBA Rank（順位だけで名前が無い）", Q["220"], None, False),
    ("239 NBA Rank トップ10（1位ヨキッチ）は通す", Q["239"], None, True),
    ("227 レブロン18位は通す", Q["227"], None, True),
    ("171 フューチャーパワーランキング（見出しに順位）は通す", Q["171"], None, True),
    ("合成: ESPNがランキングを発表しただけ", {"id": "9999", "date": "2026-12-06", "headline": "ESPNが最新パワーランキングを発表", "excerpt": "", "points": [], "subject": [], "category": "NBA"},
     ["ESPNは現地時間12月6日、最新のパワーランキングを発表した。"], False),
    ("合成: 順位と名前が画面にあるランキングは通す", {"id": "9999", "date": "2026-12-06", "headline": "ESPNパワーランキング、スパーズが首位", "excerpt": "", "points": [], "subject": [], "category": "NBA"},
     ["ESPNは最新のパワーランキングを公開し、スパーズが1位、レイカーズが2位、ロケッツが3位に入った。"], True),
    ("球団の人事発表は対象外（693 CEO退任）", Q["693"], None, True),
]
bad = 0
for name, it, body, want in cases:
    ok, why = g.check(it, body=body, items=list(Q.values()))
    flag = "OK " if ok == want else "NG "
    bad += ok != want
    print(flag + name + ("" if ok else "  ← 止まる: " + " / ".join(why)))
# 直近3か月の全記事: 止まる本数が少数（誤爆していない）こと
stop = [i for i in Q.values() if i["date"] >= "2026-09-01" and not g.check(i, items=list(Q.values()))[0]]
print(f"2026-09-01 以降 {sum(1 for i in Q.values() if i['date'] >= '2026-09-01')} 本中、止まる {len(stop)} 本: {[i['id'] for i in stop]}")
if len(stop) > 10:
    bad += 1
    print("NG 止まる本数が多すぎる（誤爆の疑い）")
sys.exit(1 if bad else 0)
