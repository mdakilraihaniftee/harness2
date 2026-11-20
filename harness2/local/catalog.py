"""Pinned catalog of vetted open-weight Qwen checkpoints and their serving contracts.

Every value here was read from the official Hugging Face model card / config.json at the pinned
revision (see docs/local_qwen/01_hardware_and_model_selection.md).  Parser flags are not
guessed: ``qwen3_coder`` matches the ``<tool_call><function=..><parameter=..>`` XML grammar in
the Qwen3-Coder and Qwen3.5/3.6 chat templates, and ``hermes`` matches the JSON ``<tool_call>``
grammar of Qwen3-2507 instruct models.  Changing the model, revision or quantization is a
different experimental condition and changes the model-config fingerprint.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

GIB = 1024**3


@dataclass(frozen=True)
class ModelEntry:
    key: str
    repo: str
    revision: str
    served_name: str
    quantization: str  # "fp8-block128" | "bf16"
    weight_bytes: int  # sum of *.safetensors at the pinned revision
    total_params_b: float
    active_params_b: float | None
    license: str
    num_layers: int
    kv_attention_layers: int  # layers that keep a growing KV cache
    num_kv_heads: int
    head_dim: int
    max_context: int
    tool_parser: str
    reasoning_parser: str | None = None
    thinking_default: bool = False
    extra_vllm_args: tuple[str, ...] = ()
    # Fixed per-sequence state that does not scale with context (Gated DeltaNet layers).
    per_sequence_state_bytes: int = 0
    min_vllm: str = "0.10.0"
    notes: str = ""
    # Recommended sampling (model card); recorded in run provenance.
    sampling: dict = field(default_factory=dict)

    @property
    def weight_gib(self) -> float:
        return self.weight_bytes / GIB

    def kv_bytes_per_token(self, kv_dtype_bytes: int = 2) -> int:
        return 2 * self.kv_attention_layers * self.num_kv_heads * self.head_dim * kv_dtype_bytes

    def to_dict(self) -> dict:
        d = asdict(self)
        d["weight_gib"] = round(self.weight_gib, 2)
        d["kv_bytes_per_token_bf16"] = self.kv_bytes_per_token(2)
        return d


CATALOG: dict[str, ModelEntry] = {
    e.key: e
    for e in (
        ModelEntry(
            key="qwen3-coder-30b-a3b-fp8",
            repo="Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8",
            revision="dcaee4d4dfc5ee71ad501f01f530e5652438fde0",
            served_name="qwen3-coder-30b-a3b-instruct-fp8",
            quantization="fp8-block128",
            weight_bytes=31_175_618_584,
            total_params_b=30.5,
            active_params_b=3.3,
            license="apache-2.0",
            num_layers=48,
            kv_attention_layers=48,
            num_kv_heads=4,
            head_dim=128,
            max_context=262_144,
            tool_parser="qwen3_coder",
            notes="Primary. Non-thinking agentic-coding model; fits one 48 GB GPU.",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repetition_penalty": 1.05},
        ),
        ModelEntry(
            key="qwen3-coder-30b-a3b-bf16",
            repo="Qwen/Qwen3-Coder-30B-A3B-Instruct",
            revision="b2cff646eb4bb1d68355c01b18ae02e7cf42d120",
            served_name="qwen3-coder-30b-a3b-instruct",
            quantization="bf16",
            weight_bytes=61_066_575_656,
            total_params_b=30.5,
            active_params_b=3.3,
            license="apache-2.0",
            num_layers=48,
            kv_attention_layers=48,
            num_kv_heads=4,
            head_dim=128,
            max_context=262_144,
            tool_parser="qwen3_coder",
            notes="Full precision. TP=2 on 48 GB GPUs; single A100-80GB / GH200.",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repetition_penalty": 1.05},
        ),
        ModelEntry(
            key="qwen3.6-35b-a3b-fp8",
            repo="Qwen/Qwen3.6-35B-A3B-FP8",
            revision="c653bba46dfa06e9658dcc0b0dc87fe4685f14a2",
            served_name="qwen3.6-35b-a3b-fp8",
            quantization="fp8-block128",
            weight_bytes=37_463_662_160,
            total_params_b=35.0,
            active_params_b=3.0,
            license="apache-2.0",
            num_layers=40,
            kv_attention_layers=10,
            num_kv_heads=2,
            head_dim=256,
            max_context=262_144,
            tool_parser="qwen3_coder",
            reasoning_parser="qwen3",
            thinking_default=True,
            extra_vllm_args=("--language-model-only",),
            per_sequence_state_bytes=64 * 1024**2,
            min_vllm="0.19.0",
            notes="Higher-quality alternative (hybrid DeltaNet MoE, thinking by default). "
            "Tight on one 48 GB GPU; TP=2 recommended. Separate experimental condition.",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5},
        ),
        ModelEntry(
            key="qwen3.5-35b-a3b-fp8",
            repo="Qwen/Qwen3.5-35B-A3B-FP8",
            revision="9d1823d2dee688a6b25e77009dc727688c44936e",
            served_name="qwen3.5-35b-a3b-fp8",
            quantization="fp8-block128",
            weight_bytes=37_463_724_680,
            total_params_b=35.0,
            active_params_b=3.0,
            license="apache-2.0",
            num_layers=40,
            kv_attention_layers=10,
            num_kv_heads=2,
            head_dim=256,
            max_context=262_144,
            tool_parser="qwen3_coder",
            reasoning_parser="qwen3",
            thinking_default=True,
            extra_vllm_args=("--language-model-only",),
            per_sequence_state_bytes=64 * 1024**2,
            min_vllm="0.17.0",
            notes="Superseded by Qwen3.6-35B-A3B (same architecture).",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5},
        ),
        ModelEntry(
            key="qwen2.5-coder-7b-instruct",
            repo="Qwen/Qwen2.5-Coder-7B-Instruct",
            revision="c03e6d358207e414f1eca0bb1891e29f1db0e242",
            served_name="qwen2.5-coder-7b-instruct",
            quantization="bf16",
            weight_bytes=15_231_271_864,
            total_params_b=7.6,
            active_params_b=None,
            license="apache-2.0",
            num_layers=28,
            kv_attention_layers=28,
            num_kv_heads=4,
            head_dim=128,
            max_context=32_768,
            tool_parser="hermes",
            notes="Small/fast 7B coder profile (user-requested). Dense BF16, ~15 GB: fits one "
            "48 GB GPU with large KV headroom or shares a GPU. 32K native context. Separate "
            "experimental condition; expected weaker multi-step tool use than 30B-A3B.",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repetition_penalty": 1.05},
        ),
        ModelEntry(
            key="qwen3-8b",
            repo="Qwen/Qwen3-8B",
            revision="b968826d9c46dd6066d109eabc6255188de91218",
            served_name="qwen3-8b",
            quantization="bf16",
            weight_bytes=16_381_516_776,
            total_params_b=8.2,
            active_params_b=None,
            license="apache-2.0",
            num_layers=36,
            kv_attention_layers=36,
            num_kv_heads=8,
            head_dim=128,
            max_context=40_960,
            tool_parser="hermes",
            reasoning_parser="qwen3",
            thinking_default=True,
            notes="Small hybrid-thinking alternative to the 7B coder (32K native context).",
            sampling={"temperature": 0.6, "top_p": 0.95, "top_k": 20},
        ),
        ModelEntry(
            key="qwen3-4b-instruct-2507",
            repo="Qwen/Qwen3-4B-Instruct-2507",
            revision="cdbee75f17c01a7cc42f958dc650907174af0554",
            served_name="qwen3-4b-instruct-2507",
            quantization="bf16",
            weight_bytes=8_044_982_000,
            total_params_b=4.0,
            active_params_b=None,
            license="apache-2.0",
            num_layers=36,
            kv_attention_layers=36,
            num_kv_heads=8,
            head_dim=128,
            max_context=262_144,
            tool_parser="hermes",
            notes="Debug/plumbing only. Never used for research conditions.",
            sampling={"temperature": 0.7, "top_p": 0.8, "top_k": 20},
        ),
    )
}

PRIMARY_MODEL = "qwen3-coder-30b-a3b-fp8"


def get(key: str) -> ModelEntry:
    try:
        return CATALOG[key]
    except KeyError:
        raise KeyError(f"unknown local model {key!r}; known: {', '.join(CATALOG)}") from None


def by_served_name(name: str) -> ModelEntry | None:
    return next((e for e in CATALOG.values() if e.served_name == name), None)


# --------------------------------------------------------------------------------------------
# Memory model.  Deliberately conservative: vLLM's --gpu-memory-utilization is the fraction of
# TOTAL device memory this instance may claim; it is not "use whatever is free".  We therefore
# derive it from an explicit peak estimate and refuse when the estimate does not fit.
# --------------------------------------------------------------------------------------------

CUDA_CONTEXT_GIB = 0.6  # CUDA/NCCL context per process
ACTIVATION_GIB = 1.5  # profile-run activations + sampler buffers for <= 8k prefill chunks
CUDA_GRAPH_GIB = 1.0  # captured graphs (0 with --enforce-eager)


@dataclass(frozen=True)
class MemoryEstimate:
    weights_gib_per_gpu: float
    kv_gib_per_gpu: float
    overhead_gib_per_gpu: float
    safety_gib_per_gpu: float
    total_gib_per_gpu: float
    kv_tokens: int
    tp: int
    pp: int

    def to_dict(self) -> dict:
        return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def estimate(
    entry: ModelEntry,
    *,
    max_model_len: int,
    max_num_seqs: int,
    tp: int = 1,
    pp: int = 1,
    kv_cache_dtype: str = "auto",
    kv_tokens: int | None = None,
    safety_gib: float = 1.5,
    enforce_eager: bool = False,
) -> MemoryEstimate:
    """Per-GPU peak estimate.  ``kv_tokens`` defaults to one full-length sequence plus a
    quarter-length budget for every additional concurrent sequence (agent sessions rarely all
    sit at max length; vLLM pre-empts rather than OOMs when KV runs out)."""
    if max_model_len > entry.max_context:
        raise ValueError(f"max_model_len {max_model_len} exceeds {entry.key} limit {entry.max_context}")
    shards = tp * pp
    kv_bytes = 1 if kv_cache_dtype.startswith("fp8") else 2
    if kv_tokens is None:
        kv_tokens = max_model_len + max(0, max_num_seqs - 1) * (max_model_len // 4)
    kv = kv_tokens * entry.kv_bytes_per_token(kv_bytes) + max_num_seqs * entry.per_sequence_state_bytes
    weights = entry.weight_bytes / GIB / shards * 1.02  # +2 % unsharded embeddings/norms
    overhead = CUDA_CONTEXT_GIB + ACTIVATION_GIB + (0 if enforce_eager else CUDA_GRAPH_GIB)
    if shards > 1:
        overhead += 0.5  # NCCL buffers
    kv_gib = kv / GIB / shards
    total = weights + kv_gib + overhead + safety_gib
    return MemoryEstimate(weights, kv_gib, overhead, safety_gib, total, kv_tokens, tp, pp)


__all__ = ["CATALOG", "PRIMARY_MODEL", "ModelEntry", "MemoryEstimate", "estimate", "get"]
