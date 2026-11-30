"""队伍判定：从喊话短语或源文件名推断归属。"""

from __future__ import annotations


def team_of_phrase(phrase: str, team_by_name: dict[str, str]) -> str:
    """按短语前缀/包含关系识别队伍，例如“蓝队进球了” -> 蓝队。"""
    teams = sorted(set(team_by_name.values()), key=len, reverse=True)
    for team in teams:
        if phrase.startswith(team):
            return team
    for team in teams:
        if team and team in phrase:
            return team
    return ""


def expected_team(filename: str, team_by_name: dict[str, str]) -> str:
    """按文件名关键字限制队伍：含 blue 只认蓝队，含 red 只认红队。"""
    stem = filename.lower()
    for keyword, team in team_by_name.items():
        if keyword.lower() in stem:
            return team
    return ""
