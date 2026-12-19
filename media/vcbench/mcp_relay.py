"""Private stdio MCP relay; accepted calls outlive this transport connection."""
import json
import socket
import sys


def exchange(address, request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(address)
        client.sendall(json.dumps(request).encode()+b"\n")
        line = client.makefile("rb").readline()
        if not line:
            raise RuntimeError("Bridge disconnected; accepted execution outcome is unknown; do not replay")
        return json.loads(line)


def delivery(address, request_id, event):
    try:
        exchange(address, {"method": "delivery/report", "id": request_id, "event": event})
    except (OSError, ValueError, RuntimeError):
        # The bridge's sealed result remains authoritative. Failure to acknowledge
        # delivery must never cause a second tool execution.
        pass


def main():
    address = sys.argv[1]
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        try:
            if method == "initialize":
                result = {"protocolVersion": req["params"]["protocolVersion"], "capabilities": {"tools": {}},
                          "serverInfo": {"name": "vcbench", "version": "1"}}
            elif method == "ping":
                result = {}
            elif method in ("tools/list", "tools/call"):
                # Preserve the client's identity; retries of the same id retrieve
                # the retained response instead of executing the tool again.
                result = exchange(address, req)
            else:
                raise ValueError("Unsupported MCP method")
            out = {"result": result}
        except Exception as exc:
            out = {"error": {"code": -32603, "message": str(exc)}}
        try:
            print(json.dumps({"jsonrpc": "2.0", "id": req["id"], **out}), flush=True)
        except BrokenPipeError:
            if method == "tools/call":
                delivery(address, req["id"], "client_disconnected")
            return
        if method == "tools/call":
            delivery(address, req["id"], "relay_stdout_written")


if __name__ == "__main__":
    main()
