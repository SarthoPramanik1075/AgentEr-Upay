"""API contract: every response the web app reads must match the TypeScript type the web app declares for it.

The endpoints return plain dicts (no response models), so types generated from the OpenAPI schema would say `unknown`
for every response. Instead this test reads the frontend's own declarations (lib/types.ts and component-local types),
calls each endpoint, and checks recursively that every non-optional field exists with a compatible JSON type, string
literals included. A backend change that renames or drops a field the UI reads, or a frontend type that promises a
field the API never sends, fails here.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
SAMPLE = 25                                  # list elements checked per array


# ----------------------------------------------------------------------------------------------- TypeScript reading
def _split_top(s: str, sep: str) -> list[str]:
    """Split on `sep` outside brackets and string literals."""
    out, depth, cur, quote = [], 0, [], None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in "<{([":
            depth += 1
            cur.append(ch)
        elif ch in ">})]":
            depth -= 1
            cur.append(ch)
        elif depth == 0 and s.startswith(sep, i):
            out.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [x.strip() for x in out if x.strip()]


def _strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(?m)//[^\n]*$", "", src)


def _block(src: str, start: int) -> tuple[str, int]:
    """The text inside the braces that open at src[start] == '{'."""
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1:i], i + 1
    raise ValueError("unbalanced braces")


def _fields(body: str) -> dict[str, tuple[bool, str]]:
    out = {}
    for part in _split_top(body.replace("\n", " "), ";"):
        for item in _split_top(part, ","):          # `a: number, b: string` inside one-line objects
            m = re.match(r"^(readonly\s+)?([A-Za-z_$][\w$]*|\"[^\"]+\")(\?)?\s*:\s*(.+)$", item, flags=re.S)
            if m:
                out[m.group(2).strip('"')] = (bool(m.group(3)), m.group(4).strip())
    return out


def load_types() -> tuple[dict, dict]:
    interfaces: dict[str, dict] = {}
    aliases: dict[str, str] = {}
    files = [p for p in FRONTEND.rglob("*.ts*") if "node_modules" not in p.parts and ".next" not in p.parts
             and p.suffix in (".ts", ".tsx") and not p.name.endswith(".d.ts")]
    for p in files:
        src = _strip_comments(p.read_text(encoding="utf-8"))
        for m in re.finditer(r"(?:export\s+)?interface\s+(\w+)(?:<[^>]*>)?\s*(?:extends\s+([\w\s,<>]+?))?\s*\{", src):
            body, _ = _block(src, m.end() - 1)
            f = {}
            for base in [b.strip() for b in (m.group(2) or "").split(",") if b.strip()]:
                f.update({"__extends__" + base: (False, base)})
            f.update(_fields(body))
            assert m.group(1) not in interfaces or interfaces[m.group(1)] == f, f"type {m.group(1)} declared twice"
            interfaces[m.group(1)] = f
        for m in re.finditer(r"(?:export\s+)?type\s+(\w+)\s*=\s*", src):
            rest = src[m.end():]
            depth, end = 0, len(rest)
            for i, ch in enumerate(rest):
                if ch in "<{([":
                    depth += 1
                elif ch in ">})]":
                    depth -= 1
                elif ch == ";" and depth == 0:
                    end = i
                    break
            aliases[m.group(1)] = rest[:end].strip()
    return interfaces, aliases


# ----------------------------------------------------------------------------------------------- checking
class Checker:
    def __init__(self, interfaces, aliases):
        self.i, self.a = interfaces, aliases
        self.errors: list[str] = []

    def ok(self, v, t: str, path: str) -> bool:
        errs_before = len(self.errors)
        good = self._ok(v, t.strip(), path)
        if good:
            del self.errors[errs_before:]
        return good

    def _ok(self, v, t: str, path: str) -> bool:
        while t.startswith("(") and t.endswith(")") and len(_split_top(t[1:-1], "|")) >= 1 and _balanced(t[1:-1]):
            t = t[1:-1].strip()
        alts = _split_top(t, "|")
        if len(alts) > 1:
            if any(self.ok(v, a, path) for a in alts):
                return True
            self.errors.append(f"{path}: {v!r:.60} is none of {t}")
            return False
        parts = _split_top(t, "&")
        if len(parts) > 1:
            return all(self.ok(v, p, path) for p in parts)
        if t in ("unknown", "any"):
            return True
        if t == "null" or t == "undefined":
            return self._is(v is None, v, t, path)
        if t == "string":
            return self._is(isinstance(v, str), v, t, path)
        if t == "number":
            return self._is(isinstance(v, (int, float)) and not isinstance(v, bool), v, t, path)
        if t == "boolean":
            return self._is(isinstance(v, bool), v, t, path)
        if t in ("true", "false"):
            return self._is(v is (t == "true"), v, t, path)
        if re.fullmatch(r'"[^"]*"', t):
            return self._is(v == t[1:-1], v, t, path)
        if re.fullmatch(r"-?\d+(\.\d+)?", t):
            return self._is(v == float(t), v, t, path)
        if t.endswith("[]"):
            if not self._is(isinstance(v, list), v, t, path):
                return False
            return all(self.ok(x, t[:-2], f"{path}[{n}]") for n, x in enumerate(v[:SAMPLE]))
        m = re.fullmatch(r"(Array|ReadonlyArray)<(.+)>", t, flags=re.S)
        if m:
            return self._ok(v, m.group(2) + "[]", path)
        m = re.fullmatch(r"Record<(.+)>", t, flags=re.S)
        if m:
            k, val = _split_top(m.group(1), ",")
            if not self._is(isinstance(v, dict), v, t, path):
                return False
            keys = self._literal_keys(k)
            if keys is not None:                          # Record<"a" | "b", V>: exactly those keys are promised
                return self._object(v, {key: (False, val) for key in keys}, path)
            return all(self.ok(x, val, f"{path}.{key}") for key, x in list(v.items())[:SAMPLE])
        m = re.fullmatch(r"Partial<(.+)>", t, flags=re.S)
        if m:
            inner = m.group(1).strip()
            if inner in self.i:
                return self._object(v, self._fields_of(inner), path, partial=True)
            rk = re.fullmatch(r"Record<(.+)>", inner, flags=re.S)
            if rk:
                k, val = _split_top(rk.group(1), ",")
                keys = self._literal_keys(k)
                if keys is not None:
                    return self._object(v, {key: (True, val) for key in keys}, path)
            return self.ok(v, inner, path)
        m = re.fullmatch(r"(\w+)\[\"(\w+)\"\]", t)          # indexed access: Reconciliation["status"]
        if m and m.group(1) in self.i:
            return self.ok(v, self._fields_of(m.group(1))[m.group(2)][1], path)
        if t.startswith("{") and t.endswith("}"):
            return self._object(v, _fields(t[1:-1]), path)
        if re.fullmatch(r"\[.*\]", t, flags=re.S):                      # tuple
            items = _split_top(t[1:-1], ",")
            return self._is(isinstance(v, list) and len(v) == len(items), v, t, path) and \
                all(self.ok(x, it, f"{path}[{n}]") for n, (x, it) in enumerate(zip(v, items)))
        name = re.sub(r"<.*>$", "", t)
        if name in self.i:
            return self._object(v, self._fields_of(name), path)
        if name in self.a:
            return self.ok(v, self.a[name], path)
        self.errors.append(f"{path}: unknown type {t}")
        return False

    def _literal_keys(self, k: str) -> list[str] | None:
        """The keys of a string-literal union type (resolving aliases), or None for string-like keys."""
        k = k.strip()
        if k in self.a:
            k = self.a[k]
        alts = _split_top(k, "|")
        if all(re.fullmatch(r'"[^"]*"', a) for a in alts):
            return [a[1:-1] for a in alts]
        return None

    def _fields_of(self, name: str) -> dict:
        f = {}
        for k, (opt, typ) in self.i[name].items():
            if k.startswith("__extends__"):
                f.update(self._fields_of(re.sub(r"<.*>$", "", typ)))
            else:
                f[k] = (opt, typ)
        return f

    def _object(self, v, fields: dict, path: str, partial=False) -> bool:
        if not self._is(isinstance(v, dict), v, "object", path):
            return False
        good = True
        for k, (opt, typ) in fields.items():
            if k not in v:
                if not (opt or partial or "undefined" in _split_top(typ, "|")):
                    self.errors.append(f"{path}.{k}: missing (declared {typ})")
                    good = False
                continue
            if v[k] is None and opt and not self.ok(None, typ, path):
                continue                                     # an optional field sent as null reads as absent
            good = self.ok(v[k], typ, f"{path}.{k}") and good
        return good

    def _is(self, cond: bool, v, t: str, path: str) -> bool:
        if not cond:
            self.errors.append(f"{path}: expected {t}, got {type(v).__name__} {v!r:.60}")
        return cond


def _balanced(s: str) -> bool:
    d = 0
    for ch in s:
        d += ch in "<{(["
        d -= ch in ">})]"
        if d < 0:
            return False
    return d == 0


# ----------------------------------------------------------------------------------------------- contracts
# (method, path, body, auth, TypeScript type): the pairs the web app uses (grep api< / useApi< in frontend/).
CONTRACTS = [
    ("GET", "/me", None, "admin", "User"),
    ("GET", "/sim/state", None, "agent", "SimState"),
    ("GET", "/agents/A01/forecast", None, "agent", "Forecast"),
    ("GET", "/agents/A07/forecast?explain=false", None, "admin", "Forecast"),
    ("GET", "/agents/A01/history?days=30", None, "agent", "History"),
    ("GET", "/agents/A03/reveal", None, "admin", "Reveal"),
    ("GET", "/alerts?status=open&limit=5", None, "admin", "AlertItem[]"),
    ("GET", "/alerts?agent_id=A01&limit=20", None, "agent", "AlertItem[]"),
    ("GET", "/admin/overview", None, "admin", "Overview"),
    ("GET", "/admin/orders", None, "admin", "Order[]"),
    ("GET", "/admin/dispatch-plan", None, "admin", "DispatchPlan"),
    ("GET", "/admin/config", None, "admin", "RulesView"),
    ("GET", "/admin/events", None, "admin", "EventItem[]"),
    ("GET", "/admin/audit?limit=12", None, "admin", "AuditItem[]"),
    ("GET", "/admin/adaptive", None, "admin", "AdaptiveView"),
    ("GET", "/admin/detected-events", None, "admin", "DetectedEventRow[]"),
    ("GET", "/admin/detection-evidence", None, "admin", "DetectionEvidence"),
    ("GET", "/admin/allocation", None, "admin", "AllocationPlan"),
    ("POST", "/admin/allocation/solve", {"locks": {}}, "admin", "AllocationPlan"),
    ("GET", "/admin/routes", None, "admin", "RouteView"),
    ("GET", "/admin/routing-evidence", None, "admin", "RoutingEvidence"),
    ("GET", "/admin/economics", None, "admin", "EconomicsView"),
    ("GET", "/admin/model-evidence", None, "admin", "ModelEvidence"),
    ("GET", "/admin/alert-evidence", None, "admin", "AlertEvidence"),
    ("GET", "/admin/fairness", None, "admin", "Fairness"),
    ("GET", "/admin/policy-arms", None, "admin", "PolicyArms"),
    ("GET", "/admin/lost-demand", None, "admin", "LostDemand"),
    ("GET", "/admin/quality-evidence", None, "admin", "QualityEvidence"),
    ("GET", "/admin/eid-evidence", None, "admin", "EidEvidence"),
    ("GET", "/admin/data-faults", None, "admin", "Faults"),
    ("GET", "/impact", None, "admin", "Impact"),
    ("POST", "/sim/advance", None, "admin", "{ state: SimState; pipeline: PipelineStep | null; job: PipelineJob }"),
]


@pytest.fixture(scope="module")
def ts_types():
    return load_types()


def test_parser_reads_the_frontend_types(ts_types):
    interfaces, aliases = ts_types
    assert len(interfaces) >= 60 and "Forecast" in interfaces and "Status" in aliases
    assert interfaces["SimState"]["read_only"] == (True, "boolean")


@pytest.mark.parametrize("method,path,body,who,ts", CONTRACTS, ids=[f"{c[0]} {c[1]}" for c in CONTRACTS])
def test_response_matches_frontend_type(client, admin, agent_a01, ts_types, method, path, body, who, ts):
    headers = admin if who == "admin" else agent_a01
    r = client.request(method, path, json=body, headers=headers)
    assert r.status_code == 200, r.text[:300]
    chk = Checker(*ts_types)
    ok = chk.ok(r.json(), ts, ts.split("<")[0] if not ts.startswith("{") else "response")
    assert ok, "\n".join(chk.errors[:15])


def test_checker_catches_drift(ts_types):
    chk = Checker(*ts_types)
    good = {"username": "a", "role": "admin", "agent_id": None, "display_name": "A"}
    assert chk.ok(good, "User", "User")
    assert not chk.ok({**good, "role": "boss"}, "User", "User")             # literal union
    assert not chk.ok({k: v for k, v in good.items() if k != "display_name"}, "User", "User")
    assert not chk.ok({**good, "agent_id": 5}, "User", "User")


def test_checker_catches_drift_in_a_real_response(client, admin, ts_types):
    f = client.get("/agents/A01/forecast?explain=false", headers=admin).json()
    assert Checker(*ts_types).ok(f, "Forecast", "Forecast")
    broken = {k: v for k, v in f.items() if k != "status"}
    chk = Checker(*ts_types)
    assert not chk.ok(broken, "Forecast", "Forecast") and any(".status: missing" in e for e in chk.errors)
    retyped = {**f, "cash": {**f["cash"], "recommended_level": "120000"}}       # number sent as a string
    chk = Checker(*ts_types)
    assert not chk.ok(retyped, "Forecast", "Forecast") and any("recommended_level" in e for e in chk.errors)
