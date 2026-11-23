"""Mem0 dashboard configuration and its application-owned memory engine."""

from knowledge_assistant.personal_memory.engine import EXTRACTION_SYSTEM, MemoryEngine
from knowledge_assistant.personal_memory.runtime import memory_runtime
from knowledge_assistant.settings import settings


def get_memory_instance() -> MemoryEngine:
    if memory_runtime.engine is None:
        raise RuntimeError("Memory service is not ready")
    return memory_runtime.engine


def get_current_config() -> dict:
    return {
        "version": "v1.1",
        "managed_by": "Knowledge Assistant",
        "llm": {"provider": "openai", "config": {"model": "memory", "reasoning_effort": "low"}},
        "embedder": {
            "provider": "shared-gemma",
            "config": {"model": "EmbeddingGemma 2", "dimensions": 768},
        },
        "vector_store": {
            "provider": "qdrant",
            "config": {"collection_name": settings.memory_collection},
        },
        "custom_instructions": EXTRACTION_SYSTEM,
    }


def update_config(config: dict) -> dict:
    raise ValueError("Memory providers are configured by the application services.")
