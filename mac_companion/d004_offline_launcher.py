"""Start Companion on a temporary loopback port with synthetic A execution channels."""
import argparse
from contextlib import ExitStack
import socket

from mac_companion import mcp_server
from mac_companion.d004_codes import CALL_NOT_ADMITTED, OUTCOME_UNAVAILABLE, WIRE_REFUSALS
from mac_companion.d004_execution import ExecutionDenied
from mac_companion.d004_fixture_ipc import FixtureIPCError, request_execution


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", help="Attempt scope already bound by synthetic A.")
    parser.add_argument("execution_fd", nargs="+", type=int, help="Inherited one-shot sockets.")
    args = parser.parse_args(argv)
    if min(args.execution_fd) < 3 or len(set(args.execution_fd)) != len(args.execution_fd):
        parser.error("execution descriptors must be distinct and outside standard I/O")

    with ExitStack() as resources:
        channels = []
        try:
            for fd in args.execution_fd:
                channel = resources.enter_context(socket.socket(fileno=fd))
                if channel.family != socket.AF_UNIX or channel.type != socket.SOCK_STREAM:
                    parser.error("execution channels must be connected Unix stream sockets")
                channel.getpeername()
                channels.append(channel)
        except OSError:
            parser.error("execution channels must be connected Unix stream sockets")
        pending = iter(channels)

        def execute(scope, tool, parameters):
            if scope != args.scope:
                raise ExecutionDenied(CALL_NOT_ADMITTED)
            channel = next(pending, None)
            if channel is None:
                raise ExecutionDenied(OUTCOME_UNAVAILABLE)
            try:
                return request_execution(channel, tool, parameters)
            except FixtureIPCError as exc:
                code = str(exc)
                raise ExecutionDenied(code if code in WIRE_REFUSALS else OUTCOME_UNAVAILABLE) from exc

        mcp_server.main(["--d004"], execute_d004=execute, port=0)


if __name__ == "__main__":
    main()
