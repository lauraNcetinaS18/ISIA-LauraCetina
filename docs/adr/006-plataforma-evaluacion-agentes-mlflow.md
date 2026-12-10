# ADR-006: Plataforma autohospedada para evaluación de agentes con MLflow 3

- **Estado**: Aceptado
- **Fecha**: 2026-12-10
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: No aplica

---

## 1. Contexto y Problema

El Hito H005 introduce triaje agéntico con respaldo determinista (ADR-005) y el repositorio ya cuenta con un módulo `evals/` externo al núcleo para ejecutar evaluaciones. IncidentOps necesita una plataforma para evaluar de forma reproducible a los agentes LangGraph y comparar su desempeño frente a los clasificadores deterministas heredados, combinando métricas exactas de clasificación y evaluación de la calidad de las justificaciones.

La decisión estructural es qué plataforma de evaluación se adopta y qué frontera la separa del núcleo de negocio y de la operación. Sin esta decisión, la evaluación queda como un proceso ad hoc no reproducible; las librerías de evaluación pueden filtrarse a `src/domain/` o `src/application/`; o se corre el riesgo de contaminar la base de datos operativa (`db`, `incidentops`) con datos y ejecuciones de evaluación. La decisión es difícil de revertir porque fija el runtime de evaluación, el modelo de registro de experimentos y la integración de `evals/` con la infraestructura.

Restricciones vigentes: la evaluación no debe acoplar librerías de evaluación al dominio ni a la aplicación; no debe modificar la base de datos operativa; y se debe evitar depender de licencias pagas o cuentas externas. La arquitectura hexagonal (ADR-003) exige que las dependencias apunten hacia adentro y que el dominio permanezca agnóstico de frameworks y servicios externos.

Factores de decisión:

- **Reproducibilidad**: ejecutar la misma suite de evaluación con resultados comparables entre corridas.
- **Aislamiento arquitectónico**: mantener `evals/` y la plataforma de evaluación fuera de `src/domain/` y `src/application/`.
- **Aislamiento de datos**: no leer ni escribir la base operativa; usar un corpus de evaluación separado.
- **Licenciamiento y soberanía**: sin licencias pagas, sin cuentas externas obligatorias y con control local de los datos.
- **Complejidad operativa**: despliegue simple, activable solo cuando se necesita evaluar.
- **Ajuste técnico**: soporte para métricas exactas y LLM-as-a-Judge integrado al flujo Python/`uv` del proyecto.

---

## 2. Opciones Consideradas

1. **Opción A — MLflow 3 autohospedado** ✅
   - Ventajas: cubre el flujo requerido con `mlflow.genai.evaluate()`, decorador `@scorer` para métricas exactas/personalizadas y `make_judge` para LLM-as-a-Judge; el tracking de experimentos, corridas y artefactos es reproducible y local. Se despliega como un único contenedor oficial (`ghcr.io/mlflow/mlflow:v3.18.0`) bajo `profiles: ["eval"]`, con backend SQLite persistente en volumen, sin tocar `db`. Código abierto (Apache 2.0), sin licencia paga ni cuenta externa; integración natural con Python y `uv`.
   - Desventajas: añade un servicio y un volumen a mantener; el backend SQLite es adecuado para uso local/de equipo pequeño, pero no para alta concurrencia ni alta disponibilidad multiusuario; `make_judge` con Gemini introduce una dependencia externa solo durante la ejecución del juez.

2. **Opción B — LangSmith**
   - Ventajas: buena experiencia de trazado y evaluación para LangChain/LangGraph; operación de infraestructura propia baja en su modalidad SaaS; SDK maduro para flujos de agentes.
   - Desventajas: el uso sostenido y las capacidades completas dependen de cuenta/plan comercial; envía datos de evaluación fuera del entorno controlado; contradice la restricción de evitar licencias pagas o cuentas externas. La modalidad autohospedada/empresarial no es el camino mínimo ni elimina la dependencia contractual.

3. **Opción C — Arize Phoenix**
   - Ventajas: proyecto open source autohospedable, con observabilidad y evaluación de LLMs; buen soporte de trazas y flujos basados en OpenTelemetry; puede ejecutarse en contenedor.
   - Desventajas: su modelo de integración se orienta más a instrumentación/tracing que al flujo `evaluate()` con scorers ya planteado en `evals/`; exige adaptar convenciones y superficie de evaluación. Aporta más componentes conceptuales de los necesarios para una suite reproducible y aislada por perfil.

4. **Opción D — Langfuse autohospedado**
   - Ventajas: plataforma open source autohospedable con trazas, evaluaciones y gestión de prompts; útil para observabilidad continua de aplicaciones LLM.
   - Desventajas: el despliegue autohospedado realista incorpora mayor huella operativa (servicios/configuración adicionales según modo) que un contenedor único; su modelo de proyectos/trazas/puntajes exige más adaptación que el flujo directo de evaluación por corridas. Mayor complejidad de operación para el alcance actual de evaluaciones offline aisladas.

---

## 3. Decisión Arquitectónica

Se elige la **Opción A: MLflow 3 autohospedado**. La plataforma de evaluación se ubica fuera del núcleo de negocio: `evals/` es un módulo externo que consume contratos/superficies públicas de los adaptadores y registra resultados en MLflow, sin que `src/domain/` ni `src/application/` importen MLflow ni librerías de evaluación. La infraestructura de evaluación se aísla mediante el perfil `eval` de Docker Compose y no modifica la base de datos operativa.

La decisión concreta de runtime e integración es:

- Imagen oficial `ghcr.io/mlflow/mlflow:v3.18.0` en el servicio `mlflow`, activable solo con `profiles: ["eval"]`.
- Backend de tracking persistente en SQLite (`sqlite:////mlflow/mlflow.db`) y artefactos servidos en volumen (`mlflow_data`), sin servicio adicional de base de datos para MLflow.
- Integración con `db-eval` (`postgres: pgvector/pgvector:pg16`, base `incidentops_eval`, volumen separado) como corpus aislado de evaluación; `db` operativa (`incidentops`) no participa en la evaluación.
- SDK `mlflow.genai.evaluate()` como punto de entrada de la suite; métricas exactas y personalizadas con decorador `@scorer`; evaluación de calidad de justificaciones con `make_judge` respaldado por Gemini, configurado por entorno fuera del dominio.

```mermaid
flowchart TB
    subgraph Negocio["Núcleo de negocio (sin dependencias de evaluación)"]
        direction TB
        Domain["src/domain/\nreglas puras + modelos"]
        App["src/application/\nIncidentService + puertos"]
        Adapters["src/adapters/\ninbound / outbound"]
        Adapters --> App --> Domain
    end

    subgraph Operativo["Runtime operativo (siempre disponible)"]
        DB[("db operativa\nPostgreSQL + pgvector\nincidentops")]
        API["api / CLI / MCP\nadaptadores inbound"]
        API --> Adapters
        DB -.->|"persistencia operativa"| Adapters
    end

    subgraph EvalProfile["Infraestructura de evaluación (Docker Compose profile: eval)"]
        DBEval[("db-eval\nPostgreSQL + pgvector\nincidentops_eval\ncorpus aislado")]
        MLflow["contenedor MLflow\nghcr.io/mlflow/mlflow:v3.18.0\nbackend SQLite persistente + artifacts"]
    end

    Evals["evals/\nmódulo externo de evaluación\ndatasets + scorers + mlflow.genai.evaluate()"]

    Evals -->|"invoca contratos públicos / adaptadores"| Adapters
    Evals -->|"lee/escribe corpus de evaluación"| DBEval
    Evals -->|"registra runs, métricas y juicios"| MLflow
```

Las flechas continuas representan dependencias/invocaciones de evaluación o de aplicación; la flecha discontinua representa persistencia operativa. No existe conexión desde la infraestructura `eval` hacia la base operativa.

---

## 4. Consecuencias y Trade-offs

- Positivas: la evaluación de agentes LangGraph queda reproducible y comparable frente al baseline determinista, con métricas exactas y juicio de justificaciones en una misma suite. La plataforma es open source, autohospedada y sin costo por licencia ni cuenta externa. El aislamiento por `profiles: ["eval"]` evita costo operativo por defecto y mantiene la DB operativa intacta. La frontera preserva ADR-003 y la constitución: `evals/` y MLflow permanecen fuera de `src/domain/` y `src/application/`.
- Negativas / Trade-offs: se incorpora un servicio y un volumen adicional de infraestructura. El backend SQLite de MLflow es suficiente para evaluación local/de equipo pequeño, pero limita concurrencia y alta disponibilidad; escalar a un backend compartido exigiría una decisión posterior. `make_judge` con Gemini depende de configuración externa al ejecutar el juez (API key/modelo), por lo que las corridas con juez no son completamente offline; las métricas exactas con `@scorer` sí pueden ejecutarse sin juez externo. Existe riesgo de erosión de frontera si `evals/` importa internos del dominio en lugar de contratos públicos; esto debe controlarse en revisión.
