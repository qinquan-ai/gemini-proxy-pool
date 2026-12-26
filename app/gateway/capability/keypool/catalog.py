"""模型配额目录与账本字段契约（单一真源）。

从 key_manager 拆出：模型表、候选集、废除清单、默认值、持久化字段。
对外符号保持不变，由 keypool barrel 统一导出。
"""

from datetime import timedelta, timezone

CANONICAL_MODELS = {
    # ---------- Lite 梯队：15 RPM / 250K TPM / 500 RPD ----------
    "gemini-3.5-flash-lite": {
        "limit_rpm": 15,
        "limit_rpd": 500,
        "limit_tpd": 10_000_000,
        "tpm": 250_000,
        "tier": "lite",
        "is_core": True,
        "category": "Lite 主力",
    },
    "gemini-3.1-flash-lite": {
        "limit_rpm": 15,
        "limit_rpd": 500,
        "limit_tpd": 10_000_000,
        "tpm": 250_000,
        "tier": "lite",
        "is_core": True,
        "category": "Lite 备用",
    },
    # ---------- 非 Lite 梯队：5 RPM / 250K TPM / 20 RPD ----------
    "gemini-3.8-flash": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": True,
        "category": "旗舰 Flash",
    },
    # 限流页已无条目，但 2026-10-28 实测可调用（返回 503 high demand，说明请求打到了模型，不是 404）。
    # 按能力排 3.8 之后；拥堵由熔断摘除，不靠降序绕开。
    "gemini-3.7-flash": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "Flash 主力（页面未列）",
    },
    "gemini-3.6-flash": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": True,
        "category": "主力 Flash",
    },
    # 限流页已无条目，但 2026-10-28 实测 200 正常返回（1.5s）。仍属非 Lite 梯队，参与默认调度。
    "gemini-3.5-flash": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "Flash 备用（页面未列）",
    },
    # 2026-12-26 快照中限流页已不单列、ListModels 未列，ListQuotaModels 中挂于
    # gemini-3.5-flash-lite 组及独立条目；12-26 Round 2 实测 HTTP 200 可用（3.17s）。
    "gemini-2.5-flash": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 10_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "经典 Flash",
    },
    # 名字带 Lite，但实测配额是 10 RPM / 20 RPD，只有 3.5-lite 的 1/25。
    # 必须按非 Lite 记账，否则第 21 次就撞 429。
    # 2026-12-26 ListModels 未列，Round 2 实测 HTTP 200 可用（1.66s）。
    "gemini-2.5-flash-lite": {
        "limit_rpm": 10,
        "limit_rpd": 20,
        "limit_tpd": 10_000_000,
        "tpm": 250_000,
        "tier": "lite",
        "is_core": False,
        "category": "经典 Lite（按非 Lite 记账）",
    },
    # ---------- 不常用：在支持数组内，但默认不参与自动降级 ----------
    "gemini-3-flash-preview": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "预览通道",
    },
    # 2026-12-26 AI Studio 快照新增可直连文本模型（5 RPM / 250K TPM / 20 RPD，ListModels 支持 generateContent）。
    # 第 1 轮先放 UNCOMMON_MODELS：限流器与面板精确按 5/20 记账，暂不进入默认聊天降级链。
    # Round 2 实测：gemini-helium HTTP 200 可用（6.77s）；gemini-4-hydrogen 30s ReadTimeout（未返回 404/429，待长超时复测）。
    "gemini-helium": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "Helium 文本",
    },
    "gemini-4-hydrogen": {
        "limit_rpm": 5,
        "limit_rpd": 20,
        "limit_tpd": 3_000_000,
        "tpm": 250_000,
        "tier": "flash",
        "is_core": False,
        "category": "Hydrogen 文本",
    },
    "gemma-4-31b-it": {
        "limit_rpm": 30,
        "limit_rpd": 14400,
        "limit_tpd": 20_000_000,
        "tpm": 16_000,
        "tier": "text",
        "is_core": False,
        "category": "开源文本（TPM 仅 16K）",
    },
    "gemma-4-26b-a4b-it": {
        "limit_rpm": 30,
        "limit_rpd": 14400,
        "limit_tpd": 20_000_000,
        "tpm": 16_000,
        "tier": "text",
        "is_core": False,
        "category": "开源文本（TPM 仅 16K）",
    },
    # ---------- Embedding：单独一族，不参与聊天模型降级 ----------
    # 2026-11-27 AI Studio 限流页实测：两个条目各有独立配额，互不共享。
    #   Gemini Embedding 1 (= gemini-embedding-001): 100 RPM / 30K TPM / 1000 RPD
    #   Gemini Embedding 2 (= gemini-embedding-2):   100 RPM / 30K TPM / 1000 RPD
    # 限流页只给 RPM/TPM/RPD，未给 TPD；按 1000 次 × 30K 的上界留 30M 记账，
    # 实际限制由 RPM/RPD 先触发，TPD 不作为瓶颈。
    "gemini-embedding-001": {
        "limit_rpm": 100,
        "limit_rpd": 1000,
        "limit_tpd": 30_000_000,
        "tpm": 30_000,
        "tier": "embedding",
        "is_core": False,
        "category": "嵌入（Embedding 1）",
    },
    "gemini-embedding-2": {
        "limit_rpm": 100,
        "limit_rpd": 1000,
        "limit_tpd": 30_000_000,
        "tpm": 30_000,
        "tier": "embedding",
        "is_core": False,
        "category": "嵌入（Embedding 2）",
    },
}

# 不常用模型：必须是 CANONICAL_MODELS 的子集。
# 作用：显式指定模型名仍可路由，但自动降级链与默认候选集不包含它们。
UNCOMMON_MODELS = (
    "gemini-3-flash-preview",
    "gemini-helium",
    "gemini-4-hydrogen",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
    "gemini-embedding-001",
    "gemini-embedding-2",
)

# 常用模型 = 支持数组去掉不常用部分，保持定义顺序
PRIMARY_MODELS = tuple(m for m in CANONICAL_MODELS if m not in UNCOMMON_MODELS)

# 已废除的模型：状态文件里可能留着历史消耗记录，但不得再出现在候选、面板与额度接口里
DEPRECATED_MODELS = frozenset(
    {
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-2.5-pro",
        "gemini-1.5-flash",
        "gemini-1.5-pro",
        "gemini-3-flash",
        "gemini-3.1-pro-preview",
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-4-argon",
    }
)

DEFAULT_MODEL_RPD = {m: meta["limit_rpd"] for m, meta in CANONICAL_MODELS.items()}
DEFAULT_FALLBACK_RPD = 20
DEFAULT_FALLBACK_TPD = 2_000_000

# Google AI Studio resets free quotas daily at 00:00 Pacific Time (PT)
# PT in daylight saving time is PDT (UTC-7)
PACIFIC_TZ = timezone(timedelta(hours=-7))

PERSISTED_FIELDS = {
    "req_count",
    "success_count",
    "failure_count",
    "rate_limit_count",
    "input_tokens",
    "output_tokens",
    "thought_tokens",
    "total_tokens",
    "cached_tokens",
    "today_input_tokens",
    "today_output_tokens",
    "today_total_tokens",
    "today_req_count",
    "today_success_count",
    "today_failure_count",
    "today_rate_limit_count",
    "today_peak_tpm",
    "cooldown_until",
    "disabled",
    "last_error",
    "last_used_at",
    "model_quotas",
}


