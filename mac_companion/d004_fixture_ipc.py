"""D004 offline v1 wire contract over an inherited, connected stream socket."""
import json
from socket import SHUT_WR
from time import monotonic


VERSION = "1"
REQUEST_BYTES = 4096
RESPONSE_BYTES = 16384
TIMEOUT = 5
ERRORS = frozenset({
    "D004_INVALID_REQUEST", "D004_CALL_NOT_ADMITTED",
    "D004_TOOL_FAILED", "D004_OUTCOME_UNAVAILABLE",
})


class FixtureIPCError(RuntimeError):
    """A fixed refusal code or an unavailable transport with unknown outcome."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate IPC field")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("non-finite IPC number")


def read_frame(channel, limit):
    """One bounded UTF-8 JSON object, delimited by the sender's write EOF."""
    deadline = monotonic() + TIMEOUT
    data = bytearray()
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("D004 IPC read deadline")
        channel.settimeout(remaining)
        chunk = channel.recv(min(4096, limit + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("D004 IPC frame too large")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object,
                       parse_constant=_reject_constant)
    if type(value) is not dict:
        raise ValueError("D004 IPC frame must be an object")
    return value


def write_frame(channel, value, limit):
    data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > limit:
        raise ValueError("D004 IPC frame too large")
    channel.settimeout(TIMEOUT)
    channel.sendall(data)
    channel.shutdown(SHUT_WR)


def request_execution(channel, tool, parameters):
    """Consume one connected socket. Transport failures are never retried."""
    try:
        with channel:
            write_frame(channel, {"version": VERSION, "tool": tool, "parameters": parameters},
                        REQUEST_BYTES)
            response = read_frame(channel, RESPONSE_BYTES)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise FixtureIPCError("D004_IPC_UNAVAILABLE") from exc
    if response.get("version") == VERSION:
        if set(response) == {"version", "result"} and type(response["result"]) is dict:
            return response["result"]
        if set(response) == {"version", "error"} and isinstance(response["error"], str):
            if response["error"] in ERRORS:
                raise FixtureIPCError(response["error"])
    raise FixtureIPCError("D004_IPC_UNAVAILABLE")
