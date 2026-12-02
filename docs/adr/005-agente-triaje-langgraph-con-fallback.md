# ADR-005: Agente de Triaje LangGraph con Respaldo Determinista

- **Estado**: Aceptado
- **Fecha**: 2026-12-01
- **Autor(es)**: Equipo IncidentOps — Semana 3 (ISIA)
- **Reemplaza a**: ADR-003 (parcialmente: la restricción «motor de triaje exclusivamente determinista por reglas»)
- **Reemplazado por**: No aplica

---

## 1. Contexto y Problema

El motor de triaje de `src/domain/triage_rules.py` clasifica severidad, componente, equipo
de guardia y clave de correlación con reglas léxicas `if/elif` sobre el texto del reporte.
Esa estrategia tiene límites estructurales ya observados: un reporte parafraseado que no usa
las palabras clave (un fallo de cobros descrito como «no se puede finalizar la compra en el
checkout», sin «502» ni «pasarela») se clasifica mal; una palabra aislada como «hoy» o
«urgente» infla la severidad de una cuenta individual; y una fuga de datos entre
organizaciones (IDOR por `tenant_id`) no se detecta como riesgo de seguridad porque no
contiene los términos que la regla espera. Al mismo tiempo, el servicio debe seguir
respondiendo cuando no hay red, no hay cuota de LLM o falta `GEMINI_API_KEY`.

La decisión estructural es **dónde vive la inteligencia de clasificación y cómo se garantiza
la disponibilidad determinista**. Es difícil de revertir porque fija un puerto nuevo en la
aplicación, el lugar de la dependencia de LLM y el contrato de respuesta que consumen REST,
CLI y MCP. ADR-003 estableció que el dominio es puro y determinista; esta decisión debe
ampliarlo sin romper esa frontera ni perder el comportamiento verificable de las Semanas 1–2.

Restricciones vigentes: el dominio no importa frameworks, drivers ni SDKs de LLM; el triaje
debe seguir siendo reproducible y 100% probable offline; cualquier clasificador con IA debe
tener un respaldo determinista garantizado; los contratos previos no deben romperse.

---

## 2. Opciones Consideradas

1. **Opción A — Reemplazar `triage_rules.py` dentro de `src/domain/` acoplando el LLM al dominio**
   - Ventajas: un único punto de clasificación; no aparece un puerto nuevo; menos
     indirección aparente a corto plazo.
   - Desventajas: viola ADR-003 al importar `langchain-google-genai`/LangGraph en el núcleo;
     el dominio deja de ser puro, determinista y probable sin red; se pierde el respaldo
     cuando falta la clave o la cuota; las pruebas del dominio pasarían a depender de un
     servicio externo. Rompe la frontera hexagonal. **Descartada.**

2. **Opción B — `TriageClassifierPort` en la aplicación, regla determinista en el dominio y agente LangGraph en un adaptador outbound** ✅
   - Ventajas: el dominio conserva `classify_incident_report` como baseline puro y como
     mecanismo de respaldo; el agente con IA (`LangGraphTriageAgent`) vive en
     `src/adapters/outbound/` detrás del puerto, junto a los demás adaptadores de salida;
     reutiliza `IncidentSemanticSearchPort` para recuperar incidentes históricos similares
     como contexto; el fallback a `RuleBasedTriageClassifier` es automático y verificable;
     REST, CLI y MCP consumen el mismo `IncidentService` sin conocer el motor activo; las
     pruebas son 100% offline con dobles.
   - Desventajas: añade un puerto y un adaptador nuevos; hay dos caminos de clasificación
     (agéntico y determinista) que deben converger en el mismo contrato `TriageResult`;
     exige disciplina para que el resultado del LLM se valide contra los literales de dominio
     antes de aceptarlo.

---

## 3. Decisión Arquitectónica

Se elige la **Opción B**. La inteligencia de clasificación se mueve detrás de un puerto de
aplicación nuevo, `TriageClassifierPort`, con dos implementaciones que devuelven el mismo
`TriageResult`:

- `RuleBasedTriageClassifier` (adaptador que envuelve el `classify_incident_report` del
  dominio) es el baseline determinista y el mecanismo de respaldo.
- `LangGraphTriageAgent` (adaptador outbound) construye un grafo de estados que recupera
  incidentes históricos similares vía `IncidentSemanticSearchPort`, razona la clasificación
  con Gemini y cae automáticamente al baseline ante error, timeout, ausencia de
  `GEMINI_API_KEY` o un resultado fuera de los literales válidos (`SeverityLevel`,
  `TeamName`).

El dominio permanece 100% puro y determinista: no importa LangGraph, `langchain_*` ni MCP, y
`classify_incident_report` sigue intacto. `IncidentService` recibe opcionalmente el
clasificador; si no se inyecta, usa el baseline del dominio como hasta ahora (compatibilidad
hacia atrás). La fábrica inyecta `LangGraphTriageAgent` cuando existe `GEMINI_API_KEY` y el
baseline cuando falta.

Esta decisión reemplaza **parcialmente** la restricción de ADR-003 / `docs/constitution.md`
«motor de triaje exclusivamente determinista por reglas»: el motor determinista deja de ser
el único clasificador y pasa a ser el baseline y el respaldo garantizado detrás del puerto.
El resto de ADR-003 (frontera hexagonal, dominio puro) permanece vigente. El registro es
append-only: no se reescribe el cuerpo de ADR-003.

```mermaid
flowchart LR
    subgraph Inbound["Adaptadores primarios"]
        Rest["REST / FastAPI"]
        Cli["CLI / Typer"]
        Mcp["MCP / stdio"]
    end
    subgraph App["Aplicación"]
        Service["IncidentService"]
        PortT["TriageClassifierPort"]
        PortS["IncidentSemanticSearchPort"]
    end
    subgraph Domain["Dominio puro"]
        Rules["classify_incident_report"]
    end
    subgraph Outbound["Adaptadores secundarios"]
        Rule["RuleBasedTriageClassifier"]
        Agent["LangGraphTriageAgent<br/>(Gemini + LangGraph)"]
        Store["PgVectorIncidentSemanticStore"]
    end

    Rest --> Service
    Cli --> Service
    Mcp --> Service
    Service --> PortT
    Service --> PortS
    Rule -. implementa .-> PortT
    Agent -. implementa .-> PortT
    Store -. implementa .-> PortS
    Rule --> Rules
    Agent --> Rules
    Agent --> PortS
```

Las flechas continuas son dependencias de código; las discontinuas, implementación de un
puerto. Ninguna flecha entra al dominio desde un adaptador: `RuleBasedTriageClassifier` y
`LangGraphTriageAgent` usan la función pura del dominio, pero el dominio no los conoce.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: el triaje entiende reportes parafraseados y detecta riesgos de seguridad que
  la regla léxica no veía; el historial de incidentes similares aporta contexto sin playbooks
  externos; la disponibilidad determinista queda garantizada por el fallback; el dominio sigue
  puro y probable offline; REST, CLI y MCP exponen `strategy` y `similar_incident_ids` sin
  conocer el motor; añadir otro clasificador futuro solo requiere implementar el puerto.
- **Negativas / Trade-offs**: hay dos rutas de clasificación que deben mantener el mismo
  contrato; el resultado del LLM debe validarse contra los literales de dominio antes de
  aceptarse, o se degrada a fallback; se asume dependencia de `langchain-google-genai` y
  LangGraph, confinada al adaptador outbound; la calidad del triaje agéntico depende de la
  cuota y latencia de Gemini, mitigadas por el respaldo.
- **Condiciones que reabrirían la decisión**: necesidad de un proveedor de LLM distinto o
  local, requisito de reentrenar/afinar un clasificador propio, o un cambio del contrato
  `TriageResult` que afecte a los adaptadores primarios. Cualquiera se registraría en un ADR
  posterior, no editando este.
