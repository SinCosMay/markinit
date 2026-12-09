# Structured inference providers

Markinit sends instructions and research data in separate fields and requests a JSON Schema response without tools. A result enters the in-memory cache after both Pydantic validation and the research caller's domain checks. The cache is scoped to the provider, endpoint, credential, quota project, model, and request options.

| Provider ID | Credential supplied by the application | Inference |
| --- | --- | --- |
| `openai` | OpenAI API key | Chat Completions with strict JSON Schema, `store: false`, and `max_completion_tokens`. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat) |
| `chatgpt` | OAuth access token authorized for ChatGPT plan usage | Public Responses API with `store: false` and `stream: true`. The picker uses displayable models from the account catalog, including compatible models available through Codex. [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) |
| `anthropic` | Claude API key | Messages with `output_config.format` set to JSON Schema. [Claude structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) |
| `gemini` | Gemini Developer API key | Native `generateContent` with `responseJsonSchema`. [Gemini GenerateContent](https://aistudio.google.com/api-reference/generate-content/generate-content) |
| `gemini-adc` | Scoped Google access token and Cloud quota project | Native Gemini with an OAuth bearer and the `x-goog-user-project` header. The credential owner acquires and refreshes the access token. [Gemini OAuth](https://aistudio.google.com/docs/oauth) |
| `openrouter` | OpenRouter API key | Chat Completions with strict JSON Schema and routing that requires the requested parameters. [OpenRouter Structured Outputs](https://openrouter.ai/docs/guides/features/structured-outputs) |
| `compatible` | The configured endpoint's bearer API key | Chat Completions at a trusted HTTPS base URL, with strict JSON Schema and `max_tokens`. The endpoint must implement this request shape and expose `/models` for discovery. |

The application passes the active secret as `ProviderConfig.api_key`, including for the two bearer-token providers. Set `quota_project` for `gemini-adc`. Set `rate_key` to a stable account or connection identifier if a quota should stay in effect across token rotations. Each provider has its own rate scope. The existing OpenAI environment configuration still supports a trusted HTTPS base URL override. ChatGPT, Claude, native Gemini, and OpenRouter have fixed official destinations. The HTTP client disables redirects and environment proxy settings.

`discover_models(config)` returns `id`, `label`, and `reasoning_efforts` in catalog order. It reads up to four pages with a 2 MB limit per page and one request deadline across all pages. Model capabilities and account access vary. Discovery uses capability fields where available and known model IDs for OpenAI and Gemini effort choices. A successful catalog fetch confirms catalog access. Structured inference requires the selected model to support the JSON Schema request. Discovery errors contain a safe message and an HTTP status when one is available.

## Request and usage limits

- Every inference call uses the earlier of its own deadline and the debate deadline. JSON responses have a 128,000-byte limit. ChatGPT event streams have a 512,000-byte limit that includes per-token frames and the terminal response. Strict budgets decline inference on the ChatGPT-plan endpoint because it lacks a supported output token cap. [ChatGPT preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- Provider-reported refusals, truncation, unexpected output blocks, and invalid JSON trigger the caller's fallback. ChatGPT requires a terminal `response.completed` event. The transport pauses ChatGPT-plan calls briefly after a streamed usage-limit error. [ChatGPT errors and recovery](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)
- HTTP 429 and recognized quota errors in event streams end the call and set a process-local cooldown for the provider, endpoint, and credential or supplied rate key. Request metrics count dispatched inference calls. Cache hits have their own counter. The [inference budget controls](INFERENCE_BUDGETS.md) document the pause setting, request limits, and SQLite token reservations.
- Token counts come from provider usage fields, including reported Gemini thoughts and Claude cached inputs. Cost uses OpenRouter's reported generation charge when available or estimates from measured tokens and configured per-million rates. The total is unavailable when a call's cost cannot be determined. [OpenRouter usage accounting](https://openrouter.ai/docs/cookbook/administration/usage-accounting)

Codex-capable account models use the direct Responses transport. The adapters accept only credentials supplied by the application. OAuth registration, sign-in, refresh, and storage belong to the application layer.

## Local settings and restart behavior

Enable the private settings UI with `MARKINIT_LOCAL_SETTINGS=1` on the loopback server. Model assignments, including per-role overrides and reasoning effort, are saved in `selection.json` under `MARKINIT_LOCAL_SETTINGS_DIR` (default `~/.config/markinit`). This file contains model configuration and survives a credential disconnect or server restart.

Keys submitted in the settings UI stay in memory by default. Set `MARKINIT_LOCAL_PERSIST_API_KEYS=1` to opt in to encrypted persistence. Markinit creates `providers.key` with owner-only permissions and uses it to encrypt `providers.enc`. Keep this setting enabled on subsequent starts to reopen the vault. An explicitly configured `MARKINIT_LOCAL_VAULT_KEY` takes precedence and enables the same persistence without generating a local key. The configured value must be a Fernet key. Deleting a local key through the UI removes the stored override. A separately configured environment credential can still supply that connection.

When an existing encrypted profile opens with its configured key, Markinit copies validated model assignments to `selection.json` if that file is absent and continues using the original ciphertext. A missing, invalid, or mismatched key can make the encrypted vault unavailable. The settings API refuses credential writes in this state and model assignments remain independently editable. Restore the original key or restart with the original vault configuration to recover the stored credentials.

The local storage directory must belong to the process user and allow writes only by that owner. Credential files, the generated key, the advisory lock, and model assignments are owner-only. The generated key protects the ciphertext from a copy of `providers.enc` alone. An account or backup with access to both files can decrypt the credentials. An operator-supplied key can be kept separately.

The existing ChatGPT registration and OAuth session remain in `chatgpt.json` and use the same explicit local authorization flow. Google ADC requires `MARKINIT_GOOGLE_ADC=1` and a local **Connect Google credentials** action. When encrypted storage is enabled, Markinit saves the Google connection choice. Google manages its own credentials. [ChatGPT authorization and storage](CHATGPT_AUTH.md)

## Public settings

`MARKINIT_PUBLIC_DEPLOYMENT=1` closes all local management and sign-in routes and leaves the local settings directory untouched. The public inference profile uses explicit `MARKINIT_<PROVIDER>_API_KEY` values and Markinit model settings. Generic SDK environment aliases such as `OPENAI_API_KEY`, `OPENAI_MODEL`, and `OPENAI_BASE_URL` are for private profiles. Use deployment-authorized project keys for public inference. The public settings and health endpoints report connection metadata and never return credential values. ChatGPT-plan and Google ADC connections are private.
