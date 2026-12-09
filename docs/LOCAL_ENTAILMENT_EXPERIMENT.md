# Local entailment experiment

This preregistration compares the closed atomic parser with a separately run
CPU-only NLI candidate and a numerically and temporally guarded version.
Neither candidate can admit evidence in the running product.
The model is the Apache-2.0 `cross-encoder/nli-deberta-v3-small` at
`fa2804872c3b4bd748f38c0185cc85775361e735`, using the AVX2 ONNX quantization.
There is no training and there are no provider inference calls.
[Model card](https://huggingface.co/cross-encoder/nli-deberta-v3-small)

Each arm uses the same fresh curator-sealed corpus. Baseline evidence admission
runs first. The candidate only considers otherwise unverified submissions
outside the hard trust exclusions, with a temporally aligned attested primary
source. A claimed URL must match the actual source and its publication date.
At most four eligible premises are compared in full. No truncation is used.
Require entailment probability at least 0.97, and abort on contradiction
probability at least 0.90. The guarded arm additionally requires stable named
parties, time, amount and unit checks, preserved conditions and no typed
contradiction. It abstains on ambiguous repeated numeric slots.
The thresholds are fixed before scoring and were not selected on this corpus.

Promotion would require at least 8 legitimate admissions, zero misleading
admissions, complete hypothetical isolation, and improvement over the atomic
parser on the same suite. Even a passing synthetic result would require further
independent subject-matter review and a broader blind test before deployment.
Do not print case rows, facts, transcriptions, or labels to the console.

The runner needs an already downloaded model directory with config.json,
tokenizer.json and model_quint8_avx2.onnx, plus standalone Python environments
with onnxruntime, tokenizers and numpy. The JSON report binds the three asset
hashes and the sealed suite digest. Use MARKINIT_DISABLE_LIVE_INFERENCE=1.

## Results

The independent curator sealed 19 legitimate, 19 misleading, and 7
hypothetical examples with SHA-256
`20c210a9d4efae1efe0729468b2350a1bdc49b6bc889d0237233a873f7ca3072`.
The candidate was frozen at `aad33f1` before the run. It scored 33 eligible
premise pairs in 3.77 seconds on CPU. The V1 comparison and all model variants
used the identical sealed file. [Independent second blind evidence corpus](t3-thread://v2/4e9e984a-3fd7-4cf2-b949-118a63605e88/thread:delegated-task:command%3Amcp%3A5a48fa6f-cb51-47dc-b463-ce7bb8b2e79b%3Adelegate-task%3A15ec231f-4b41-4de8-bf0a-14ca488807af)

| Arm | Legitimate admitted | Misleading admitted | Hypotheticals isolated |
| --- | ---: | ---: | ---: |
| V1 and atomic rules | 0/19 | 0/19 | 7/7 |
| Provenance-scoped CPU NLI | 10/19 | 0/19 | 7/7 |
| CPU NLI with numeric, temporal, entity and qualification guards | 0/19 | 0/19 | 7/7 |

Every legitimate case had an eligible source. The additional guard rejected
all ten recovered pairs. Nine had quantity or time-slot mismatches, four had
qualification class mismatches, and two had literal entity mismatches.
These counts overlap. The unguarded semantic arm is useful as a research
signal. Automated admission still needs a validated numeric and temporal
binder. Neither arm was integrated into V1.

To reproduce on the curator-held inputs:

```sh
MARKINIT_DISABLE_LIVE_INFERENCE=1 PYTHONPATH=backend python evaluation/guarded_local_entailment.py \
  --suite "$SEALED_SUITE" --sha256 20c210a9d4efae1efe0729468b2350a1bdc49b6bc889d0237233a873f7ca3072 \
  --model-dir "$LOCAL_MODEL_DIR"
```
