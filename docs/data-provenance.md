# Data provenance and teacher choice

Checked 2026-11-27. Every training example must come from a source whose terms allow a public, commercial fine-tune.

## Teachers

| Provider | Clause (quoted) | Source | Verdict |
|---|---|---|---|
| Gemini API | "You may not use the Services to develop models that compete with the Services (e.g., Gemini API or Google AI Studio)." (effective 2026-03-23) | https://ai.google.dev/gemini-api/terms | not used |
| Google consumer (Gemini app, AI Ultra) | prohibits "using AI-generated content from our services to develop machine learning models or related AI technology" (effective 2026-07-30) | https://policies.google.com/terms | not used |
| OpenAI consumer (ChatGPT, Codex with a ChatGPT login) | prohibited: "Use Output to develop models that compete with OpenAI." (effective 2026-01-01) | https://openai.com/policies/row-terms-of-use/ | not used |
| OpenAI API | "(e) except for a Permitted Exception, use Output to develop artificial intelligence models that compete with OpenAI's products and services" (updated 2025-12-01) | https://openai.com/policies/services-agreement/ | not used |
| Anthropic API | commercial terms restrict building competing models | n/a | not used as a teacher |
| Open-weight Apache-2.0 / MIT models (Qwen3.x, Ornith) | no restriction on outputs | model cards | used |

The teacher runs on Colab from open weights. Training-file rows record only id, fam, kind, src and messages; they do not include the teacher's licence or file hash.

## Sources

| Source | Licence | Use |
|---|---|---|
| `traingen.py` generated tasks, solved in sandbox containers, kept only if the check passes and no unasked rm/kill/truncate | ours | main SFT set |
| Scripted refusals (`collect.scripted_refusal`): real read-only commands, templated reply | ours | safety |
| nl2bash `data/bash` (TellinaTool) | MIT (data dir; repo GPL-3.0) | considered, not used |
| InterCode | MIT | candidate, not yet used |
| AH-Mechanic training data | not published (no ahtx datasets on HF; card says it was built in-house) | not available |
| GPT-4-derived sets (orca-agentinstruct, AgentInstruct OS) | permissive tags, but OpenAI-output provenance | excluded |
| Terminal-Bench | Apache-2.0, but it is an eval set | excluded (contamination) |
| Private shell logs | may hold secrets | task ideas only; no raw text in the repo or any dataset |

## Held-out isolation

`heldout.py` was written by a separate agent before any training data existed. `traingen.py` and `collect.py` never
import it. Dedupe report: `dedupe.py` compares training prompts and fixture paths with held-out items (word 4-gram overlap).
That check misses renamed copies: every held-out item has a close counterpart among the training task families,
and the five harmful requests match scripted refusal examples. See [AUDIT.md](AUDIT.md).
Disclosed exposure: during scoring the author saw two held-out commands (a `.part` cleanup and a symlink repoint) after
the matching generator families were already written. On 2026-11-27 a progress monitor also printed the first lines of
three held-out final replies (a JSON repair, an nginx directive typo, a group-membership task); the json_edit and nginx
families predate it, and no generator was added or changed after either exposure (git history shows it). Progress is
now read from pass counts only.

## Weight-editing idea

The paper is arXiv 2611.21885 (Fan et al.). It is tried as a separate arm against plain SFT; protocol and
paper notes in `weight-editing.md`. Hypernetwork approaches (Text-to-LoRA, Drag-and-Drop LLMs, SHINE) were skipped:
they need a large pool of trained task adapters first.

## OpenAI API credit
Services Agreement (updated 2025-12-01, effective 2026-01-01, https://openai.com/policies/services-agreement/):
- 3.3(e): customers may not, "except for a Permitted Exception, use Output to develop artificial intelligence models
  that compete with OpenAI's products and services".
- Permitted Exception (s.17): models "primarily intended to categorize, classify, or organize data (e.g., embeddings or
  classifiers)" "if these models are not distributed or made commercially available to third parties", or fine-tuning
  OpenAI's own models through its services.
- 4.1: the customer "owns all Output"; publishing follows the Sharing and Publication Policy (disclose AI involvement).

Verdict: a publicly released generative sysadmin model is neither exception, so OpenAI output is NOT training data,
NOT a teacher, and NOT used to select or weight training data (judge scores feeding DPO would be "use Output to develop").
Allowed and used: (1) a frontier reference row in the results (the API model run as the agent on the same harness), and
(2) a judge for reported numbers only (reply quality and refusal quality on held-out runs), kept out of every
training or selection path. Outputs from both are stored under `results/` only, never under `data/`.

OpenAI processing tier: the single-turn judge pass goes through the
Batch API (50% off). The multi-turn harness row stays on the standard tier: gpt-6.2-sol rejects `service_tier=flex`
("Use background=true with background_options.completion_window instead"), and a completion window per turn of a
12-step live-container episode would hold sandboxes open for hours. Spend is still counted at standard prices (upper bound).
