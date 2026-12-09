"""Render a self-contained offline audit report with escaped content."""
from html import escape
from m6eda.audit import audit

def render(project):
    findings=audit(project)
    rows="".join("<tr>"+"".join("<td>"+escape(str(f.get(k,"")))+"</td>" for k in ("rule","side","ref","field"))+"</tr>" for f in findings)
    return '<!doctype html><html lang="en"><meta charset="utf-8"><title>M6 audit</title><h1>M6 offline audit</h1><p>Normalized input only; not real EDA acceptance.</p><table><thead><tr><th>Rule</th><th>Side</th><th>Ref</th><th>Field</th></tr></thead><tbody>'+rows+'</tbody></table></html>'
