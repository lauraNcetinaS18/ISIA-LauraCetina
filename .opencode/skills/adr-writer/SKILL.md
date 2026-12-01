---
name: adr-writer
description: Úsala solo cuando se cree, revise o actualice un Architecture Decision Record (ADR/MADR) en docs/adr/ de IncidentOps; exige una sola decisión estructural por ADR, alternativas reales, registro append-only, metadatos correctos y Mermaid solo estructural.
---

# ADR Writer (IncidentOps)

Usa esta skill para redactar o revisar ADR en `docs/adr/`. Antes de escribir, lee
`docs/adr/000-template.md`, `.specify/memory/constitution.md`, `docs/constitution.md`,
`docs/adr/003-arquitectura-hexagonal.md` y los ADR existentes. La plantilla manda sobre
cualquier variante de MADR.

## 1. Decide si corresponde un ADR

- Un ADR registra **una sola decisión arquitectónica estructural y difícil de revertir**:
  fronteras entre capas, topología, contratos entre módulos, mecanismo de persistencia,
  integración entre canales o modelo de despliegue.
- Si hay varias decisiones independientes, crea varios ADR.
- No uses un ADR para bugs, refactorizaciones locales, detalles de implementación, tareas,
  comandos ni criterios funcionales.
- Antes de crear uno nuevo, busca un ADR que ya cubra la decisión. Si la cambia, redacta un
  ADR nuevo que reemplace al anterior; no reescribas el histórico.

## 2. Ubicación, nombre y plantilla

- Archivo: `docs/adr/NNN-titulo-corto.md`, con el siguiente número disponible.
- Título: `# ADR-NNN: Título Corto de la Decisión Arquitectónica`.
- Reutiliza la estructura de `docs/adr/000-template.md`:
  1. `## 1. Contexto y Problema`
  2. `## 2. Opciones Consideradas`
  3. `## 3. Decisión Arquitectónica`
  4. `## 4. Consecuencias y Trade-offs`
- No inventes secciones numeradas nuevas. Si necesitas factores de decisión, inclúyelos
  como lista dentro de `## 1`, no como una sección adicional.
- Escribe en español, con el mismo tono técnico y conciso de los ADR existentes.

## 3. Metadatos obligatorios

Usa el bloque de la plantilla, inmediatamente debajo del título:

```markdown
- **Estado**: Propuesto | Aceptado | Reemplazado por ADR-XXX
- **Fecha**: YYYY-MM-DD
- **Autor(es)**: Equipo o personas responsables
- **Reemplaza a**: ADR-XXX | No aplica
```

- `Estado`: usa solo los valores de la plantilla. No inventes estados nuevos.
- `Fecha`: fecha de la decisión, no la del borrador.
- `Autor(es)`: equipo o personas reales; evita atribuciones genéricas.
- `Reemplaza a`: identifica el ADR anterior exacto o escribe `No aplica`.
- `Reemplazado por`: en esta plantilla se expresa en `Estado` como
  `Reemplazado por ADR-XXX`; no agregues un campo duplicado salvo que la plantilla cambie.
- `Componentes Afectados` es opcional. Si lo usas, nombra fronteras estables
  (`src/domain/`, `src/application/services.py`, `src/adapters/outbound/`). No uses enlaces
  relativos, permalinks, números de línea, hashes de commit ni rutas efímeras.

## 4. Contenido mínimo

### Contexto y problema

- Explica la situación actual, la restricción que obliga a decidir y qué se rompe si no se
  decide.
- Declara explícitamente los **factores de decisión**: determinismo, acoplamiento,
  reversibilidad, verificabilidad, coste operativo, seguridad, rendimiento o restricciones
  constitucionales.
- Describe una sola decisión; no dupliques requisitos funcionales de `spec.md` ni tareas de
  `plan.md`.

### Opciones consideradas

- Presenta **al menos dos opciones arquitectónicas reales**, viables en este repositorio.
- Para cada una, incluye ventajas y desventajas auténticas; evita hombres de paja.
- Marca la opción elegida y las descartadas. Una opción puede ser el statu quo si es real.
- Conecta cada ventaja o desventaja con los factores de decisión.

### Decisión arquitectónica

- Indica qué opción se elige y por qué, usando los factores de decisión.
- Describe la frontera resultante: qué depende de qué, qué queda dentro y qué queda fuera.
- No incluyas pasos de implementación, listas de comandos ni tareas tácticas.
- Los diagramas Mermaid son opcionales y **solo estructurales**: fronteras, capas,
  dependencias o topología de componentes. No diagrames algoritmos, secuencias de llamadas,
  estados de negocio ni pasos de código.

### Consecuencias y trade-offs

- Registra consecuencias positivas, negativas y compromisos asumidos.
- Indica riesgos, costes de migración y condiciones futuras que podrían reabrir la decisión.
- Si hace falta una decisión posterior, refersela como futuro ADR; no la conviertas en tarea.

## 5. Registro append-only

- Nunca modifiques el cuerpo de un ADR aceptado.
- Para cambiar una decisión, crea un ADR nuevo con `Reemplaza a: ADR-XXX`.
- La única modificación retroactiva permitida es cambiar el `Estado` del ADR anterior a
  `Reemplazado por ADR-YYY`; no reescribas su contexto, opciones, decisión ni consecuencias.

## 6. Límites de contenido

- No copies escenarios BDD ni criterios funcionales de `spec.md`.
- No copies listas de archivos ni tareas de `plan.md`.
- No incluyas comandos de verificación, instrucciones de despliegue ni checklists tácticas.
- No uses el ADR como inventario de cambios; describe la decisión y su frontera.
- No inventes componentes, restricciones o alternativas que no existan en el repositorio.

## 7. Revisión rápida

Antes de entregar un ADR, verifica:

- [ ] Hay una sola decisión estructural.
- [ ] Se reutilizó la plantilla MADR del repositorio.
- [ ] Hay al menos dos opciones reales con ventajas y desventajas.
- [ ] Contexto, factores, decisión y consecuencias están conectados.
- [ ] Los metadatos son correctos y el estado es coherente con el histórico.
- [ ] No se modificó ningún ADR aceptado, salvo el estado de reemplazo.
- [ ] No hay BDD, tareas, comandos ni listas de archivos duplicados.
- [ ] `Componentes Afectados`, si existe, usa nombres estables y sin enlaces frágiles.
- [ ] Los Mermaid, si existen, son estructurales y aportan claridad.
