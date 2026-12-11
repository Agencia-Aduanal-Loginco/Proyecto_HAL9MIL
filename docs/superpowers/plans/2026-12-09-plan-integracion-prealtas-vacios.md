# Plan de integración y mejoras — Pre-altas y entrega de vacíos en HAL9MIL

| Campo | Valor |
|---|---|
| Fecha | 2026-12-10 |
| Spec | `docs/superpowers/specs/2026-12-10-prealta-vacios-design.md` |
| Ubicación sugerida | `docs/superpowers/plans/2026-12-10-prealta-vacios-plan.md` |
| Duración estimada | 8–10 semanas (1 desarrollador), entregando valor desde la semana 3 |

---

## 1. Diagnóstico del proceso actual

Partiendo del flujo "Pre-Alta Loginco" documentado:

| # | Problema actual | Riesgo | Cómo se resuelve |
|---|---|---|---|
| 1 | El caso más común es **"sin aviso"**: depende de que alguien recuerde pedir datos | Contenedores olvidados → demoras | Detección automática desde CASA (cada contenedor pagado genera su pre-alta) |
| 2 | Tres entradas distintas (notificación, factura, nada) con tratamiento manual | Inconsistencia, retrabajo | Un solo pipeline: todo correo/documento entra al mismo buzón y se clasifica con Jev |
| 3 | Captura manual de contenedor, BL, naviera | Errores de dedo (un dígito mal = rechazo en patio) | Claude extrae, Python valida dígito verificador ISO 6346 y cruza contra CASA |
| 4 | "Validar B/L vs contenedor" es visual | Contenedor reutilizado asignado a la referencia equivocada | Cruce triple contenedor + BL + naviera; ambigüedad → revisión obligatoria |
| 5 | No hay control de días libres | Pago de demoras | Fecha límite calculada + semáforo + alertas T-3 / T-1 / 0 |
| 6 | La regla "no programar traslado sin pre-alta" es de palabra | Viajes perdidos al patio | La máquina de estados no permite `TRASLADO_PROGRAMADO` sin folio |
| 7 | Evidencia (EIR) dispersa en correos | Cierres sin soporte, disputas con naviera | EIR obligatorio para `ENTREGADA`, validado contra el contenedor |
| 8 | API Loginco "en desarrollo" bloquea la automatización | Esperar indefinidamente | Gateway con implementación manual hoy y API mañana, sin cambiar nada más |
| 9 | Sin métricas | No se sabe cuánto cuesta el proceso | Dashboard + sección en reporte semanal + análisis Claude |

---

## 2. Flujo objetivo

```mermaid
flowchart TD
    A["CASA: referencia pagada<br/>con contenedores"] --> B{"¿Existe pre-alta<br/>del ciclo?"}
    B -->|No| C["Crear pre-alta SIN_AVISO<br/>fecha límite estimada"]
    E["Correo naviera / factura / EIR<br/>→ buzón prealtas@"] --> F["Jev clasifica<br/>Claude extrae JSON"]
    F --> G["Validador determinista<br/>ISO 6346 · BL · naviera · fechas"]
    C --> G
    B -->|Sí| G
    G -->|Exacto| H["LISTA"]
    G -->|Dudoso| I["Cola de revisión<br/>grupo Vacios"]
    I -->|Aprueba| H
    H --> J["Gateway Loginco<br/>Manual hoy / API mañana"]
    J --> K["PREALTA_CONFIRMADA<br/>folio"]
    K --> L["Programar traslado<br/>transportista + cita"]
    L --> M["EIR recibido<br/>y validado"]
    M --> N["CERRADA"]
    H -.-> Z["Alertas días libres<br/>WhatsApp / correo"]
    K -.-> Z
    L -.-> Z
```

---

## 3. Fases

### Fase 0 — Descubrimiento y trámites (semana 1)

Objetivo: cerrar las preguntas abiertas del spec y arrancar lo que tiene tiempos externos.

- [ ] Sesión con tráfico/operaciones: validar estados, responsables y excepciones (refrigerados, clientes que devuelven por su cuenta).
- [ ] Reunir **30–50 documentos reales** por tipo y naviera (notificaciones, facturas, EIR, citas) → golden set anonimizado.
- [ ] Catálogo inicial de navieras: owner codes, dominios de correo, días libres, patios, canal de pre-alta.
- [ ] Definir con quien desarrolla la API de Loginco el contrato de eventos (§9 del spec).
- [ ] **Iniciar aprobación de plantillas WhatsApp en Meta** (tarda días; no debe bloquear la Fase 3).
- [ ] Decidir buzón: subdominio con MX a SendGrid (recomendado) o IMAP.
- [ ] Dar de alta en Jev los nuevos tipos de documento y probar con el golden set.

**Entregable:** spec actualizado sin preguntas abiertas + golden set + catálogos en Excel.

---

### Fase 1 — Base operativa sin IA (semanas 2–3)

Objetivo: que el equipo ya trabaje en HAL9MIL aunque todo sea manual. **Esta fase sola ya elimina el riesgo de olvidos.**

- [ ] Prerrequisito técnico: mover APScheduler a un componente **worker** en DO App Platform (o advisory locks) para que los jobs no corran duplicados con 2 workers de Gunicorn.
- [ ] Crear app `vacios/`: modelos `Naviera`, `Patio`, `PreAltaVacio`, `PreAltaEvento`, `Notificacion`; migraciones; admin.
- [ ] `vacios/iso6346.py` + normalización de BL + cálculo de fecha límite (con pruebas).
- [ ] `vacios/estados.py`: función única `transicionar()` con todas las reglas.
- [ ] Job `vacios_detectar_sin_aviso`.
- [ ] Vistas: tablero kanban, lista, detalle con bitácora, alta manual, captura de folio (`ManualGateway`).
- [ ] Sección "Vacíos" en el detalle de referencia.
- [ ] Grupo `Vacios` y permisos.
- [ ] Carga inicial de pre-altas abiertas que hoy lleva el equipo (import desde Excel).

**Criterios de aceptación**
- Todo contenedor de una referencia pagada en los últimos 30 días aparece en el tablero en ≤ 1 h.
- No se puede pasar a `TRASLADO_PROGRAMADO` sin folio ni a `CERRADA` sin EIR (probado).
- Un número de contenedor con dígito verificador inválido no se puede guardar.

---

### Fase 2 — Ingesta de correo + Jev + Claude (semanas 4–5)

Objetivo: los datos llegan solos.

- [ ] Extraer a `core/ia/` el cliente Jev, el cliente Claude y el almacenamiento privado que hoy viven en `glosa/` (sin cambiar comportamiento de glosa; correr sus pruebas).
- [ ] Modelos `CorreoEntrante` y `DocumentoVacio`.
- [ ] Webhook `/vacios/inbound/` (SendGrid Inbound Parse, Basic Auth, idempotente por `Message-ID`).
- [ ] Clasificación Jev de cuerpo + adjuntos con respaldo por palabras clave.
- [ ] Esquemas JSON de Claude: `NOTIFICACION_PREALTA`, `FACTURA_NAVIERA`, `EIR`, `CITA_PATIO`.
- [ ] `services_validacion.py` con reglas V1–V11 y cálculo de `confianza_match`.
- [ ] Cola de revisión con documento y campos lado a lado; reglas fallidas resaltadas.
- [ ] Job `vacios_reprocesar_atorados`.
- [ ] Pruebas con golden set (Claude simulado en CI, real en validación manual).

**Criterios de aceptación**
- Golden set: 100 % de números de contenedor extraídos correctos **o** enviados a revisión (0 errores que pasen solos a `LISTA`).
- El mismo correo reenviado dos veces no crea duplicados.
- Un EIR de otro contenedor no cierra la pre-alta.

**Piloto en sombra (2 semanas, en paralelo con Fase 3):** el sistema procesa correos reales pero el equipo sigue con su proceso; cada día se comparan diferencias. Solo al terminar sin errores se permite el avance automático a `LISTA`.

---

### Fase 3 — Notificaciones y alertas (semana 6)

- [ ] Modelo `Notificacion` con `clave_dedupe` y reintentos.
- [ ] Jobs `vacios_alertas_vencimiento`, `vacios_sin_eir`, `vacios_resumen_diario`.
- [ ] Plantillas WhatsApp aprobadas conectadas (`send_template`).
- [ ] Correo HTML de resumen diario (SendGrid).
- [ ] Comandos del bot: `vacio <cont>`, `vacios hoy`, `vacios vencidos`, `vacios revision`.
- [ ] Notificaciones in-app (badge en sidebar con pendientes de revisión).

**Criterios de aceptación**
- Ninguna alerta se envía dos veces aunque el job se ejecute dos veces.
- Todo contenedor a ≤ 1 día de vencer genera alerta a coordinadores.

---

### Fase 4 — Integración con Loginco / navieras (semanas 7–8, depende de la API)

- [ ] `LogincoApiGateway` con `Idempotency-Key`, backoff y manejo 4xx/5xx.
- [ ] Webhook `/vacios/api/webhook/loginco/` con firma HMAC y registro idempotente de eventos.
- [ ] Job `vacios_reconciliar_gateway`.
- [ ] `CorreoGateway` para navieras sin API: Claude redacta, **usuario aprueba**, SendGrid envía.
- [ ] Interruptor por naviera (`canal_prealta`) para migrar una por una.

**Criterios de aceptación**
- Reenviar la misma pre-alta no crea dos registros en Loginco.
- Una caída de la API deja las pre-altas en `PREALTA_ENVIADA` y se reconcilian solas al volver.

Si la API no está lista, esta fase se pospone sin afectar las demás: `ManualGateway` sigue funcionando.

---

### Fase 5 — Métricas, reporte y mejora continua (semanas 9–10)

- [ ] `vacios/metricas.py` y `/vacios/dashboard/` (cumplimiento de días libres, tiempos, % automático, precisión Jev, costo Claude, demoras evitadas).
- [ ] Sección "Vacíos" en el reporte semanal + `analizar_vacios_semanal()` con Claude.
- [ ] Comando `vacios_evaluar_golden` para medir precisión antes de cambiar prompts o modelo.
- [ ] Ajuste de umbrales: navieras con 100 % de exactitud sostenida pueden saltar revisión de V6/V7.
- [ ] Actualizar `context.md` con la app `vacios/`.

---

## 4. Cronograma

```mermaid
gantt
    title Pre-altas y vacíos — HAL9MIL
    dateFormat  YYYY-MM-DD
    axisFormat  %d/%m
    section Base
    F0 Descubrimiento y trámites     :f0, 2026-12-14, 5d
    F1 Base operativa sin IA         :f1, after f0, 10d
    section Automatización
    F2 Correo + Jev + Claude         :f2, after f1, 10d
    Piloto en sombra                 :p1, after f2, 10d
    F3 Notificaciones                :f3, after f2, 5d
    section Integración
    F4 Gateway Loginco (según API)   :f4, after f3, 10d
    F5 Métricas y reporte            :f5, after f4, 10d
```

> Considerar el periodo vacacional de fin de año: si la Fase 0 se cruza con el 24 dic – 6 ene, recorrer el calendario una semana.

---

## 5. Dónde se usa Claude y dónde Jev

| Uso | Herramienta | Modelo / config | Por qué |
|---|---|---|---|
| Clasificar correo y adjuntos | **Jev** | `JEV_AI_API_KEY` | Ya entrenado para documentos aduanales; se mide su precisión |
| Extraer datos de notificación, factura, EIR, cita | **Claude** | `IA_MODELO_EXTRACCION` (`claude-sonnet-5-5`), JSON outputs | Lectura de documentos heterogéneos de cada naviera |
| Redactar correo de solicitud de datos faltantes a la naviera | **Claude** | mismo modelo, plantilla fija | Ahorra tiempo; siempre aprobado por un usuario |
| Análisis semanal de vacíos | **Claude** | mismo modelo que los demás reportes | Consistencia con reporte actual |
| Decidir match, estado, alertas | **Python** | — | Determinista, auditable, cero alucinaciones |

Estimación de costo: 1 llamada de extracción por documento nuevo (las lecturas se reutilizan por hash). Con ~200–400 contenedores/mes el costo es bajo; se reporta real en el dashboard.

---

## 6. Controles para "cero errores"

La IA no puede garantizar cero errores; el diseño lo logra porque **nada sale hacia la naviera sin pasar reglas deterministas**, y lo dudoso siempre lo decide una persona:

1. **Dígito verificador ISO 6346** en cada número de contenedor, en toda entrada (correo, UI, Excel, API).
2. **Texto fuente obligatorio**: Claude debe citar dónde vio el número; si no aparece en el documento, se rechaza.
3. **Cruce triple** contenedor + BL + naviera contra CASA.
4. **Remitentes confiables** por dominio; correos de dominios desconocidos siempre a revisión.
5. **Una sola pre-alta activa por contenedor** (restricción en base de datos).
6. **Idempotencia** en correos, webhooks, API y notificaciones.
7. **Máquina de estados** que bloquea saltos (sin folio no hay traslado, sin EIR no hay cierre).
8. **Bitácora inmutable** de cada cambio con usuario y fuente.
9. **Piloto en sombra** antes de habilitar el avance automático.
10. **Golden set** que se corre antes de cualquier cambio de prompt/modelo.

---

## 7. Mejoras adicionales recomendadas

| Mejora | Beneficio | Esfuerzo |
|---|---|---|
| Scheduler en worker separado | Evita jobs y avisos duplicados (también afecta reportes actuales) | Bajo |
| Módulo común `core/ia/` | Glosa y vacíos comparten Jev/Claude sin duplicar código | Bajo |
| Catálogo de clientes con "devuelve por su cuenta" | Evita pre-altas innecesarias | Bajo |
| Captura de fecha de descarga real en `sync_agent` (si CASA u otra fuente la tiene) | Fecha límite exacta desde el día 1 | Medio |
| Portal/enlace para transportista (solo su contenedor, subir EIR por foto) | EIR llega en minutos, no días | Medio |
| Consulta ETA AAALAC Fonatrac ya existente para anticipar descargas | Planear patios antes del arribo | Bajo |
| Cálculo de demoras evitadas en pesos | Justifica el proyecto ante dirección | Bajo |

---

## 8. Riesgos

| Riesgo | Prob. | Impacto | Mitigación |
|---|---|---|---|
| API de Loginco se retrasa | Alta | Medio | `ManualGateway` desde el día 1; Fase 4 desacoplada |
| Formatos muy distintos por naviera | Media | Medio | Golden set por naviera; revisión humana hasta acumular exactitud |
| Meta tarda en aprobar plantillas | Media | Bajo | Trámite en Fase 0; correo como respaldo |
| El equipo sigue usando Excel paralelo | Media | Alto | Import inicial + tablero más rápido que el Excel + resumen diario |
| Fecha de inicio de días libres imprecisa (proxy `fecha_arribo`) | Alta | Medio | Marcar fuente en UI; documento de naviera la corrige; alertas conservadoras |
| Contenedor reutilizado en varias referencias | Media | Alto | Regla V5 + restricción de pre-alta activa única |

---

## 9. Responsables (propuesta)

| Actividad | Responsable | Apoyo |
|---|---|---|
| Desarrollo HAL9MIL | Tony (Xoyoc.NET) | — |
| Validación de flujo y golden set | Jefe de tráfico | Equipo de vacíos |
| Contrato y desarrollo de API | Equipo plataforma Loginco | Tony |
| Catálogos navieras/patios | Operaciones | — |
| Aprobación de plantillas WhatsApp | Tony | Admin Twilio/Meta |
| Piloto en sombra | Equipo de vacíos | Tony |

---

## 10. Siguientes pasos inmediatos

1. Revisar este plan y el spec con tráfico/operaciones y responder las 7 preguntas abiertas.
2. Juntar los documentos de muestra por naviera.
3. Enviar a Meta las 3 plantillas de WhatsApp.
4. Arrancar Fase 1 con el scheduler en worker y la app `vacios/`.
