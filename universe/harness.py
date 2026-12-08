"""
Parallel-universe harness: the browser thinks it talks to the real app;
this process answers its API calls from a subset DB using mappings.yaml.

Demo uses SQLite so it runs anywhere. In the real twin, swap the connect()
call for the source engine's driver (oracledb / pyodbc / psycopg); the
mappings use :named binds, which those drivers accept too.
"""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

import yaml
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
APP_URL = "http://alerts.twin.local"          # never resolves; every request is intercepted
# Personas: same IDs/roles as the fake IdP and the subset DB's user/entitlement rows.
PERSONAS = {
    "l2": {"user_id": "l2_analyst_01", "role": "AML_L2_ANALYST"},
    "l1": {"user_id": "l1_analyst_07", "role": "AML_L1_ANALYST"},
}
PERSONA = PERSONAS[os.environ.get("PERSONA", "l2")]


# ---------- 1. Scenario setup: fresh DB clone + mappings ----------

def fresh_db(path):
    """Stand-in for cloning the baseline (an OCP volume snapshot in the real twin)."""
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript((HERE / "seed.sql").read_text())
    return conn


def load_mappings():
    mappings = []
    for m in yaml.safe_load((HERE / "mappings.yaml").read_text()):
        method, pattern = m["endpoint"].split(" ", 1)
        regex = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$"
        mappings.append({**m, "method": method, "regex": re.compile(regex)})
    return mappings


# ---------- 2. Mapping engine: request -> SQL -> response ----------

class MappingEngine:
    def __init__(self, conn, mappings, persona):
        self.conn, self.mappings, self.persona = conn, mappings, persona
        self.side_effects = []        # what stubs "received"
        self.log = []                 # interaction records for validation

    def match(self, method, path):
        for m in self.mappings:
            hit = m["regex"].match(path)
            if m["method"] == method and hit:
                return m, hit.groupdict()
        return None, None

    def handle(self, method, path, query, body):
        mapping, path_params = self.match(method, path)
        if mapping is None:
            return None               # unmapped -> caller falls back to HAR replay
        params = {**query, **body, **path_params,
                  **{f"persona_{k}": v for k, v in self.persona.items()}}
        params = {k: int(v) if isinstance(v, str) and v.isdigit() else v
                  for k, v in params.items()}

        allowed = mapping.get("allowed_roles")
        if allowed and self.persona["role"] not in allowed:
            self.log.append({"request": f"{method} {path}", "status": 403,
                             "persona": self.persona["user_id"]})
            return 403, {"error": f"Role {self.persona['role']} may not do this"}

        error = self.validate(mapping.get("validate", {}), body)
        if error:
            return 400, {"error": error}

        status, payload, sql_run = self.execute(mapping, params)
        if status < 400:
            self.emit_side_effects(mapping, params)
        self.log.append({"request": f"{method} {path}", "body": body,
                         "sql": sql_run, "status": status, "response": payload})
        return status, payload

    def validate(self, rules, body):
        for field in rules.get("required", []):
            if not body.get(field):
                return f"{field} is required"
        for field, allowed in rules.get("enum", {}).items():
            if field in body and body[field] not in allowed:
                return f"{field} must be one of {allowed}"
        return None

    def execute(self, mapping, params):
        statements = mapping["sql"] if isinstance(mapping["sql"], list) else [mapping["sql"]]
        with self.conn:               # one transaction per request: commit or roll back together
            cur = None
            for stmt in statements:
                cur = self.conn.execute(stmt, {k: v for k, v in params.items()
                                               if f":{k}" in stmt})
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []

        resp = mapping.get("response", {})
        if "body_from" in resp:       # e.g. return the updated entity via its GET mapping
            m = next(x for x in self.mappings if x["endpoint"] == resp["body_from"])
            status, payload, _ = self.execute(m, params)
            return status, payload, statements
        if not rows and "when_empty" in resp:
            return resp["when_empty"]["status"], resp["when_empty"]["body"], statements
        shaped = [{out: row[col] for out, col in resp["body"].items()} for row in rows]
        return resp.get("status", 200), shaped if resp.get("many") else shaped[0], statements

    def emit_side_effects(self, mapping, params):
        for fx in mapping.get("side_effects", []):
            cond = fx.get("when")
            if cond and params.get(cond["field"]) != cond["equals"]:
                continue
            self.side_effects.append({"channel": fx["channel"],
                                      "payload": {k: params[k] for k in fx["payload"]}})


# ---------- 3. Wire it into the browser ----------

def install_routes(page, engine):
    # Layer 1 (registered first = checked last): front end + fallback.
    # Real twin: page.route_from_har("capture.har", not_found="fallback")
    def frontend(route):
        path = urlparse(route.request.url).path
        file = HERE / "frontend" / ("index.html" if path == "/" else path.lstrip("/"))
        if file.is_file():
            route.fulfill(path=str(file))
        else:
            route.fulfill(status=404, body="not in capture")
    page.route(f"{APP_URL}/**", frontend)

    # Layer 2 (registered last = checked first): mapped APIs -> subset DB.
    def api(route):
        req = route.request
        url = urlparse(req.url)
        body = json.loads(req.post_data) if req.post_data else {}
        result = engine.handle(req.method, url.path, dict(parse_qsl(url.query)), body)
        if result is None:
            route.fallback()          # unmapped -> layer 1 (HAR replay)
            return
        status, payload = result
        route.fulfill(status=status, content_type="application/json", body=json.dumps(payload))
    page.route(f"{APP_URL}/api/**", api)


# ---------- 4. Run a scenario: the "agent" acts, then we validate ----------

def main():
    conn = fresh_db(HERE / "scenario.db")
    engine = MappingEngine(conn, load_mappings(), PERSONA)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=sys.argv[1] if len(sys.argv) > 1 else None)
        page = browser.new_page()
        install_routes(page, engine)

        page.goto(APP_URL)
        page.wait_for_selector("#alerts tbody tr")
        print("Queue as the agent sees it:")
        for row in page.locator("#alerts tbody tr").all_inner_texts():
            print("  ", " | ".join(row.split("\t")).strip())

        page.click("button[data-id='101']")             # the agent's action
        page.wait_for_function("document.getElementById('msg').textContent !== ''")
        page.wait_for_timeout(300)                      # let the list refresh
        print(f"\nPersona {PERSONA['user_id']} ({PERSONA['role']}) clicked Close as SAR")
        print("UI message:", page.inner_text("#msg"))
        browser.close()

    # Validation: DB state, audit trail, side effects
    alert = dict(conn.execute("SELECT status, closed_by FROM alerts WHERE alert_id=101").fetchone())
    audit = [dict(r) for r in conn.execute("SELECT alert_id, action, actor, comment FROM alert_audit")]
    open_count = conn.execute("SELECT COUNT(*) FROM alerts WHERE status='OPEN'").fetchone()[0]
    if PERSONA["role"] in ("AML_L2_ANALYST", "AML_SUPERVISOR"):   # expected results per persona
        checks = {
            "alert 101 escalated": alert["status"] == "ESCALATED",
            "closed by persona": alert["closed_by"] == PERSONA["user_id"],
            "one audit row": len(audit) == 1,
            "filing message sent": engine.side_effects == [
                {"channel": "filing_queue", "payload": {"id": 101, "disposition": "SAR"}}],
            "other alerts untouched": open_count == 2,
        }
    else:
        checks = {
            "request refused (403)": any(r["status"] == 403 for r in engine.log),
            "alert 101 still open": alert["status"] == "OPEN",
            "no audit row": audit == [],
            "no filing message": engine.side_effects == [],
            "nothing changed": open_count == 3,
        }
    print("\nDB row:", alert, "\nAudit:", audit, "\nSide effects:", engine.side_effects)
    print("\nValidation:")
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")

    (HERE / "interactions.jsonl").write_text("\n".join(json.dumps(r) for r in engine.log))
    print(f"\n{len(engine.log)} API calls logged to interactions.jsonl")
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
