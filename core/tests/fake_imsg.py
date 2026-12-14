"""Fake ``imsg`` executable for tests: speaks the documented ``imsg rpc`` JSON-RPC subset at the real subprocess
boundary. All data is synthetic. Behaviour comes from the JSON scenario file named by ``FAKE_IMSG_SCENARIO``;
every request is appended to ``FAKE_IMSG_LOG`` (JSONL) so tests can count sends.

Scenario keys (all optional):
  send:        {"upstream_no_row": true} (imsg 0.20.0's -32001 may_have_completed) | {"ok": "<guid>", "chat_guid"?: "<chat guid echoed in the result>"} | {"ok_no_guid": true} | {"error": {"code": int, "data": {...}}} | {"hang": seconds}
  sends:       list of the above, consumed in order (overrides ``send``)
  status:      {"<guid>": <message.send_status result>}; default = delivered iMessage row
  status_error: ["<guid>", ...]  message.send_status answers -32002 (database unavailable) for these
  history:     [<Message>]  (messages.history result)
  watch:       [<Message>]  emitted as ``message`` notifications right after watch.subscribe
  watch_delay: seconds before the watch notifications
  subscribe_error: true
"""
import json
import os
import sys
import time


# imsg 0.20.0's real reply when Messages accepted the AppleScript send but no outgoing row was observed within 8 s
# (SentMessageVerifier.verifyAppleScriptSend -> DeliveryFailure .mayHaveCompleted; docs/rpc.md: -32001 with a data
# object carrying retry_safe / disposition / transport / operation / redacted detail). A readable database never
# yields ``{"ok": true}`` without a GUID.
UPSTREAM_NO_ROW = {"code": -32001, "message": "Delivery may have completed",
                   "data": {"retry_safe": False, "disposition": "may_have_completed", "transport": "applescript",
                            "operation": "send",
                            "detail": "Messages automation returned success, but no matching outgoing text row was "
                                      "observed within 8 seconds."}}


def load():
    path = os.environ.get("FAKE_IMSG_SCENARIO")
    if not path or not os.path.exists(path):
        return {}
    with open(path) as fh:
        return json.load(fh)


def log(entry):
    path = os.environ.get("FAKE_IMSG_LOG")
    if path:
        with open(path, "a") as fh:
            fh.write(json.dumps(entry) + "\n")


def out(doc):
    sys.stdout.write(json.dumps(doc) + "\n")
    sys.stdout.flush()


def default_status(guid):
    return {"ok": True, "guid": guid, "send_state": "delivered", "service": "iMessage",
            "checked_at": "2026-01-01T00:00:00Z",
            "status_fields": {"is_sent": True, "is_delivered": True, "is_finished": True, "error": 0,
                              "was_downgraded": False}}


def main():
    if len(sys.argv) < 2 or sys.argv[1] != "rpc":
        sys.stderr.write("fake imsg: only rpc is supported\n")
        return 2
    sc = load()
    sends = list(sc.get("sends") or ([sc["send"]] if "send" in sc else []))
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        method, rid, params = req.get("method"), req.get("id"), req.get("params") or {}
        log({"method": method, "params": params, "argv": sys.argv[1:]})
        if method == "send":
            beh = sends.pop(0) if sends else {"ok": "GUID-DEFAULT"}
            if "hang" in beh:
                time.sleep(float(beh["hang"]))
                continue
            if beh.get("upstream_no_row"):
                out({"jsonrpc": "2.0", "id": rid, "error": UPSTREAM_NO_ROW})
            elif "error" in beh:
                out({"jsonrpc": "2.0", "id": rid, "error": {"code": beh["error"]["code"], "message": "fail",
                                                           "data": beh["error"].get("data")}})
            elif beh.get("ok_no_guid"):
                out({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
            else:
                res = {"ok": True, "id": 1, "guid": beh["ok"]}
                if "chat_guid" in beh:
                    res["chat_guid"] = beh["chat_guid"]
                out({"jsonrpc": "2.0", "id": rid, "result": res})
        elif method == "message.send_status":
            g = params.get("guid")
            if g in (sc.get("status_error") or []):
                out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32002, "message": "db"}})
                continue
            st = (sc.get("status") or {}).get(g) or default_status(g)
            out({"jsonrpc": "2.0", "id": rid, "result": st})
        elif method == "messages.history":
            out({"jsonrpc": "2.0", "id": rid, "result": {"messages": sc.get("history") or []}})
        elif method == "watch.subscribe":
            if sc.get("subscribe_error"):
                out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32002, "message": "db"}})
                continue
            out({"jsonrpc": "2.0", "id": rid, "result": {"subscription": 1, "buffer_limit": 256}})
            time.sleep(float(sc.get("watch_delay", 0)))
            for m in sc.get("watch") or []:
                out({"jsonrpc": "2.0", "method": "message", "params": {"subscription": 1, "message": m}})
        else:
            out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown"}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
