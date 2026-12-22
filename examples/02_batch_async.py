"""Processing many requests at once – without blocking everyone else.

Your key has a limit on parallel requests (usually 4) and on requests per minute.
Instead of firing 500 requests at once (and getting 429), we limit concurrency with
a semaphore and leave the rest to the client's retry logic.
"""
import asyncio
import os
import time

from openai import AsyncOpenAI

MAX_PARALLEL = 4  # = your key's limit (check: curl $LLM_API_BASE/../key/info -H "Authorization: Bearer $LLM_API_KEY")

client = AsyncOpenAI(base_url=os.environ["LLM_API_BASE"], api_key=os.environ["LLM_API_KEY"], max_retries=8, timeout=300)
sem = asyncio.Semaphore(MAX_PARALLEL)


async def classify(text: str) -> str:
    async with sem:
        r = await client.chat.completions.create(
            model="qwen-coder",
            messages=[{"role": "system", "content": "Rate the sentiment of the review. Answer with one word: POSITIVE, NEGATIVE or NEUTRAL."},
                      {"role": "user", "content": text}],
            max_tokens=5, temperature=0,
        )
        return r.choices[0].message.content.strip()


async def main():
    samples = ["Great product, I recommend it to everyone.", "The product is so-so, nothing special.", "Awful, it broke after a week."]
    reviews = [samples[i % 3] for i in range(40)]
    t0 = time.perf_counter()
    labels = await asyncio.gather(*(classify(r) for r in reviews))
    for review, label in list(zip(reviews, labels, strict=True))[:5]:
        print(f"{label:10} {review}")
    print(f"{len(reviews)} requests in {time.perf_counter() - t0:.1f} s")


asyncio.run(main())
