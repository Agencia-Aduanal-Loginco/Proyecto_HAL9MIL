# Bajas de DODA, cancelación y vigencia de AVC

Fecha: 2026-12-02
Estado: borrador para revisión
Alcance: `sync_agent/sync_agent.py`, `referencias/models.py`, `referencias/sync_views.py`,
`referencias/modulacion.py` (solo payload), pruebas y una migración.

## 1. Problema

Revisión del esquema real de CASA (`docs/resultado.txt`) contra la implementación:

1. Los avisos de cruce (AVC) dados de baja en CASA siguen contando como vigentes.
   `fetch_avisos_cruce` no lee `SAAIO_CRUCE.FEC_BAJA` y la sync incremental solo trae
   avisos por `FEC_EMIAVC`, así que una baja posterior nunca llega a Django. Un expediente
   puede quedar `COMPLETO` con un AVC cancelado.
2. El código interpreta `SAAIO_DODA.BAJ_DODA` como "folio del DODA que este reemplaza".
   CASA no liga el DODA nuevo con el viejo: al dar de baja, solo llena en el DODA viejo
   `BAJ_DODA` (con su propio `NUM_DODA`), `FEC_BAJA` y los sellos `BAJ_SELLO`/`BAJ_SELLO2`.
   Confirmado con datos reales (sección 2).
   Consecuencias:
   - Comentarios del modelo, del agente y de la vista describen algo que no pasa.
   - La subconsulta incremental `TRIM(d.NUM_DODA) IN (SELECT TRIM(n.BAJ_DODA) ...)` solo
     se encuentra a sí misma; es redundante con `FEC_BAJA >= ?`.
   - `BAJ_DODA` mide 40 en CASA y se trunca a 34. Hoy no se pierde nada (trae el folio,
     9 caracteres), pero se iguala al largo real.
3. La sync completa (`--full-sync`) solo manda DODAs con `FEC_BAJA IS NULL` y AVC con
   vigencia futura, así que no puede corregir una baja que se perdió en una incremental.
4. Solo se lee `NUM_CAN1`; `NUM_CAN2` a `NUM_CAN10` se pierden.
5. La vigencia del AVC se compara contra el instante exacto de `FEC_VIGAVC`. Si CASA la
   guarda como fecha a medianoche, el AVC se marca vencido al empezar su último día.

Lo que ya funciona bien y no cambia: el modelo de detalle `DodaReferencia`, la relación
aviso-contenedor por `ID_CRUCE`, la elección del DODA activo más reciente por referencia
y la regla de no notificar DODAs que llegan ya dados de baja.

## 1.1 Relación con specs previos

- `2026-08-31-doda-sync-incremental-design.md` supuso que `BAJ_DODA` guarda el folio
  del DODA reemplazado y que existe una "cadena de reemplazo". Los datos de la sección 2
  muestran que no: CASA copia el folio del propio DODA al darlo de baja. Este spec
  reemplaza esa parte (subconsulta incremental, comentarios y "DODA de reemplazo").
  El resto de ese spec sigue vigente.
- Ese mismo spec decidió que `--full-sync` siembre solo DODAs activos para no arrastrar
  histórico ni disparar correos. Este spec cambia eso (sección 4.2) con una ventana de
  90 días: no dispara correos porque `_upsert_dodas` marca como notificado todo DODA que
  se crea ya dado de baja, y la ventana evita arrastrar el histórico completo.
- `2026-11-24-aviso-cruce-avc-y-expediente-design.md` no contempló bajas de AVC ni más
  de un candado. Este spec lo amplía sin cambiar el modelo del expediente.

## 2. Paso 0: confirmar la semántica en CASA

Consultas a correr en cada patente:

```sql
SELECT ID_DODA, NUM_DODA, BAJ_DODA, FEC_DODAE, FEC_BAJA
FROM SAAIO_DODA
WHERE BAJ_DODA IS NOT NULL OR FEC_BAJA IS NOT NULL
ORDER BY FEC_DODAE DESC;

SELECT FIRST 20 ID_CRUCE, ACUSE_AVC, FEC_EMIAVC, FEC_VIGAVC, FEC_BAJA
FROM SAAIO_CRUCE
ORDER BY FEC_EMIAVC DESC;
```

Resultado de la primera consulta (2026-12-02, una patente):

| ID_DODA | NUM_DODA | BAJ_DODA | FEC_DODAE | FEC_BAJA |
|---|---|---|---|---|
| 38 | 138719425 | 138719425 | 19/12/2025 12:40 | 19/12/2025 01:11 |
| 27 | 138139133 | 138139133 | 05/12/2025 06:32:24 | 05/12/2025 06:34:46 |

Conclusiones:
- `BAJ_DODA` se llena con el `NUM_DODA` del propio registro y siempre junto con
  `FEC_BAJA`. No apunta a otro DODA. La sección 4 queda confirmada.
- Solo 2 bajas de 185 DODAs.
- Pendiente menor: en el registro 38 la hora de baja parece anterior a la de emisión;
  probablemente el editor muestra formato de 12 horas (12:40 a. m.). No afecta la lógica,
  que solo revisa si `FEC_BAJA` es nula.
- Pendiente: repetir en las otras patentes si tienen DODAs de Kasu.

Resultado de la segunda consulta (`SAAIO_CRUCE`, 2026-12-02; igual en las 3 patentes
según Tony):

| ID_CRUCE | ACUSE_AVC | FEC_EMIAVC | FEC_VIGAVC |
|---|---|---|---|
| 1 a 5 | (vacío) | (vacío) | (vacío) |
| 6 | AVC5114112026... | 14/11/2026 02:34:36 | 21/11/2026 |
| 7 | AVC5117112026... | 17/11/2026 01:12:55 | 24/11/2026 |
| 10 | AVC5101122026... | 01/12/2026 12:18:34 | 08/12/2026 |

Conclusiones:
- `FEC_EMIAVC` trae hora; `FEC_VIGAVC` se muestra sin hora, es decir, 00:00:00 (la
  columna es TIMESTAMP y el editor oculta la medianoche). Siempre es la fecha de
  emisión + 7 días, lo que coincide con la vigencia de 7 días que comunicó la ANAM.
  Aplica la rama de medianoche de la sección 5.3.
- Los registros 1 a 5 no tienen acuse (capturas sin transmitir). El filtro debe
  excluirlos aunque `ACUSE_AVC` venga como cadena vacía y no como NULL (sección 5.2).
- `FEC_CRUCE` viene vacía en todos; no se usa.

## 3. Decisiones

| Tema | Decisión | Origen |
|---|---|---|
| Qué significa `BAJ_DODA` | Folio del propio DODA cancelado; marca de baja | Confirmado con datos |
| DODA dado de baja | Se identifica por `fecha_baja` no nula o `baj_doda` no vacío | Derivado |
| Expediente cuyo único AVC está cancelado | `FALTA_AVC` (hay que tramitar otro) | Supuesto de Claude |
| Estado `CANCELADO` de `ExpedienteExtraccion` | Sigue sin usarse; no se toca | Supuesto de Claude |
| Notificaciones por baja de DODA o AVC | Ninguna; solo cambia el estado en HAL9MIL | Supuesto de Claude |
| Fin de vigencia del AVC | `FEC_VIGAVC` llega a 00:00:00: vale hasta el final de ese día (hora de México). Si algún día trae hora, vale hasta esa hora | Datos confirmados; incluir el último día es supuesto de Claude |
| Candados | Se leen los 10; se guardan en lista; `candado` conserva el primero | Supuesto de Claude |
| Ventana de bajas en `--full-sync` | 90 días, configurable | Supuesto de Claude |

## 4. DODA

### 4.1 Modelo (`referencias/models.py`)

- `Doda.baj_doda`: `max_length` 34 a 40. Comentario nuevo: "SAAIO_DODA.BAJ_DODA: CASA
  copia aquí el NUM_DODA del propio registro al darlo de baja. Vacío = DODA vigente."
- Propiedad `Doda.dado_de_baja`: `bool(self.fecha_baja or self.baj_doda)`.
- No se agregan `BAJ_SELLO`/`BAJ_SELLO2` (no hay uso para ellos).

### 4.2 Agente (`fetch_dodas`)

- `clean(baj_doda, 40)`.
- Incremental: el filtro queda `FEC_DODAE >= ? OR FEC_BAJA >= ?`. Se elimina la
  subconsulta por `BAJ_DODA` y sus dos parámetros.
- Completo: `FEC_BAJA IS NULL OR FEC_BAJA >= hoy - N días`, con
  `N = opciones.dias_bajas_full_sync` (default 90) en `config.ini`. Así un `--full-sync`
  corrige bajas recientes que se hayan perdido.
- Se actualiza el docstring.

### 4.3 Vista (`_upsert_dodas`)

- `baj_doda` se corta a 40.
- Se conserva la regla actual: un DODA que se crea ya dado de baja se marca como
  notificado y no dispara modulación. Se corrige el comentario ("DODA de reemplazo" por
  "DODA que llega ya dado de baja").
- Un DODA que pasa de vigente a baja: solo se actualizan los campos. No se notifica ni se
  revierte nada enviado antes.

### 4.4 Expediente (`_recalcular_expedientes`)

El filtro actual (`fecha_baja__isnull=True, baj_doda=''`) ya es correcto con la
semántica confirmada. Se cambia solo para usar una sola definición:
`Q(fecha_baja__isnull=True) & Q(baj_doda='')` en un helper `Doda.objects.vigentes()`
(manager o queryset) que se reutilice en `modulacion.py` si aplica.

Las referencias de un DODA que cambia a baja deben recalcularse: ya ocurre porque
`affected_refs` incluye las referencias de cada DODA del payload.

## 5. Aviso de cruce

### 5.1 Modelo

- `AvisoCruce.fecha_baja = DateTimeField(null=True, blank=True)`.
- Propiedad `AvisoCruce.cancelado`: `self.fecha_baja is not None`.
- Método `AvisoCruce.fin_vigencia()` con la regla de 5.3.
- `AvisoCruceContenedor.candados = JSONField(default=list, blank=True)`.
  `candado` se queda igual (primer candado) porque `modulacion.py` lo usa en el hash
  que evita pushes repetidos a Kasu; cambiarlo provocaría un reenvío masivo.

### 5.2 Agente (`fetch_avisos_cruce`)

- El SELECT del encabezado agrega `c.FEC_BAJA` y el dict agrega `fecha_baja`.
- Base: `ACUSE_AVC IS NOT NULL AND TRIM(ACUSE_AVC) <> ''` (excluye capturas sin
  transmitir).
- Incremental: base `AND (FEC_EMIAVC >= ? OR FEC_BAJA >= ?)`.
- Completo: base `AND (FEC_VIGAVC >= hoy OR FEC_BAJA >= hoy - N días)`. Como
  `FEC_VIGAVC` es medianoche, `>= hoy` ya incluye el aviso cuyo último día es hoy.
  Así un aviso vigente que se canceló se actualiza.
- `since_dt` se pasa como string `'%Y-%m-%d %H:%M:%S'`, igual que en `fetch_dodas`.
- Contenedores: SELECT de `NUM_CAN1` a `NUM_CAN10`; `candados` es la lista de valores no
  vacíos con `clean(x, 21)` en orden; `candado` es el primero o `''`.
- `num_cont` se limpia a 30 (largo real) antes de normalizar.

### 5.3 Fin de vigencia

```
fin_vigencia(aviso):
    si fecha_vigencia es None: None (se considera vigente, como hoy)
    local = timezone.localtime(fecha_vigencia)
    si local.time() == 00:00:00:
        devolver el final de ese día local (23:59:59.999999)
    si no:
        devolver fecha_vigencia
```

Zona: `settings.TIME_ZONE` (`America/Mexico_City`, `USE_TZ = True`). `_parse_dt` ya
vuelve aware las fechas ingenuas con esa zona, así que 00:00 de CASA se interpreta como
medianoche local.

Ejemplo: emisión 14/11/2026 02:34, `FEC_VIGAVC` 21/11/2026 00:00. Hoy el expediente pasa a
`AVC_VENCIDO` desde las 00:00 del 21/11; con esta regla, desde las 00:00 del 22/11.

Riesgo a validar con operación: si la ANAM cuenta los 7 días desde la hora de emisión
(vence el 21/11 a las 02:34), esta regla mostraría el AVC vigente unas horas de más ese
último día. Si se prefiere la opción conservadora, basta con que `fin_vigencia()` devuelva
`fecha_vigencia` tal cual (comportamiento actual).

### 5.4 Vista (`_upsert_avisos_cruce`)

- Guarda `fecha_baja` con `_parse_dt`.
- Guarda `candados` (acepta lista ausente: `[]`; compatibilidad con payloads viejos que
  solo traen `candado`).

### 5.5 Expediente

En `_recalcular_expedientes`, al clasificar candidatos:

1. Se descartan los avisos con `cancelado`.
2. Vigente: `fin_vigencia()` es None o `>= now`.
3. Vencido: el resto.

Resultado por contenedor:

| AVC no cancelados | Estado AVC |
|---|---|
| Al menos uno vigente | `COMPLETO` (el de `fecha_emision` más reciente) |
| Solo vencidos | `AVC_VENCIDO` |
| Ninguno (no hay, o todos cancelados) | `FALTA_AVC` y `aviso_contenedor = None` |

La combinación con DODA no cambia.

### 5.6 Payload a Kasu (`modulacion.py`)

Se agrega `candados` (lista) al payload. El hash sigue con `candado`. Sin otros cambios.

## 6. Migración

Una migración en `referencias`:
- `Doda.baj_doda` a `max_length=40`.
- `AvisoCruce.fecha_baja`.
- `AvisoCruceContenedor.candados`.

Sin migración de datos. La primera sync incremental después del despliegue no trae las
bajas viejas de AVC; para eso se corre una vez `sync_agent.py --full-sync` por patente.

## 7. Herramienta de diagnóstico

`sync_agent/check_saaio_cruce.py` en el repo es una versión vieja (solo imprime
columnas). Se reemplaza por la versión que generó `docs/resultado.txt` (tipos, largos,
nulos, conteo y marca de columnas a revisar, incluyendo `SAAIO_DODA`/`SAAIO_DODADO`).
Tony debe pasar esa versión; si no existe, se reescribe leyendo `RDB$RELATION_FIELDS`.

## 8. Pruebas

`referencias/test_cruce_sync.py` (vista y expediente):
- AVC vigente que llega con `fecha_baja`: expediente pasa de `COMPLETO` a `FALTA_AVC`.
- Dos AVC para el mismo contenedor, el más reciente cancelado: queda `COMPLETO` con el
  otro.
- `fecha_vigencia` hoy a 00:00 local: sigue `COMPLETO` hoy; con `now` al día siguiente,
  `AVC_VENCIDO`.
- `fecha_vigencia` con hora pasada del mismo día: `AVC_VENCIDO`.
- Payload con `candados` de 3 elementos: se guardan en orden y `candado` es el primero.
- Payload viejo sin `candados`: `candados == []`.
- DODA vigente que luego llega con `baj_doda` de 40 caracteres y `fecha_baja`: se guarda
  completo, no notifica, y el expediente toma otro DODA vigente o queda sin DODA.

`sync_agent/test_sync_agent.py` (agente, con cursor falso):
- Incremental de DODA arma el filtro sin la subconsulta y con 3 parámetros.
- Completo de DODA y de AVC incluye la ventana de bajas.
- Contenedores con `NUM_CAN1`, vacío en `NUM_CAN2` y valor en `NUM_CAN3` dan
  `candados` de 2 elementos.

Comando: `python3 manage.py test referencias` y `python3 -m pytest sync_agent` (o el
runner que ya usa `test_sync_agent.py`).

## 9. Fuera de alcance

- Usar `PAT_AGEN2`, `PAT_AGEN3` y `PAT_CRUCE`.
- Guardar `BAJ_SELLO`, `BAJ_SELLO2`, `OBS_LOC`, `DAT_ADIC`.
- Notificar bajas o cancelaciones.
- Usar el estado `CANCELADO` del expediente.

## 10. Reparto

- Claude: paso 0 con los datos de Tony, cambios de modelo, migración, lógica del
  expediente y revisión final.
- Codex (`codex-rescue`): pruebas de la sección 8 y el reemplazo de
  `check_saaio_cruce.py`, con revisión de Claude antes de aceptarlos.

## 11. Avance

2026-12-02, implementado:
- Sección 5.3 (fin de vigencia): `AvisoCruce.fin_vigencia()`, `estado_vigencia()`
  (`VIGENTE`, `VENCE_HOY`, `VENCIDO`, `SIN_FECHA`) y `esta_vigente()`.
  `_recalcular_expedientes` ya usa `esta_vigente()`. Se confirmó con
  `CAST(FEC_VIGAVC AS VARCHAR(30))` que CASA guarda solo la fecha (`21-NOV-2026`).
- Pedido nuevo de Tony: el detalle de la referencia (`/referencias/<num_refe>/`)
  muestra un indicador de AVC en el encabezado (vigente / vence hoy / vencido / sin
  fecha, con liga a la sección) y una tarjeta "Aviso de cruce y DODA" con cada AVC
  (acuse, emisión, vigencia, unidad, contenedores y candado), la lista de contenedores
  sin AVC vigente y los DODA de la referencia (activo o dado de baja). Se busca por
  `num_refe`, no por FK. El estado se calcula al abrir la página, no al sincronizar.
- Pruebas: 11 nuevas en `referencias/test_cruce_sync.py`; `manage.py test referencias`
  pasa (126).

Pendiente: secciones 4, 5.1 (`fecha_baja`, `candados`), 5.2, 5.4, 5.5 (cancelados),
5.6, 6 y 7. Cuando exista `AvisoCruce.fecha_baja`, `estado_vigencia()` debe devolver
`CANCELADO` y el detalle debe mostrarlo.
