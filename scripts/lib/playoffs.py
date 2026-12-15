"""Playoff bracket logic. Pure functions, no file I/O.

Every league: 6 seeds, seeds 1 and 2 on bye, no reseeding, one week per round.
  round 1 (first playoff week): 4 v 5, 3 v 6
  semifinals:                   1 v winner(4/5), 2 v winner(3/6)
  final (championship week):    the two semifinal winners; the winner is the league champion
Keystone championship: the 14 finalists (2 per league) are ranked by championship-week score, top 3 = podium.

ESPN's own pairings are used as soon as they exist; until then winners are advanced from the previous round.
"""
from __future__ import annotations

WINNERS = "WINNERS_BRACKET"


def _side(team_id: int | None, seed_of: dict[int, int], points: float | None = None, waiting_for: str = "") -> dict:
    return {"team_id": team_id, "seed": seed_of.get(team_id), "points": points,
            "waiting_for": "" if team_id is not None else waiting_for}


def _game(week: dict | None, week_no: int, top: int | None, bottom: int | None, seed_of: dict, waiting: tuple[str, str]) -> dict:
    """One bracket game. top/bottom are the teams we expect from the previous round (None = not decided yet)."""
    out = {"week": week_no, "matchup_id": None, "status": "upcoming", "winner_team_id": None,
           "sides": [_side(top, seed_of, None, waiting[0]), _side(bottom, seed_of, None, waiting[1])]}
    if not week or (top is None and bottom is None):
        return out
    m = next((m for m in week["matchups"] if m["playoff_tier"] == WINNERS and m["away_team_id"] is not None
              and {top, bottom} & {m["home_team_id"], m["away_team_id"]}), None)
    if not m:
        return out
    pts = {m["home_team_id"]: m["home_points"], m["away_team_id"]: m["away_points"]}
    if top not in pts:   # keep the expected team on its own line and let ESPN fill in the other one
        top = next(t for t in pts if t != bottom)
    if bottom not in pts or bottom == top:
        bottom = next(t for t in pts if t != top)
    decided = m["winner"] != "UNDECIDED"
    started = decided or any((x["home_points"] or 0) > 0 or (x["away_points"] or 0) > 0 for x in week["matchups"])
    out["matchup_id"] = m["matchup_id"]
    out["status"] = "final" if decided else "live" if started else "upcoming"
    out["winner_team_id"] = {"HOME": m["home_team_id"], "AWAY": m["away_team_id"]}.get(m["winner"])
    out["sides"] = [_side(t, seed_of, pts[t] if started else None) for t in (top, bottom)]
    return out


def league_bracket(seeds: list[int], weeks: list[dict], regular_season_weeks: int) -> dict:
    """seeds: team ids in seed order (at least 6). weeks: normalized week files."""
    seed_of = {t: i for i, t in enumerate(seeds, 1)}
    by_week = {w["matchup_period"]: w for w in weeks}
    w1, w2, w3 = (regular_season_weeks + i for i in (1, 2, 3))
    s = seeds
    r1 = [_game(by_week.get(w1), w1, s[3], s[4], seed_of, ("", "")),
          _game(by_week.get(w1), w1, s[2], s[5], seed_of, ("", ""))]
    semis = [_game(by_week.get(w2), w2, s[0], r1[0]["winner_team_id"], seed_of, ("", "Winner of 4 / 5")),
             _game(by_week.get(w2), w2, s[1], r1[1]["winner_team_id"], seed_of, ("", "Winner of 3 / 6"))]
    final = _game(by_week.get(w3), w3, semis[0]["winner_team_id"], semis[1]["winner_team_id"], seed_of, ("", ""))
    return {"round1": r1, "semis": semis, "final": final}


def podium(finals: list[dict]) -> list[dict]:
    """Top 3 finalists by championship-week score. Empty until every league's final is decided."""
    if not finals or any(f["status"] != "final" for f in finals):
        return []
    return sorted((s for f in finals for s in f["sides"]), key=lambda s: -s["points"])[:3]
