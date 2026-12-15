### Task 3: Models, Naviera Alias & Migration

**Files:**
- Modify: `vacios/models.py`
- Create: Migration in `vacios/migrations/`
- Test: `vacios/tests.py`

**Interfaces:**
- Consumes: None
- Produces: `PreAltaVacio` verification fields (`verificacion_bl_estado`, `verificacion_bl`, `verificacion_bl_en`, `verificacion_bl_huella`), `Naviera.alias` field, initial migration data for Maersk.

**Instructions:**
1. Update `vacios/models.py` adding `verificacion_bl_estado`, `verificacion_bl`, `verificacion_bl_en`, `verificacion_bl_huella` to `PreAltaVacio`, and `alias` to `Naviera`.
2. Generate Django migration (`python manage.py makemigrations vacios`).
3. Add initial data migration for Maersk naviera alias (`MAERSK, MAERSK LINE, MAERSK A/S, MAERSK LINE A/S`).
4. Run `python manage.py migrate` and verify test suite.
5. Commit with message `feat(vacios): add B/L verification fields to PreAltaVacio and alias to Naviera with migration`.
