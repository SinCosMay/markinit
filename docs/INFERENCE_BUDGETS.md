# Live inference controls

Set `MARKINIT_DISABLE_LIVE_INFERENCE=1` in the process environment to pause model inference and model discovery. The provider checks the setting before outbound HTTP and before admission to the inference ledger. Apply the pause to every worker and CLI process. Calls already sent can still be metered by the provider.

## Limits

| Environment variable | Default |
| --- | ---: |
| `MARKINIT_INFERENCE_MAX_REQUESTS_PER_RUN` | 20 |
| `MARKINIT_INFERENCE_MAX_INPUT_TOKENS_PER_RUN` | 10,000 |
| `MARKINIT_INFERENCE_MAX_OUTPUT_TOKENS_PER_RUN` | 3,000 |
| `MARKINIT_INFERENCE_MAX_REQUESTS_PER_DAY` | 100 |
| `MARKINIT_INFERENCE_MAX_INPUT_TOKENS_PER_DAY` | 60,000 |
| `MARKINIT_INFERENCE_MAX_OUTPUT_TOKENS_PER_DAY` | 12,000 |

Use integers from zero through one billion. A zero limit prevents requests under that budget. Invalid configuration blocks inference.

Initialize the ledger with `Store(database_path)`. Create one `InferenceBudget.from_env(store.path, run_id=run_id)` per logical run and pass it as `budget=` to every `StructuredProvider` in that run. Give a connectivity probe its own run budget on the same database. Workers and CLI processes must point to the same SQLite file to share daily limits. Model discovery uses a catalog endpoint and shares the pause and process-local provider cooldown.

Each outbound inference requires a committed SQLite reservation of one request, an input estimate based on serialized request bytes plus framing allowance, and the output token cap sent to the provider. Fully metered responses reconcile their reservations to reported token counts. Timeouts, cancellations and incomplete accounting retain the reservation. If partial usage exceeds the reservation, the ledger charges the higher reported count in that dimension and keeps the rest reserved. A reported overrun blocks new requests for the run and its UTC admission day. Requests already dispatched can finish. Reservations survive a process restart and remain on the UTC day of admission.

HTTP 429 and quota failures in a ChatGPT event stream end the exchange immediately. Later requests in that worker observe the provider cooldown, including longer `Retry-After` values. Validated cache hits during normal operation require no reservation.

## Provider usage and billing

Markinit enforces the number of admitted calls and the request estimates it reserves. Provider tokenization, hidden reasoning and billing can differ. A strict budget requires an output cap on the request. The ChatGPT-plan endpoint provides no supported cap, so the strict inference path falls back before sending. Local timeouts and byte limits control transport. Provider-side token ceilings, account credits, quotas, and billing controls depend on provider settings and enforcement.

The compact experiment targets a typical 5,000 combined tokens. A combined
per-run ceiling defaults to 10,000 and may be configured downward with
`MARKINIT_INFERENCE_MAX_TOTAL_TOKENS_PER_RUN`; the daily combined bound defaults
to 60,000 with `MARKINIT_INFERENCE_MAX_TOTAL_TOKENS_PER_DAY`. Input estimates
at request admission are deliberately conservative. Model reports reconcile
admitted estimates and separately record reasoning and provider cache reads
when supplied. These are subsets of output and input, respectively.
