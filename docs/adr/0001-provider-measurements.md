# 1. Providers, their agreement, and the threshold

26.12.2026. Settles the open points of build step 1 in the [specification](../spec.md) (sections 7, 8 and 16).

## Measured

One text list of 42 pieces, from one character to 1,500 words, in several languages and code, compared at 1024 dimensions:

| | TensorX | NanoGPT |
|---|---|---|
| Address | `https://api.tensorx.ai/v1/embeddings` | `https://api.nano-gpt.com/api/v1/embeddings` |
| Model name | `qwen/qwen3-embedding-8b` | `qwen/qwen3-embedding-8b` |
| Vector length | 4096 | 4096 |
| Input limit | 40960 tokens (its model list) | 32768 tokens (its model list) |
| One request of 32 to 128 texts | 1 to 3 s | 5 to 26 s |
| Same text twice | identical in one batch shape, 0.9999 in another | down to 0.9937 |

Between the two, the lowest similarity was 0.9938 and the median 0.9966. Qwen3-Embedding-4B and 0.6B, cut to the same length, came out between -0.05 and 0.06.

## Decided

- **The threshold is 0.98, not 0.99.** 0.99 leaves too little room when NanoGPT differs from itself by 0.006. Another model is near 0, so 0.98 loses nothing.
- **The input limit is 32768 tokens,** the smaller of the two, so that a chunk works with both.
- **TensorX comes first** when both keys are set, because it is faster.
- Up to 64 texts per request, 4 requests at once, and two minutes of patience.
