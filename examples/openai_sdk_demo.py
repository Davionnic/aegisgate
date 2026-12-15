"""Drop-in OpenAI Python SDK example targeting AegisGate.

Demonstrates:
1. Standard `AsyncOpenAI` client pointed at `http://localhost:8000/v1` with zero
   application-code changes beyond `base_url` and virtual `api_key`.
2. Policy selection via the `X-Aegis-Policy` request header and inspection of
   AegisGate response telemetry headers (`X-Aegis-*`).
3. Two-tier L1/L2 semantic cache hits on paraphrased prompts.
4. Real-time SSE token streaming with reversible PII vault rehydration.

Prerequisites:
    pip install openai
    # Start AegisGate locally (make dev-backend or docker compose up)
    python examples/openai_sdk_demo.py
"""

from __future__ import annotations

import asyncio
import os
import sys

try:
    from openai import AsyncOpenAI
except ImportError as exc:  # pragma: no cover - optional demo dependency
    raise SystemExit(
        "The official OpenAI SDK is required for this demo. Install it with:\n"
        "  pip install openai"
    ) from exc


BASE_URL = os.getenv("AEGISGATE_BASE_URL", "http://localhost:8000/v1")
API_KEY = os.getenv("AEGISGATE_API_KEY", "ag_live_demo_aegisgate_showcase_key_2026")
POLICY = os.getenv("AEGISGATE_POLICY", "balanced-prod")


def _print_aegis_headers(headers: dict[str, str]) -> None:
    """Display all X-Aegis-* telemetry headers returned by the gateway."""
    aegis_headers = {
        key: value for key, value in headers.items() if key.lower().startswith("x-aegis-")
    }
    if not aegis_headers:
        print("  (no X-Aegis-* headers present)")
        return
    for key, value in sorted(aegis_headers.items()):
        print(f"  {key}: {value}")


async def demo_non_streaming_and_semantic_cache(client: AsyncOpenAI) -> None:
    """Send an initial prompt, then a paraphrase to trigger an L2 semantic cache hit."""
    print("\n=== 1. Non-Streaming Completion + Telemetry Headers ===")
    raw_first = await client.chat.completions.with_raw_response.create(
        model="aegis-balanced",
        messages=[
            {
                "role": "system",
                "content": "You are a concise distributed-systems architect.",
            },
            {
                "role": "user",
                "content": "Explain why circuit breakers prevent cascading failures in AI gateways.",
            },
        ],
        temperature=0.2,
        extra_headers={"X-Aegis-Policy": POLICY},
    )
    first = raw_first.parse()
    print(f"Assistant: {first.choices[0].message.content}\n")
    print("Telemetry headers (first call):")
    _print_aegis_headers(dict(raw_first.headers))

    print("\n=== 2. Paraphrased Prompt (L2 Semantic Cache Lookup) ===")
    raw_second = await client.chat.completions.with_raw_response.create(
        model="aegis-balanced",
        messages=[
            {
                "role": "system",
                "content": "You are a concise distributed-systems architect.",
            },
            {
                "role": "user",
                "content": (
                    "Why do circuit breakers stop cascading outages in production AI gateways?"
                ),
            },
        ],
        temperature=0.2,
        extra_headers={"X-Aegis-Policy": POLICY},
    )
    second = raw_second.parse()
    print(f"Assistant: {second.choices[0].message.content}\n")
    print("Telemetry headers (second call):")
    _print_aegis_headers(dict(raw_second.headers))


async def demo_streaming_with_pii_vault(client: AsyncOpenAI) -> None:
    """Stream tokens over SSE while AegisGate vaults PII outbound and rehydrates inbound."""
    print("\n=== 3. Streaming SSE + Reversible PII Token Vault ===")
    stream = await client.chat.completions.create(
        model="aegis-balanced",
        messages=[
            {
                "role": "user",
                "content": (
                    "Draft a one-sentence confirmation email to ada.lovelace@example.com "
                    "referencing support ticket #4821."
                ),
            }
        ],
        stream=True,
        extra_headers={"X-Aegis-Policy": POLICY},
    )

    sys.stdout.write("Streamed assistant: ")
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            sys.stdout.write(chunk.choices[0].delta.content)
            sys.stdout.flush()
    print("\n")


async def main() -> None:
    """Run all three OpenAI SDK showcase flows against AegisGate."""
    print(f"Connecting AsyncOpenAI -> {BASE_URL} (policy={POLICY})")
    async with AsyncOpenAI(base_url=BASE_URL, api_key=API_KEY) as client:
        await demo_non_streaming_and_semantic_cache(client)
        await demo_streaming_with_pii_vault(client)


if __name__ == "__main__":
    asyncio.run(main())
