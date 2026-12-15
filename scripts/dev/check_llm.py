"""One tiny call to confirm the model key works and report token usage. Costs a fraction of a cent."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "bench"))
from common import LLM, answer_prompt, parse_answer

async def main():
    llm = LLM(concurrency=1)
    text, usage, secs = await llm.chat(answer_prompt(
        "Which company did the article say Flexport's founder returned to lead?",
        "[TechCrunch | 2023-09-14 | Flexport] Ryan Petersen returned as CEO of Flexport, replacing Dave Clark."))
    print(f"model={llm.model} answer={parse_answer(text)!r} in={usage.tokens_in} out={usage.tokens_out} "
          f"cost=${usage.cost:.6f} {secs:.2f}s")
    await llm.aclose()
asyncio.run(main())
