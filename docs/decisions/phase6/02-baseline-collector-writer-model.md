# Decision 2: Session/Writer Model for Baseline Collector

**Status:** ACCEPTED
**Date:** 2026-12-17
**Deciders:** Honoka (architecture review), Erika (audit)
**Related:** PR #TBD, G1 Design Review (t_6403d0af)

## Context

`PRERSBaselineCollector` (`services/autonomy-core/src/autonomy_core/prers_baseline_collector.py`) has **5 concurrent collection methods** all writing to the same JSONL state file and `PRERSValidator` simultaneously:

1. `collect_cron_sample()` — hourly scheduled
2. `collect_dream_cycle_sample()` — triggered by dream cycle
3. `collect_bicameral_sample()` — triggered by bicameral deliberation
4. `collect_stress_sample()` — triggered by stress detector
5. `collect_apparception_sample()` — triggered by apperception layer

All call `_add_sample()` which directly:
- Appends to `self.validator.samples` (not thread-safe)
- Appends to `self.state.samples` (shared list)
- Updates `self.state.stats` (shared dict)
- No synchronization between concurrent callers

Additionally, `_get_current_prers()` returns **hardcoded values** (lines 309-317) instead of reading from the live system.

## Decision

**Adopt Option A:** Collector = single writer; sources submit via **async queue (channel)**; collector serializes.

**Architecture:**
```
Sources (cron, dream, bicameral, stress, apperception)
        │
        ▼
asyncio.Queue[PRERSSample]  ← single ingress channel
        │
        ▼
Collector._writer_task()  ← single consumer task
        │
        ├─▶ validator.add_sample()
        ├─▶ state.samples.append()
        ├─▶ stats update
        └─▶ periodic _save_state()
```

**Changes to `PRERSBaselineCollector`:**
1. Add `self._ingress_queue: asyncio.Queue[PRERSSample] = asyncio.Queue()` in `__init__`
2. Add `self._writer_task: asyncio.Task` — runs `_writer_loop()` that drains queue sequentially
3. Change all `collect_*_sample()` methods to **enqueue** instead of direct `_add_sample()`:
   ```python
   async def collect_cron_sample(self):
       sample = PRERSSample(...)
       await self._ingress_queue.put(sample)
   ```
4. Remove `_add_sample()` direct calls from collection methods
5. Implement `_writer_loop()`:
   ```python
   async def _writer_loop(self):
       while not self._shutdown_event.is_set():
           sample = await self._ingress_queue.get()
           self._add_sample(sample)  # now single-threaded
           self._ingress_queue.task_done()
   ```
6. Start `_writer_task` in `start()`, cancel in `stop()`
7. Replace `_get_current_prers()` with actual system integration (read from identity service, dream cycle state, etc.)

## Consequences

- **Positive:** Eliminates race conditions; preserves current collector architecture; simple async pattern; enables backpressure via queue maxsize.
- **Negative:** Collection becomes async (callers must `await`); slight latency between enqueue and persist (mitigated by fast writer loop).
- **Risk:** Low — standard async producer/consumer pattern.

## Implementation Notes

- Set `queue_maxsize = 1000` in config for backpressure
- `_get_current_prers()` → integrate with `identity` service HTTP API or shared memory
- HTTP `/collect` endpoint already enqueues — align with new pattern
- Ensure `_writer_loop` handles exceptions without crashing collector

## Verification

- Concurrent stress test: spawn 50 parallel `collect_*` calls → no data corruption, all samples persisted
- `grep -n "_add_sample" prers_baseline_collector.py` → only in `_writer_loop`
- All existing tests pass + new concurrency test