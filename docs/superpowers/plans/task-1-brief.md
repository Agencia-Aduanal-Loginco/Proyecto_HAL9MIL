### Task 1: Normalization Core & Glosa Refactor

**Files:**
- Create: `core/normalizacion.py`
- Modify: `glosa/services_cruce.py`
- Test: `glosa/tests.py`

**Interfaces:**
- Consumes: None
- Produces: `norm_guia(guia: str) -> str`, `misma_guia(g1: str, g2: str) -> bool`, `norm_texto(texto: str) -> str`

**Instructions:**
1. Create `core/normalizacion.py` with `norm_guia`, `misma_guia`, and `norm_texto`.
2. Update `glosa/services_cruce.py` to import `norm_guia` and `misma_guia` from `core.normalizacion`.
3. Run `pytest glosa/tests.py -v` to verify no regressions.
4. Commit changes with message `refactor(core): extract normalization functions for guide numbers and text`.
