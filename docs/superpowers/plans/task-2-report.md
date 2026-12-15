# Task 2 Report: Glosa Signals & Processing Hook

## Status
DONE

## Commits
- `82f5ae0` feat(glosa): add documento_procesado signal and emit on processing/changes

## Test Summary
130 tests passed successfully across glosa app tests (including new unit test for `documento_procesado` signal).

## Details of Changes
1. Created `glosa/signals.py` defining `documento_procesado = Signal()`.
2. Updated `glosa/services_procesamiento.py` to import `documento_procesado` and emit it at the end of `procesar_documento`.
3. Updated `glosa/views.py` to emit `documento_procesado` when documents are replaced or type changed.
4. Created `glosa/tests/test_signals.py` to verify signal emission.

## Concerns
None.
