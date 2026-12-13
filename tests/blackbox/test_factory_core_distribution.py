"""Black-box installation and isolation contract for the factory-core distribution."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_ISOLATION_PROBE = """
import hashlib
import importlib.metadata
import json
import sys
from pathlib import Path

import factory_core
import factory_core.architecture
import factory_core.attestation
import factory_core.evaluation
import factory_core.result
import factory_core.semantic
import factory_core.task
import factory_core.typed_plan
import factory_core.workflow

site_root = Path(sys.argv[1]).resolve()
repo_root = Path(sys.argv[2]).resolve()

loaded = {}
for mod in (
    factory_core,
    factory_core.architecture,
    factory_core.attestation,
    factory_core.evaluation,
    factory_core.result,
    factory_core.semantic,
    factory_core.task,
    factory_core.typed_plan,
    factory_core.workflow,
):
    mod_path = Path(mod.__file__).resolve()
    assert site_root in mod_path.parents, f"{mod.__name__} loaded from unexpected path: {mod_path}"
    assert repo_root not in mod_path.parents, f"{mod.__name__} leaked from repo root: {mod_path}"
    loaded[mod.__name__] = str(mod_path)

meta = importlib.metadata.metadata("factory-core")
requires = importlib.metadata.requires("factory-core") or []
assert meta["Name"] == "factory-core"
assert requires == [], f"unexpected dependencies: {requires}"

blocked = {}
for forbidden in ("m6eda", "mac_companion", "mac_orchestrator", "d004_contract", "f006_export"):
    try:
        __import__(forbidden)
    except ModuleNotFoundError as exc:
        blocked[forbidden] = str(exc)
    else:
        raise AssertionError(f"forbidden repo module imported in clean core venv: {forbidden}")

caps, deps = factory_core.task.validate_task(
    task_id="CORE-PKG-001",
    project_id="software-demo",
    kind="engineering",
    title="Installed core smoke task",
    objective="Verify installed factory_core primitives outside repository CWD",
    acceptance_criteria=["Workflow completes using only approved tool"],
    priority=50,
    requires_approval=False,
    max_attempts=2,
    actor_id="builder-1",
    required_capabilities=["read_doc"],
    depends_on=[],
)
assert caps == ["read_doc"] and deps == []

steps = [
    {"tool": "arbitrary_shell", "arguments": {"cmd": "id"}},
    {"tool": "read_doc", "arguments": {"name": "README.md"}},
    {"final": "done"},
]
wf = factory_core.workflow.run_workflow(
    {"task_id": "CORE-PKG-001"},
    lambda _task, _tools, events: steps[len(events)],
    capabilities=[{"name": "read_doc"}, {"name": "write_file"}],
    allowed_tools=["read_doc"],
    max_steps=4,
    invoke=lambda name, args: {"tool": name, "args": args},
    base_sha256="a" * 64,
    policy_sha256="b" * 64,
)
assert wf["status"] == "finished"
assert wf["events"][0] == {
    "action": {"tool": "arbitrary_shell", "arguments": {"cmd": "id"}},
    "ok": False,
    "error": "tool denied by policy",
}
assert wf["events"][1] == {
    "action": {"tool": "read_doc", "arguments": {"name": "README.md"}},
    "ok": True,
    "result": {"tool": "read_doc", "args": {"name": "README.md"}},
}

body = json.dumps({"ok": True}).encode("utf-8")
binding = factory_core.result.ResultBinding("software-demo", "CORE-PKG-001", 1, "c" * 40)
assert factory_core.result.verify_result_body(
    binding, binding, body, hashlib.sha256(body).hexdigest()
) == body

reports = factory_core.evaluation.iteration_reports(
    {
        "iteration_tests": {
            "attempt": 1,
            "candidate_commit": "c" * 40,
            "blackbox": {
                "status": "passed", "run_ref": "bb-1",
                "report_sha256": "1" * 64, "passed": 1, "failed": 0, "skipped": 0,
            },
            "whitebox": {
                "status": "passed", "run_ref": "wb-1",
                "report_sha256": "2" * 64, "passed": 1, "failed": 0, "skipped": 0,
            },
        }
    },
    attempt=1,
    candidate="c" * 40,
)
assert factory_core.evaluation.both_passed(reports) is True

print(json.dumps({
    "loaded": loaded,
    "requires": requires,
    "blocked": blocked,
    "workflow_status": wf["status"],
    "both_passed": True,
}))
"""


class FactoryCoreDistributionContractTests(unittest.TestCase):
    def test_wheel_installs_only_factory_core_and_runs_outside_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            wheels = root / "wheels"
            wheels.mkdir()
            clean_venv = root / "clean_venv"
            work_cwd = root / "outside_cwd"
            work_cwd.mkdir()

            build_env = {k: v for k, v in os.environ.items()
                         if k not in {"PYTHONPATH", "PIP_REQUIRE_VIRTUALENV"}}
            wheel_build = subprocess.run(
                [sys.executable, "-m", "pip", "wheel", "--no-build-isolation",
                 "--no-deps", "--wheel-dir", str(wheels), str(ROOT)],
                capture_output=True, text=True, check=False, timeout=60, env=build_env,
            )
            self.assertEqual(wheel_build.returncode, 0, wheel_build.stderr + wheel_build.stdout)
            built = list(wheels.glob("factory_core-*.whl"))
            self.assertEqual(len(built), 1)
            with zipfile.ZipFile(built[0]) as archive:
                names = archive.namelist()
            py_members = sorted(name for name in names if name.endswith(".py"))
            self.assertEqual(py_members, [
                "factory_core/__init__.py",
                "factory_core/architecture.py",
                "factory_core/attestation.py",
                "factory_core/evaluation.py",
                "factory_core/result.py",
                "factory_core/semantic.py",
                "factory_core/task.py",
                "factory_core/typed_plan.py",
                "factory_core/workflow.py",
            ])

            venv.create(clean_venv, with_pip=True)
            venv_python = clean_venv / "bin" / "python"
            install = subprocess.run(
                [str(venv_python), "-m", "pip", "install", "--no-index",
                 "--no-deps", "--find-links", str(wheels), "factory-core"],
                capture_output=True, text=True, check=False, timeout=60, env=build_env,
            )
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)

            probe_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            probe = subprocess.run(
                [str(venv_python), "-I", "-B", "-c", _ISOLATION_PROBE,
                 str(clean_venv), str(ROOT)],
                cwd=work_cwd, capture_output=True, text=True, check=False,
                timeout=30, env=probe_env,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr + probe.stdout)
            payload = json.loads(probe.stdout)
            self.assertEqual(len(payload["loaded"]), 9)
            self.assertEqual(payload["requires"], [])
            self.assertTrue(payload["both_passed"])
            self.assertEqual(set(payload["blocked"]), {
                "m6eda", "mac_companion", "mac_orchestrator", "d004_contract", "f006_export",
            })
