# Task 1 Report: Normalization Core & Glosa Refactor

## Status
DONE

## Commits
- `a433609` - refactor(core): extract normalization functions for guide numbers and text

## Summary of Changes
1. Created `core/normalizacion.py` containing:
   - `norm_guia(guia: str) -> str`
   - `misma_guia(g1: str, g2: str) -> bool`
   - `norm_texto(texto: str) -> str`
2. Refactored `glosa/services_cruce.py` to import `norm_guia`, `misma_guia`, and `norm_texto` (aliased as `normalizar_texto`) from `core.normalizacion`, removing duplicate local private helper functions.
3. Added unit tests for normalization core functions in `core/tests.py`.
4. Verified that all test suites pass successfully (147 tests passed, including all glosa cruce and core normalization tests).

## Test Summary
Ran 147 tests successfully with zero regressions (Django test runner via SQLite).

## Concerns
None.
