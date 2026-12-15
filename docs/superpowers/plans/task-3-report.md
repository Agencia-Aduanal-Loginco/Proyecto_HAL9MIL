# Reporte de Tarea 3: Modelos, Naviera Alias y Migración

**Estado:** DONE
**Fecha:** 2026-12-14

## Resumen de Cambios

1. **`vacios/models.py`**:
   - Se añadió el campo `alias` a `Naviera` (`models.CharField(max_length=255, blank=True)`) junto con el método auxiliar `lista_alias()`.
   - Se añadieron los campos de verificación de B/L a `PreAltaVacio`:
     - `verificacion_bl_estado` (CharField con opciones `PENDIENTE`, `BL_EN_PROCESO`, `SIN_BL`, `DISCREPANCIA`, `ADVERTENCIA`, `OK`, con `db_index=True`).
     - `verificacion_bl` (`models.JSONField(default=dict, blank=True)`).
     - `verificacion_bl_en` (`models.DateTimeField(null=True, blank=True)`).
     - `verificacion_bl_huella` (`models.CharField(max_length=64, blank=True)`).

2. **Migraciones (`vacios/migrations/0005_...py`)**:
   - Se generó y aplicó la migración de esquema añadiendo `alias` a `Naviera` y los campos `verificacion_bl_*` a `PreAltaVacio`.
   - Se añadió una migración de datos (`RunPython`) para inicializar/actualizar los alias de la naviera Maersk con `MAERSK, MAERSK LINE, MAERSK A/S, MAERSK LINE A/S`.

3. **Pruebas y Verificación**:
   - Se ejecutó el conjunto de pruebas de `vacios` (`python manage.py test vacios`), resultando en **64 pruebas exitosas (OK)**.

4. **Commit**:
   - `feat(vacios): add B/L verification fields to PreAltaVacio and alias to Naviera with migration` (commit `027bac5`).

## Preocupaciones / Notas
- Ninguna. Los modelos y migraciones están listos y validados con la suite existente.
