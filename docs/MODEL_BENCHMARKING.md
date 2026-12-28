# Model Benchmarking

ZERX runs an internal benchmark suite to build a data-driven model leaderboard. Benchmark results drive routing priority.

---

## Benchmark Categories

| Category | Description | Metric |
|---|---|---|
| General QA | Factual questions with known answers | Exact match / LLM-graded accuracy |
| Reasoning | Multi-step logic problems | LLM-graded correctness |
| Coding | Generate a correct function from a description | Execute tests pass/fail |
| Debugging | Identify and fix a bug in provided code | Execute fixed code, check output |
| Mathematics | Numerical and symbolic problems | Exact answer match |
| Tool Selection | Choose the right tool from a set | Exact tool name match |
| JSON Reliability | Output valid JSON matching a schema | Schema validation pass rate |
| Instruction Following | Follow specific formatting rules | Rule check pass rate |
| Summarization | Summarize a document accurately | LLM-graded recall score |
| Context Retention | Answer a question buried in a long context | Exact answer match |

---

## Benchmark Test Sets

Each category has 20 test prompts. Prompts are deterministic and versioned in `backend/src/benchmark/test_sets/`.

**Scoring:**
- 20 prompts per category × 10 categories = 200 total evaluations per model
- Each prompt scores 0 or 1 (pass/fail)
- Category score = (passed / 20) × 100
- Overall score = mean of all category scores

---

## Measured Metrics

For every benchmark request, record:
- `passed: bool` (correctness)
- `latency_ms` (wall clock from request send to full response)
- `time_to_first_token_ms` (for streaming responses)
- `tokens_per_second` (output_tokens / (latency_ms / 1000))
- `input_tokens`
- `output_tokens`

---

## Benchmark Execution

Benchmarks run:
1. On first provider configuration (baseline)
2. On a weekly schedule (automated, low priority)
3. On admin request (manual trigger from dashboard)
4. Never during peak hours (configurable quiet window)

Benchmark requests consume provider quota. The system uses 1 request per test prompt, so 200 requests per model per full benchmark run. With OpenRouter's 50/day free limit, a full benchmark on one model takes 4 days at free-tier limits, or 1 day with 1,000/day access.

**Strategy:** Run partial benchmarks (5 prompts per category = 50 total) for initial leaderboard, then full benchmarks over time.

---

## Leaderboard

Stored in `backend/src/benchmark/leaderboard.json`:

```json
{
  "last_updated": "2025-01-28T00:00:00Z",
  "models": [
    {
      "model_id": "openrouter::z-ai/glm-5.3:free",
      "display_name": "Z.ai GLM 5.3 (free)",
      "overall_score": null,
      "category_scores": {
        "general_qa": null,
        "reasoning": null,
        "coding": null,
        "debugging": null,
        "mathematics": null,
        "tool_selection": null,
        "json_reliability": null,
        "instruction_following": null,
        "summarization": null,
        "context_retention": null
      },
      "performance": {
        "avg_latency_ms": null,
        "avg_time_to_first_token_ms": null,
        "avg_tokens_per_second": null
      },
      "benchmark_requests_run": 0,
      "last_benchmarked_at": null
    }
  ]
}
```

Scores remain `null` until actual benchmark data is collected. ZERX does not invent scores.

---

## Important Constraints

1. Benchmark results reflect ZERX's specific test set, not general claims about model quality.
2. Results will differ from public leaderboards (MMLU, HumanEval, etc.) due to test set differences.
3. ZERX must never claim to be better than ChatGPT or Claude based on benchmark scores, as those models are not in the free pool and are not benchmarked.
4. Benchmark scores from the OpenRouter API (`artificial_analysis` data) are used as initial estimates until ZERX's own benchmarks run.
