"""Public /tips.csv and admin tips feed."""

from __future__ import annotations

from fastapi.testclient import TestClient
from kalchas_api.app import app
from kalchas_api.tips import market_for, render_csv, rows_from_alerts


def test_first_half_over_current_total() -> None:
    market, selection = market_for("0-0", 18)
    assert market == "FIRST_HALF_GOALS_05"
    assert selection == "Over 0.5 Goals"


def test_second_half_uses_full_game_market() -> None:
    market, selection = market_for("1-1", 62)
    assert market == "OVER_UNDER_25"
    assert selection == "Over 2.5 Goals"


def test_first_half_stoppage_stays_first_half_by_status() -> None:
    assert market_for("1-0", 47, status="1H") == ("FIRST_HALF_GOALS_15", "Over 1.5 Goals")
    assert market_for("1-0", 45, status="HT")[0] == "OVER_UNDER_15"
    assert market_for("1-0", 47)[0] == "OVER_UNDER_15"


def test_first_half_goal_always_sends_the_half_time_market() -> None:
    rows = rows_from_alerts(
        [
            {
                "match_id": "m9",
                "home_team": "Boca Juniors",
                "away_team": "Platense",
                "score": "0-0",
                "minute": 52,
                "status_short": "2H",
                "strategy_key": "fh_goal",
                "created_at": "2026-12-03T00:00:00Z",
            }
        ]
    )
    assert (rows[0]["market_type"], rows[0]["selection_name"], rows[0]["bet_type"]) == (
        "FIRST_HALF_GOALS_05",
        "Over 0.5 Goals",
        "BACK",
    )


def test_one_row_per_match_collects_strategies() -> None:
    rows = rows_from_alerts(
        [
            {
                "match_id": "m1",
                "home_team": "Twente",
                "away_team": "Sittard",
                "score": "0-0",
                "minute": 22,
                "strategy_key": "delta_5min",
                "created_at": "2026-10-10T20:00:00+00:00",
            },
            {
                "match_id": "m1",
                "home_team": "Twente",
                "away_team": "Sittard",
                "score": "0-0",
                "minute": 23,
                "strategy_key": "pressure_index",
                "created_at": "2026-10-10T20:00:10+00:00",
            },
        ]
    )
    assert len(rows) == 1
    assert rows[0]["event_name"] == "Twente v Sittard"
    assert rows[0]["strategies"] == ["delta_5min", "pressure_index"]
    assert rows[0]["correlation_method"] == "passthrough"


def test_csv_header_matches_bfbot() -> None:
    body = render_csv(
        [
            {
                "event_name": "Twente v Sittard",
                "market_type": "FIRST_HALF_GOALS_05",
                "selection_name": "Over 0.5 Goals",
            }
        ]
    )
    lines = body.strip().splitlines()
    assert lines[0] == "Provider,EventName,MarketType,SelectionName,BetType"
    assert lines[1] == "Kalchas,Twente v Sittard,FIRST_HALF_GOALS_05,Over 0.5 Goals,BACK"


def test_empty_csv_is_header_only() -> None:
    body = render_csv([])
    assert body.strip() == "Provider,EventName,MarketType,SelectionName,BetType"


def test_tips_csv_renders_live_rows(monkeypatch) -> None:
    import kalchas_api.tips as tips_mod

    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(
        "kalchas_db.tips_export.get_settings_sync",
        lambda dsn: {"alert_window_seconds": 30},
    )
    monkeypatch.setattr(
        "kalchas_db.tips_export.list_open_alerts_in_window_sync",
        lambda dsn, window_seconds: [
            {
                "match_id": "m1",
                "home_team": "Twente",
                "away_team": "Sittard",
                "score": "0-0",
                "minute": 22,
                "strategy_key": "delta_5min",
                "created_at": "2026-10-10T20:00:00+00:00",
            }
        ],
    )
    monkeypatch.setattr("kalchas_db.tips_export.record_log_rows_sync", lambda dsn, rows: None)
    monkeypatch.setattr(
        "kalchas_db.tips_export.record_poll_sync",
        lambda dsn, row_count, user_agent: None,
    )
    res = TestClient(app).get("/tips.csv")
    assert res.status_code == 200
    assert "Kalchas,Twente v Sittard,FIRST_HALF_GOALS_05,Over 0.5 Goals,BACK" in res.text
    assert tips_mod.PROVIDER == "Kalchas"


def test_tips_csv_is_public(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    res = TestClient(app).get("/tips.csv")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert res.text.strip().startswith("Provider,EventName,MarketType,SelectionName,BetType")


def test_tips_window_accepts_half_hour() -> None:
    from kalchas_api.tips import TipsWindowIn
    from kalchas_db.tips_export import DEFAULT_WINDOW_SECONDS, MAX_WINDOW_SECONDS

    assert TipsWindowIn(alert_window_seconds=1800).alert_window_seconds == 1800
    assert DEFAULT_WINDOW_SECONDS == 1800
    assert MAX_WINDOW_SECONDS == 3600


def test_admin_tips_requires_session(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "s3cret")
    client = TestClient(app)
    assert client.get("/api/admin/tips").status_code == 401
    client.post("/api/admin/login", json={"password": "s3cret"})
    res = client.get("/api/admin/tips")
    assert res.status_code == 503


def test_comeback_lays_the_leader_on_match_odds_in_its_own_row() -> None:
    base = {
        "match_id": "m2",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "score": "0-1",
        "minute": 60,
    }
    rows = rows_from_alerts(
        [
            {**base, "strategy_key": "delta_5min", "created_at": "2026-12-01T20:00:00+00:00"},
            {
                **base,
                "strategy_key": "comeback",
                "team": "home",
                "created_at": "2026-12-01T20:00:05+00:00",
            },
        ]
    )
    assert len(rows) == 2
    goal, lay = rows
    assert (goal["market_type"], goal["bet_type"]) == ("OVER_UNDER_15", "BACK")
    assert (lay["market_type"], lay["selection_name"], lay["bet_type"]) == (
        "MATCH_ODDS",
        "Chelsea",
        "LAY",
    )
    body = render_csv(rows).splitlines()
    assert body[2] == "Kalchas,Arsenal v Chelsea,MATCH_ODDS,Chelsea,LAY"


def test_comeback_without_a_side_is_left_out() -> None:
    rows = rows_from_alerts(
        [
            {
                "match_id": "m3",
                "home_team": "A",
                "away_team": "B",
                "score": "1-0",
                "minute": 50,
                "strategy_key": "comeback",
                "created_at": "2026-12-01T20:00:00+00:00",
            }
        ]
    )
    assert rows == []


def _fh_alert(**extra: object) -> dict[str, object]:
    return {
        "match_id": "m10",
        "home_team": "Rangers",
        "away_team": "Dundee Utd",
        "score": "0-0",
        "minute": 5,
        "status_short": "1H",
        "strategy_key": "fh_goal",
        "created_at": "2026-12-03T00:00:00Z",
        **extra,
    }


def test_min_price_holds_back_a_cheap_first_half_tip() -> None:
    odds = {"h1": {"0.5": {"over": 1.166}}, "ft": {"0.5": {"over": 1.02}}}
    assert rows_from_alerts([_fh_alert(live_goal_odds=odds, tips_min_price=1.26)]) == []
    kept = rows_from_alerts([_fh_alert(live_goal_odds=odds, tips_min_price=1.15)])
    assert kept[0]["market_type"] == "FIRST_HALF_GOALS_05"


def test_min_price_reads_the_over_bet_when_live_odds_lack_the_line() -> None:
    over_bet = {"bets": {"ht_o05": {"period": "h1", "line": 0.5, "price": 1.3}}}
    alert = _fh_alert(live_goal_odds={"h1": {"1.5": {"over": 1.5}}}, over_bet=over_bet)
    assert len(rows_from_alerts([{**alert, "tips_min_price": 1.26}])) == 1
    assert rows_from_alerts([{**alert, "tips_min_price": 1.31}]) == []


def test_min_price_without_a_recorded_price_sends_nothing() -> None:
    assert rows_from_alerts([_fh_alert(tips_min_price=1.26)]) == []
    assert len(rows_from_alerts([_fh_alert(tips_min_price=None)])) == 1


def test_min_price_does_not_touch_the_comeback_lay() -> None:
    lay = {
        "match_id": "m11",
        "home_team": "Chelsea",
        "away_team": "Crystal Palace",
        "score": "0-1",
        "minute": 81,
        "team": "home",
        "strategy_key": "comeback",
        "tips_min_price": 5.0,
        "created_at": "2026-12-03T00:00:00Z",
    }
    assert rows_from_alerts([lay])[0]["bet_type"] == "LAY"
