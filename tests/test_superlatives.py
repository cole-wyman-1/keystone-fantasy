from fixture_league import TEAM_IDS, WEEKS
from lib.records import games_from_weeks, standings
from lib.superlatives import build, rank_entries


def awards():
    who = lambda t: {"slot_id": f"X-{t}", "owner": f"O{t}", "team_name": f"T{t}", "league_code": "X"}  # noqa: E731
    raw = games_from_weeks(WEEKS)
    games = [{**g, **who(g["team_id"]), "opp_team_name": f"T{g['opp_id']}"} for g in raw]
    rows = [{**r, **who(r["team_id"])} for r in standings(raw, TEAM_IDS, 14)]
    star = {"player_id": 7, "name": "Star", "position": "RB"}
    starts = {("X", 1, 1): [{**star, "points": 30.0}], ("X", 2, 1): [{**star, "points": 30.0}], ("X", 1, 2): [{**star, "points": 5.0}]}
    return {a["id"]: a["entries"] for s in build(rows, games, {}, starts, {"X": "League X"}) for a in s["awards"]}


def test_headline_awards_match_hand_computed_fixture():
    a = awards()
    assert [e["team_name"] for e in a["best_record"]][:2] == ["T3", "T1"]   # both 2-1, T3 has more points
    assert [e["rank"] for e in a["best_record"]] == [1, 1, 3, 3]
    assert (a["most_pf"][0]["team_name"], a["most_pf"][0]["value"]) == ("T2", 300)
    assert (a["least_pa"][0]["team_name"], a["least_pa"][0]["value"]) == ("T4", 260)
    assert (a["best_week"][0]["team_name"], a["best_week"][0]["value"], a["best_week"][0]["week"]) == ("T2", 130, 3)
    assert (a["worst_week"][0]["team_name"], a["worst_week"][0]["value"]) == ("T1", 60)
    assert (a["closest"][0]["team_name"], a["closest"][0]["value"]) == ("T3", 1)
    assert all(len(v) <= 5 for v in a.values())


def test_player_awards_list_each_player_once():
    a = awards()
    assert len(a["solo"]) == 1 and [h["team_name"] for h in a["solo"][0]["holders"]] == ["T1", "T2"]
    assert a["franchise"][0]["value"] == 35.0 and [h["team_name"] for h in a["franchise"][0]["holders"]] == ["T1"]


def test_rank_entries_low_is_best():
    assert [(e["value"], e["rank"]) for e in rank_entries([{"value": v} for v in (3, 1, 1, 2)], high=False)] == [(1, 1), (1, 1), (2, 3), (3, 4)]
