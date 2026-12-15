"""Integration checks on generated data/site (skipped if compute.py hasn't run)."""
import json
import re
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parent.parent / "data" / "site"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

pytestmark = pytest.mark.skipif(not (SITE / "meta.json").exists(), reason="run scripts/compute.py first")


def test_no_emails_in_site_data():
    for p in SITE.glob("*.json"):
        assert not EMAIL.search(p.read_text()), f"email address found in {p.name}"


def test_every_slot_has_a_team_and_league():
    people = json.loads((SITE / "people.json").read_text())
    assert len(people) == 84
    assert all(p["team"] for p in people.values())


def test_standings_match_espn_records():
    """Our standings (from matchups) must agree with ESPN's own W-L and PF for completed weeks.
    Regular season only: our standings freeze after it, and ESPN's record is not guaranteed to."""
    root = SITE.parent / "espn"
    if json.loads((SITE / "meta.json").read_text())["weeks_complete"] > json.loads((SITE / "recap.json").read_text())["regular_season_weeks"]:
        pytest.skip("playoffs under way")
    standings = json.loads((SITE / "standings.json").read_text())
    for code, rows in standings.items():
        league = json.loads((root / code / "league.json").read_text())
        espn = {t["espn_team_id"]: t["espn_record"] for t in league["teams"]}
        for r in rows:
            e = espn[r["team_id"]]
            assert (r["wins"], r["losses"], r["ties"]) == (e["wins"], e["losses"], e["ties"]), (code, r["owner"])
            assert abs(r["points_for"] - e["points_for"]) < 0.02, (code, r["owner"])


def test_every_matchup_has_lineups_that_add_up():
    """Both teams of every published matchup have a lineup whose starters sum to the matchup score."""
    weekly = json.loads((SITE / "weekly.json").read_text())
    lineups = json.loads((SITE / "lineups.json").read_text())
    keys = set()
    for code, weeks in weekly.items():
        for wk, w in weeks.items():
            for m in w["matchups"]:
                keys.add(m["key"])
                for side in ("home", "away"):
                    lu = lineups[code][wk][str(m[side]["team_id"])]
                    total = sum(s["player"]["points"] for s in lu["starters"] if s["player"])
                    assert abs(total - m[side]["points"]) < 0.02, (code, wk, m[side]["team_name"])
    assert len(keys) == sum(len(w["matchups"]) for weeks in weekly.values() for w in weeks.values())  # page urls unique


def test_profile_links_and_headshots():
    """Manager links only ever point at keystone.com or LinkedIn, and every photo we publish exists on disk."""
    people = json.loads((SITE / "people.json").read_text())
    public = SITE.parent.parent / "site" / "public"
    for p in people.values():
        url = p.get("profile_url")
        if url:
            assert re.match(r"https://(www\.)?(keystone\.com/our-people/|linkedin\.com/in/)", url), (p["slot_id"], url)
            assert p["profile_source"] in ("keystone", "linkedin")
        if p.get("photo"):
            assert (public / p["photo"]).is_file(), (p["slot_id"], p["photo"])


def test_bracket_matches_espn_round_one():
    """Our seeds 3-6 pairings are exactly ESPN's first playoff round, and the two byes are our seeds 1 and 2."""
    playoffs = json.loads((SITE / "playoffs.json").read_text())
    assert len(playoffs["leagues"]) == 7 and len(playoffs["champions"]) == 7
    for lg in playoffs["leagues"]:
        path = SITE.parent / "espn" / lg["code"] / "weeks" / f"{playoffs['weeks'][0]}.json"
        if not path.exists():
            continue
        espn = [m for m in json.loads(path.read_text())["matchups"] if m["playoff_tier"] == "WINNERS_BRACKET"]
        assert {frozenset(s["team_id"] for s in g["sides"]) for g in lg["round1"]} == \
            {frozenset((m["home_team_id"], m["away_team_id"])) for m in espn if m["away_team_id"] is not None}, lg["code"]
        assert {g["sides"][0]["team_id"] for g in lg["semis"]} == {m["home_team_id"] for m in espn if m["away_team_id"] is None}, lg["code"]


def test_recap_agrees_with_standings():
    recap = json.loads((SITE / "recap.json").read_text())
    rows = [r for lg in json.loads((SITE / "standings.json").read_text()).values() for r in lg]
    a = {x["id"]: x["entries"] for s in recap["sections"] for x in s["awards"]}
    assert a["most_pf"][0]["value"] == max(r["points_for"] for r in rows)
    assert a["least_pa"][0]["value"] == min(r["points_against"] for r in rows)
    assert a["best_week"][0]["value"] == max(r["high"] for r in rows)
    assert a["worst_week"][0]["value"] == min(r["low"] for r in rows)
