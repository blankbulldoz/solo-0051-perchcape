"""
最少可复跑对照：通过生产入口 API.route（与 HTTP /api/perchcape/ 同一条代码路径）
重建两班次在撤离同一个带卷 Pod 时的落位分歧，并定位真正决定分歧的观测。

运行：  python3 -I handoff/reproduce.py
"""
import sys
import tempfile
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))  # 仓库根，import perchcape
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))        # 本目录，import scenario

from perchcape.api import API
from perchcape.archive import Archive
from perchcape.store import Store

import scenario as S

PASS, FAIL = "OK", "XX"
results = []


def check(name, condition, detail=""):
    results.append((condition, name, detail))
    print(f"[{PASS if condition else FAIL}] {name}" + (f" — {detail}" if detail else ""))
    return condition


def main():
    api = API(Archive(Store(tempfile.mkdtemp(prefix="perchcape-handoff-"))))
    ids = {}

    def freeze(raw):
        out = api.route("POST", "snapshots", raw)
        return out["id"]

    # ---------- 入口 1：导入（冻结快照，内容摘要存档） ----------
    variants = {
        "A 基线": S.A,
        "B 分歧": S.B,
        "撤回卷区": S.FIX_VOL,
        "撤回污点": S.FIX_TAINT,
        "两项都撤回": S.FIX_BOTH,
        "仅卷区变更": S.ONLY_VOL,
        "仅污点变更": S.ONLY_TAINT,
        "B+同名复建": S.B_RECREATED,
        "B+无关标签": S.B_LABELED,
    }
    for name, raw in variants.items():
        ids[name] = freeze(raw)
    # 相同输入重复提交 -> 同一档案摘要（证据幂等）
    check("导入幂等：重复提交 A 返回同一 id", freeze(S.A) == ids["A 基线"], ids["A 基线"][:12])
    check("A 与 B 是不同快照（摘要不同）", ids["A 基线"] != ids["B 分歧"])

    def inspect(sid):
        return api.route("POST", "inspect", {"snapshot": sid, "pod": S.POD_KEY})

    def rehearse(sid):
        out = api.route("POST", "rehearsals",
                        {"snapshot": sid, "waves": S.WAVES})
        wave = out["result"]["waves"][0]
        return wave["status"], wave["moves"][0]["to_node"] if wave.get("moves") else None

    def free_table(sid):
        return {r["name"]: tuple(sorted(r["free"].items())) for r in inspect(sid)["nodes"]}

    def verdict(sid, node):
        row = next(c for c in inspect(sid)["candidates"] if c["node"] == node)
        return row["eligible"], [r["code"] for r in row["reasons"]]

    # ---------- 入口 2：候选（容量核对 + 逐节点候选原因） ----------
    cap_a, cap_b = free_table(ids["A 基线"]), free_table(ids["B 分歧"])
    print("\n剩余容量核对值（inspect.free，全部变体逐节点相同）：")
    for node in ("node-a", "node-b", "node-c"):
        print(f"  {node}: {dict(cap_a[node])}")
    check("两班次节点同名且剩余容量核对值完全一致", cap_a == cap_b, str(cap_a))
    check("所有变体剩余容量都与基线一致",
          all(free_table(sid) == cap_a for sid in ids.values()))

    elig_a_b, why_a_b = verdict(ids["A 基线"], "node-b")
    elig_b_b, why_b_b = verdict(ids["B 分歧"], "node-b")
    check("A：node-b 候选合格", elig_a_b is True)
    check("B：node-b 候选不合格", elig_b_b is False)
    check("B：node-b 同时被污点和卷区两项阻断",
          {"taints", "volume_zone"} <= set(why_b_b), str(why_b_b))
    check("A/B：node-c 始终合格（备选始终存在）",
          verdict(ids["A 基线"], "node-c")[0] and verdict(ids["B 分歧"], "node-c")[0])

    # ---------- 入口 3：预演（整波撤离的实际落位） ----------
    print("\n落位对照（预演 waves=[node-a]）：")
    landing = {}
    for name, sid in ids.items():
        status, target = rehearse(sid)
        landing[name] = target
        print(f"  {name:<10} status={status:<9} 落位 -> {target}")
    check("基线 A 原落位为 node-b", landing["A 基线"] == "node-b")
    check("班次 B 分歧落位为 node-c", landing["B 分歧"] == "node-c")

    # ---------- 逐项撤回 / 单独施加：定位充分与必要条件 ----------
    print("\n条件组合结论：")
    check("仅撤回卷区（污点仍在）修不好，仍落 node-c",
          landing["撤回卷区"] == "node-c", "污点单独就足以否决 node-b")
    check("仅撤回污点（卷区仍 west）修不好，仍落 node-c",
          landing["撤回污点"] == "node-c", "卷区单独就足以否决 node-b")
    check("两项同时撤回才恢复原落位 node-b",
          landing["两项都撤回"] == "node-b")
    check("只动卷区（无污点）已足以把落位翻到 node-c",
          landing["仅卷区变更"] == "node-c", "卷区收紧是充分条件")
    check("只加污点（卷区不动）也足以把落位翻到 node-c",
          landing["仅污点变更"] == "node-c", "污点同样是充分条件")

    # ---------- 红鲱鱼：看似有影响、实际不改变本维护案 ----------
    check("node-b 同名复建（换 UID）落位仍是 node-c",
          landing["B+同名复建"] == "node-c")
    check("node-c 无关标签变更落位仍是 node-c",
          landing["B+无关标签"] == "node-c")

    # ---------- compare 入口：同名复建 vs 原实例普通变更 ----------
    def node_c_compare(sid_b):
        rows = api.route("POST", "compare",
                         {"left": ids["A 基线"], "right": sid_b})["changes"]["nodes"]
        return {r["key"]: r["status"] for r in rows}

    status_changed = node_c_compare(ids["B+无关标签"])
    status_rebuilt = node_c_compare(ids["B+同名复建"])
    check("普通变更：node-c 同 UID 改标签 -> compare 判 changed",
          status_changed.get("node-c") == "changed", str(status_changed))
    check("同名复建：node-c 换 UID -> compare 判 replaced",
          status_rebuilt.get("node-c") == "replaced", str(status_rebuilt))
    # node-b 在 B 与 A 之间是同 UID 的污点普通变更，应判 changed 而非 replaced
    status_b = node_c_compare(ids["B 分歧"])
    check("node-b 污点为原实例普通变更 -> compare 判 changed",
          status_b.get("node-b") == "changed", str(status_b))

    # ---------- 汇总 ----------
    total, ok = len(results), sum(1 for c, _, _ in results if c)
    print(f"\n核对 {ok}/{total} 通过")
    if ok != total:
        sys.exit(1)


if __name__ == "__main__":
    main()
