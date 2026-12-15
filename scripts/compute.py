"""Derive everything the site needs from data/master.json + data/espn/ and write data/site/.

Outputs (all JSON, no emails anywhere):
  meta.json, leagues.json, people.json, standings.json, weekly.json, highs.json,
  records.json, power.json, trades.json, lineups.json
  playoffs.json (combined 7-league bracket, Final 14, podium), recap.json (regular-season superlatives)
  sweats.json (Monday Night Sweats) is a snapshot: rewritten only by a refresh that lands between
  Sunday night and Monday night football, otherwise left as it was.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.icons import profile_icons  # noqa: E402
from lib.espn_ids import LINEUP_SLOT_MAP  # noqa: E402
from lib.lineup import display_lineup, optimal_lineup  # noqa: E402
from lib.playoffs import league_bracket, podium  # noqa: E402
from lib.superlatives import build as build_superlatives  # noqa: E402
from lib.sweats import estimate_win_prob, in_final_day_window, pick_sweats, remaining_starters  # noqa: E402
from lib.trades import PRO_TEAMS, sides as trade_sides  # noqa: E402
from lib.records import (games_from_weeks, playoff_picture, power_rank, record_book, standings,  # noqa: E402
                         weekly_highs)

ROOT = Path(__file__).resolve().parent.parent
MASTER = ROOT / "data" / "master.json"
ESPN = ROOT / "data" / "espn"
SITE = ROOT / "data" / "site"
LOGOS = ROOT / "data" / "logos.json"
PROFILES = ROOT / "data" / "profiles.json"   # from fetch_profiles.py: slot id -> {url, source, photo}
PROFILE_FIELDS = ["keystone_group", "favorite_team", "home_city", "college", "company"]
RECORD_N_OVERALL, RECORD_N_LEAGUE = 10, 5
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def load_league(code: str) -> tuple[dict, list[dict]]:
    ldir = ESPN / code
    league = json.loads((ldir / "league.json").read_text())
    weeks = []
    for p in sorted((ldir / "weeks").glob("*.json"), key=lambda p: int(p.stem)):
        weeks.append(json.loads(p.read_text()))
    return league, weeks


def lineup_extras(week: dict, slot_counts: dict) -> dict[int, dict]:
    """team_id -> bench/optimal/top player for one week."""
    out = {}
    for tid, lu in week["lineups"].items():
        players = lu["players"]
        starters = [p for p in players if p["started"]]
        bench = [p for p in players if not p["started"] and p["lineup_slot_id"] != 21]
        actual = round(sum(p["points"] for p in starters), 2)
        optimal, _ = optimal_lineup(players, slot_counts)
        top = max(players, key=lambda p: p["points"]) if players else None
        out[int(tid)] = {
            "bench_points": round(sum(p["points"] for p in bench), 2),
            "optimal_points": optimal,
            "left_on_table": round(max(optimal - actual, 0.0), 2),
            "top_player": {"name": top["name"], "position": top["position"], "points": top["points"],
                           "started": top["started"]} if top else None,
        }
    return out


def public_lineup(lu: dict, slot_counts: dict, players_db: dict) -> dict:
    """One team-week for the roster / box score views: starters (slot order), bench, IR."""
    def pro_team(p: dict) -> str:
        if p.get("pro_team"):
            return p["pro_team"]
        if p["player_id"] < 0:   # D/ST ids are -(16000 + pro team id)
            return PRO_TEAMS.get(-p["player_id"] - 16000, "")
        return players_db.get(str(p["player_id"]), {}).get("pro_team", "")

    def pub(p: dict | None) -> dict | None:
        return p and {"id": p["player_id"], "name": p["name"], "position": p["position"], "pro_team": pro_team(p), "points": p["points"]}

    d = display_lineup(lu["players"], slot_counts, LINEUP_SLOT_MAP)
    return {"starters": [{"slot": s["slot"], "player": pub(s["player"])} for s in d["starters"]],
            "bench": [pub(p) for p in d["bench"]], "ir": [pub(p) for p in d["ir"]]}


def sweat_candidates(code: str, league_name: str, week: dict, label: dict) -> list[dict]:
    """Every undecided matchup of an in-progress week, with each side's score, win probability
    (ESPN's; ours only if ESPN sent none) and starters still to play."""
    as_of, out = week["fetched_utc"], []
    for m in week["matchups"]:
        if m["away_team_id"] is None or m["winner"] != "UNDECIDED":
            continue
        sides = {}
        for side in ("home", "away"):
            tid = m[f"{side}_team_id"]
            left = remaining_starters(week["lineups"].get(str(tid), {}).get("players", []), as_of)
            sides[side] = {"team_id": tid, **label[tid], "points": m[f"{side}_points"], "projected": m.get(f"{side}_projected"),
                           "espn_win_prob": m.get(f"{side}_win_prob"),
                           "remaining": [{k: p.get(k) for k in ("name", "position", "pro_team", "projected", "game", "game_utc")} for p in left]}
        h, a = sides["home"], sides["away"]
        h["est_win_prob"] = estimate_win_prob(h["points"] - a["points"], h["remaining"], a["remaining"])
        a["est_win_prob"] = round(1 - h["est_win_prob"], 3)
        espn = h["espn_win_prob"] is not None and a["espn_win_prob"] is not None
        for s in (h, a):
            s["win_prob"] = s["espn_win_prob"] if espn else s["est_win_prob"]
        lead = round(abs(h["points"] - a["points"]), 2)
        out.append({"key": f"{code}-w{week['matchup_period']}-{m['matchup_id']}".lower(), "league_code": code, "league_name": league_name,
                    "week": week["matchup_period"], "win_prob_source": "espn" if espn else "estimate",
                    "leader": "home" if h["points"] > a["points"] else "away" if a["points"] > h["points"] else None,
                    "lead": lead, "home": h, "away": a})
    return out


_LOGOS = json.loads(LOGOS.read_text()) if LOGOS.exists() else {"nfl": {}, "college": {}}
_PROFILES = json.loads(PROFILES.read_text()) if PROFILES.exists() else {}


def public_person(slot: dict) -> dict:
    """Strip emails and blanks; what the site is allowed to know about a person."""
    profile = {k: slot[k] for k in PROFILE_FIELDS if slot.get(k)}
    # a company that just repeats the city (form mis-entry) or is Keystone itself is not an "outside job"
    comp = profile.get("company", "")
    if comp and (comp.strip().lower() == profile.get("home_city", "").strip().lower() or "keystone" in comp.lower()):
        profile["company_internal"] = comp   # kept for the About list, no badge
        del profile["company"]
    logos = {}
    if profile.get("college") and _LOGOS["college"].get(profile["college"]):
        logos["college"] = _LOGOS["college"][profile["college"]]
    if profile.get("favorite_team") and _LOGOS["nfl"].get(profile["favorite_team"]):
        logos["favorite_team"] = _LOGOS["nfl"][profile["favorite_team"]]
    comp_logo = _LOGOS.get("company", {}).get(profile.get("company", ""))
    if comp_logo and comp_logo != logos.get("college"):   # don't show the college crest twice
        logos["company"] = comp_logo
    link = _PROFILES.get(slot["slot_id"], {})
    return {
        "slot_id": slot["slot_id"], "slug": slot["slot_id"].lower(), "display_name": slot["display_name"],
        "profile_url": link.get("url"), "profile_source": link.get("source"),   # keystone.com page or LinkedIn
        "photo": link.get("photo"),                                            # headshots/<slot>.jpg, self-hosted
        "first_name": slot["first_name"], "last_name": slot["last_name"],
        "league_code": slot["league_code"], "league_name": slot["league_name"],
        "is_commissioner": slot["is_commissioner"], "manager_seat": slot["manager_seat"],
        "profile": profile,
        "icons": profile_icons(profile),   # emoji: hometown always, college/NFL only as fallback
        "logos": logos,                    # site-relative PNG paths for college + NFL team
    }


def main() -> int:
    master = json.loads(MASTER.read_text())
    season = master["season"]
    slots_by_key = {(s["league_code"], s["espn_team_id"]): s for s in master["slots"]}
    SITE.mkdir(parents=True, exist_ok=True)

    leagues_out, standings_out, weekly_out, lineups_out = [], {}, {}, {}
    people = {s["slot_id"]: {**public_person(s), "team": None, "weeks": [], "in_progress": None} for s in master["slots"]}
    all_games, all_extras, all_rows = [], {}, []
    league_records = {}
    weeks_complete_by_league = {}
    highs_by_week: dict[int, dict] = defaultdict(dict)
    high_counts: Counter = Counter()
    fetch_meta = json.loads((ESPN / "fetch_meta.json").read_text()) if (ESPN / "fetch_meta.json").exists() else {}
    players_db = json.loads((ESPN / "players.json").read_text()) if (ESPN / "players.json").exists() else {}
    trades_out = []
    pro_schedule = json.loads((ESPN / "pro_schedule.json").read_text()) if (ESPN / "pro_schedule.json").exists() else {}
    sweat_pool, sweat_as_of = [], None
    brackets, starts, recap_games = [], {}, []

    for lg in master["leagues"]:
        code = lg["code"]
        league, weeks = load_league(code)
        team_ids = [t["espn_team_id"] for t in league["teams"]]
        label = {}  # team_id -> (slot_id, owner display, team name)
        for t in league["teams"]:
            s = slots_by_key.get((code, t["espn_team_id"]))
            owner = s["display_name"] if s else ", ".join(o["display"] for o in t["owners"]) or "Unknown"
            label[t["espn_team_id"]] = {"slot_id": s["slot_id"] if s else None, "owner": owner, "team_name": t["name"],
                                        "abbrev": t["abbrev"], "logo": t.get("logo", "")}
            if s:
                people[s["slot_id"]]["team"] = {"team_id": t["espn_team_id"], "name": t["name"], "abbrev": t["abbrev"],
                                                "logo": t.get("logo", "")}

        def tag(g: dict) -> dict:
            l = label[g["team_id"]]
            o = label[g["opp_id"]]
            return {**g, "league_code": code, "league_name": lg["name"], "slot_id": l["slot_id"], "owner": l["owner"],
                    "team_name": l["team_name"], "opp_slot_id": o["slot_id"], "opp_owner": o["owner"], "opp_team_name": o["team_name"]}

        games = [tag(g) for g in games_from_weeks(weeks)]
        complete_weeks = [w for w in weeks if w["complete"]]
        n_complete = max((w["matchup_period"] for w in complete_weeks), default=0)
        weeks_complete_by_league[code] = n_complete
        extras = {}
        for w in weeks:
            for tid, e in lineup_extras(w, league["lineup_slot_counts"]).items():
                extras[(code, tid, w["matchup_period"])] = e
        all_extras.update(extras)
        all_games.extend(games)

        rows = standings(games, team_ids, league["regular_season_weeks"])
        playoff_picture(rows, league["playoff_teams"] or 0, league["regular_season_weeks"] or 14, n_complete)
        for r in rows:
            r.update({"league_code": code, "league_name": lg["name"], **label[r["team_id"]]})
        all_rows.extend(rows)
        standings_out[code] = rows

        highs = weekly_highs(games)
        for wk, h in highs.items():
            highs_by_week[wk][code] = {k: h["high"][k] for k in ("slot_id", "owner", "team_name", "points", "team_id")}
            high_counts[h["high"]["slot_id"]] += 1

        # weekly matchups (complete + in-progress) for league pages and person pages
        weekly_out[code] = {}
        lineups_out[code] = {}
        for w in weeks:
            wk = w["matchup_period"]
            lineups_out[code][str(wk)] = {tid: public_lineup(lu, league["lineup_slot_counts"], players_db)
                                          for tid, lu in w["lineups"].items()}
            for tid, lu in w["lineups"].items():   # weeks are in order, so this ends on the latest lineup
                s = slots_by_key.get((code, int(tid)))
                if s and lu["players"]:
                    people[s["slot_id"]]["roster_week"] = wk
            ms = []
            for m in w["matchups"]:
                if m["away_team_id"] is None:
                    continue
                h, a = label[m["home_team_id"]], label[m["away_team_id"]]
                eh, ea = extras.get((code, m["home_team_id"], wk), {}), extras.get((code, m["away_team_id"], wk), {})
                ms.append({"key": f"{code}-w{wk}-{m['matchup_id']}".lower(),
                           "home": {"team_id": m["home_team_id"], **h, "points": m["home_points"], **{k: eh.get(k) for k in ("bench_points", "optimal_points")}},
                           "away": {"team_id": m["away_team_id"], **a, "points": m["away_points"], **{k: ea.get(k) for k in ("bench_points", "optimal_points")}},
                           "winner": m["winner"], "margin": round(abs(m["home_points"] - m["away_points"]), 2),
                           "playoff_tier": m["playoff_tier"]})
            entry = {"week": wk, "complete": w["complete"], "matchups": ms}
            if w["complete"] and wk in highs:
                entry["high"] = highs_by_week[wk][code]
                entry["low"] = {k: highs[wk]["low"][k] for k in ("slot_id", "owner", "team_name", "points")}
            weekly_out[code][str(wk)] = entry
            # person series
            for m in ms:
                for side, opp in (("home", "away"), ("away", "home")):
                    sid = m[side]["slot_id"]
                    if not sid:
                        continue
                    rec = {"week": wk, "matchup_key": m["key"], "points": m[side]["points"], "opp_slot_id": m[opp]["slot_id"], "opp_owner": m[opp]["owner"],
                           "opp_team_name": m[opp]["team_name"], "opp_points": m[opp]["points"],
                           "bench_points": m[side]["bench_points"], "optimal_points": m[side]["optimal_points"]}
                    if w["complete"]:
                        rec["result"] = "T" if m["home"]["points"] == m["away"]["points"] else ("W" if m[side]["points"] > m[opp]["points"] else "L")
                        rec["league_high"] = highs_by_week[wk][code]["slot_id"] == sid
                        wk_pts = sorted((x["points"] for mm in ms for x in (mm["home"], mm["away"])), reverse=True)
                        rec["rank_in_league"] = wk_pts.index(m[side]["points"]) + 1
                        people[sid]["weeks"].append(rec)
                    else:
                        people[sid]["in_progress"] = rec

        league_records[code] = record_book(games, extras, RECORD_N_LEAGUE)

        # regular-season recap inputs
        reg_weeks = league["regular_season_weeks"] or 14
        key_of = {(wk, m[s]["team_id"]): m["key"] for wk, e in weekly_out[code].items() for m in e["matchups"] for s in ("home", "away")}
        recap_games.extend({**g, "matchup_key": key_of[(str(g["week"]), g["team_id"])]} for g in games if g["week"] <= reg_weeks)
        for w in complete_weeks:
            for tid, lu in w["lineups"].items():
                starts[(code, int(tid), w["matchup_period"])] = [p for p in lu["players"] if p["started"]]

        # playoff bracket, seeded by ESPN
        seeds = [t["espn_team_id"] for t in sorted(league["teams"], key=lambda t: t["espn_playoff_seed"] or 99)]
        b = league_bracket(seeds, weeks, reg_weeks)
        for g in (*b["round1"], *b["semis"], b["final"]):
            g["key"] = f"{code}-w{g['week']}-{g['matchup_id']}".lower() if g["matchup_id"] is not None else None
            for s in g["sides"]:
                s["league_code"] = code
                s.update({k: label[s["team_id"]][k] for k in ("slot_id", "owner", "team_name")} if s["team_id"] is not None else {})
        brackets.append({"code": code, "name": lg["name"], "seeds_final": n_complete >= reg_weeks, **b})

        for w in weeks:
            kickoffs = [g["utc"] for g in pro_schedule.get(str(w["scoring_period"]), {}).values()]
            if not w["complete"] and in_final_day_window(kickoffs, w["fetched_utc"]):
                sweat_pool.extend(sweat_candidates(code, lg["name"], w, label))
                sweat_as_of = max(sweat_as_of or "", w["fetched_utc"])

        tpath = ESPN / code / "trades.json"
        for t in (json.loads(tpath.read_text()) if tpath.exists() else []):
            if t["status"] != "EXECUTED":
                continue  # pending / canceled / declined proposals never reach the site
            rec = {"id": t["id"], "league_code": code, "league_name": lg["name"], "status": t["status"], "status_label": t["status_label"],
                   "proposed_utc": t["proposed_utc"], "processed_utc": t["processed_utc"], "week": t["scoring_period"],
                   "sides": trade_sides(t, label, players_db)}
            trades_out.append(rec)
            for sd in rec["sides"]:
                if sd["slot_id"] and t["status"] == "EXECUTED":
                    people[sd["slot_id"]].setdefault("trades", []).append(rec["id"])
        leagues_out.append({
            "code": code, "name": lg["name"], "slug": code.lower(), "espn_name": league["espn_name"],
            "espn_league_id": league["espn_league_id"], "managed_by": lg["managed_by"],
            "regular_season_weeks": league["regular_season_weeks"], "playoff_teams": league["playoff_teams"],
            "scoring_format": league["scoring_format"], "weeks_complete": n_complete,
            "current_week": league["status"]["current_matchup_period"],
            "teams": [{"team_id": t["espn_team_id"], **label[t["espn_team_id"]]} for t in league["teams"]],
        })

    # overall highs per week
    highs_out = {"weeks": [], "leaderboard": []}
    for wk in sorted(highs_by_week):
        per = highs_by_week[wk]
        best_code = max(per, key=lambda c: per[c]["points"])
        highs_out["weeks"].append({"week": wk, "per_league": per, "overall": {"league_code": best_code, **per[best_code]}})
    highs_out["leaderboard"] = [{"slot_id": sid, "owner": people[sid]["display_name"], "league_code": people[sid]["league_code"],
                                 "team_name": people[sid]["team"]["name"] if people[sid]["team"] else "", "count": c}
                                for sid, c in high_counts.most_common()]

    # power ranking across all leagues
    power = power_rank(all_rows)
    for r in power:
        if r["slot_id"]:
            people[r["slot_id"]]["power_rank"] = r["power_rank"]
    keep = ("power_rank", "power_score", "slot_id", "owner", "team_name", "league_code", "league_name", "wins", "losses", "ties",
            "ppg", "points_for", "all_play_pct", "last3_ppg", "luck", "high", "rank")
    power_out = [{k: r[k] for k in keep} for r in power]

    # per-person summary
    for r in all_rows:
        sid = r["slot_id"]
        if not sid:
            continue
        p = people[sid]
        p["record"] = {k: r[k] for k in ("wins", "losses", "ties", "points_for", "points_against", "ppg", "streak", "rank",
                                        "expected_wins", "luck", "all_play_wins", "all_play_losses", "playoff", "games_back",
                                        "longest_win_streak", "longest_loss_streak")}
        if p["weeks"]:
            p["best_week"] = max(p["weeks"], key=lambda w: w["points"])
            p["worst_week"] = min(p["weeks"], key=lambda w: w["points"])
            p["weekly_high_count"] = high_counts.get(sid, 0)
            p["bench_total"] = round(sum(w["bench_points"] or 0 for w in p["weeks"]), 2)
            p["left_on_table_total"] = round(sum(max((w["optimal_points"] or 0) - w["points"], 0) for w in p["weeks"]), 2)

    records_out = {"overall": record_book(all_games, all_extras, RECORD_N_OVERALL), "per_league": league_records,
                   "luck": {"luckiest": sorted([{k: r[k] for k in ("slot_id", "owner", "team_name", "league_code", "wins", "losses", "expected_wins", "luck")} for r in all_rows], key=lambda r: -r["luck"])[:RECORD_N_OVERALL],
                            "unluckiest": sorted([{k: r[k] for k in ("slot_id", "owner", "team_name", "league_code", "wins", "losses", "expected_wins", "luck")} for r in all_rows], key=lambda r: r["luck"])[:RECORD_N_OVERALL]},
                   "streaks": {"longest_win": sorted([{k: r[k] for k in ("slot_id", "owner", "team_name", "league_code", "longest_win_streak", "streak")} for r in all_rows], key=lambda r: -r["longest_win_streak"])[:RECORD_N_OVERALL],
                               "longest_loss": sorted([{k: r[k] for k in ("slot_id", "owner", "team_name", "league_code", "longest_loss_streak", "streak")} for r in all_rows], key=lambda r: -r["longest_loss_streak"])[:RECORD_N_OVERALL]}}

    finals = [b["final"] for b in brackets]
    playoffs_out = {"weeks": [brackets[0]["round1"][0]["week"], brackets[0]["semis"][0]["week"], finals[0]["week"]],
                    "leagues": brackets, "podium": podium(finals),
                    "champions": [{"code": b["code"], "name": b["name"],
                                   "team": next((s for s in b["final"]["sides"] if s["team_id"] == b["final"]["winner_team_id"]), None)
                                   if b["final"]["winner_team_id"] is not None else None} for b in brackets]}
    reg = max(l["regular_season_weeks"] or 14 for l in leagues_out)
    through = min(reg, min(weeks_complete_by_league.values()))
    recap_games = [g for g in recap_games if g["week"] <= through]
    recap_out = {"regular_season_weeks": reg, "through_week": through, "final": through == reg,
                 "totals": {"games": len(recap_games) // 2, "points": round(sum(g["points"] for g in recap_games), 2),
                            "average": round(sum(g["points"] for g in recap_games) / max(len(recap_games), 1), 2),
                            "within_one": sum(g["result"] == "W" and g["points"] - g["opp_points"] < 1 for g in recap_games)},
                 "sections": build_superlatives(all_rows, recap_games, all_extras, starts,
                                                {l["code"]: l["name"] for l in leagues_out})}

    trades_out.sort(key=lambda t: (t["processed_utc"] or t["proposed_utc"] or ""), reverse=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    weeks_complete = min(weeks_complete_by_league.values()) if weeks_complete_by_league else 0
    meta = {"season": season, "generated_utc": now, "last_successful_fetch_utc": fetch_meta.get("fetched_utc", now),
            "weeks_complete": weeks_complete, "weeks_complete_by_league": weeks_complete_by_league,
            "current_week": max((l["current_week"] or 0) for l in leagues_out) if leagues_out else None,
            "n_people": sum(1 for p in people.values() if not p["is_commissioner"]), "n_leagues": len(leagues_out),
            "n_trades": sum(1 for t in trades_out if t["status"] == "EXECUTED")}

    for name, obj in {"meta": meta, "leagues": leagues_out, "people": people, "standings": standings_out, "weekly": weekly_out,
                      "highs": highs_out, "records": records_out, "power": power_out, "trades": trades_out,
                      "lineups": lineups_out, "playoffs": playoffs_out, "recap": recap_out}.items():
        text = json.dumps(obj, indent=0, ensure_ascii=False, separators=(",", ":"))
        assert not EMAIL_RE.search(text), f"{name}.json would contain an email address"
        (SITE / f"{name}.json").write_text(text)
    if sweat_pool:   # otherwise keep the last Monday snapshot
        sweats = {"week": max(c["week"] for c in sweat_pool), "as_of_utc": sweat_as_of, "candidates": len(sweat_pool),
                  "sweats": pick_sweats([c for c in sweat_pool if c["week"] == max(x["week"] for x in sweat_pool)])}
        text = json.dumps(sweats, indent=0, ensure_ascii=False, separators=(",", ":"))
        assert not EMAIL_RE.search(text), "sweats.json would contain an email address"
        (SITE / "sweats.json").write_text(text)
        print(f"Monday Night Sweats: week {sweats['week']}, {len(sweats['sweats'])} of {len(sweat_pool)} undecided matchups")
    print(f"Wrote data/site/*.json: {len(leagues_out)} leagues, {len(people)} people, weeks complete = {weeks_complete}, "
          f"power #1 = {power_out[0]['owner']} ({power_out[0]['league_code']}) {power_out[0]['ppg']} ppg" if power_out else "no games yet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
