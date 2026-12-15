### Task 2: Glosa Signals & Processing Hook

**Files:**
- Create: `glosa/signals.py`
- Modify: `glosa/services_procesamiento.py`, `glosa/views.py`
- Test: `glosa/tests/`

**Interfaces:**
- Consumes: None
- Produces: `documento_procesado = Signal()` in `glosa/signals.py`

**Instructions:**
1. Create `glosa/signals.py` defining `documento_procesado = Signal()`.
2. In `glosa/services_procesamiento.py`, import `documento_procesado` and call `documento_procesado.send(sender=DocumentoReferencia, documento=doc)` at the end of `procesar_documento`.
3. In `glosa/views.py`, send `documento_procesado.send(sender=DocumentoReferencia, documento=doc)` when documents are replaced, deactivated, or type changed.
4. Run tests and commit with message `feat(glosa): add documento_procesado signal and emit on processing/changes`.
