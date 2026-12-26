"""The embedding models Shiori knows. The model is the identity, the provider is interchangeable."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Model:
    id: str
    dimensions: int  # length of the full vector
    default_dimensions: int
    max_tokens: int  # input limit
    query_format: str  # documents are embedded as they are

    def query(self, instruction: str, question: str) -> str:
        return self.query_format.format(instruction=instruction, question=question)


MODELS = {
    m.id: m
    for m in [
        # https://huggingface.co/Qwen/Qwen3-Embedding-8B. NanoGPT accepts 32768 tokens, TensorX 40960.
        Model("qwen3-embedding-8b", 4096, 1024, 32768, "Instruct: {instruction}\nQuery:{question}"),
    ]
}


def estimate_tokens(text: str) -> int:
    """Characters divided by four: close enough, and no tokenizer dependency."""
    return (len(text) + 3) // 4
