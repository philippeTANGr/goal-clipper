from .dedup import dedup, dedup_by_phrase
from .matcher import find_hits, find_near_misses
from .teams import expected_team, team_of_phrase

__all__ = ["dedup", "dedup_by_phrase", "find_hits", "find_near_misses",
           "expected_team", "team_of_phrase"]
