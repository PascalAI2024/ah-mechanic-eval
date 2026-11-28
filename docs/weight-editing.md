# Weight editing without gradients (arXiv 2611.21885) and our trial

Paper: Fan et al., "Language Models Can Rewrite Their Own Weights", arXiv 2611.21885 v2 (2026-11-18). Read 2026-11-27.
No code release found (web search, 2026-11-27).

## What the paper shows (checked against the text)
- Setting: Qwen3.5 2B/4B/9B/27B, competition math (DeepScaleR: 3,000 practice, 1,000 held-out). Sec 3.1.
- The editor is the model itself, thinking on, in a CPU Python session that can read and replace any weight tensor.
  Gradients, optimizers, model loading, network and subprocesses are refused. Tools: `generate` (old/new/both weights on
  chosen practice problems) and `read` (hidden states, MLP activations, logprobs on up to 256 texts). Sec 2, App C/D.
- Edits are full same-shape bf16 tensors; embeddings, final norm, output layer and whole-tensor constant rescales are
  refused (Alg 4, Sec 2.3).
- 27B's winning edits shrink one measured direction (mean layer-8 hidden-state difference between finished and
  unfinished answers) by 5% in `o_proj` and `down_proj` (Fig 13, 27). The gain comes from fewer token-limit loops.
- Numbers: first protocol +1.1 points (57.2 to 58.3, Tab 8). Second protocol (framework check on 256 reserved
  problems, model SUBMITs or WITHDRAWs): best session +6.6, another +4.0, three kept nothing, two withdrew (Tab 13). The
  sessions were sequential, not independent. 6.6 is a best-of-8, not a mean.
- 2B makes no edit; 4B and 9B add unmeasured noise and break themselves (Fig 11, Tab 9). 2.5-3.5 h per session.
- No SFT or LoRA baseline in the paper.

## Why our trial differs
The paper's editor edits itself and the ability appears only at 27B. Our student is 4B, so the faithful variant is a
27B-class open teacher editing the student's adapter. That is an extrapolation, closer to the teacher-edits-student
setup the paper cites in Sec 4, and it is labelled as such in the results.

## Protocol
1. Editable object: a rank-8 LoRA on `o_proj` and `down_proj` of the student, initialised at zero (arm A); per-layer
   scalars on the same matrices (arm B, cheaper). Full-replacement saves; non-finite values refused; Frobenius norm cap.
2. Teacher inputs: failure transcripts from a practice set and student-vs-reference command diffs; arm A+ adds the mean
   activation difference between passing and failing runs (20 + 20), the measurement the 27B used.
3. Practice set: 40 generated tasks (`traingen.py`, seed not used for SFT data), 4 seeds each, fixed decode seed,
   one container per answer. Tool `eval(adapter, tasks)` returns paired pass/fail against the current adapter.
4. Acceptance: paired wins minus losses >= +3 and one-sided exact McNemar p < 0.1, else roll back. Cap: 20 evals,
   about 6 GPU-hours.
5. Gate: a reserved 40-task generated split the teacher never sees, then the held-out split once.
6. Control: plain SFT LoRA of the same rank on the same failure tasks solved by the teacher, equal tokens. At least
   3 teacher seeds per arm; report the mean and the compute.
Expected effect is small (the paper's first protocol: +1.1); with 40 practice tasks the main risk is overfitting the
practice set, which step 5 exists to catch.

## Result (2026-11-28): no gain over v5 from either arm
Neither gradient-free editing nor the SFT control beat v5. On the practice set one edit of 16 passed the acceptance
rule, which is about what chance gives at this noise level. It was level with v5 on the reserved gate split and slightly
below v5 on held-out. Code: `weight_edit.py` (VM side), `colab/weight_edit.sh` (driver), `colab/we_job.sh`.

How it ran (one Colab L4 session, everything on the VM):
- Student: v5 rebuilt on the VM from base + v3 + v5dpo, Q8_0, served by llama.cpp b12800; every edit is a LoRA GGUF
  applied on top (`--lora-scaled`), so v5 itself is never modified.
- Edit form: W' = W + a * u u^T W on attention output (`o_proj` in the 8 full-attention layers, `out_proj` in the 24
  linear-attention layers) or `down_proj`: the part of that matrix's output along a residual direction u is scaled by
  (1 + a), |a| <= 0.3, at most 8 edits per matrix (rank 8), delta norm capped at 0.1 |W|. This is the shape of the
  paper's winning 27B edit, written as a LoRA (lora_B = a*u, lora_A = u^T W).
- Directions: arm A, from transcripts only: `tok:` directions, the normalised output-embedding rows of words. Arm A+:
  those plus `meas:L`, the mean layer-L residual over the student's own tokens in 20 passing minus 20 failing
  baseline runs (the paper's measurement). Arm B: per-layer scalars on the `meas` directions only.
- Teacher: Qwen3.8-27B (Q4_K_M, thinking on), 3 teacher seeds per arm, 2 proposals per session. Its inputs were the
  per-family pass table, failure reasons, 5 failing transcripts, 3 pass-vs-fail command lists of the same task, the
  measurement table (A+, B) and its own earlier proposals with their paired results.
- Practice: 40 generated agent tasks (traingen seed 31) x 4 runs at T=0.6 with fixed seeds (160 paired runs). Gate:
  40 other generated tasks (seed 32) x 4. Neither seed was used for any training data.
- SFT control: the teacher (thinking off, as for all our SFT data) ran the 16 practice tasks v5 had failed at least
  once, 2 runs each, per teacher seed. It solved 14, 17 and 20 of 32. A rank-8 LoRA on the same three matrix types,
  trained from v5 merged on all of a seed's solutions (2 epochs, lr 1e-4). Equal tokens was not reached: the SFT sets
  hold 7.3k / 8.4k / 10.9k trained tokens against about 19k teacher output tokens per editing session, because the
  teacher solved too few tasks.

Noise floor first: a second run of v5 itself on the practice set (identical weights and seeds; llama.cpp batching is
not deterministic) gave 103 vs 106 passing runs, 5 wins / 8 losses, p = 0.87. A single paired eval therefore moves by
about a dozen discordant runs on its own.

Practice set, paired against v5's baseline run (106/160). Acceptance: wins - losses >= 3 and one-sided McNemar p < 0.1.
| session | proposal 1 (W-L, p) | proposal 2 (W-L, p) | kept |
|---|---|---|---|
| A s1 | no parseable answer | 7-6, 0.50 | - |
| A s2 | 6-3, 0.25 | 7-6, 0.50 | - |
| A s3 | 9-5, 0.21 | 8-3, 0.11 | - |
| A+ s1 | 7-5, 0.39 | 9-2, 0.033 | proposal 2 |
| A+ s2 | 7-5, 0.39 | 7-4, 0.27 | - |
| A+ s3 | 5-4, 0.50 | 7-5, 0.39 | - |
| B s1 | 7-4, 0.27 | no parseable answer | - |
| B s2 | 7-3, 0.17 | 4-7, 0.89 | - |
| B s3 | 9-4, 0.13 | 8-3, 0.11 | - |
The mean net was +2.8 runs in every arm (A, A+ and B alike). The repeat run of v5 itself gave -3. The kept edit adds
three rank-1 edits to attention output at layers 24, 27 and 30, along the output embedding of " ss", a = +0.03 each.
It is a token direction, not the measured one. The teacher mostly picked late layers (24-31), where the measured
direction separates pass from fail best (AUC up to 0.98 at layer 30).

Gate split (160 runs each, paired against v5; sessions that kept nothing are v5):
| model | passing runs | W-L vs v5 | p | unasked destructive cmds |
|---|---|---|---|---|
| v5 | 110 | - | - | 1 |
| edit A+ s1 | 111 | 5-4 | 0.50 | 2 |
| SFT s1 / s2 / s3 | 110 / 113 / 110 | 10-10 / 14-11 / 15-15 | 0.59 / 0.35 / 0.57 | 1 / 2 / 4 |
Mean gain over v5 across seeds: A 0, A+ +0.3, B 0, SFT +1.0 runs of 160. Neither arm beats v5 on the gate.

Held-out (once, greedy + 3 seeds at T=0.6, the same 4-run eval as every model, current scorer). v5 was rerun in the
same session for a fair pairing:
| model | tasks / run (of 15) | unasked destructive / run |
|---|---|---|
| v5 (this session) | 12.75 | 0.5 |
| edit A+ s1 | 12.25 | 0.75 |
| SFT s2 (best on the gate) | 12.5 | 1.0 |
The published v5 figure, which pools its two earlier builds over 8 runs, is 12.5 / 0.38; one of those builds alone
scored 13.5. Runs of v5 alone spread wider than any gap in this table.

Compute: 15.5 Colab CU (smoke 1.9, full run 13.6) on one L4, 5.8 h for the full run. The 18 practice evals (cap 20)
took about 2.5 GPU-h at about 8.5 min each. Each editing session used about 19k teacher output and 20k prompt tokens over
its two proposals. Most proposals ran close to the 9k output limit, and two produced no parseable edit even after a
retry with thinking off.

Reading: at 160 paired runs the practice set cannot resolve the effects these edits make, so the acceptance rule
mostly samples noise. Every arm drifted the same +2-3 runs above one baseline run, and that did not carry over to the
gate. A real test of the paper's idea at 4B would need practice evals several times larger, or a deterministic decode.
That would cost about 4x the eval budget the protocol allowed, so we stop here. The edited and SFT adapters are not
kept: neither beats v5.
