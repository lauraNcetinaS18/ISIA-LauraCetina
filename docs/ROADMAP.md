# Roadmap — IncidentOps

Hitos de evolución de producto y operaciones, en orden incremental.

| ID | Hito | Objetivo / cierre |
|---|---|---|
| H001 | Triaje multi-interfaz | Clasificar y enrutar reportes de forma determinista, sin persistencia, con consumo inmediato desde web y terminal. |
| H002 | Resumen de incidentes activos | Consultar incidentes activos e incumplimientos de SLA, con filtrado por componente, desde web y terminal. |
| H003 | Ciclo de vida, duplicados y SLA | Registrar incidentes entrantes de forma persistente, alertar si existe otro equivalente abierto y auditar el SLA en cualquier instante de referencia. |
| H004 | Persistencia relacional dedicada y runtime en contenedores | Ejecutar el servicio de forma reproducible en contenedores con base de datos relacional dedicada y verificación operativa real de conectividad. |
| H005 | Triaje agéntico con respaldo determinista | Sustituir las reglas literales de severidad, componente, equipo y clave de correlación por un agente que use incidentes similares del historial como referencia, preservando el motor determinista como respaldo automático en todos los canales (REST, CLI y MCP). |
| H006 | Evaluación Sistemática de Agentes (Graders & Evals) | Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas heredados frente a los agentes LangGraph, mediante métricas exactas de clasificación y evaluación de la calidad de las justificaciones con LLM-as-a-Judge, sobre MLflow 3 autohospedado con infraestructura aislada mediante Docker Compose y el perfil `eval`. |
| H007 | Endurecimiento de Seguridad en Adaptadores y Quality Gates | Cerrar los cuatro vectores del threat model (V1–V4) aplicando defensa en profundidad en los adaptadores: saneamiento y delimitación XML del contenido externo no confiable en los agentes LangGraph (triaje y duplicados) con pisos de seguridad que preservan invariantes críticos ante inyección directa y RAG Poisoning; mínimo privilegio y etiquetado de datos no confiables en el servidor MCP; autenticación opcional por `X-API-Key`, límites de entrada y errores 500 genéricos en la API HTTP; contenedor no-root; y compuertas de calidad en CI (cobertura ≥80% y análisis estático de seguridad `ruff --select S`), manteniendo `src/domain/` 100% puro. |
