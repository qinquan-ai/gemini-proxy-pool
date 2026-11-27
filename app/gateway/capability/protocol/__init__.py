"""协议转换能力公开面。"""
from .embedding_adapter import (
    EmbeddingInputError, build_batch_payload, embedding_response_to_openai,
    embedding_tag, normalize_embedding_model, normalize_inputs,
)
from .responses_adapter import (
    chat_completion_to_response, response_envelope, responses_to_chat_request, sse_event,
)
from .thought_signatures import thought_signature_store
from .translator import openai_to_gemini, translate_tools
__all__ = ["EmbeddingInputError", "build_batch_payload", "embedding_response_to_openai",
    "embedding_tag", "normalize_embedding_model", "normalize_inputs",
    "chat_completion_to_response", "response_envelope", "responses_to_chat_request", "sse_event",
    "thought_signature_store", "openai_to_gemini", "translate_tools"]
