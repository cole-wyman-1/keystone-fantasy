from lib.playoffs import league_bracket, podium

SEEDS = [11, 12, 13, 14, 15, 16, 17, 18]   # team ids in seed order


def mu(mid, h, a, hp=0.0, ap=0.0, winner="UNDECIDED", tier="WINNERS_BRACKET"):
    return {"matchup_id": mid, "home_team_id": h, "away_team_id": a, "home_points": hp, "away_points": ap, "winner": winner, "playoff_tier": tier}


def wk(n, *ms):
    return {"matchup_period": n, "matchups": list(ms)}


def teams(game):
    return [s["team_id"] for s in game["sides"]]


BYES = (mu(1, 11, None, ap=None), mu(4, 12, None, ap=None))
W15_OPEN = wk(15, BYES[0], mu(2, 14, 15), mu(3, 13, 16), BYES[1], mu(5, 17, 18, tier="LOSERS_CONSOLATION_LADDER"))
W15 = wk(15, BYES[0], mu(2, 14, 15, 90, 100, "AWAY"), mu(3, 13, 16, 120, 80, "HOME"), BYES[1])
W16 = wk(16, mu(6, 15, 11, 99, 98, "HOME"), mu(7, 12, 13, 70, 75, "AWAY"), mu(8, 14, 16, 200, 10, "HOME", "WINNERS_CONSOLATION_LADDER"))
W17 = wk(17, mu(9, 13, 15, 130, 110, "HOME"), mu(10, 11, 12, 180, 90, "HOME", "WINNERS_CONSOLATION_LADDER"))


def test_before_playoffs_is_seeded_and_blank():
    b = league_bracket(SEEDS, [], 14)
    assert [teams(g) for g in b["round1"]] == [[14, 15], [13, 16]]
    assert [teams(g) for g in b["semis"]] == [[11, None], [12, None]]
    assert teams(b["final"]) == [None, None]
    assert podium([b["final"]]) == []


def test_matchups_set_but_not_started_show_no_scores():
    b = league_bracket(SEEDS, [W15_OPEN], 14)
    assert b["round1"][0]["status"] == "upcoming" and b["round1"][0]["sides"][0]["points"] is None


def test_winners_advance_before_espn_posts_the_next_round():
    b = league_bracket(SEEDS, [W15], 14)
    assert [teams(g) for g in b["semis"]] == [[11, 15], [12, 13]]
    assert teams(b["final"]) == [None, None]


def test_full_run_ignores_consolation_games():
    b = league_bracket(SEEDS, [W15, W16, W17], 14)
    assert [g["winner_team_id"] for g in b["semis"]] == [15, 13]
    assert [(s["team_id"], s["seed"], s["points"]) for s in b["final"]["sides"]] == [(15, 5, 110), (13, 3, 130)]
    assert b["final"]["winner_team_id"] == 13 and b["final"]["matchup_id"] == 9


def test_podium_needs_every_final_and_can_include_a_losing_finalist():
    done = league_bracket(SEEDS, [W15, W16, W17], 14)["final"]
    other = {"status": "final", "sides": [{"team_id": 1, "points": 105.0}, {"team_id": 2, "points": 60.0}]}
    assert [s["points"] for s in podium([done, other])] == [130, 110, 105.0]
    assert podium([done, {**other, "status": "live"}]) == []
