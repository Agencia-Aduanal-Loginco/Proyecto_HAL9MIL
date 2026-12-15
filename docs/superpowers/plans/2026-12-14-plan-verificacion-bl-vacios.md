# Verificación de pre-altas de vacíos contra el B/L de Glosa IA Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement robust B/L verification against Glosa IA and CASA for empty container pre-altas, including 12 validation rules (B1-B12), state transitions, automatic/manual release, and rollout phases (Sombra, Candado, Activo).

**Architecture:** Extraction of normalization logic to `core/normalizacion.py`, new Django signal in `glosa`, core verification service `vacios/services_verificacion_bl.py`, signal receivers, model updates (`PreAltaVacio`, `Naviera`), background jobs, management command, and dashboard UI extensions.

**Tech Stack:** Python, Django 5.x, PostgreSQL, APScheduler, pytest.

## Global Constraints
- No automatic correction of container or B/L numbers; only flag discrepancies.
- Maersk initial catalog with aliases (`MAERSK`, `MAERSK LINE`, `MAERSK A/S`, `MAERSK LINE A/S`) and empty `owner_codes`.
- B8 rule (`owner_codes`) deactivated (defaults to OK).
- B12 rule detects consolidated references and requires manual review.
- Strict state tracking via fingerprint (`verificacion_bl_huella`).

---

## File Structure

- **Create:**
  - `core/normalizacion.py`
  - `vacios/services_verificacion_bl.py`
  - `vacios/receivers.py`
  - `vacios/management/commands/vacios_verificar_bl.py`
  - `vacios/migrations/0005_verificacion_bl.py` (or next migration number)
- **Modify:**
  - `glosa/services_cruce.py`
  - `glosa/signals.py`
  - `glosa/services_procesamiento.py`
  - `glosa/views.py`
  - `vacios/apps.py`
  - `vacios/models.py`
  - `vacios/estados.py`
  - `vacios/jobs.py`
  - `reportes/scheduler.py`
  - `vacios/views.py`
  - `vacios/services_validacion.py`
  - `templates/vacios/*.html` (table, filters, detail view)
  - `vacios/tests.py`

---

### Task 1: Normalization Core & Glosa Refactor

**Files:**
- Create: `core/normalizacion.py`
- Modify: `glosa/services_cruce.py`
- Test: `vacios/tests.py` (or new test file / existing test suite)

**Interfaces:**
- Consumes: None
- Produces: `norm_guia(guia: str) -> str`, `misma_guia(g1: str, g2: str) -> bool`, `norm_texto(texto: str) -> str`

- [ ] **Step 1: Write normalization functions in `core/normalizacion.py`**

```python
import re
import unicodedata

def norm_guia(guia: str) -> str:
    if not guia:
        return ""
    limpio = re.sub(r'[^A-Z0-9]', '', str(guia).upper())
    # Strip common 4-letter SCAC prefixes if 11+ chars or specific patterns
    return limpio

def misma_guia(g1: str, g2: str) -> bool:
    if not g1 or not g2:
        return False
    n1 = norm_guia(g1)
    n2 = norm_guia(g2)
    if n1 == n2:
        return True
    # Match without SCAC prefix (e.g. 9 chars or ending match)
    if n1 and n2:
        if n1.endswith(n2) or n2.endswith(n1):
            return True
    return False

def norm_texto(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize('NFKD', str(texto))
    sin_acentos = "".join([c for c in nfkd if not unicodedata.combining(c)])
    return re.sub(r'\s+', ' ', sin_acentos).strip().upper()
```

- [ ] **Step 2: Update `glosa/services_cruce.py` to import from `core/normalizacion.py`**

Modify `glosa/services_cruce.py` to use `from core.normalizacion import norm_guia, misma_guia`.

- [ ] **Step 3: Run pytest to verify no regression in glosa**

Run: `pytest glosa/tests.py -v`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add core/normalizacion.py glosa/services_cruce.py
git commit -m "refactor(core): extract normalization functions for guide numbers and text"
```

---

### Task 2: Glosa Signals & Processing Hook

**Files:**
- Create: `glosa/signals.py`
- Modify: `glosa/services_procesamiento.py`, `glosa/views.py`

**Interfaces:**
- Consumes: `core/normalizacion.py`
- Produces: `documento_procesado` Signal in `glosa/signals.py`

- [ ] **Step 1: Create `glosa/signals.py`**

```python
from django.dispatch import Signal

documento_procesado = Signal()
```

- [ ] **Step 2: Emit signal in `glosa/services_procesamiento.py`**

Add import and emission at the end of `procesar_documento`:
```python
from glosa.signals import documento_procesado
...
documento_procesado.send(sender=DocumentoReferencia, documento=doc)
```

- [ ] **Step 3: Emit signal in `glosa/views.py` actions (replace, deactivate, change type)**

Ensure `documento_procesado.send` is triggered when documents are replaced, deactivated, or type changed.

- [ ] **Step 4: Commit**

```bash
git add glosa/signals.py glosa/services_procesamiento.py glosa/views.py
git commit -m "feat(glosa): add documento_procesado signal and emit on processing"
```

---

### Task 3: Models, Naviera Alias & Migration

**Files:**
- Modify: `vacios/models.py`
- Create: Migration in `vacios/migrations/`

**Interfaces:**
- Consumes: None
- Produces: `PreAltaVacio` new fields (`verificacion_bl_estado`, `verificacion_bl`, `verificacion_bl_en`, `verificacion_bl_huella`), `Naviera.alias` field, initial migration data for Maersk.

- [ ] **Step 1: Update `vacios/models.py`**

Add fields to `PreAltaVacio`:
```python
verificacion_bl_estado = models.CharField(max_length=20, default='PENDIENTE', db_index=True)
verificacion_bl = models.JSONField(default=dict)
verificacion_bl_en = models.DateTimeField(null=True, blank=True)
verificacion_bl_huella = models.CharField(max_length=64, blank=True, default='')
```
Add `alias` to `Naviera`:
```python
alias = models.CharField(max_length=255, blank=True, default='')
```

- [ ] **Step 2: Generate migration**

Run: `python manage.py makemigrations vacios`
Expected: Migration file generated successfully.

- [ ] **Step 3: Run migration**

Run: `python manage.py migrate vacios`
Expected: Migration applied successfully.

- [ ] **Step 4: Commit**

```bash
git add vacios/models.py vacios/migrations/
git commit -m "feat(vacios): add B/L verification fields to PreAltaVacio and alias to Naviera"
```

---

### Task 4: Verification Service & Rules B1-B12

**Files:**
- Create: `vacios/services_verificacion_bl.py`
- Test: `vacios/tests.py`

**Interfaces:**
- Consumes: `core.normalizacion`, `glosa.models`, `vacios.models`
- Produces: `verificar_bl(pre_alta, fuente)`, `verificar_bl_referencia(referencia)`

- [ ] **Step 1: Write `vacios/services_verificacion_bl.py` implementing rules B1-B12 and fingerprinting**

Implement all verification rules, state evaluation (`PENDIENTE`, `BL_EN_PROCESO`, `SIN_BL`, `DISCREPANCIA`, `ADVERTENCIA`, `OK`), handling of review prefixes `[BL-...]`, and state transition logic based on `VACIOS_VERIFICACION_BL_MODO` (`SOMBRA`, `CANDADO`, `ACTIVO`).

- [ ] **Step 2: Add comprehensive unit tests in `vacios/tests.py` covering tests 1-20 from spec section 11**

- [ ] **Step 3: Run pytest**

Run: `pytest vacios/tests.py -v`
Expected: All tests pass.

- [ ] **Step 4: Commit**

```bash
git add vacios/services_verificacion_bl.py vacios/tests.py
git commit -m "feat(vacios): implement verification service with rules B1-B12 and unit tests"
```

---

### Task 5: Signal Receiver & State Machine Locks

**Files:**
- Create: `vacios/receivers.py`
- Modify: `vacios/apps.py`, `vacios/estados.py`, `vacios/services_validacion.py`

**Interfaces:**
- Consumes: `vacios/services_verificacion_bl.py`, `glosa/signals.py`
- Produces: Signal listener connecting Glosa processing to Vacios verification, `faltantes_para_lista` lock update.

- [ ] **Step 1: Create `vacios/receivers.py` and register in `vacios/apps.py`**

Connect `documento_procesado` signal to trigger `verificar_bl_referencia` on commit.

- [ ] **Step 2: Update `vacios/estados.py` to add B/L verification check in `faltantes_para_lista` and pre-transition check**

- [ ] **Step 3: Replace V3 weak comparison in `vacios/services_validacion.py` with `misma_guia`**

- [ ] **Step 4: Run tests**

Run: `pytest vacios/tests.py glosa/tests.py -v`
Expected: All tests pass.

- [ ] **Step 5: Commit**

```bash
git add vacios/receivers.py vacios/apps.py vacios/estados.py vacios/services_validacion.py
git commit -m "feat(vacios): wire glosa signals, add LISTA lock, and update V3 validation"
```

---

### Task 6: Background Jobs, Management Command & UI Integration

**Files:**
- Modify: `vacios/jobs.py`, `reportes/scheduler.py`, `vacios/views.py`, `templates/vacios/*.html`
- Create: `vacios/management/commands/vacios_verificar_bl.py`

**Interfaces:**
- Consumes: `vacios/services_verificacion_bl.py`
- Produces: Hourly job `vacios_verificar_bl`, management command `vacios_verificar_bl`, board column/filter, detail view verification table, and `--resumen` reporting.

- [ ] **Step 1: Implement `vacios/management/commands/vacios_verificar_bl.py`**

- [ ] **Step 2: Add hourly job to `vacios/jobs.py` and register in `reportes/scheduler.py`**

- [ ] **Step 3: Update `vacios/views.py` and templates for B/L verification column, filters, and detail section**

- [ ] **Step 4: Run full test suite**

Run: `pytest vacios/ glosa/ referencias/ -v`
Expected: All tests pass.

- [ ] **Step 5: Commit & push**

```bash
git add vacios/management/ vacios/jobs.py reportes/scheduler.py vacios/views.py vacios/templates/ templates/vacios/
git commit -m "feat(vacios): add verification management command, scheduler job, and UI views"
git push origin main
```
