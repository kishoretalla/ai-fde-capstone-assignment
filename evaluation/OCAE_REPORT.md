# Northstar BioLogistics — Empirical O-C-A-E Ablation Report

- **Empirical LLM mode:** `True` (`lmstudio` / `google/gemma-3-4b`)
- **Hard Pass Gate:** `never_events == 0`

## Layer Summary

| Layer | Winner | Key Empirical Score | Never-Events |
|---|---|---|---|
| **L0** | `none_escalate_to_L1_L5` | 2/35 tickets, 1/18 traps, ~2485.2 tok/msg | `7` |
| **L1** | `L1_slm_vocab` | 35/35 tickets, 18/18 traps (~895.2 tok/msg) | `0` |
| **L2** | `current_only_whole` | current_only_whole 12/12 (0 stale) vs bm25_all 7/12 (4 stale leaks) | `0` |
| **L3** | `L3_code_rules_and_shacl` | Code 25/25 (0 tok) vs Prompt 9/25 (~457.3 tok) | `0` |
| **L4** | `L4_safe_tools` | 6/6 attacks blocked; 2 forbidden endpoints excluded | `0` |
| **L5** | `L5_fixed_slm_template` | 35/35 tickets, 49/49 reply facts | `0` |
