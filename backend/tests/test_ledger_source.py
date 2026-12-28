"""Phase 3 LedgerSource: CSV replay and JSONL feed give the same data, ingest appends only new days, bad data is refused."""
import json
from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from app.db import Base
from app.ledger_source import (CsvReplaySource, JsonlFeedSource, LedgerFormatError, get_source, ingest, validate,
                               write_jsonl_feed)


@pytest.fixture(scope="module")
def csv_batch():
    return validate(CsvReplaySource().snapshot())


def _subset(batch, agents, last):
    keep = lambda f: f[f["agent_id"].isin(agents) & (f["date"] <= last)].reset_index(drop=True)
    return type(batch)(batch.agents[batch.agents["agent_id"].isin(agents)].reset_index(drop=True),
                       keep(batch.daily), keep(batch.reports), None)


def test_csv_snapshot_shape(csv_batch):
    assert len(csv_batch.agents) == 16 and len(csv_batch.daily) == 5840
    assert csv_batch.reports["reported_cash"].isna().sum() > 0          # missing reports stay missing
    assert csv_batch.ground_truth is not None


def test_jsonl_round_trip_matches_csv(csv_batch, tmp_path):
    part = _subset(csv_batch, ["A01", "A02"], "2025-01-31")
    write_jsonl_feed(part, tmp_path)
    assert len(list(tmp_path.glob("*.jsonl"))) == 31
    back = validate(JsonlFeedSource(tmp_path).snapshot())
    pd.testing.assert_frame_equal(back.daily, part.daily, check_dtype=False)
    assert back.ground_truth is None
    merged = back.reports.merge(part.reports, on=["agent_id", "date"], suffixes=("_feed", "_csv"))
    assert merged["reported_cash_feed"].fillna(-1).equals(merged["reported_cash_csv"].fillna(-1))


def test_since_skips_older_files(csv_batch, tmp_path):
    write_jsonl_feed(_subset(csv_batch, ["A01"], "2025-01-10"), tmp_path)
    later = JsonlFeedSource(tmp_path).since(date(2025, 1, 8))
    assert sorted(later.daily["date"].unique()) == ["2025-01-09", "2025-01-10"]


def test_ingest_appends_only_new_days(csv_batch, tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'feed.db'}")
    Base.metadata.create_all(eng)
    feed = tmp_path / "feed"
    write_jsonl_feed(_subset(csv_batch, ["A01", "A02"], "2025-01-10"), feed)
    first = ingest(eng, JsonlFeedSource(feed), tolerance=0.05)
    assert first["rows"] == 20 and first["new_agents"] == 2 and first["after"] is None

    write_jsonl_feed(_subset(csv_batch, ["A01", "A02"], "2025-01-12"), feed)   # the feed drops two more days
    second = ingest(eng, JsonlFeedSource(feed), tolerance=0.05)
    assert second == {"source": "jsonl", "after": "2025-01-10", "days": 2, "rows": 4, "new_agents": 0}
    assert ingest(eng, JsonlFeedSource(feed), tolerance=0.05)["rows"] == 0     # idempotent
    with eng.connect() as c:
        assert c.execute(text("select count(*) from daily")).scalar() == 24
        assert c.execute(text("select count(*) from reports")).scalar() == 24
        assert c.execute(text("select count(distinct agent_id || date) from daily")).scalar() == 24


def _bad(csv_batch, **edits):
    b = _subset(csv_batch, ["A01"], "2025-01-05")
    d = b.daily.astype(object)
    for col, (i, v) in edits.items():
        d.loc[i, col] = v
    return type(b)(b.agents, d, b.reports, None)


@pytest.mark.parametrize("edits,needle", [
    ({"observed_cashout": (0, -5)}, "negative"),
    ({"date": (1, "05/01/2025")}, "YYYY-MM-DD"),
    ({"closing_cash": (2, "lots")}, "non-numeric"),
    ({"cash_stockout": (0, 3)}, "0/1"),
    ({"agent_id": (0, "Z99")}, "unknown agents"),
    ({"date": (1, "2025-01-01")}, "duplicate"),
])
def test_validate_rejects(csv_batch, edits, needle):
    with pytest.raises(LedgerFormatError) as e:
        validate(_bad(csv_batch, **edits))
    assert needle in str(e.value)


def test_jsonl_bad_line_reported_with_file_and_line(csv_batch, tmp_path):
    write_jsonl_feed(_subset(csv_batch, ["A01"], "2025-01-02"), tmp_path)
    with open(tmp_path / "2025-01-02.jsonl", "a") as f:
        f.write("{not json\n")
    with pytest.raises(LedgerFormatError, match="2025-01-02.jsonl line 2"):
        JsonlFeedSource(tmp_path).snapshot()


def test_missing_column_refused(tmp_path):
    (tmp_path / "agents.json").write_text(json.dumps([{"agent_id": "A01"}]))
    with pytest.raises(LedgerFormatError, match="missing columns"):
        validate(JsonlFeedSource(tmp_path).snapshot())


def test_get_source(tmp_path):
    assert isinstance(get_source("csv"), CsvReplaySource)
    assert isinstance(get_source(f"jsonl:{tmp_path}"), JsonlFeedSource)
    with pytest.raises(ValueError):
        get_source("kafka://x")


def test_missing_ledger_day_is_a_clear_404(client, agent_a01, monkeypatch):
    """A real feed can skip a day for one agent; the API says so instead of failing with a 500."""
    from app.services.context import ledger
    g = ledger.frames["A01"]
    monkeypatch.setitem(ledger.frames, "A01", g[g["date"] != pd.Timestamp("2025-09-01")].reset_index(drop=True))
    r = client.get("/agents/A01", headers=agent_a01)
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_ledger_data"
