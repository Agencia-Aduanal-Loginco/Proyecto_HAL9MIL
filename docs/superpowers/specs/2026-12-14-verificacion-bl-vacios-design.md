# Spec: Verificación de pre-altas de vacíos contra el B/L de Glosa IA

| Campo | Valor |
|---|---|
| Proyecto | HAL9MIL, Loginco |
| Fecha | 2026-12-14 |
| Estado | Aprobado con decisiones del 2026-12-14 (sección 12) |
| Ubicación | `docs/superpowers/specs/2026-12-14-verificacion-bl-vacios-design.md` |
| Relacionado | `2026-12-10-prealta-vacios-design.md` (app `vacios/`), `2026-11-23-glosa-automatica-ia-port-design.md` (app `glosa/`) |

---

## 1. Objetivo

Antes de que una pre-alta salga hacia Loginco o la naviera, comprobar que el número de contenedor, el B/L y la naviera coinciden con el **B/L que se subió a Glosa IA** para esa referencia y con lo que trae **CASA**.

Regla central pedida:

> Si la referencia **no tiene B/L en Glosa**, la pre-alta pasa a **Revisión Requerida**. Si el B/L existe pero algún dato no cuadra, también pasa a **Revisión Requerida** con el motivo exacto.

Ninguna pre-alta llega a `LISTA` sin una verificación de B/L aprobada, ya sea por el sistema o por una persona del grupo `Vacios`.

### Fuera de alcance

- Corregir automáticamente números de contenedor o de B/L. El sistema solo señala la diferencia; la corrección la hace una persona en CASA, en Glosa o en la pre-alta.
- Leer BL que lleguen por correo a `vacios/inbound/`. Eso sigue el flujo de `DocumentoVacio`; este spec usa solo el BL de Glosa.
- Cambiar la extracción de Glosa. Se usa tal como está hoy.
- Referencias consolidadas (varios B/L house bajo un master). Quedan para una fase posterior; mientras tanto se detectan y van a revisión manual (regla B12).
- Navieras distintas de Maersk. El catálogo inicial solo carga Maersk; las demás se agregan después sin cambiar código.

### Principio (igual que glosa y vacíos)

| Paso | Quién | Decide |
|---|---|---|
| Leer el B/L | Claude, en `glosa/services_extraccion.py` (esquema `BL`) | No |
| Cruzar BL vs CASA vs pre-alta | Python determinista (`vacios/services_verificacion_bl.py`) | Sí, solo para mandar a revisión |
| Liberar una revisión | Persona del grupo `Vacios`, o el sistema cuando no hubo diferencias de contenedor (sección 6) | Sí |

---

## 2. Lo que ya existe y se reutiliza

| Pieza | Dónde | Uso aquí |
|---|---|---|
| `DocumentoReferencia` con `tipo_documento='BL'`, `activo`, `procesamiento_estado`, `datos_extraidos` | `glosa/models.py` | Fuente del B/L |
| Esquema `BL`: `numero_bl`, `naviera`, `buque`, `viaje`, `contenedores[{numero, sello, tipo, bultos, peso_bruto_kg}]` | `glosa/services_extraccion.py` | Datos a cruzar |
| Post-proceso BL: fusiona renglones repetidos y valida dígito verificador; deja `advertencias` | `glosa/services_extraccion.py` (`_fusionar_contenedores_bl`) | Regla B10 |
| `_norm_guia`, `_misma_guia` (acepta B/L sin prefijo SCAC) | `glosa/services_cruce.py` | Reglas B3 y B4 |
| `normalizar_contenedor`, `validar_iso6346` | `vacios/iso6346.py` | Reglas B5 y B6 |
| `GuiaBL` (M/H) y `Contenedor` de CASA | `referencias/models.py` | Lado CASA |
| `transicionar(..., 'REVISION_REQUERIDA', detalles=...)` y `faltantes_para_lista` | `vacios/estados.py` | Cambio de estado y candado para `LISTA` |
| `procesar_documento` | `glosa/services_procesamiento.py` | Punto donde se dispara la verificación |

Se recomienda mover `_norm_guia` y `_misma_guia` a `core/normalizacion.py` para que `vacios` no importe funciones privadas de `glosa`. `glosa` las sigue importando desde ahí.

---

## 3. Qué B/L se usa

Para la referencia de la pre-alta:

1. Documentos `DocumentoReferencia` con `tipo_documento='BL'` y `activo=True`.
2. Si alguno está en `PENDIENTE` o `PROCESANDO`: resultado `BL_EN_PROCESO`. No se cambia el estado; se vuelve a verificar cuando termine.
3. Si alguno está en `ERROR`: cuenta como regla B2 fallida.
4. Glosa sube siempre el **B/L master**. Con varios B/L activos y listos (varias hojas del mismo master): se combinan los contenedores de todos y se toman todos los `numero_bl` leídos. Si los números no son compatibles entre sí, falla B9.
5. El B/L puede subirse en cualquier momento del ciclo. No hay plazo: mientras no exista, la pre-alta espera en `SIN_BL` y el candado impide pasarla a `LISTA`.

---

## 4. Reglas de verificación

Cada regla deja un renglón en el resultado con `codigo`, `estado` (`OK`, `ADVERTENCIA`, `FALLA`), `valor_casa`, `valor_bl`, `valor_prealta` y `mensaje`. Solo `FALLA` manda a revisión.

| Código | Regla | Si no se cumple |
|---|---|---|
| **B1** | La referencia tiene al menos un B/L activo en Glosa | FALLA: "La referencia no tiene B/L en Glosa." |
| **B2** | Ningún B/L activo quedó en `ERROR` y su clasificación no requiere revisión (`DocumentoReferencia.requiere_revision` es falso) | FALLA |
| **B3** | `numero_bl` leído corresponde a la guía **master** de CASA (`GuiaBL.tipo_guia = 'M'`) usando `_misma_guia`, que acepta el número con o sin prefijo SCAC (los B/L de Maersk vienen sin prefijo, p. ej. `279663873`) | FALLA: B/L del documento distinto al master de CASA |
| **B4** | `pre_alta.bl` corresponde a `numero_bl` leído (`_misma_guia`) | FALLA |
| **B5** | `pre_alta.contenedor` aparece **exacto** (normalizado) en los contenedores del B/L | FALLA. No se aceptan coincidencias aproximadas: un dígito distinto es otro contenedor |
| **B6** | Los contenedores del B/L y los de CASA (`ref.contenedores`) son el mismo conjunto | FALLA en las pre-altas cuyo contenedor está en CASA pero no en el B/L. Si el B/L trae contenedores que CASA no tiene: ADVERTENCIA en todas las pre-altas de la referencia ("CASA puede estar desfasado") |
| **B7** | La naviera leída del B/L corresponde a `pre_alta.naviera` (por nombre normalizado o alias del catálogo, ver sección 5) | FALLA si las dos existen y difieren. ADVERTENCIA si el B/L no trae naviera o no se reconoce |
| **B8** | El prefijo del contenedor (owner code) está en `naviera.owner_codes` | ADVERTENCIA (no bloquea). **Desactivada por ahora**: Maersk usa muchos contenedores de leasing (UETU, GCXU, TCKU) y no se cargan prefijos. Si `owner_codes` está vacío la regla queda en OK |
| **B9** | Si hay varios B/L activos, sus números no se contradicen entre sí | FALLA |
| **B10** | El contenedor de la pre-alta no tiene advertencias de extracción (dígito verificador inválido, apariciones repetidas con datos distintos) | FALLA si el dígito verificador del dato leído es inválido; ADVERTENCIA en lo demás |
| **B11** | Tipo de contenedor del B/L (`40'HC`) equivale al de CASA (`40HC`) tras normalizar | ADVERTENCIA |
| **B12** | La referencia no es consolidada: tiene una sola guía master en CASA y ninguna guía house (`tipo_guia = 'H'`) | FALLA: "Referencia consolidada: verificación manual". Se libera solo por una persona hasta que exista la fase de consolidadas |

Resultado global (`verificacion_bl_estado`):

| Valor | Cuándo |
|---|---|
| `PENDIENTE` | Nunca se ha verificado |
| `BL_EN_PROCESO` | Hay un B/L procesándose en Glosa |
| `SIN_BL` | Falla B1 |
| `DISCREPANCIA` | Falla cualquier otra regla |
| `ADVERTENCIA` | Sin fallas, con al menos una advertencia |
| `OK` | Todas las reglas en OK |

---

## 5. Cambios de modelo

### `PreAltaVacio` (migración nueva en `vacios`)

| Campo | Tipo | Notas |
|---|---|---|
| `verificacion_bl_estado` | CharField(20), choices de la sección 4, default `PENDIENTE`, `db_index` | Para filtros y conteos |
| `verificacion_bl` | JSONField(default=dict) | `{"reglas": [...], "documentos_bl": [ids], "numero_bl": "...", "verificado_en": "ISO"}` |
| `verificacion_bl_en` | DateTimeField(null) | Último cruce |
| `verificacion_bl_huella` | CharField(64, blank) | `sha256` de los datos usados (ids y `hash_sha256` de los BL, guías y contenedores de CASA, contenedor/bl/naviera de la pre-alta). Si no cambia, no se vuelve a cruzar ni se generan eventos repetidos |

### `Naviera`

| Campo | Tipo | Notas |
|---|---|---|
| `alias` | CharField(255, blank) | Separados por coma. Lo que lee Claude se compara contra `nombre`, `code` y `alias` normalizados (mayúsculas, sin acentos ni signos) |

Carga inicial (migración de datos): solo **Maersk**, con `alias = MAERSK, MAERSK LINE, MAERSK A/S, MAERSK LINE A/S` y `owner_codes` vacío. Las demás navieras se dan de alta en el admin cuando se necesiten.

### Motivos de revisión

`motivos_revision` hoy es una lista de textos. Para poder liberar automáticamente solo lo que puso la verificación, los motivos que agregue este módulo se guardan con prefijo de código: `"[BL-B5] El contenedor UETU6700615 no aparece en el B/L KA0032115."`. El resto de motivos no cambia.

---

## 6. Efecto sobre el estado de la pre-alta

Función única `verificar_bl(pre_alta, fuente)` en `vacios/services_verificacion_bl.py`:

1. Calcula el resultado y la huella. Si la huella es igual a la guardada, no hace nada.
2. Guarda `verificacion_bl*` y crea un `PreAltaEvento` con `estado_anterior = estado_nuevo` y `fuente='verificacion_bl'` con el resumen (deja rastro aunque el estado no cambie).
3. Según el resultado y el estado actual:

| Resultado | Estado actual | Acción |
|---|---|---|
| `SIN_BL` o `DISCREPANCIA` | `SIN_AVISO`, `LISTA` | `transicionar(..., 'REVISION_REQUERIDA', fuente='verificacion_bl', detalles=motivos)` |
| `SIN_BL` o `DISCREPANCIA` | `PREALTA_ENVIADA`, `PREALTA_CONFIRMADA`, `TRASLADO_PROGRAMADO` | Igual, y además notificación inmediata por WhatsApp a coordinadores: el dato ya salió hacia Loginco |
| `SIN_BL` o `DISCREPANCIA` | `REVISION_REQUERIDA` | Agrega los motivos `[BL-...]` nuevos que no estén ya |
| cualquiera | `ENTREGADA`, `CERRADA`, `CANCELADA` | Solo guarda el resultado; no cambia estado |
| `OK` o `ADVERTENCIA` | `REVISION_REQUERIDA`, todos sus motivos son `[BL-...]` y **ninguno es de contenedor** (B5, B6, B10) | Liberación automática al estado del que venía (`SIN_AVISO` o `LISTA`; si venía de un estado posterior, a `SIN_AVISO`) con evento "Verificación de B/L corregida: liberada por el sistema". Cubre: llegó el B/L que faltaba (B1), se corrigió el número de B/L (B3, B4), la naviera (B7), CASA se actualizó, etc. |
| `OK` o `ADVERTENCIA` | `REVISION_REQUERIDA` con algún motivo de contenedor (B5, B6, B10), de consolidada (B12) o un motivo manual sin prefijo `[BL-` | No libera; la persona del grupo `Vacios` decide. En el detalle se muestra "La verificación de B/L ya está OK" |
| `BL_EN_PROCESO` | cualquiera | No cambia estado |

### Candado para pasar a `LISTA`

En `faltantes_para_lista` se agrega:

- `verificacion_bl_estado` debe ser `OK` o `ADVERTENCIA`. En cualquier otro caso: "Verificación contra B/L de Glosa pendiente o con diferencias".

Antes de validar, `transicionar` hacia `LISTA` ejecuta `verificar_bl` para no decidir con un resultado viejo.

### Aprobación manual

Si una persona del grupo `Vacios` libera una pre-alta con `DISCREPANCIA` (por ejemplo, el B/L tiene un error de la naviera y CASA es correcto), el motivo de la transición es obligatorio, como hoy, y queda en la bitácora. Mientras la huella no cambie, la verificación no la vuelve a mandar a revisión por la misma diferencia: se guarda `verificacion_bl.aprobado_por` y `aprobado_huella`.

---

## 7. Cuándo se ejecuta

| Disparador | Alcance |
|---|---|
| Glosa termina de procesar un documento tipo `BL` (o se reemplaza, se desactiva o se cambia su tipo) | Todas las pre-altas activas de esa referencia |
| `vacios_detectar_sin_aviso` crea una pre-alta | Esa pre-alta |
| Sync de CASA cambia guías o contenedores de una referencia | Pre-altas activas de esa referencia (vía el job horario) |
| Se edita contenedor, B/L o naviera de la pre-alta (`actualizar_datos`) | Esa pre-alta |
| Transición hacia `LISTA` | Esa pre-alta |
| Job `vacios_verificar_bl`, cada hora al minuto 20 | Pre-altas no terminales con estado `PENDIENTE`, `BL_EN_PROCESO`, `SIN_BL`, o `verificacion_bl_en` de más de 24 h |

Para no acoplar `glosa` a `vacios`, Glosa emite una señal y Vacíos la escucha:

```python
# glosa/signals.py
from django.dispatch import Signal
documento_procesado = Signal()  # kwargs: documento

# glosa/services_procesamiento.py, al final de procesar_documento (dentro del try, tras recalcular_glosa)
documento_procesado.send(sender=DocumentoReferencia, documento=doc)

# vacios/apps.py -> ready(): conecta vacios.receivers.al_procesar_documento_glosa
# que filtra tipo_documento == 'BL' y llama verificar_bl_referencia(doc.referencia)
```

La verificación corre con `transaction.on_commit` y un error en ella se registra en log sin romper el procesamiento de Glosa.

Con Gunicorn de 2 workers, el job horario se protege igual que los demás jobs de vacíos; la huella evita eventos duplicados si corre dos veces.

---

## 8. Interfaz

### Tablero `/vacios/`

- Columna "B/L" con insignia: `OK` (verde), `Advertencia` (ámbar), `Diferencias` (rojo), `Sin B/L` (gris oscuro), `En proceso` (azul).
- Filtro nuevo "Verificación B/L".
- En Historial se puede filtrar `SIN_BL` para ver qué referencias faltan por subir el B/L a Glosa.

### Detalle `/vacios/<id>/`

Sección nueva "Verificación contra B/L de Glosa":

| Dato | CASA | B/L Glosa | Pre-alta | Resultado |
|---|---|---|---|---|
| Número de B/L | KA0032115 | KA0032115 | KA0032115 | OK |
| Contenedor | UETU6700615 | UETU6700615 | UETU6700615 | OK |
| Naviera | | MAERSK A/S | MAERSK LINE | OK (alias) |
| Owner code | | | UETU | OK (B8 desactivada) |
| Tipo | 40HC | 40'HC | | OK |

- Enlace al documento en Glosa (`glosa_ia_detalle`) y botón "Volver a verificar" (grupo `Vacios`).
- Si es `SIN_BL`: enlace directo a la glosa de la referencia para subirlo.

### Glosa

En la página de glosa de la referencia, aviso: "Hay N pre-altas de vacíos esperando este B/L" cuando la referencia tiene pre-altas en `SIN_BL`. Así quien sube documentos sabe que hace falta.

### Reportes

- Resumen diario: línea "Sin B/L en Glosa: N" y "Con diferencias de B/L: N".
- Bot de WhatsApp: `vacio <contenedor>` incluye el resultado de la verificación.

---

## 9. Despliegue sin inundar la cola de revisión

Hoy hay unas 620 pre-altas abiertas y muchas referencias pueden no tener B/L en Glosa todavía. Encender B1 de golpe las mandaría todas a revisión.

| Fase | Variable `VACIOS_VERIFICACION_BL_MODO` | Comportamiento |
|---|---|---|
| 1. Sombra (1 semana) | `SOMBRA` | Calcula y guarda resultados, muestra la columna y la sección en el detalle. **No cambia estados ni bloquea `LISTA`.** Comando `python manage.py vacios_verificar_bl --resumen` lista cuántas hay por resultado y por regla |
| 2. Candado | `CANDADO` | Bloquea el paso a `LISTA` (sección 6) pero no mueve pre-altas existentes a revisión |
| 3. Activo | `ACTIVO` | Aplica la tabla de la sección 6 completa. Solo afecta pre-altas creadas a partir de `VACIOS_VERIFICACION_BL_DESDE` (fecha), para no reabrir el histórico |

Se pasa de fase cuando el resumen de sombra muestre que las diferencias reportadas son reales (revisión manual de una muestra de 20 a 30).

---

## 10. Archivos

| Archivo | Cambio |
|---|---|
| `core/normalizacion.py` | Nuevo: `norm_guia`, `misma_guia`, `norm_texto` |
| `glosa/services_cruce.py` | Importa las funciones de `core/normalizacion.py` |
| `glosa/signals.py` | Nuevo: `documento_procesado` |
| `glosa/services_procesamiento.py` | Envía la señal al terminar |
| `glosa/views.py` (reemplazar, desactivar, cambiar tipo) | Envía la señal |
| `vacios/services_verificacion_bl.py` | Nuevo: reglas B1 a B12, `verificar_bl`, `verificar_bl_referencia` |
| `vacios/receivers.py`, `vacios/apps.py` | Receptor de la señal |
| `vacios/models.py` + migración | Campos de la sección 5 |
| `vacios/estados.py` | Candado en `faltantes_para_lista`; verificación antes de `LISTA` |
| `vacios/jobs.py`, `reportes/scheduler.py` | Job `vacios_verificar_bl` |
| `vacios/management/commands/vacios_verificar_bl.py` | Nuevo: corrida manual y `--resumen` |
| `vacios/views.py`, `templates/vacios/*.html` | Columna, filtro, sección de detalle, botón |
| `vacios/services_validacion.py` | Reemplazar la comparación débil de V3 (`pre_alta.bl in bl_doc`) por `misma_guia` |

---

## 11. Pruebas

Unitarias (`vacios/tests.py`, con `DocumentoReferencia` creados en la prueba, sin llamar a Claude):

1. Referencia sin B/L: `SIN_BL`, pre-alta `SIN_AVISO` pasa a `REVISION_REQUERIDA` con motivo `[BL-B1]`.
2. Se sube el B/L y cuadra: la misma pre-alta se libera sola a `SIN_AVISO`.
3. B/L con contenedor que difiere en un dígito: `DISCREPANCIA` B5, no hay coincidencia aproximada.
4. B/L sin prefijo SCAC vs CASA con prefijo: B3 OK.
5. B/L de otra referencia (número distinto a CASA): B3 FALLA.
6. Naviera "MAERSK A/S" con alias configurado: B7 OK; "MSC" contra pre-alta Maersk: FALLA.
7. Contenedor de leasing (`UETU`) con Maersk y `owner_codes` vacío: B8 en OK, la pre-alta puede ir a `LISTA`.
8. B/L en `PROCESANDO`: no cambia estado; al terminar, la señal dispara la verificación.
9. B/L en `ERROR`: B2 FALLA.
10. Dos B/L activos con números incompatibles: B9 FALLA.
11. Pre-alta en `PREALTA_CONFIRMADA` con diferencia: pasa a revisión y genera notificación WhatsApp (dedupe por huella).
12. Revisión con motivo manual más `[BL-B1]`: al llegar el B/L no se libera sola.
13. Aprobación manual con discrepancia: el job no la vuelve a mandar a revisión mientras la huella no cambie; si cambia, sí.
14. Huella igual: correr dos veces no crea eventos nuevos.
15. Modo `SOMBRA`: guarda resultados, no cambia estados, no bloquea `LISTA`.
16. Un error dentro de la verificación no deja el documento de Glosa en `ERROR`.
17. Revisión por `[BL-B3]` (número de B/L distinto): al corregir el documento en Glosa se libera sola y regresa a `LISTA` si venía de ahí.
18. Revisión por `[BL-B5]` (contenedor): aunque después cuadre, no se libera sola.
19. Referencia con guía house en CASA: B12 FALLA y no se libera sola.
20. B3 compara solo contra la guía `M`; una guía `H` igual al B/L no la hace pasar.

Regresión: suites de `glosa` y `vacios` completas.

---

## 12. Decisiones (2026-12-14)

| # | Pregunta | Decisión | Dónde aplica |
|---|---|---|---|
| 1 | ¿Qué B/L sube Glosa? | Siempre el **master** | B3 compara solo contra `GuiaBL` tipo `M` |
| 2 | ¿Cuándo se sube? | En cualquier momento, sin plazo | Sección 3, punto 5: la pre-alta espera en `SIN_BL` |
| 3 | ¿Puede liberar el sistema? | Sí, **siempre que no haya diferencias en el contenedor** | Sección 6: libera si no hubo motivos B5, B6, B10 ni B12; lo de contenedor lo libera una persona |
| 4 | Navieras y prefijos | Por ahora solo **Maersk**, sin prefijos de owner code | Sección 5 (carga inicial) y B8 desactivada |
| 5 | Consolidadas | Fase posterior | B12 las detecta y las manda a revisión manual |

### Pendiente de confirmar

- Si "sin prefijo" se refería al número de B/L de Maersk (sin `MAEU`) y no a los owner codes, no cambia nada: B3 ya acepta el número con o sin prefijo y B8 queda desactivada de todas formas.
