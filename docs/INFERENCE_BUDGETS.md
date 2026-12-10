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

## Free-only public judging

The Vercel entry point requires an operator-confirmed Free project for live
inference. A catalog listing or a successful key check does not establish the
account's billing tier. Before activating a project, confirm the provider
dashboard shows Free with billing disabled. Record the active model quotas
from that dashboard. Keep production credentials in Vercel server Secrets.

`MARKINIT_FREE_INFERENCE_PROJECTS` is a server-side JSON setting keyed by
`groq` or `gemini`. Each entry has an `account` identifier, the lowercase
`key_sha256` of the verified credential, `account_limits` in
`[RPM, TPM, RPD]` order, and a `model_limits` mapping from official model IDs
to the same quota tuple. Use the provider organization or project identity
consistently. Replacing a key requires verifying the Free project and
updating the fingerprint. Register only models that the account is approved
to call on its Free plan.

Allowed candidates are Groq GPT-OSS 120B and 20B, and Gemini 3.1 Flash-Lite,
3.5 Flash-Lite and 3.8 Flash. A missing model or an unverified account stays
disabled. The ledger checks per-model and aggregate project capacity in one
transaction. It conservatively counts reserved input and output until tokens
are reported. Provider cooldowns persist by model; aggregate quota still
applies as the panel moves to the next approved provider. The compact panel
can spend at most one additional outbound attempt on failover. The public
service retains per-run ceilings, a shared daily cap and abuse controls.
Vercel's public narration endpoint serves existing cached audio in this mode.

Use `scripts/benchmark_free_inference.py` to compare strict response validation,
distinct openings, directed rebuttals, judgment, latency and metering on
identical synthetic inputs. Its `--catalog` option only reads availability.
Groq's response headers report RPD and TPM. The account dashboard also shows
RPM. Gemini lacks the same response quota headers and its per-model values
should come from Google AI Studio. [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)

## Confirmed Gemini project on Vercel

AI Studio showed 15 RPM, 250,000 TPM and 500 RPD for 3.1 Flash-Lite, and
15 RPM, 250,000 TPM and 500 RPD for 3.5 Flash-Lite, and 5 RPM, 250,000 TPM and 20 RPD for 3.8 Flash. The screenshots establish
model quotas. The combined account limits configured in Markinit are
application ceilings. Gemini still enforces any additional provider limits.
Live models also need to appear in the existing key's text generation catalog.

With `MARKINIT_GEMINI_FREE_CONFIRMED=1`, the build uses the existing Vercel
Gemini secret to list models. It writes the intersection of available text
models and `MARKINIT_GEMINI_FREE_QUOTAS` into a server-only artifact pinned to
that key. Remove the confirmation before rotating to an unverified project.
Authorized manual deployments can request one small structured probe per
eligible model with `verify_gemini=true` and can target one model with
`verify_gemini_model`. Regular builds list models without invoking inference.
They only admit previously verified models listed in the production
`MARKINIT_GEMINI_FREE_READY_MODELS` setting. The Build log contains model identifiers and probe
status, never credentials or returned text.
