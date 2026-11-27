"""流水线公开面：阶段顺序 build → route → execute → deliver。"""
from .build import build_generation_config, build_gemini_payload
from .deliver import complete_with_retry
from .execute import AttemptResult, outcome_from_status, run_candidates, slot_headers
from .responses_stream import responses_stream_with_retry
from .streaming import stream_with_retry
from .route import (
    DeadlineBelowFloor, RouteSpec, build_candidates, extract_fallback_models,
    extract_target_key, normalize_model, parse_route_spec,
)
__all__ = ["build_generation_config", "build_gemini_payload", "complete_with_retry",
    "AttemptResult", "outcome_from_status", "run_candidates", "slot_headers",
    "responses_stream_with_retry", "DeadlineBelowFloor", "RouteSpec", "build_candidates",
    "extract_fallback_models", "extract_target_key", "normalize_model", "parse_route_spec"]
