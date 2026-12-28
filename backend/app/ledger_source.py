"""Where ledger data comes from. Everything downstream (seeding, the in-memory ledger, forecasts) reads the database;
this module is the one seam between the outside world and that database.

- CsvReplaySource: the synthetic dataset this prototype ships with (also carries ground truth and replayed reports).
- JsonlFeedSource: a directory of daily drop files, `YYYY-MM-DD.jsonl`, one JSON object per agent per day, plus an
  `agents.json`. This is the shape a real ledger export would take; it has no ground truth.

Both pass through the same `validate()`, and `ingest()` appends only days the database does not have yet, which is how
a nightly job would pull a real feed. Choose with UPAY_LEDGER_SOURCE=csv (default) or jsonl:<directory>.
"""
from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from . import settings

AGENT_COLS = ["agent_id", "division", "location_type", "urban", "garment", "remittance", "agri", "university",
              "capacity_cash", "capacity_efloat"]
DAILY_COLS = ["agent_id", "date", "observed_cashout", "observed_cashin", "opening_cash", "closing_cash",
              "opening_efloat", "closing_efloat", "cash_topup", "efloat_topup", "cash_stockout", "efloat_stockout"]
TRUTH_COLS = ["agent_id", "date", "true_cashout_demand", "true_cashin_demand", "unserved_cashout", "unserved_cashin"]
REPORT_COLS = ["agent_id", "date", "reported_cash"]          # reported_cash NaN = the agent sent no count that day
_NONNEG = ["observed_cashout", "observed_cashin", "opening_cash", "closing_cash", "opening_efloat", "closing_efloat",
           "cash_topup", "efloat_topup"]


class LedgerFormatError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class LedgerBatch:
    agents: pd.DataFrame                       # AGENT_COLS
    daily: pd.DataFrame                        # DAILY_COLS, date as YYYY-MM-DD strings
    reports: pd.DataFrame | None = None        # REPORT_COLS
    ground_truth: pd.DataFrame | None = None   # TRUTH_COLS (synthetic data only)

    def after(self, d: date | None) -> "LedgerBatch":
        if d is None:
            return self
        cut = d.isoformat()
        keep = lambda f: None if f is None else f[f["date"] > cut].reset_index(drop=True)
        return LedgerBatch(self.agents, keep(self.daily), keep(self.reports), keep(self.ground_truth))


class LedgerSource(ABC):
    name: str

    @abstractmethod
    def snapshot(self) -> LedgerBatch:
        """Everything the source holds, for the first load."""

    def since(self, after: date | None) -> LedgerBatch:
        """Only the days after `after` (all days when None). Sources that can filter at the origin override this."""
        return self.snapshot().after(after)


class CsvReplaySource(LedgerSource):
    name = "csv"

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or settings.DATA_CSV)

    def snapshot(self) -> LedgerBatch:
        df = pd.read_csv(self.path, parse_dates=["date"]).sort_values(["agent_id", "date"])
        df["date"] = df["date"].dt.strftime("%Y-%m-%d")
        agents = df.drop_duplicates("agent_id").rename(
            columns={"agent_capacity_cash": "capacity_cash", "agent_capacity_efloat": "capacity_efloat"})[AGENT_COLS]
        rep = df[["agent_id", "date", "reported_cash"]].copy()
        rep.loc[df["report_missing"] == 1, "reported_cash"] = float("nan")
        return LedgerBatch(agents.reset_index(drop=True), df[DAILY_COLS].reset_index(drop=True),
                           rep.reset_index(drop=True), df[TRUTH_COLS].reset_index(drop=True))


class JsonlFeedSource(LedgerSource):
    """`<dir>/agents.json` (list of agent objects) and `<dir>/YYYY-MM-DD.jsonl` (one ledger record per line; an optional
    `reported_cash` field carries the agent's own count). Files are read in date order; `since()` skips older files
    without opening them."""
    name = "jsonl"

    def __init__(self, directory: Path | str):
        self.dir = Path(directory)

    def _files(self, after: date | None):
        for p in sorted(self.dir.glob("????-??-??.jsonl")):
            if after is None or p.stem > after.isoformat():
                yield p

    def _read(self, after: date | None) -> LedgerBatch:
        agents = pd.DataFrame(json.loads((self.dir / "agents.json").read_text(encoding="utf-8")))
        recs = []
        for p in self._files(after):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip():
                    try:
                        recs.append(json.loads(line))
                    except json.JSONDecodeError as e:
                        raise LedgerFormatError([f"{p.name} line {n}: not JSON ({e.msg})"])
        daily = pd.DataFrame(recs, columns=sorted({k for r in recs for k in r} | set(DAILY_COLS)))
        reports = None
        if "reported_cash" in daily:
            reports = daily[REPORT_COLS].copy()
            reports["reported_cash"] = pd.to_numeric(reports["reported_cash"], errors="coerce")
        return LedgerBatch(agents, daily, reports, None)

    def snapshot(self) -> LedgerBatch:
        return self._read(None)

    def since(self, after: date | None) -> LedgerBatch:
        return self._read(after)


def write_jsonl_feed(batch: LedgerBatch, directory: Path | str) -> Path:
    """Export a batch in the feed layout (for demos and tests, and to show partners the expected format)."""
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    (out / "agents.json").write_text(batch.agents[AGENT_COLS].to_json(orient="records"), encoding="utf-8")
    daily = batch.daily[DAILY_COLS]
    if batch.reports is not None:
        daily = daily.merge(batch.reports, on=["agent_id", "date"], how="left")
    for d, g in daily.groupby("date"):
        (out / f"{d}.jsonl").write_text(g.to_json(orient="records", lines=True), encoding="utf-8")
    return out


def validate(batch: LedgerBatch, known_agents: set[str] | None = None) -> LedgerBatch:
    """Normalise types and reject anything a real ledger must never contain. Returns the cleaned batch."""
    problems: list[str] = []
    for name, frame, cols in (("agents", batch.agents, AGENT_COLS), ("daily", batch.daily, DAILY_COLS)):
        missing = [c for c in cols if c not in frame.columns]
        if missing:
            problems.append(f"{name}: missing columns {missing}")
    if problems:
        raise LedgerFormatError(problems)
    d = batch.daily[DAILY_COLS].copy()
    if d.empty:
        return LedgerBatch(batch.agents[AGENT_COLS].copy(), d, batch.reports, batch.ground_truth)
    d["agent_id"] = d["agent_id"].astype(str).str.upper()
    parsed = pd.to_datetime(d["date"], format="%Y-%m-%d", errors="coerce")
    if parsed.isna().any():
        problems.append(f"daily: {int(parsed.isna().sum())} rows with a date that is not YYYY-MM-DD")
    d["date"] = parsed.dt.strftime("%Y-%m-%d")
    for c in DAILY_COLS[2:]:
        v = pd.to_numeric(d[c], errors="coerce")
        if v.isna().any():
            problems.append(f"daily.{c}: {int(v.isna().sum())} missing or non-numeric values")
        d[c] = v
    for c in _NONNEG:
        if (d[c] < 0).any():
            problems.append(f"daily.{c}: {int((d[c] < 0).sum())} negative values")
    for c in ("cash_stockout", "efloat_stockout"):
        if not d[c].dropna().isin([0, 1]).all():
            problems.append(f"daily.{c}: values other than 0/1")
    dup = d.duplicated(["agent_id", "date"])
    if dup.any():
        problems.append(f"daily: {int(dup.sum())} duplicate (agent_id, date) rows")
    agents = batch.agents[AGENT_COLS].copy()
    agents["agent_id"] = agents["agent_id"].astype(str).str.upper()
    allowed = set(agents["agent_id"]) | (known_agents or set())
    unknown = sorted(set(d["agent_id"]) - allowed)
    if unknown:
        problems.append(f"daily: unknown agents {unknown[:5]}")
    if problems:
        raise LedgerFormatError(problems)
    for c in ("cash_stockout", "efloat_stockout"):
        d[c] = d[c].astype(int)
    return LedgerBatch(agents, d.sort_values(["agent_id", "date"]).reset_index(drop=True), batch.reports, batch.ground_truth)


def get_source(spec: str | None = None, csv_path=None) -> LedgerSource:
    spec = spec or os.getenv("UPAY_LEDGER_SOURCE", "csv")
    if csv_path is not None or spec == "csv":
        return CsvReplaySource(csv_path)
    if spec.startswith("jsonl:"):
        return JsonlFeedSource(spec[len("jsonl:"):])
    raise ValueError(f"Unknown UPAY_LEDGER_SOURCE {spec!r}; use csv or jsonl:<directory>")


def last_ledger_date(engine) -> date | None:
    with engine.connect() as c:
        v = c.execute(text("select max(date) from daily")).scalar()
    return date.fromisoformat(v) if v else None


def ingest(engine, source: LedgerSource, tolerance: float) -> dict:
    """Append the days after the database's last ledger date. New agents are added; existing rows are never
    rewritten (a correction to a past day needs an explicit, audited path, not a silent overwrite)."""
    last = last_ledger_date(engine)
    with engine.connect() as c:
        known = {r[0] for r in c.execute(text("select agent_id from agents"))}
    batch = validate(source.since(last), known)
    new_agents = batch.agents[~batch.agents["agent_id"].isin(known)]
    if not new_agents.empty:
        new_agents.to_sql("agents", engine, if_exists="append", index=False)
    if batch.daily.empty:
        return {"source": source.name, "after": last.isoformat() if last else None, "days": 0, "rows": 0}
    batch.daily.to_sql("daily", engine, if_exists="append", index=False)
    if batch.ground_truth is not None and not batch.ground_truth.empty:
        batch.ground_truth[TRUTH_COLS].to_sql("ground_truth", engine, if_exists="append", index=False)
    report_rows(batch, tolerance).to_sql("reports", engine, if_exists="append", index=False)
    return {"source": source.name, "after": last.isoformat() if last else None,
            "days": int(batch.daily["date"].nunique()), "rows": int(len(batch.daily)),
            "new_agents": int(len(new_agents))}


def report_rows(batch: LedgerBatch, tolerance: float) -> pd.DataFrame:
    """One reconciliation row per ledger day: the agent's reported count (if any) against the ledger closing cash."""
    from .rules.business_rules import reconcile
    d = batch.daily[["agent_id", "date", "closing_cash"]]
    if batch.reports is not None:
        d = d.merge(batch.reports[REPORT_COLS], on=["agent_id", "date"], how="left")
    else:
        d = d.assign(reported_cash=float("nan"))
    rows = []
    for r in d.itertuples(index=False):
        rep = None if pd.isna(r.reported_cash) else float(r.reported_cash)
        rc = reconcile(float(r.closing_cash), rep, tolerance)
        rows.append(dict(agent_id=r.agent_id, date=r.date, reported_cash=rep, ledger_cash=float(r.closing_cash),
                         gap=rc["gap"], gap_pct=rc["gap_pct"], status=rc["status"], source="replay", submitted_at=None))
    return pd.DataFrame(rows, columns=["agent_id", "date", "reported_cash", "ledger_cash", "gap", "gap_pct", "status",
                                       "source", "submitted_at"])
