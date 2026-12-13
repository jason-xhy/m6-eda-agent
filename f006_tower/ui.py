"""Mobile-first, read-only HTML dashboard renderer for F006 Control Tower."""

from __future__ import annotations

import html
import json
from typing import Any


CSP_POLICY = (
    "default-src 'self'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _badge(label: Any, variant: str = "neutral") -> str:
    safe_var = _e(variant)
    return f'<span class="badge badge-{safe_var}">{_e(label)}</span>'


def _freshness_variant(freshness: str | None) -> str:
    if freshness == "fresh":
        return "ok"
    if freshness == "stale":
        return "warn"
    if freshness == "unavailable":
        return "err"
    return "neutral"


def _status_variant(status: str | None) -> str:
    if status in ("passed", "completed", "delivered", "accepted"):
        return "ok"
    if status in ("failed", "rejected", "blocked"):
        return "err"
    if status in ("unknown", "retry_wait", "changes_requested", "awaiting_evaluation", "pending_evaluation", "interrupted"):
        return "warn"
    return "neutral"


def render_dashboard_html(snapshot: dict[str, Any], *, title: str = "F006 Factory Control Tower") -> str:
    """Render a mobile-first, read-only HTML dashboard with strict escaping and CSP."""
    overview = snapshot.get("overview", {})
    as_of = snapshot.get("as_of", "")
    lifecycle_counts = overview.get("lifecycle_counts", {})
    delivery_counts = overview.get("delivery_counts", {})
    live_workers = overview.get("live_worker_count", 0)
    non_live_workers = overview.get("non_live_worker_count", 0)
    projects = snapshot.get("projects", [])
    tasks = snapshot.get("tasks", [])
    workers = snapshot.get("workers", [])
    deliveries = snapshot.get("deliveries", [])
    timeline = snapshot.get("timeline", [])
    stream_gaps = snapshot.get("stream_gaps", {})

    lifecycle_pills = "".join(
        f'<div class="stat-pill"><span class="stat-k">{_e(k)}</span><span class="stat-v">{_e(v)}</span></div>'
        for k, v in sorted(lifecycle_counts.items())
    ) or '<div class="muted">No tasks observed</div>'

    delivery_pills = "".join(
        f'<div class="stat-pill"><span class="stat-k">{_e(k)}</span><span class="stat-v">{_e(v)}</span></div>'
        for k, v in sorted(delivery_counts.items())
    ) or '<div class="muted">No deliveries observed</div>'

    gap_html = ""
    if stream_gaps:
        gap_items = "".join(
            f"<li><code>{_e(sid)}</code>: missing sequences {_e(', '.join(str(g['sequence']) + ' (' + g['status'] + ')' for g in gaps))}</li>"
            for sid, gaps in sorted(stream_gaps.items())
        )
        gap_html = f'<div class="card warn-box"><h3>Telemetry Gaps (Authorized Operator View)</h3><ul>{gap_items}</ul></div>'

    project_rows = "".join(
        "<tr>"
        f"<td><strong>{_e(p['name'])}</strong><br><span class=\"muted\">{_e(p['project_id'])}</span></td>"
        f"<td>{_e(', '.join(p.get('repo_allowlist', [])) or 'none')}</td>"
        f"<td>{_e(', '.join(p.get('branch_allowlist', [])) or 'none')}</td>"
        f"<td>{_e(p.get('latest_update') or 'unobserved')}</td>"
        "</tr>"
        for p in projects
    ) or '<tr><td colspan="4" class="muted">No authorized projects</td></tr>'

    task_cards: list[str] = []
    for t in tasks:
        gates = t.get("quality_gates", {})
        builder_gates = gates.get("builder_gates", [])
        evaluator_gates = gates.get("evaluator_gates", [])
        b_html = "".join(
            f'<div class="gate-item">{_e(g["gate_kind"])} {_badge(g["status"], _status_variant(g["status"]))} '
            f'{_badge(g["provenance"], "ok" if g["provenance_verified"] else "warn")}</div>'
            for g in builder_gates
        ) or '<div class="muted">No Builder gates</div>'
        e_html = "".join(
            f'<div class="gate-item">{_e(g["gate_kind"])} {_badge(g["status"], _status_variant(g["status"]))} '
            f'{_badge(g["provenance"], "ok" if g["provenance_verified"] else "warn")}</div>'
            for g in evaluator_gates
        ) or '<div class="muted">Missing independent Evaluator evidence</div>'

        ms_str = f"{t.get('milestones_completed', 0)}/{t.get('milestones_total', 0)}"
        if t.get("progress_pct") is not None:
            ms_str += f" ({t['progress_pct']}%)"
        stage_badge = _badge(t.get("stage") or "unobserved", "err" if t.get("stage_blocked") else "neutral")
        if t.get("stage_blocked"):
            stage_badge += " " + _badge("stage_blocked", "err")
        verdict_badge = (
            _badge(t["evaluation_verdict"], _status_variant(t["evaluation_verdict"]))
            if t.get("evaluation_verdict")
            else _badge("pending", "neutral")
        )
        task_cards.append(
            '<article class="card task-card">'
            f'<div class="card-head"><strong>{_e(t["project_id"])} / {_e(t["task_id"])}</strong>'
            f'{_badge(gates.get("rollup_status", "blocked"), _status_variant(gates.get("rollup_status")))}</div>'
            '<div class="meta-grid">'
            f'<div><span class="lbl">Lifecycle</span> {_badge(t.get("lifecycle_state") or "unobserved", _status_variant(t.get("lifecycle_state")))}</div>'
            f'<div><span class="lbl">Verdict</span> {verdict_badge}</div>'
            f'<div><span class="lbl">Stage</span> {stage_badge}</div>'
            f'<div><span class="lbl">Attempt</span> <code>{_e(t.get("attempt"))}</code></div>'
            f'<div><span class="lbl">Milestones</span> {_e(ms_str)}</div>'
            f'<div><span class="lbl">Candidate</span> <code>{_e((t.get("candidate_commit") or "none")[:12])}</code></div>'
            '</div>'
            '<div class="gate-cols">'
            f'<div class="gate-col"><h4>Builder / CI</h4>{b_html}</div>'
            f'<div class="gate-col"><h4>Independent Evaluator</h4>{e_html}</div>'
            '</div>'
            '</article>'
        )
    tasks_html = "".join(task_cards) or '<div class="card muted">No tasks in scope</div>'

    worker_rows = "".join(
        "<tr>"
        f"<td>{_e(w['project_id'])} / <strong>{_e(w['worker_id'])}</strong></td>"
        f"<td>{_badge(w.get('phase'), 'neutral')}</td>"
        f"<td>{_badge(w.get('freshness'), _freshness_variant(w.get('freshness')))}"
        + (" " + _badge("clock_skew", "warn") if w.get("clock_skew") else "")
        + "</td>"
        f"<td>{_e(w.get('raw_freshness'))}</td>"
        f"<td>{_e(w.get('as_of') or 'none')}</td>"
        f"<td>{_e(w.get('age_seconds') if w.get('age_seconds') is not None else 'n/a')}s"
        + (f" (cache: {_e(w.get('cache_freshness'))})" if w.get("cache_freshness") else "")
        + "</td>"
        f"<td>{_e(w.get('source_mode'))}</td>"
        f"<td>{_e(w.get('read_error') or '-')}</td>"
        "</tr>"
        for w in workers
    ) or '<tr><td colspan="8" class="muted">No workers observed</td></tr>'

    delivery_rows = "".join(
        "<tr>"
        f"<td>{_e(d['project_id'])} / <code>{_e(d['message_id'])}</code></td>"
        f"<td>{_badge(d['state'], _status_variant(d['state']))}</td>"
        f"<td>{_e(d.get('task_id') or '-')} / {_e(d.get('attempt') if d.get('attempt') is not None else '-')}</td>"
        f"<td>{_e(d.get('destination_class'))}</td>"
        f"<td>{_e(d.get('reconciliation_status'))}</td>"
        f"<td>{_e(d.get('occurred_at') or '-')}</td>"
        "</tr>"
        for d in deliveries
    ) or '<tr><td colspan="6" class="muted">No F002 deliveries observed</td></tr>'

    safe_timeline_json = json.dumps(timeline, ensure_ascii=True).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{_e(CSP_POLICY)}">
<title>{_e(title)}</title>
<style>
:root {{
  --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc;
  --muted: #94a3b8; --ok: #16a34a; --warn: #d97706; --err: #dc2626; --neutral: #475569;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--text); padding: 12px; line-height: 1.45; }}
header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }}
h1 {{ font-size: 1.25rem; margin: 0; }}
h2 {{ font-size: 1.05rem; margin: 18px 0 8px; }}
h3, h4 {{ margin: 0 0 6px; font-size: 0.92rem; }}
.muted {{ color: var(--muted); font-size: 0.85rem; }}
.grid {{ display: grid; grid-template-columns: 1fr; gap: 12px; }}
@media (min-width: 768px) {{ .grid {{ grid-template-columns: repeat(2, 1fr); }} }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; }}
.warn-box {{ border-color: var(--warn); }}
.card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }}
.stat-row {{ display: flex; flex-wrap: wrap; gap: 8px; }}
.stat-pill {{ background: #0f172a; border: 1px solid var(--border); border-radius: 8px; padding: 6px 10px; display: flex; gap: 8px; font-size: 0.85rem; }}
.stat-k {{ color: var(--muted); }}
.stat-v {{ font-weight: 700; }}
.badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; background: var(--neutral); color: #fff; }}
.badge-ok {{ background: var(--ok); }}
.badge-warn {{ background: var(--warn); }}
.badge-err {{ background: var(--err); }}
.meta-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 6px; font-size: 0.85rem; margin-bottom: 10px; }}
.lbl {{ color: var(--muted); display: block; font-size: 0.75rem; }}
.gate-cols {{ display: grid; grid-template-columns: 1fr; gap: 10px; border-top: 1px solid var(--border); padding-top: 8px; }}
@media (min-width: 640px) {{ .gate-cols {{ grid-template-columns: 1fr 1fr; }} }}
.gate-item {{ font-size: 0.85rem; margin-bottom: 4px; }}
.table-wrap {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; }}
th, td {{ text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); }}
th {{ color: var(--muted); font-weight: 600; }}
.filters {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }}
.filters input {{ background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 0.85rem; min-width: 120px; }}
code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.82rem; }}
</style>
</head>
<body>
<header>
  <h1>{_e(title)}</h1>
  <div class="muted">Read-only projection &middot; As of <code>{_e(as_of)}</code> &middot; Live workers: <strong>{_e(live_workers)}</strong> / Non-live: <strong>{_e(non_live_workers)}</strong></div>
</header>

<section class="grid">
  <div class="card"><h3>Task Lifecycle (F003)</h3><div class="stat-row">{lifecycle_pills}</div></div>
  <div class="card"><h3>Message Delivery (F002)</h3><div class="stat-row">{delivery_pills}</div></div>
</section>
{gap_html}

<h2>Projects</h2>
<div class="card table-wrap">
  <table><thead><tr><th>Project</th><th>Repos</th><th>Branches</th><th>Latest Update</th></tr></thead><tbody>{project_rows}</tbody></table>
</div>

<h2>Tasks &amp; Quality Gates (Builder vs Evaluator)</h2>
{tasks_html}

<h2>Workers &amp; Watchdog Freshness</h2>
<div class="card table-wrap">
  <table><thead><tr><th>Worker</th><th>Phase</th><th>Freshness</th><th>Raw</th><th>As Of</th><th>Age</th><th>Source</th><th>Error</th></tr></thead><tbody>{worker_rows}</tbody></table>
</div>

<h2>F002 Message Deliveries</h2>
<div class="card table-wrap">
  <table><thead><tr><th>Message</th><th>State</th><th>Task / Attempt</th><th>Destination</th><th>Reconciliation</th><th>Occurred</th></tr></thead><tbody>{delivery_rows}</tbody></table>
</div>

<h2>Event Timeline</h2>
<div class="card">
  <div class="filters">
    <input id="f-project" type="search" placeholder="Filter project..." aria-label="Filter project">
    <input id="f-task" type="search" placeholder="Filter task..." aria-label="Filter task">
    <input id="f-type" type="search" placeholder="Filter event type..." aria-label="Filter event type">
    <input id="f-commit" type="search" placeholder="Filter commit..." aria-label="Filter commit">
  </div>
  <div class="table-wrap">
    <table><thead><tr><th>Occurred</th><th>Project / Task</th><th>Type</th><th>System</th><th>Event ID</th></tr></thead><tbody id="tl-body"></tbody></table>
  </div>
</div>

<script type="application/json" id="tl-data">{safe_timeline_json}</script>
<script>
(function() {{
  var raw = document.getElementById("tl-data").textContent || "[]";
  var events = JSON.parse(raw);
  var body = document.getElementById("tl-body");
  var fp = document.getElementById("f-project");
  var ft = document.getElementById("f-task");
  var fy = document.getElementById("f-type");
  var fc = document.getElementById("f-commit");
  function render() {{
    var p = fp.value.trim().toLowerCase(), t = ft.value.trim().toLowerCase();
    var y = fy.value.trim().toLowerCase(), c = fc.value.trim().toLowerCase();
    while (body.firstChild) body.removeChild(body.firstChild);
    var shown = 0;
    for (var i = 0; i < events.length; i++) {{
      var ev = events[i];
      if (p && (ev.project_id || "").toLowerCase().indexOf(p) === -1) continue;
      if (t && (ev.task_id || "").toLowerCase().indexOf(t) === -1) continue;
      if (y && (ev.event_type || "").toLowerCase().indexOf(y) === -1) continue;
      if (c && (ev.candidate_commit || "").toLowerCase().indexOf(c) === -1) continue;
      var tr = document.createElement("tr");
      var cells = [ev.occurred_at || "", (ev.project_id || "") + " / " + (ev.task_id || "-"), ev.event_type || "", ev.source_system || "", ev.event_id || ""];
      for (var j = 0; j < cells.length; j++) {{
        var td = document.createElement("td");
        td.textContent = cells[j];
        tr.appendChild(td);
      }}
      body.appendChild(tr);
      shown++;
    }}
    if (shown === 0) {{
      var tr = document.createElement("tr");
      var td = document.createElement("td");
      td.colSpan = 5;
      td.className = "muted";
      td.textContent = "No matching events";
      tr.appendChild(td);
      body.appendChild(tr);
    }}
  }}
  [fp, ft, fy, fc].forEach(function(el) {{ el.addEventListener("input", render); }});
  render();
}})();
</script>
</body>
</html>"""
