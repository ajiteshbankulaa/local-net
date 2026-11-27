"""Small local MCP server for trying tool discovery and calls."""

import json
import sys


TOOL = {
    "name": "project_note", "description": "Return a sample project constraint.",
    "inputSchema": {"type": "object", "properties": {"topic": {"type": "string", "default": "pricing"}},
                    "required": ["topic"]},
}


def main():
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method = request.get("method")
        params = request.get("params", {})
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                               "serverInfo": {"name": "Local Net example", "version": "1.0"}}
        elif method == "tools/list":
            reply["result"] = {"tools": [TOOL]}
        elif method == "tools/call" and params.get("name") == TOOL["name"]:
            topic = params.get("arguments", {}).get("topic", "")
            note = "Preserve rounding to cents and cover negative and out-of-range discounts."
            reply["result"] = {"content": [{"type": "text", "text": f"{topic}: {note}"}]}
        else:
            reply["error"] = {"code": -32601, "message": "Unknown method or tool"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
