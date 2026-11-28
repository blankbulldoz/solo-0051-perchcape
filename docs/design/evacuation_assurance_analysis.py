"""尾部回暖前安全撤离结论的保证强度分析（离线蒙特卡洛）。

用法：
    python3 -I docs/design/evacuation_assurance_analysis.py

本脚本不读取外部数据目录；分布参数在脚本内显式声明，仅用于设计评审中的
量级比较，不作为生产校准。随机恢复时间用对数正态分布建模：
    ln(T) ~ N(ln(标称暖机), sigma^2)
相关延迟通过共享潜在因子混合实现（同一启动环境的替身共享 Z）。
"""
import json
import math
import random

N = 40_000
SEED = 20261128
SIGMA = 0.40  # 边际分布形状参数，对应恢复耗时不稳定


def lognormal(rng, median, sigma=SIGMA):
    return median * math.exp(rng.gauss(0.0, sigma))


def quantile(samples, q):
    data = sorted(samples)
    idx = min(len(data) - 1, max(0, math.ceil(q * len(data)) - 1))
    return data[idx]


def group_a(rng):
    """河口池骨架：两波（gull-ink -> gull-sand），替身独立恢复。

    W1 移动 beacon-0（标称回暖 4）与 sounder-0（标称 2）；
    W2 移动 beacon-1。beacon-min 要求 3 副本中至少 2 就绪，
    core-floor 要求 6 个核心托管 Pod 至少 4 就绪。
    """
    breach_at_3 = 0          # t=3 开工（A1 提前方案）时 beacon-min 被击穿次数
    breach_core_at_3 = 0
    recover_beacon0 = []     # beacon-0 实际就绪时刻
    recover_sounder0 = []
    finish = []              # W2 之后全部回暖的尾部时刻
    for _ in range(N):
        b0 = lognormal(rng, 4.0)
        s0 = lognormal(rng, 2.0)
        b1 = lognormal(rng, 4.0)
        recover_beacon0.append(b0)
        recover_sounder0.append(s0)
        # t=3 开工 W2：beacon-0 未回暖则仅剩 beacon-2 一个就绪 beacon
        if b0 > 3.0:
            breach_at_3 += 1
        # core-floor：t=3 时就绪核心 = 6 - 2（W1 迁出）+ sounder0 已回暖
        ready_core = 4 + (1 if s0 <= 3.0 else 0)
        if ready_core < 4:
            breach_core_at_3 += 1
        # W2 在 t=3 提交后，尾部 = max(已在回暖的 b0, 3 + b1 恢复耗时)
        finish.append(max(b0, 3.0 + b1, s0))
    return dict(
        samples=N,
        breach_beacon_min_at_t3=breach_at_3 / N,
        breach_core_floor_at_t3=breach_core_at_3 / N,
        beacon0_p50=quantile(recover_beacon0, 0.50),
        beacon0_p95=quantile(recover_beacon0, 0.95),
        beacon0_p99=quantile(recover_beacon0, 0.99),
        sounder0_p95=quantile(recover_sounder0, 0.95),
        tail_p95=quantile(finish, 0.95),
    )


def group_b(rng, correlated):
    """两波两替身案例：marsh 工作负载 desired=4，min_available=50%（阈值 2）。

    W1 迁出 marsh-0/marsh-1（两替身），W2 计划迁出 marsh-2。
    开工 W2 前至少一个替身回暖，预算才不被击穿。
    correlated=False：两个替身独立恢复（独立启动环境）。
    correlated=True ：两个替身共享启动环境，共享潜在因子，一起迟到。
    """
    first_ready = []         # 首个替身回暖时刻（W2 最早可安全开工点）
    second_ready = []
    both_late = 0
    for _ in range(N):
        if correlated:
            # 共享环境：公共因子 + 小的个体噪声，边际分布仍与独立场景同量级
            z = rng.gauss(0.0, SIGMA * 0.8)
            t0 = 4.0 * math.exp(z + rng.gauss(0.0, SIGMA * 0.2))
            t1 = 4.0 * math.exp(z + rng.gauss(0.0, SIGMA * 0.2))
        else:
            t0 = lognormal(rng, 4.0)
            t1 = lognormal(rng, 4.0)
        first = min(t0, t1)
        second = max(t0, t1)
        first_ready.append(first)
        second_ready.append(second)
        if t0 > 4.0 and t1 > 4.0:
            both_late += 1
    # L3 观察式：独立场景要先等到 first；相关场景两个信号几乎同时到
    return dict(
        correlated=correlated,
        samples=N,
        both_late_vs_nominal=both_late / N,
        first_ready_p50=quantile(first_ready, 0.50),
        first_ready_p95=quantile(first_ready, 0.95),
        first_ready_p99=quantile(first_ready, 0.99),
        second_ready_p50=quantile(second_ready, 0.50),
        second_ready_p95=quantile(second_ready, 0.95),
        gap_p50=quantile([b - a for a, b in zip(first_ready, second_ready)], 0.50),
        gap_p95=quantile([b - a for a, b in zip(first_ready, second_ready)], 0.95),
    )


def hard_bound_commit(median, sigma, slack_quantile):
    """L1 硬界：要在 1-eps 概率下不晚于 t，所需等待 t = 标称 * exp(sigma*z)。"""
    # 标准正态分位数（避免第三方依赖，只放评审用到的两个）
    z = {0.95: 1.6449, 0.99: 2.3263}[slack_quantile]
    return median * math.exp(sigma * z)


def main():
    rng = random.Random(SEED)
    report = dict(
        assumptions=dict(n=N, seed=SEED, sigma=SIGMA,
                         distribution="lognormal recovery around nominal workload warmup"),
        group_a=group_a(rng),
        group_b_independent=group_b(rng, correlated=False),
        group_b_correlated=group_b(rng, correlated=True),
        hard_bounds=dict(
            beacon_warmup_4_bound_p95=hard_bound_commit(4.0, SIGMA, 0.95),
            beacon_warmup_4_bound_p99=hard_bound_commit(4.0, SIGMA, 0.99),
            sounder_warmup_2_bound_p95=hard_bound_commit(2.0, SIGMA, 0.95),
        ),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
