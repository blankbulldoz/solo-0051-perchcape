"""
HTTP 冒烟：启动生产 HTTP 服务，用 urllib 走真实 /api/perchcape/ 入口复算同一现象。
运行：  python3 -I handoff/http_check.py
"""
import json
import pathlib
import sys
import tempfile
from threading import Thread
from urllib.request import Request, urlopen

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0]))   # 仓库根
sys.path.insert(0, str(HERE))              # 本目录

from perchcape.api import API, PREFIX
from perchcape.archive import Archive
from perchcape.http import server
from perchcape.store import Store

import scenario as S


def call(base, route, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    req = Request(base + PREFIX + route, data=body,
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as resp:
        return json.load(resp)


def main():
    with tempfile.TemporaryDirectory(prefix="perchcape-http-") as state:
        with server("127.0.0.1", 0, API(Archive(Store(state)))) as app:
            Thread(target=app.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{app.server_port}"

            id_a = call(base, "snapshots", S.A)["id"]
            id_b = call(base, "snapshots", S.B)["id"]

            def landing(sid):
                out = call(base, "rehearsals",
                           {"snapshot": sid, "waves": S.WAVES})
                return out["result"]["waves"][0]["moves"][0]["to_node"]

            print("HTTP 落位  A ->", landing(id_a))
            print("HTTP 落位  B ->", landing(id_b))

            cand = call(base, "inspect", {"snapshot": id_b, "pod": S.POD_KEY})
            node_b = next(c for c in cand["candidates"] if c["node"] == "node-b")
            print("HTTP B node-b 候选原因 ->", [r["code"] for r in node_b["reasons"]])

            diff = call(base, "compare", {"left": id_a, "right": id_b})["changes"]
            print("HTTP compare 变更类型 ->",
                  {kind: [(e["key"], e["status"]) for e in rows]
                   for kind, rows in diff.items() if rows})

            assert landing(id_a) == "node-b"
            assert landing(id_b) == "node-c"
            assert {"taints", "volume_zone"} <= {r["code"] for r in node_b["reasons"]}
            print("\nHTTP 入口复算与进程内结果一致。")


if __name__ == "__main__":
    main()
