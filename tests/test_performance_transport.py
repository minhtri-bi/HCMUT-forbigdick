"""Lossless response-local plan transport, exercised with the actual JS API client."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

from hcmut_planner.app import routes_planner, routes_workspace
from hcmut_planner.app.plan_transport import send_plan_json
from hcmut_planner.app.routes_context import ServerContext
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)

_API_JS = Path(__file__).resolve().parents[1] / "src/hcmut_planner/web/js/03_api_and_filters.js"


class _Response:
    def __init__(self, state: AppState, version: str | None):
        self.state = state
        self.headers = {"X-BKPlan-Transport": version} if version else {}
        self.body = b""

    def _resolve_session(self):
        return "synthetic", self.state, {}

    def _send_json(self, status: int, payload: dict, _headers: dict) -> None:
        assert status == 200
        self.body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def _client(body: bytes, *, method: str, compact: bool) -> dict[str, Any]:
    # Count parses of actual pooled records, excluding the outer HTTP JSON parse. Merely
    # reading a variant's identity and metrics must not materialize its meetings or rubric.
    script = """
const fs = require('node:fs');
const assert = require('node:assert/strict');
const packet = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync(process.argv[1], 'utf8');
const method = process.argv[2], compact = process.argv[3] === 'yes';
const fetch = async (url, options) => {
  assert.equal(options.headers['X-BKPlan-Transport'], 'rows-v1');
  if (method === 'POST') assert.equal(options.headers['X-CSRF-Token'], 'synthetic');
  return {ok: true, headers: new Map(), json: async () => packet};
};
const client = new Function('state','fetch','csrfToken','markConnectionRecoveredIfNeeded',
    source + '\\nreturn { apiGet, apiPost };')({}, fetch, 'synthetic', () => {});
(async () => {
  const rows = new Set((packet.state || packet).plan_rows_v1);
  assert.equal(rows.size > 0, compact);
  let parses = 0;
  const parse = JSON.parse;
  JSON.parse = (s) => { if (rows.has(s)) ++parses; return parse(s); };
  const data = method === 'GET' ? await client.apiGet('/api/state')
      : await client.apiPost('/api/plan/variants', {});
  const snap = data.state || data;
  const plans = snap.variants || snap.result.clusters;
  for (const plan of plans) assert.ok(plan.selection_id);
  assert.equal(parses, 0);
  const schedule = plans[0].day_schedule;
  if (compact) {
    assert.ok(parses > 0 && parses < rows.size);
    const after = parses;
    assert.equal(plans[0].day_schedule, schedule);
    assert.equal(parses, after);
  }
  process.stdout.write(JSON.stringify(data));
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    run = subprocess.run(
        ["node", "-e", script, str(_API_JS), method, "yes" if compact else "no"],
        input=body,
        check=False,
        capture_output=True,
        timeout=5,
    )
    assert run.returncode == 0, run.stderr.decode()
    return json.loads(run.stdout)


def test_api_post_refreshes_stale_csrf_once() -> None:
    script = r"""
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const calls = [];
const response = (status, body) => ({
  ok: status < 400,
  status,
  headers: new Map([['content-type', 'application/json']]),
  json: async () => body,
});
const responses = [
  response(403, { code: 'CSRF_INVALID', error: 'stale token' }),
  response(200, { csrf_token: 'fresh' }),
  response(200, { ok: true }),
];
globalThis.parseRetryAfterSeconds = () => null;
globalThis.createCsrfError = (status, code) => new Error(`${status}:${code}`);
const fetch = async (url, options = {}) => {
  calls.push({ url, csrf: options.headers?.['X-CSRF-Token'] || '' });
  return responses.shift();
};
const client = new Function(
  'state',
  'fetch',
  'csrfToken',
  'markConnectionRecoveredIfNeeded',
  source + '\nreturn { apiPost };',
)({}, fetch, 'stale', () => {});
(async () => {
  assert.deepEqual(await client.apiPost('/api/scan/start', { mode: 'credentials' }), { ok: true });
  assert.deepEqual(calls, [
    { url: '/api/scan/start', csrf: 'stale' },
    { url: '/api/state', csrf: '' },
    { url: '/api/scan/start', csrf: 'fresh' },
  ]);
  process.stdout.write('ok');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
"""
    run = subprocess.run(
        ["node", "-e", script, str(_API_JS)],
        check=False,
        capture_output=True,
        timeout=5,
    )
    assert run.returncode == 0, run.stderr.decode()
    assert run.stdout.decode() == "ok"


def test_issued_plans_and_variants_roundtrip_and_shrink(tmp_path: Path) -> None:
    state = AppState(root_dir=tmp_path, cloud_mode=True)
    courses = tuple(
        WorkspaceCourse(code=code, name=f"Học phần {code}", credits=3)
        for code in ("EE2013", "CH2013", "CO2013", "ME2013", "PH2013")
    )
    state.workspace = WorkspaceData(
        term="HK262",
        earned_credits=70,
        courses=courses,
        sections=tuple(
            WorkspaceSection(
                code=c.code,
                group="CC01",
                subgroup=f"CC0{group}",
                registered=10 * group,
                capacity=50,
                slots=(WorkspaceSlot(day=day, start=group, end=group + 1, weeks=(1, 3, 7)),),
            )
            for day, c in enumerate(courses, 2)
            for group in (1, 2)
        ),
    )
    legacy = _Response(state, None)
    compact = _Response(state, "rows-v1")
    ctx = Mock(spec=ServerContext)
    flt = {"min_credits": 6, "max_credits": 6, "allowed_prefixes": ["CC"], "max_clusters": 12}
    assert routes_planner.handle_post(compact, ctx, "/api/solve", flt, None, state, {})
    assert state.last_result and len(state.last_result["clusters"]) >= 4
    solved = _client(compact.body, method="POST", compact=True)
    assert solved["result"] == json.loads(json.dumps(state.last_result))
    assert solved["requirements_audit"] == solved["result"]["requirements_audit"]
    for handler in (legacy, compact):
        assert routes_workspace.handle_bootstrap_get(handler, ctx, "/api/state")
    assert len(compact.body) < 0.8 * len(legacy.body)
    print(f"state: {len(legacy.body)} -> {len(compact.body)} bytes")
    assert _client(compact.body, method="GET", compact=True) == json.loads(legacy.body)
    assert _client(legacy.body, method="GET", compact=False) == json.loads(legacy.body)

    query = {"rank": 1, "base_selection_id": state.last_result["clusters"][0]["selection_id"]}
    for handler in (compact, legacy):
        assert routes_planner.handle_post(
            handler, ctx, "/api/plan/variants", query, None, state, {}
        )
    variants = json.loads(legacy.body)
    assert len({v["selection_id"] for v in variants["variants"]}) >= 3
    assert len(compact.body) < 0.8 * len(legacy.body)
    print(f"variants: {len(legacy.body)} -> {len(compact.body)} bytes")
    assert _client(compact.body, method="POST", compact=True) == variants


def test_nested_workspace_with_coincident_meetings_and_unknown_client(tmp_path: Path) -> None:
    state = AppState(root_dir=tmp_path, cloud_mode=True)
    meeting = {"code": "ME2003", "day": 3, "group": "VP02", "start": 1, "week_list": [1, 3]}
    plans = [
        {"selection_id": "first", "day_schedule": {"3": [meeting]}, "steps": [{"code": "ME2003"}]},
        {
            "selection_id": "second",
            "day_schedule": {"3": [{**meeting, "week_list": [2, 4]}]},
            "steps": [{"code": "ME2003"}],
        },
    ]
    payload = {"ok": True, "state": {"workspace_version": 17, "result": {"clusters": plans}}}
    compact, unknown = _Response(state, "rows-v1"), _Response(state, "unsupported")
    send_plan_json(compact, payload, {})
    send_plan_json(unknown, payload, {})
    assert _client(compact.body, method="POST", compact=True) == payload
    assert json.loads(unknown.body) == payload
