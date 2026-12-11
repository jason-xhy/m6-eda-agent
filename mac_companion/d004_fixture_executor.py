"""Trusted A side of the offline D004 composition. Executes synthetic reads only."""
from hashlib import sha256

from mac_companion.d004_execution import ExecutionDenied, ExecutionGuard
from mac_companion.d004_fixture_ipc import (
    REQUEST_BYTES, RESPONSE_BYTES, VERSION, read_frame, write_frame,
)
from mac_companion.protocol import validate_operation


OPERATIONS = {
    "companion.health": "eda.version",
    "companion.eda.doc_api": "eda.doc_api",
}


def _execute_fixture(tool, parameters):
    if tool == "companion.health":
        return {"status": "healthy", "source": "d004-offline-fixture"}
    contents = f"Synthetic documentation for {parameters['class_name']}"
    if parameters.get("method_name") is not None:
        contents += f".{parameters['method_name']}"
    return {"status": "success", "exit_code": 0, "stdout_sha256": sha256(contents.encode()).hexdigest(),
            "stdout_redacted": contents, "source": "d004-offline-fixture"}


def _request(channel):
    request = read_frame(channel, REQUEST_BYTES)
    if set(request) != {"version", "tool", "parameters"} or request["version"] != VERSION:
        raise ValueError("invalid D004 IPC envelope")
    tool, parameters = request["tool"], request["parameters"]
    if type(tool) is not str or tool not in OPERATIONS or type(parameters) is not dict:
        raise ValueError("invalid D004 IPC operation")
    validate_operation(OPERATIONS[tool], parameters)
    return tool, parameters


def serve_fixture_execution(channel, owner, scope):
    """Consume one child channel using the attempt and scope installed locally by A."""
    with channel:
        try:
            tool, parameters = _request(channel)
        except (OSError, ValueError, RecursionError):
            response = {"version": VERSION, "error": "D004_INVALID_REQUEST"}
        else:
            try:
                result = ExecutionGuard(owner).invoke(
                    scope, tool, parameters, lambda: _execute_fixture(tool, parameters))
            except ExecutionDenied as exc:
                response = {"version": VERSION, "error": str(exc)}
            else:
                response = {"version": VERSION, "result": result}
        write_frame(channel, response, RESPONSE_BYTES)
