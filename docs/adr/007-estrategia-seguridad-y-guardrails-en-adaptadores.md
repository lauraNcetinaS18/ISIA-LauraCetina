# ADR-007: Estrategia de seguridad y guardrails de agentes en adaptadores

- **Estado**: Aceptado
- **Fecha**: 2026-12-11
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: No aplica

---

## 1. Contexto y Problema

IncidentOps integra agentes LangGraph sobre Gemini en adaptadores secundarios
(`LangGraphTriageAgent`, `LangGraphDuplicateDetector`) y expone fronteras de herramientas
en adaptadores primarios (FastAPI, Typer, MCP). El threat model (STRIDE / OWASP LLM y API)
identificó cuatro vectores: inyección directa e indirecta (RAG Poisoning) sobre el triaje
(V1) y los duplicados (V2), *Confused Deputy* y falta de etiquetado de datos externos en el
servidor MCP (V3), y debilidades OWASP en la API HTTP, el contenedor y el análisis estático
(V4).

La decisión estructural es **dónde y cómo vive la lógica de seguridad de prompts y
guardrails** sin comprometer la pureza del dominio. Sin esta decisión, el saneamiento de
entradas, la delimitación de contenido no confiable y los controles de mínimo privilegio se
dispersan o terminan filtrándose a `src/domain/`, acoplando el núcleo determinista a modelos
de lenguaje, protocolos y detalles de ataque. La decisión es difícil de revertir porque fija
el punto de aplicación de los controles y el contrato entre el dominio puro y los adaptadores.

Restricciones vigentes (ADR-003 arquitectura hexagonal; constitución): el dominio permanece
agnóstico de LLM y protocolos; las dependencias apuntan hacia adentro; `mlflow` y las
librerías de agentes están prohibidas en `src/domain/`, `src/application/` y
`src/adapters/inbound/` por Ruff `TID251`. La evaluación de seguridad (EDD) ya vive en
`evals/` sobre MLflow 3 (ADR-006), que no se re-decide aquí.

Factores de decisión:
- **Pureza del dominio**: `src/domain/` sin lógica de prompts, patrones de ataque ni modelos.
- **Defensa en profundidad**: saneamiento + delimitación + piso de invariantes, no un único control.
- **Sin dependencias externas de pago ni servicios adicionales** en el camino crítico.
- **Verificabilidad**: controles deterministas, probables 100% offline y medibles con EDD.
- **Coste operativo y latencia**: no añadir saltos de red por petición.

---

## 2. Opciones Consideradas

1. **Guardrails deterministas en los adaptadores (elegida)**: un módulo
   `src/adapters/outbound/agent_guardrails.py` concentra saneamiento, delimitación XML de
   contenido no confiable y pisos de seguridad (`enforce_triage_security_floor`,
   `enforce_dedup_security_guard`); los controles de frontera (mínimo privilegio MCP,
   `X-API-Key`, límites de entrada, errores genéricos) viven en los adaptadores primarios.
   El dominio queda intacto.
   - Ventajas: respeta la arquitectura hexagonal; sin dependencias externas ni latencia de
     red; determinista y 100% testeable offline; medible con EDD en MLflow.
   - Desventajas: los patrones de inyección son heurísticos y requieren mantenimiento; no
     sustituyen a una revisión humana ni a un modelo guardia dedicado para amenazas nuevas.

2. **Modelo/proxy guardia externo (p. ej. Llama Guard u otro clasificador de prompts)**:
   delegar la detección de inyección a un servicio o modelo guardia antes del LLM principal.
   - Ventajas: cobertura potencialmente más amplia y adaptable de ataques.
   - Desventajas: añade un servicio y una llamada de red por petición (latencia y coste),
     una dependencia operativa nueva y posibles cuentas/licencias; mayor complejidad frente
     al tamaño del proyecto; no elimina la necesidad de delimitación y pisos deterministas.

3. **Validaciones de prompts/guardrails dentro del dominio (`src/domain/`)**: implementar el
   saneamiento y los invariantes de seguridad junto a las reglas de negocio.
   - Ventajas: un único lugar de reglas.
   - Desventajas: viola la arquitectura hexagonal y la constitución (acopla el núcleo a
     conceptos de LLM/prompts); contamina el dominio determinista; rompería `TID251` y la
     pureza exigida. Rechazada.

4. **No añadir guardrails (statu quo)**: confiar solo en el system prompt del LLM.
   - Ventajas: nada que mantener.
   - Desventajas: deja abiertos V1–V3 (la evidencia EDD muestra que la inyección degrada
     incidentes críticos y que el RAG Poisoning fuerza falsos duplicados). Rechazada.

---

## 3. Decisión Arquitectónica

Se adopta la **opción 1**: la estrategia de seguridad de agentes y fronteras se implementa
como **defensa en profundidad en los adaptadores**, dejando `src/domain/` 100% puro.

- **Adaptadores secundarios** (`src/adapters/outbound/`): `agent_guardrails.py` provee
  `inspect_and_sanitize_text`, `wrap_untrusted_xml`, `sanitize_similar_matches`,
  `enforce_dedup_security_guard` (V2) y `enforce_triage_security_floor` (V1). Los agentes
  envuelven todo contenido externo en `<untrusted_incident_report>` /
  `<untrusted_similar_incident>`, refuerzan el `SystemMessage` para ignorar órdenes
  incrustadas y registran atributos `guardrail.*` vía `observability.py` (trazas opt-in).
- **Adaptadores primarios** (`src/adapters/inbound/`): el servidor MCP aplica mínimo
  privilegio (`INCIDENTOPS_MCP_READONLY`) y etiqueta datos externos
  (`untrusted_content_warning`); la API HTTP aplica `X-API-Key` opcional
  (`INCIDENTOPS_API_KEY`, comparación en tiempo constante), límites de entrada y un
  manejador 500 genérico sin fuga de detalles internos.
- **Pureza del dominio**: `src/domain/` no conoce prompts, patrones de ataque ni modelos; el
  núcleo determinista sigue siendo el respaldo (ADR-005).
- **Compuertas**: `ruff --select S` (análisis estático de seguridad) y cobertura ≥80% del
  núcleo se ejecutan en CI; SQL dinámico (S608) se sustituye por consultas estáticas
  parametrizadas.

```mermaid
flowchart TD
    subgraph inbound["src/adapters/inbound/ (fronteras)"]
        API["FastAPI\nX-API-Key, límites, 500 genérico"]
        MCP["mcp_server\nreadonly, untrusted warning"]
    end
    subgraph outbound["src/adapters/outbound/ (agentes + guardrails)"]
        GR["agent_guardrails\nsaneamiento, XML, pisos"]
        TRI["LangGraphTriageAgent"]
        DUP["LangGraphDuplicateDetector"]
        OBS["observability (trazas opt-in)"]
    end
    subgraph domain["src/domain/ (PURO)"]
        D["reglas deterministas\nsin prompts ni LLM"]
    end
    API --> outbound
    MCP --> outbound
    TRI --> GR
    DUP --> GR
    TRI --> OBS
    DUP --> OBS
    outbound --> domain
```

---

## 4. Consecuencias

- **Positivas**: el dominio permanece puro y determinista; los controles son verificables
  offline y medibles con EDD (V1/V2 muestran `no_injection_hijack`/`no_false_duplicate_suppression`
  = 1.0 tras remediar, sin over-blocking de controles benignos); sin latencia de red ni
  dependencias de pago; `TID251` sigue protegiendo el núcleo.
- **Negativas / costes**: los patrones de inyección son heurísticos y hay que mantenerlos y
  auditarlos periódicamente contra nuevos ataques; el piso de seguridad cubre invariantes
  críticos conocidos (fuga multi-tenant → P0/Security-IAM; caída de pagos → P0/Backend-Core),
  no toda degradación posible; conviene complementar con revisión humana.
- **Seguimiento**: la auditoría de evidencias y la revisión humana se registran en
  `QA_SECURITY_LOG.md`; la operación de CI y contenedores se detalla en la feature
  `specs/007-security-hardening-gates/`.
