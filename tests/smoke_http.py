"""End-to-end check of a running HTTP server (live SEC data).

    python tests/smoke_http.py http://localhost:8000 <MCP_API_KEY> [<MCP_PATH_SECRET>]

Checks /health, that /mcp refuses a request without the key, that it lists the
tools and answers a real call with the key, and (if given) the secret path.
"""
import json
import sys

import urllib.error
import urllib.request

HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


class R:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

    def json(self):
        return json.loads(self.text)


class Client:
    """Just enough of an HTTP client (the standard library), so the test needs nothing installed."""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def _go(self, req, timeout=180):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return R(r.status, r.read().decode())
        except urllib.error.HTTPError as e:
            return R(e.code, e.read().decode())

    def get(self, url):
        return self._go(urllib.request.Request(url))

    def post(self, url, headers, content, timeout=180):
        return self._go(urllib.request.Request(url, data=content.encode(), headers=headers, method="POST"), timeout)


def rpc(client, url, method, params=None, key=None, id_=1):
    h = dict(HDR)
    if key:
        h["Authorization"] = f"Bearer {key}"
    body = {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}
    return client.post(url, headers=h, content=json.dumps(body), timeout=180)


def init(client, url, key=None):
    return rpc(client, url, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "smoke", "version": "1"}}, key)


def main(base, key, secret=None):
    ok = True
    with Client() as c:
        r = c.get(base + "/health")
        print("health", r.status_code, r.text)
        ok &= r.status_code == 200
        r = init(c, base + "/mcp")
        print("no key ->", r.status_code)
        ok &= r.status_code == 401
        r = init(c, base + "/mcp", "wrong-key")
        print("wrong key ->", r.status_code)
        ok &= r.status_code == 401
        r = init(c, base + "/mcp", key)
        print("initialize ->", r.status_code, r.json().get("result", {}).get("serverInfo"))
        ok &= r.status_code == 200
        r = rpc(c, base + "/mcp", "tools/list", key=key, id_=2)
        names = [t["name"] for t in r.json()["result"]["tools"]]
        print("tools:", names)
        ok &= len(names) == 20
        r = rpc(c, base + "/mcp", "tools/call", {"name": "compare_gpc_peers", "arguments": {"tickers": ["CAT", "DE"]}}, key, 3)
        res = r.json()["result"]
        text = res["content"][0]["text"]
        print("call ->", "error" if res.get("isError") else "ok", len(text), "chars;", text.splitlines()[0])
        ok &= not res.get("isError") and "Accession number" in text
        r = rpc(c, base + "/mcp", "tools/call", {"name": "search_company", "arguments": {"query": "ZZZZNOTACO123"}}, key, 4)
        res = r.json()["result"]
        print("bad company ->", "isError" if res.get("isError") else "NOT an error", res["content"][0]["text"][:100])
        ok &= bool(res.get("isError"))
        if secret:
            r = init(c, f"{base}/{secret}/mcp")
            print("secret path ->", r.status_code)
            ok &= r.status_code == 200
            r = init(c, f"{base}/{secret[:-1]}x/mcp")
            print("wrong secret path ->", r.status_code)
            ok &= r.status_code == 404
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
