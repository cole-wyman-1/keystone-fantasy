"""Regular-season superlatives across all leagues. Pure functions, no file I/O.

Every award is a top 5. Ties in a stat are broken by total points scored, and tied entries share a rank.
Entries carry ready-to-print strings (`display`, `detail`) so the page only lays them out.

  rows:    standings rows of every league (regular season only), with league_code / slot_id / owner / team_name
  games:   regular-season game rows (two per matchup), tagged the same way, plus matchup_key
  extras:  (league_code, team_id, week) -> {bench_points, optimal_points, left_on_table, top_player}
  starts:  (league_code, team_id, week) -> [{player_id, name, position, points}] for started players
"""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean, pstdev

TOP = 5


def _f(n: float, d: int = 2) -> str:
    return f"{n:,.{d}f}"


def _signed(n: float, d: int = 2) -> str:
    return f"{n:+,.{d}f}"


def rank_entries(items: list[dict], *, high: bool = True, n: int = TOP) -> list[dict]:
    """items carry `value` (and `tiebreak`, higher first). Returns the top n with shared ranks for equal values."""
    items = sorted(items, key=lambda x: (-x["value"] if high else x["value"], -x.get("tiebreak", 0)))[:n]
    out = []
    for i, x in enumerate(items, 1):
        tied = bool(out) and x["value"] == items[i - 2]["value"]
        out.append({**{k: v for k, v in x.items() if k != "tiebreak"}, "rank": out[-1]["rank"] if tied else i})
    return out


def _who(r: dict) -> dict:
    return {k: r[k] for k in ("slot_id", "owner", "team_name", "league_code")}


def build(rows: list[dict], games: list[dict], extras: dict, starts: dict, league_names: dict[str, str]) -> list[dict]:
    by_team: dict[tuple, list[dict]] = defaultdict(list)
    for g in sorted(games, key=lambda g: g["week"]):
        by_team[(g["league_code"], g["team_id"])].append(g)
    teams = [(r, by_team[(r["league_code"], r["team_id"])]) for r in rows if by_team[(r["league_code"], r["team_id"])]]
    if not teams:
        return []
    last = max(g["week"] for g in games)
    half = last // 2
    rec = lambda r: f"{r['wins']}-{r['losses']}" + (f"-{r['ties']}" if r["ties"] else "")  # noqa: E731
    extra = lambda g: extras.get((g["league_code"], g["team_id"], g["week"]), {})  # noqa: E731

    def season(value, display, detail, *, high=True, where=lambda r, gs: True):
        return rank_entries([{**_who(r), "value": round(value(r, gs), 4), "display": display(r, gs), "detail": detail(r, gs),
                              "tiebreak": r["points_for"]} for r, gs in teams if where(r, gs)], high=high)

    def weekly(value, display, detail, *, high=True, where=lambda g: True):
        return rank_entries([{**_who(g), "value": round(value(g), 4), "display": display(g), "detail": detail(g), "tiebreak": g["points"],
                              "week": g["week"], "matchup_key": g.get("matchup_key")} for g in games if where(g)], high=high)

    def award(id_, emoji, title, stat, blurb, entries):
        return {"id": id_, "emoji": emoji, "title": title, "stat": stat, "blurb": blurb, "entries": entries}

    score = lambda g: f"{_f(g['points'])} to {_f(g['opp_points'])}"  # noqa: E731
    versus = lambda g: f"vs {g['opp_team_name']}, {score(g)}"  # noqa: E731
    won = lambda g: g["result"] == "W"  # noqa: E731
    lost = lambda g: g["result"] == "L"  # noqa: E731
    pct = lambda r: (r["wins"] + 0.5 * r["ties"]) / r["games"]  # noqa: E731
    ppg = lambda gs: mean(g["points"] for g in gs)  # noqa: E731

    # weekly high in own league (ties: first seen, same as the Weekly Highs page)
    best: dict[tuple, dict] = {}
    for g in games:
        k = (g["league_code"], g["week"])
        if k not in best or g["points"] > best[k]["points"]:
            best[k] = g
    high_count = Counter((g["league_code"], g["team_id"]) for g in best.values())
    team_highs = lambda r: high_count[(r["league_code"], r["team_id"])]  # noqa: E731

    # lineup decisions
    actual = lambda gs: sum(g["points"] for g in gs)  # noqa: E731
    optimal = lambda gs: sum(max(extra(g).get("optimal_points") or 0, g["points"]) for g in gs)  # noqa: E731
    has_opt = lambda r, gs: all(extra(g).get("optimal_points") is not None for g in gs)  # noqa: E731
    thrown = lambda gs: sum(lost(g) and (extra(g).get("optimal_points") or 0) > g["opp_points"] for g in gs)  # noqa: E731

    # player and position totals, points while started only
    pos_pts: dict[tuple, float] = defaultdict(float)
    player_pts: dict[tuple, dict] = {}   # (player, league, team) -> season total
    solo = []
    for g in games:
        for p in starts.get((g["league_code"], g["team_id"], g["week"]), []):
            pos_pts[(g["league_code"], g["team_id"], p["position"])] += p["points"]
            e = player_pts.setdefault((p["player_id"], g["league_code"], g["team_id"]), {**_who(g), "player": p, "points": 0.0})
            e["points"] += p["points"]
            solo.append({**_who(g), "player": p, "points": p["points"], "week": g["week"]})

    def by_player(items, detail):
        """One entry per player (a star is rostered in every league): his best mark, and every team that got it."""
        groups: dict[int, list[dict]] = defaultdict(list)
        for x in items:
            groups[x["player"]["player_id"]].append({**x, "points": round(x["points"], 2)})
        out = []
        for xs in groups.values():
            top = max(x["points"] for x in xs)
            holders = [x for x in xs if x["points"] == top]
            first = min(x.get("week", 0) for x in holders)
            holders = [x for x in holders if x.get("week", 0) == first]
            out.append({"slot_id": None, "owner": "", "league_code": "", "team_name": f"{xs[0]['player']['name']} ({xs[0]['player']['position']})",
                        "value": top, "display": _f(top), "detail": detail(holders),
                        "holders": [{k: h[k] for k in ("slot_id", "team_name", "league_code")} for h in holders]})
        return rank_entries(out)

    n_teams = lambda hs: f"{len(hs)} team{'' if len(hs) == 1 else 's'}"  # noqa: E731

    def room(pos):
        key = lambda r: pos_pts[(r["league_code"], r["team_id"], pos)]  # noqa: E731
        return season(lambda r, gs: key(r), lambda r, gs: _f(key(r)), lambda r, gs: f"{_f(key(r) / len(gs), 1)} per week")

    # leagues
    def per_league(value, display, detail):
        out = []
        for code, name in league_names.items():
            lg = [g for g in games if g["league_code"] == code]
            if lg:
                out.append({"slot_id": None, "owner": "", "team_name": name, "league_code": code, "value": round(value(code, lg), 4),
                            "display": display(code, lg), "detail": detail(code, lg), "tiebreak": sum(g["points"] for g in lg)})
        return rank_entries(out)

    top_of_week = {w: max((g for g in games if g["week"] == w), key=lambda g: g["points"]) for w in {g["week"] for g in games}}
    crowns = Counter(g["league_code"] for g in top_of_week.values())
    centuries = lambda lg: sum(g["points"] >= 150 for g in lg)  # noqa: E731

    sections = [
        {"id": "big", "title": "The big ones", "awards": [
            award("best_record", "🏆", "The Wagon", "Best record", "Everybody hop on.",
                  season(lambda r, gs: pct(r), lambda r, gs: rec(r), lambda r, gs: f"{_f(r['points_for'])} points for")),
            award("most_pf", "🔥", "The Scoring Machine", "Most points for", "Put up numbers all season long.",
                  season(lambda r, gs: r["points_for"], lambda r, gs: _f(r["points_for"]), lambda r, gs: f"{_f(r['ppg'])} per week, {rec(r)}")),
            award("least_pa", "🧱", "The Brick Wall", "Fewest points against", "Best defense in a game where nobody plays defense.",
                  season(lambda r, gs: r["points_against"], lambda r, gs: _f(r["points_against"]),
                         lambda r, gs: f"{_f(r['points_against'] / len(gs))} allowed per week, {rec(r)}", high=False)),
            award("best_week", "💥", "The Nuke", "Most points in a week", "No survivors.",
                  weekly(lambda g: g["points"], lambda g: _f(g["points"]), versus)),
            award("worst_week", "🧊", "The Ice Age", "Fewest points in a week", "We have all been there. Not quite this far, though.",
                  weekly(lambda g: g["points"], lambda g: _f(g["points"]), versus, high=False)),
            award("most_pa", "🎯", "The Dartboard", "Most points against", "Everybody brought their A game against this team.",
                  season(lambda r, gs: r["points_against"], lambda r, gs: _f(r["points_against"]),
                         lambda r, gs: f"{_f(r['points_against'] / len(gs))} allowed per week, {rec(r)}")),
            award("worst_record", "🚽", "The Basement", "Worst record", "There is always next year.",
                  season(lambda r, gs: pct(r), lambda r, gs: rec(r), lambda r, gs: f"{_f(r['points_for'])} points for", high=False)),
            award("least_pf", "🪫", "Low Battery", "Fewest points for", "Please plug in your team.",
                  season(lambda r, gs: r["points_for"], lambda r, gs: _f(r["points_for"]), lambda r, gs: f"{_f(r['ppg'])} per week, {rec(r)}", high=False)),
        ]},
        {"id": "dominance", "title": "Hot hands and cold spells", "awards": [
            award("weekly_highs", "👑", "The Crown Collector", "Most weekly high scores", "Times finishing as the top score in their league.",
                  season(lambda r, gs: team_highs(r), lambda r, gs: f"{team_highs(r)}", lambda r, gs: f"of {len(gs)} weeks", where=lambda r, gs: team_highs(r) > 0)),
            award("all_play", "🌍", "Would Beat Anybody", "Best all-play record", "The record if you played your whole league every single week.",
                  season(lambda r, gs: r["all_play_pct"], lambda r, gs: f"{r['all_play_pct'] * 100:.1f}%",
                         lambda r, gs: f"{r['all_play_wins']:g}-{r['all_play_losses']:g} all-play, {rec(r)} real")),
            award("win_streak", "🚀", "Can't Lose", "Longest win streak", "Insufferable in the group chat.",
                  season(lambda r, gs: r["longest_win_streak"], lambda r, gs: f"{r['longest_win_streak']} wins", lambda r, gs: f"finished {rec(r)}")),
            award("loss_streak", "🕳️", "The Sinkhole", "Longest losing streak", "Thoughts and prayers.",
                  season(lambda r, gs: r["longest_loss_streak"], lambda r, gs: f"{r['longest_loss_streak']} losses", lambda r, gs: f"finished {rec(r)}")),
            award("hot_finish", "🌶️", "Peaking at the Right Time", "Best finish, last 4 weeks", "Nobody wants to see this team in the playoffs.",
                  season(lambda r, gs: ppg(gs[-4:]), lambda r, gs: _f(ppg(gs[-4:])),
                         lambda r, gs: f"per week, went {sum(map(won, gs[-4:]))}-{sum(map(lost, gs[-4:]))}")),
            award("blowout", "🚂", "The Steamroller", "Biggest blowout", "It was over by the early games.",
                  weekly(lambda g: g["points"] - g["opp_points"], lambda g: f"+{_f(g['points'] - g['opp_points'])}", versus, where=won)),
        ]},
        {"id": "luck", "title": "Luck and heartbreak", "awards": [
            award("luckiest", "🍀", "The Horseshoe", "Luckiest team", "Wins above what their scoring deserved (all-play expected wins).",
                  season(lambda r, gs: r["luck"], lambda r, gs: _signed(r["luck"]), lambda r, gs: f"{rec(r)}, expected {_f(r['expected_wins'], 1)} wins")),
            award("unluckiest", "🐈‍⬛", "Snakebitten", "Unluckiest team", "Wins below what their scoring deserved. The schedule maker owes them one.",
                  season(lambda r, gs: r["luck"], lambda r, gs: _signed(r["luck"]), lambda r, gs: f"{rec(r)}, expected {_f(r['expected_wins'], 1)} wins", high=False)),
            award("best_loss", "💔", "The Moral Victory", "Most points in a loss", "Did everything right. Still lost.",
                  weekly(lambda g: g["points"], lambda g: _f(g["points"]), versus, where=lost)),
            award("worst_win", "🥷", "The Heist", "Fewest points in a win", "A win is a win. Don't ask questions.",
                  weekly(lambda g: g["points"], lambda g: _f(g["points"]), versus, high=False, where=won)),
            award("closest", "📏", "By a Whisker", "Closest win", "Somebody is still thinking about this one.",
                  weekly(lambda g: g["points"] - g["opp_points"], lambda g: f"+{_f(g['points'] - g['opp_points'])}", versus, high=False, where=won)),
        ]},
        {"id": "coaching", "title": "Coaching decisions", "awards": [
            award("efficiency", "🧠", "Coach of the Year", "Best lineup efficiency", "Share of the best possible lineup's points actually started.",
                  season(lambda r, gs: actual(gs) / optimal(gs), lambda r, gs: f"{100 * actual(gs) / optimal(gs):.1f}%",
                         lambda r, gs: f"left {_f(optimal(gs) - actual(gs), 1)} points on the table", where=has_opt)),
            award("left_on_table", "🪑", "Bench Boss", "Most points left on the table", "Season total, best possible lineup minus the one that was started.",
                  season(lambda r, gs: optimal(gs) - actual(gs), lambda r, gs: _f(optimal(gs) - actual(gs)),
                         lambda r, gs: f"{_f((optimal(gs) - actual(gs)) / len(gs), 1)} per week", where=has_opt)),
            award("thrown", "🤦", "Beat Themselves", "Most losses a better lineup would have won", "The winning lineup was on the roster the whole time.",
                  season(lambda r, gs: thrown(gs), lambda r, gs: f"{thrown(gs)}", lambda r, gs: f"of {r['losses']} losses", where=lambda r, gs: thrown(gs) > 0)),
            award("bench_week", "🛋️", "Loaded Couch", "Most bench points in a week", "All of it counted for nothing.",
                  weekly(lambda g: extra(g)["bench_points"], lambda g: _f(extra(g)["bench_points"]),
                         lambda g: f"on the bench, starters scored {_f(g['points'])}", where=lambda g: extra(g).get("bench_points") is not None)),
        ]},
        {"id": "personality", "title": "Team personalities", "awards": [
            award("consistent", "⏱️", "The Metronome", "Most consistent", "Smallest week-to-week swing in scoring (standard deviation).",
                  season(lambda r, gs: pstdev(g["points"] for g in gs), lambda r, gs: f"±{_f(pstdev(g['points'] for g in gs), 1)}",
                         lambda r, gs: f"{_f(r['low'])} low, {_f(r['high'])} high", high=False)),
            award("volatile", "🎢", "The Roller Coaster", "Most unpredictable", "Biggest week-to-week swing in scoring (standard deviation).",
                  season(lambda r, gs: pstdev(g["points"] for g in gs), lambda r, gs: f"±{_f(pstdev(g['points'] for g in gs), 1)}",
                         lambda r, gs: f"{_f(r['low'])} low, {_f(r['high'])} high")),
            award("glow_up", "📈", "The Glow-Up", "Biggest second-half improvement", f"Points per week, weeks {half + 1}-{last} against weeks 1-{half}.",
                  season(lambda r, gs: ppg(gs[half:]) - ppg(gs[:half]), lambda r, gs: _signed(ppg(gs[half:]) - ppg(gs[:half])),
                         lambda r, gs: f"from {_f(ppg(gs[:half]), 1)} to {_f(ppg(gs[half:]), 1)} per week", where=lambda r, gs: len(gs) > half > 0)),
            award("fell_off", "📉", "Fell Off", "Biggest second-half drop", f"Points per week, weeks {half + 1}-{last} against weeks 1-{half}.",
                  season(lambda r, gs: ppg(gs[half:]) - ppg(gs[:half]), lambda r, gs: _signed(ppg(gs[half:]) - ppg(gs[:half])),
                         lambda r, gs: f"from {_f(ppg(gs[:half]), 1)} to {_f(ppg(gs[half:]), 1)} per week", high=False, where=lambda r, gs: len(gs) > half > 0)),
        ]},
        {"id": "players", "title": "Players and position rooms", "note": "Points count only while the player was in the starting lineup.", "awards": [
            award("franchise", "⭐", "The Franchise Player", "Most points by one player for one team", "Draft pick of the year.",
                  by_player(player_pts.values(), lambda hs: f"for {n_teams(hs)}")),
            award("solo", "🦸", "One-Man Show", "Best single-player week", "Carried the whole roster on one back.",
                  by_player(solo, lambda hs: f"week {hs[0]['week']}, started by {n_teams(hs)}")),
            award("qb", "🏈", "QB Room", "Most quarterback points", "", room("QB")),
            award("rb", "🐎", "RB Room", "Most running back points", "", room("RB")),
            award("wr", "🧤", "WR Room", "Most wide receiver points", "", room("WR")),
            award("te", "🧲", "TE Room", "Most tight end points", "", room("TE")),
            award("k", "🦵", "The Golden Boot", "Most kicker points", "Yes, kickers get an award.", room("K")),
            award("dst", "🛡️", "The Steel Curtain", "Most D/ST points", "", room("D/ST")),
        ]},
        {"id": "leagues", "title": "League bragging rights", "awards": [
            award("league_ppg", "🏟️", "Toughest League", "Highest average score", "Points per team per week.",
                  per_league(lambda c, lg: ppg(lg), lambda c, lg: _f(ppg(lg)), lambda c, lg: f"{centuries(lg)} scores of 150 or more")),
            award("league_crowns", "🎆", "Home of the Haymakers", "Most top scores of the week", "Weeks in which this league had the best score of all seven.",
                  per_league(lambda c, lg: crowns[c], lambda c, lg: f"{crowns[c]}", lambda c, lg: f"of {len(top_of_week)} weeks")),
        ]},
    ]
    return sections
