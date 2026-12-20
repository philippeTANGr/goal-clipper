"""规则层单测：同音归一、短语定位、逐词去重、队伍判定。"""

from goal_clipper.config import DEFAULT_TEAM_BY_NAME, Rule, RuleSet
from goal_clipper.core.asr.lexicon import normalize
from goal_clipper.core.rules import (dedup, dedup_by_phrase, expected_team,
                                     find_hits, team_of_phrase)
from goal_clipper.store.models import Hit


def _seg(start, end, text, words):
    return {"s": start, "e": end, "text": text, "words": words}


SEGMENTS = [
    _seg(148.1, 149.9, "来篮队进球了", [
        {"w": "来", "s": 148.1, "e": 148.4},
        {"w": "篮队", "s": 148.4, "e": 148.9},
        {"w": "进球了", "s": 148.9, "e": 149.9},
    ]),
    _seg(661.0, 665.2, "好球红队进球了", [
        {"w": "好球", "s": 661.0, "e": 661.9},
        {"w": "红队", "s": 661.9, "e": 662.4},
        {"w": "进球了", "s": 662.4, "e": 665.2},
    ]),
]


def test_normalize_fixes_homophone():
    assert normalize("篮 队", {"篮队": "蓝队"}) == "蓝队"
    assert normalize("懒队进球了", {"懒队": "蓝队"}) == "蓝队进球了"


def test_normalize_traditional_chars():
    assert normalize("籃队进球了", {}) == "蓝队进球了"
    assert normalize("紅隊进球了", {}) == "红队进球了"


def test_find_hits_when_chars_split_across_words():
    segments = [_seg(417.2, 419.9, "籃队进球了", [
        {"w": "籃", "s": 417.2, "e": 417.5},
        {"w": "队进球了", "s": 417.5, "e": 419.9},
    ])]
    hits = find_hits(segments, RuleSet(rules=[Rule("蓝队进球了")]))
    assert len(hits) == 1
    assert hits[0].team == "蓝队"
    assert hits[0].start == 417.2


def test_find_hits_maps_char_times():
    rules = RuleSet(rules=[Rule("蓝队进球了")])
    hits = find_hits(SEGMENTS, rules)
    assert len(hits) == 1
    assert hits[0].team == "蓝队"
    assert hits[0].start == 148.4
    assert hits[0].end == 149.9


def test_find_hits_keeps_team_from_phrase():
    rules = RuleSet(rules=[Rule("红队进球了")])
    hits = find_hits(SEGMENTS, rules)
    assert len(hits) == 1
    assert hits[0].team == "红队"


def test_find_hits_uses_each_rule_timing():
    rules = RuleSet(rules=[
        Rule("蓝队进球了", pre=12.0, post=0.5, dedup=3.0),
        Rule("红队进球了", pre=6.0, post=0.2, dedup=8.0),
    ])
    hits = {hit.phrase: hit for hit in find_hits(SEGMENTS, rules)}
    assert hits["蓝队进球了"].pre == 12.0
    assert hits["蓝队进球了"].dedup == 3.0
    assert hits["红队进球了"].pre == 6.0
    assert hits["红队进球了"].post == 0.2


def test_find_hits_tolerates_homophones_by_pinyin():
    """「岚队进求了」与「蓝队进球了」字符不同但音节一致，应命中一次。"""
    segments = [_seg(300.0, 302.4, "岚队，进求了", [
        {"w": "岚队", "s": 300.0, "e": 300.8},
        {"w": "，", "s": 300.8, "e": 300.9},
        {"w": "进求了", "s": 300.9, "e": 302.4},
    ])]
    rules = RuleSet(rules=[Rule("蓝队进球了")])
    hits = find_hits(segments, rules)
    assert len(hits) == 1
    assert hits[0].phrase == "蓝队进球了"
    assert hits[0].start == 300.0
    assert hits[0].end == 302.4


def test_pinyin_match_does_not_duplicate_exact_hit():
    rules = RuleSet(rules=[Rule("蓝队进球了")])
    hits = find_hits(SEGMENTS, rules)
    assert len(hits) == 1


def test_dedup_keeps_first_in_window():
    hits = [Hit(team="蓝队", phrase="蓝队进球了", start=748.12, end=748.48),
            Hit(team="蓝队", phrase="蓝队进球了", start=750.32, end=751.14)]
    kept, dropped = dedup(hits, 5.0)
    assert [h.start for h in kept] == [748.12]
    assert len(dropped) == 1
    assert dropped[0].drop_reason == "dedup<5s"


def test_dedup_by_phrase_uses_own_window():
    hits = [
        Hit(team="蓝队", phrase="蓝队进球了", start=100.0, end=101.0, dedup=5.0),
        Hit(team="红队", phrase="红队进球了", start=101.5, end=102.0, dedup=5.0),
        Hit(team="蓝队", phrase="蓝队进球了", start=103.0, end=103.5, dedup=5.0),
        Hit(team="红队", phrase="红队进球了", start=112.0, end=112.5, dedup=5.0),
    ]
    kept, dropped = dedup_by_phrase(hits)
    assert [h.start for h in kept] == [100.0, 101.5, 112.0]
    assert [h.start for h in dropped] == [103.0]


def test_dedup_by_phrase_does_not_cross_keywords():
    hits = [
        Hit(team="蓝队", phrase="蓝队进球了", start=200.0, end=201.0, dedup=10.0),
        Hit(team="红队", phrase="红队进球了", start=201.0, end=202.0, dedup=10.0),
    ]
    kept, dropped = dedup_by_phrase(hits)
    assert len(kept) == 2
    assert dropped == []


def test_team_filter_by_filename():
    assert expected_team("1106 -2-blue.mp4", DEFAULT_TEAM_BY_NAME) == "蓝队"
    assert expected_team("1106-3-RED.mp4", DEFAULT_TEAM_BY_NAME) == "红队"
    assert expected_team("1106-1.mp4", DEFAULT_TEAM_BY_NAME) == ""
    assert team_of_phrase("蓝队进球了", DEFAULT_TEAM_BY_NAME) == "蓝队"
