### Task 4: Verification Service & Rules B1-B12

**Files:**
- Create: `vacios/services_verificacion_bl.py`
- Modify: `vacios/tests.py`

**Interfaces:**
- Consumes: `core.normalizacion`, `glosa.models`, `vacios.models`
- Produces: `verificar_bl(pre_alta, fuente)`, `verificar_bl_referencia(referencia)`

**Instructions:**
1. Create `vacios/services_verificacion_bl.py` implementing:
   - Rules B1 through B12 as specified in design spec section 4.
   - Global status aggregation (`PENDIENTE`, `BL_EN_PROCESO`, `SIN_BL`, `DISCREPANCIA`, `ADVERTENCIA`, `OK`).
   - Fingerprint calculation (`verificacion_bl_huella`).
   - `verificar_bl(pre_alta, fuente)` and `verificar_bl_referencia(referencia)` managing state transitions and notification logic according to section 6.
2. Add comprehensive unit tests in `vacios/tests.py` covering test cases 1 through 20 from spec section 11.
3. Run tests (`.venv/bin/pytest vacios/tests.py -v`) and commit with message `feat(vacios): implement verification service with rules B1-B12 and unit tests`.
