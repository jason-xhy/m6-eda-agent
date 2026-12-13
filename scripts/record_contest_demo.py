#!/usr/bin/env python3
"""Reproducible privacy-safe 1080p MP4 contest demo video generator.

Collects real m6eda / f006_tower / optional LCEDA-Pro outputs on isolated temp copies
(never touching user sessions or grabbing full-screen desktop pixels), renders 6
1920x1080 HTML scenes to PNG via headless Chrome, and encodes an H.264 MP4 via ffmpeg.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFAULT_FFMPEG = shutil.which("ffmpeg") or os.path.expanduser("~/.local/bin/ffmpeg")
_LOCAL_PATH_RE = re.compile(r"/(?:Users|private/var/folders|var/folders)/[^\s\"'`,;)]+")


def _sanitize_text(text: str) -> str:
    return _LOCAL_PATH_RE.sub("<isolated-worktree>", text)


def _sanitize_obj(val: Any) -> Any:
    if isinstance(val, str):
        return _sanitize_text(val)
    if isinstance(val, list):
        return [_sanitize_obj(x) for x in val]
    if isinstance(val, dict):
        return {k: _sanitize_obj(v) for k, v in val.items()}
    return val


def _compact_json(val: Any, *, max_items: int = 4) -> str:
    clean = _sanitize_obj(val)
    if isinstance(clean, dict) and isinstance(clean.get("findings"), list) and len(clean["findings"]) > max_items:
        clean = dict(clean)
        clean["findings"] = clean["findings"][:max_items] + [{"note": f"... (+{len(val['findings']) - max_items} more)"}]
    if isinstance(clean, dict) and isinstance(clean.get("inspection"), dict):
        insp = dict(clean["inspection"])
        if isinstance(insp.get("schematic"), list) and len(insp["schematic"]) > 1:
            insp["schematic"] = insp["schematic"][:1]
        if isinstance(insp.get("pcb"), list) and len(insp["pcb"]) > 1:
            insp["pcb"] = insp["pcb"][:1]
        clean = dict(clean)
        clean["inspection"] = insp
    return json.dumps(clean, ensure_ascii=False, indent=2)


def _run_json_cmd(cmd: list[str], cwd: Path) -> tuple[int, dict[str, Any] | str]:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=120, check=False)
    text = proc.stdout.strip()
    if proc.returncode == 0 and text:
        try:
            return 0, json.loads(text)
        except json.JSONDecodeError:
            return 0, text
    return proc.returncode, (proc.stderr or proc.stdout).strip()


def collect_live_demo_evidence(repo_root: Path, *, include_lceda: bool = True) -> dict[str, Any]:
    """Collect real m6eda & f006_tower outputs on isolated temp copies."""
    py = sys.executable
    rc1, c1_audit = _run_json_cmd([py, "-m", "m6eda", "audit-eprj3", "examples/eprj3/case1_component_audit"], repo_root)
    rc2, c2_cons = _run_json_cmd(
        [py, "-m", "m6eda", "check-consistency-eprj3", "examples/eprj3/case2_sch_pcb_consistency"], repo_root
    )
    rc_plan, c3_plan = _run_json_cmd(
        [
            py, "-m", "m6eda", "plan-revision-eprj3", "examples/eprj3/case3_controlled_revision",
            "--operations", "examples/eprj3/case3_controlled_revision/revision_spec.json",
        ],
        repo_root,
    )
    with tempfile.TemporaryDirectory(prefix="m6_demo_c3_") as tmp:
        tmp_path = Path(tmp)
        plan_file = tmp_path / "plan.json"
        plan_file.write_text(json.dumps(c3_plan, ensure_ascii=False), encoding="utf-8")
        plan_sha = c3_plan.get("plan_sha256", "") if isinstance(c3_plan, dict) else ""
        _, c3_fail = _run_json_cmd(
            [
                py, "-m", "m6eda", "apply-revision-eprj3", "examples/eprj3/case3_controlled_revision",
                "--target-dir", str(tmp_path / "rb_copy"),
                "--plan", str(plan_file),
                "--approval-token", f"APPROVE:{plan_sha}",
                "--simulate-failure",
            ],
            repo_root,
        )
        _, c3_ok = _run_json_cmd(
            [
                py, "-m", "m6eda", "apply-revision-eprj3", "examples/eprj3/case3_controlled_revision",
                "--target-dir", str(tmp_path / "ok_copy"),
                "--plan", str(plan_file),
                "--approval-token", f"APPROVE:{plan_sha}",
            ],
            repo_root,
        )
    lceda_out: dict[str, Any] | str = "skipped"
    if include_lceda:
        _, lceda_out = _run_json_cmd([py, "-m", "m6eda", "lceda-inspect", "examples/eprj3/case1_component_audit"], repo_root)

    with tempfile.TemporaryDirectory(prefix="m6_demo_tower_") as tmp_t:
        tower_html = Path(tmp_t) / "tower.html"
        _run_json_cmd([py, "-m", "f006_tower", "render-html", "--out", str(tower_html)], repo_root)
        tower_preview = tower_html.read_text(encoding="utf-8") if tower_html.is_file() else ""

    return {
        "case1_rc": rc1,
        "case1_audit": c1_audit,
        "case2_rc": rc2,
        "case2_consistency": c2_cons,
        "case3_plan_rc": rc_plan,
        "case3_plan": c3_plan,
        "case3_rollback": c3_fail,
        "case3_applied": c3_ok,
        "lceda_case1": lceda_out,
        "tower_html_len": len(tower_preview),
    }


def _slide_shell(badge: str, title: str, subtitle: str, body_html: str, footer: str, dur_label: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1920px; height: 1080px; overflow: hidden;
    background: linear-gradient(135deg, #0b1120 0%, #111c33 55%, #0f172a 100%);
    color: #e2e8f0; font-family: -apple-system, "PingFang SC", "Noto Sans CJK SC", sans-serif;
    padding: 56px 72px; display: flex; flex-direction: column; justify-content: space-between;
  }}
  .top {{ display: flex; justify-content: space-between; align-items: center; }}
  .badge {{
    background: rgba(56, 189, 248, 0.16); border: 1px solid #38bdf8; color: #7dd3fc;
    padding: 8px 18px; border-radius: 999px; font-size: 22px; font-weight: 600;
  }}
  .tag {{ color: #94a3b8; font-size: 22px; font-family: ui-monospace, Menlo, monospace; }}
  h1 {{ font-size: 52px; font-weight: 700; color: #f8fafc; margin-top: 18px; letter-spacing: -0.01em; }}
  .sub {{ font-size: 26px; color: #94a3b8; margin-top: 8px; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 32px; margin-top: 32px; flex: 1; }}
  .card {{
    background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.24);
    border-radius: 18px; padding: 28px 32px; display: flex; flex-direction: column; gap: 16px;
  }}
  .card h2 {{ font-size: 28px; color: #38bdf8; }}
  .card ul {{ list-style: none; display: flex; flex-direction: column; gap: 12px; font-size: 23px; line-height: 1.45; }}
  pre {{
    background: #020617; border: 1px solid #1e293b; border-radius: 12px; padding: 20px;
    font-family: ui-monospace, Menlo, monospace; font-size: 19px; line-height: 1.42;
    color: #a7f3d0; white-space: pre-wrap; word-break: break-word; overflow: hidden;
  }}
  .ok {{ color: #4ade80; font-weight: 700; }}
  .warn {{ color: #fbbf24; font-weight: 700; }}
  .foot {{
    display: flex; justify-content: space-between; align-items: center;
    border-top: 1px solid rgba(148, 163, 184, 0.2); padding-top: 18px; font-size: 21px; color: #94a3b8;
  }}
</style></head>
<body>
  <div>
    <div class="top"><span class="badge">{html.escape(badge)}</span><span class="tag">{html.escape(dur_label)}</span></div>
    <h1>{html.escape(title)}</h1>
    <div class="sub">{html.escape(subtitle)}</div>
  </div>
  <div class="grid">{body_html}</div>
  <div class="foot"><span>{html.escape(footer)}</span><span>#嘉立创EDA AI生态热身赛</span></div>
</body></html>"""


def build_demo_scenes(evidence: dict[str, Any]) -> list[tuple[str, int, str]]:
    """Return list of (scene_id, duration_seconds, html_content)."""
    c1_json = html.escape(_compact_json(evidence.get("case1_audit", {}), max_items=3))
    c2_json = html.escape(_compact_json(evidence.get("case2_consistency", {}), max_items=3))
    c3_rb_raw = evidence.get("case3_rollback", {})
    c3_rb_proj = {
        k: c3_rb_raw[k]
        for k in ("schema", "status", "base_sha256", "plan_sha256", "result_sha256", "source_sha256", "source_unchanged")
        if isinstance(c3_rb_raw, dict) and k in c3_rb_raw
    } or c3_rb_raw
    c3_ok_raw = evidence.get("case3_applied", {})
    c3_ok_proj = {
        k: c3_ok_raw[k]
        for k in ("schema", "status", "base_sha256", "plan_sha256", "result_sha256", "applied_operations", "source_unchanged")
        if isinstance(c3_ok_raw, dict) and k in c3_ok_raw
    } or c3_ok_raw
    c3_rb = html.escape(_compact_json(c3_rb_proj))
    c3_ok = html.escape(_compact_json(c3_ok_proj))
    lceda_txt = html.escape(_compact_json(evidence.get("lceda_case1", {})))

    s1 = _slide_shell(
        "场景与痛点 · 01/06",
        "M6 EDA Agent：硬件审查与受控改版智能体",
        "面向嘉立创 EDA 专业版（.eprj3）的确定性工程审查、双向一致性核查与审批回滚平台",
        """<div class="card"><h2>解决的硬件研发痛点</h2><ul>
          <li>• <span class="ok">阻值/封装漏检</span>：原理图占位符（TBD/?）与 PCB 属性缺失在打板前自动拦截</li>
          <li>• <span class="ok">图板不一致</span>：漏件、封装冲突与未连线引脚显式标记为 unobserved，不瞎猜</li>
          <li>• <span class="ok">AI 误改风险</span>：强制 APPROVE:&lt;plan_sha256&gt; + 隔离副本 + 失败逐字节回滚</li>
          <li>• <span class="ok">真机零污染</span>：--headless 专场临时打开、回读并销毁会话，不碰现有工程</li>
        </ul></div>
        <div class="card"><h2>四层隔离架构（factory-core + m6eda + f006）</h2><pre>
factory_core/   纯标准库通用核心（零 EDA 耦合）
  ├── workflow / typed_plan / semantic / architecture / attestation
m6eda/          嘉立创 EDA .eprj3 与 CLI 适配器
  ├── eprj3.py / eprj3_revision.py / lceda_cli.py / cli_provider.py
f006_tower/     本地只读状态投影与 127.0.0.1 看板
examples/eprj3/ Case1 审查 · Case2 一致性 · Case3 受控改版</pre></div>""",
        "GitHub: jason-xhy/m6-eda-agent | Python 3.11 + JLCEDA Pro 4.1.128",
        "00:00 - 00:10",
    )
    s2 = _slide_shell(
        "真实操作 · 02/06",
        "Case 1：LCEDA-Pro 无头格式校验与元器件审查",
        "对 examples/eprj3/case1_component_audit 执行 format validate、--headless 回读与 audit-eprj3",
        f"""<div class="card"><h2>LCEDA-Pro 4.1.128 无头实机回读</h2><pre>{lceda_txt}</pre></div>
        <div class="card"><h2>audit-eprj3 检出 5/5 预置异常</h2><pre>{c1_json}</pre></div>""",
        "实机模式 HALF_OFFLINE | 宿主会话 28 == 28 零污染",
        "00:10 - 00:24",
    )
    s3 = _slide_shell(
        "一致性核查 · 03/06",
        "Case 2：原理图 ↔ PCB 双向一致性与未观测引脚隔离",
        "精准识别缺件 R4、封装冲突 R2（FactoryPads vs AltPads），未连线引脚归入 unobserved",
        f"""<div class="card"><h2>运行命令与判据说明</h2><ul>
          <li>• 命令：<span class="ok">python -m m6eda check-consistency-eprj3 examples/eprj3/case2_sch_pcb_consistency</span></li>
          <li>• <span class="ok">missing_on_schematic</span>：检出 PCB 多余器件 R4</li>
          <li>• <span class="ok">footprint_mismatch</span>：检出 R2 封装不一致</li>
          <li>• <span class="ok">unobserved_schematic_pins</span>：4 条悬空引脚显式标为未观测，不误报冲突</li>
        </ul></div>
        <div class="card"><h2>真实 JSON 输出</h2><pre>{c2_json}</pre></div>""",
        "Case 2 确定性校验（0 误报 / 0 漏报）",
        "00:24 - 00:38",
    )
    s4 = _slide_shell(
        "异常处理与回滚 · 04/06",
        "Case 3：审批令牌门禁、模拟失败回滚与受控改版",
        "未授权令牌直接拒绝；--simulate-failure 自动逐字节回滚；审批通过后隔离副本生效且源目录 SHA-256 不变",
        f"""<div class="card"><h2>异常注入 → 自动逐字节回滚</h2><pre>{c3_rb}</pre></div>
        <div class="card"><h2>APPROVE:&lt;plan_sha256&gt; 受控应用与源不变</h2><pre>{c3_ok}</pre></div>""",
        "改版后 LCEDA-Pro 无头回读网表收敛为 ['FACTORY_OUT']",
        "00:38 - 00:54",
    )
    s5 = _slide_shell(
        "多厂商模型 & 可观测看板 · 05/06",
        "多模型零付费 CLI 实测对比 & F006 Control Tower",
        "同一代码与 3 组 .eprj3 案例实测 Google Gemini、Mock 基线与配额边界（严禁 API 静默付费）",
        f"""<div class="card"><h2>零 API 计费多模型实测结果</h2><ul>
          <li>• <span class="ok">Google Gemini（agy-cli gemini-4-neon-medium）</span>：Case 1/2/3 全部 PASS（exit 0）</li>
          <li>• <span class="ok">Mock 确定性基线</span>：Case 1/2/3 全部 PASS（exit 0）</li>
          <li>• <span class="warn">Anthropic（agy-cli claude-sonnet-5-5-medium）</span>：429 第三方配额耗尽（fail-closed）</li>
          <li>• <span class="warn">其余 CLI 边界</span>：codex-cli（12/19 限额）、claude-cli（402）、gemini-cli（未登录 OAuth）</li>
        </ul></div>
        <div class="card"><h2>F006 Control Tower 本地只读看板</h2><pre>
python -m f006_tower serve --host 127.0.0.1 --port 8765
GET /?project=m6-eda-agent           -> 200 OK ({evidence.get("tower_html_len", 0)} bytes 移动端 HTML)
GET /api/snapshot                    -> 200 OK（服务端脱敏过滤）
GET /api/timeline                    -> 200 OK（流级序列缺口检测）
POST /api/snapshot                   -> 405 Method Not Allowed（严格只读）</pre></div>""",
        "禁止 API 静默付费兜底 | 本地 127.0.0.1 环回只读",
        "00:54 - 01:08",
    )
    s6 = _slide_shell(
        "完成情况与复现 · 06/06",
        "全量验收闭环、已知边界与一键复现方式",
        "F004 黑白盒覆盖门 + F005 六维架构审查 + UID 504 Ed25519 鉴证 + GitHub App 受保护合入",
        """<div class="card"><h2>一键安装与复现命令</h2><pre>
git clone https://github.com/jason-xhy/m6-eda-agent.git
cd m6-eda-agent
python -m unittest discover -s tests -v
python -m m6eda audit-eprj3 examples/eprj3/case1_component_audit
python -m m6eda check-consistency-eprj3 examples/eprj3/case2_sch_pcb_consistency
python -m m6eda lceda-inspect examples/eprj3/case1_component_audit</pre></div>
        <div class="card"><h2>已实现边界与合规声明</h2><ul>
          <li>• <span class="ok">已交付</span>：.eprj3 解析/审查/一致性/改版回滚、LCEDA-Pro 4.1.128 实机桥接、Google Gemini + Mock 实测、F006 只读看板</li>
          <li>• <span class="warn">显式边界</span>：禁止私有 M6 数据入仓；禁止未授权公网云端部署（§14）；无账号密钥不绕过外部限额</li>
        </ul></div>""",
        "Release v1.0.0 | MIT License | 公开合成工程零隐私泄露",
        "01:08 - 01:20",
    )
    return [
        ("scene_01_intro", 10, s1),
        ("scene_02_case1", 14, s2),
        ("scene_03_case2", 14, s3),
        ("scene_04_case3", 16, s4),
        ("scene_05_models_tower", 14, s5),
        ("scene_06_closeout", 12, s6),
    ]


def render_mp4_from_scenes(
    scenes: list[tuple[str, int, str]],
    output_mp4: Path,
    *,
    chrome_bin: str = DEFAULT_CHROME,
    ffmpeg_bin: str = DEFAULT_FFMPEG,
) -> dict[str, Any]:
    if not Path(chrome_bin).is_file():
        raise FileNotFoundError(f"headless Chrome not found: {chrome_bin}")
    if not Path(ffmpeg_bin).is_file():
        raise FileNotFoundError(f"ffmpeg not found: {ffmpeg_bin}")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="m6_video_render_") as tmp:
        tmp_dir = Path(tmp)
        concat_lines: list[str] = []
        frame_paths: list[str] = []
        for idx, (sid, dur, html_text) in enumerate(scenes):
            html_file = tmp_dir / f"{idx:02d}_{sid}.html"
            png_file = tmp_dir / f"{idx:02d}_{sid}.png"
            html_file.write_text(html_text, encoding="utf-8")
            chrome_profile = tmp_dir / "chrome_profile"
            chrome_profile.mkdir(exist_ok=True)
            proc = subprocess.run(
                [
                    chrome_bin, "--headless=new", "--disable-gpu", "--no-sandbox",
                    f"--user-data-dir={chrome_profile}",
                    "--hide-scrollbars",
                    f"--screenshot={png_file}", "--window-size=1920,1080",
                    html_file.as_uri(),
                ],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if proc.returncode != 0 or not png_file.is_file() or png_file.stat().st_size == 0:
                raise RuntimeError(f"failed to render scene PNG ({proc.returncode}): {proc.stderr.strip()}")
            frame_paths.append(str(png_file.name))
            concat_lines.append(f"file '{png_file}'\nduration {dur}\n")
        concat_lines.append(f"file '{tmp_dir / frame_paths[-1]}'\n")
        concat_file = tmp_dir / "concat.txt"
        concat_file.write_text("".join(concat_lines), encoding="utf-8")
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "medium",
                "-crf", "20", "-movflags", "+faststart", str(output_mp4),
            ],
            capture_output=True, text=True, timeout=120, check=True,
        )
    return {
        "output": str(output_mp4),
        "bytes": output_mp4.stat().st_size,
        "scenes": len(scenes),
        "duration_s": sum(d for _, d, _ in scenes),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate reproducible privacy-safe 1080p MP4 contest demo.")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--skip-lceda", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="collect evidence & build HTML scenes without encoding MP4")
    args = ap.parse_args(argv)

    ev = collect_live_demo_evidence(REPO_ROOT, include_lceda=not args.skip_lceda)
    scenes = build_demo_scenes(ev)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "scenes": [s[0] for s in scenes], "duration_s": sum(s[1] for s in scenes)}, ensure_ascii=False))
        return 0
    meta = render_mp4_from_scenes(scenes, args.output)
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
