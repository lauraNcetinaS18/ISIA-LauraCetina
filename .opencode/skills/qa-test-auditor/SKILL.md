---
name: qa-test-auditor
description: Úsala para escribir y auditar pruebas de IncidentOps con TDD guiado por contratos y cobertura real ≥80% sobre src/domain/ y src/application/. Exige casos borde derivados de la especificación antes de tocar la implementación y detecta "pruebas engañosas" (Reward Hacking): aserciones vacías, mocks que reemplazan la lógica bajo prueba, ausencia de casos límite/inválidos y pruebas que pasarían aunque se invierta una regla de negocio.
---

# QA Test Auditor (IncidentOps)

Trabaja con **TDD guiado por contratos**: escribe los casos borde en fase RED a partir de
la especificación/contrato (`specs/`, `docs/adr/`, docstrings) **antes** de tocar la
implementación, y audita que las pruebas midan reglas reales, no métricas infladas.

## 1. Contratos de referencia

- **SLA** (`src/domain/sla_calculator.py`, ADR-002): P0/P1 = 24/7; P2/P3 = L-V 08:00-18:00
  (600 min/día, fin de semana 0). Breach = `elapsed > max`; escalamiento requiere
  `status != RESOLVED` y (`is_breached` o `elapsed >= 75%`), y se mantiene tras el breach.
- **Triaje** (`src/domain/triage_rules.py`): clasifica por impacto real, nunca por palabras
  como `hoy`/`urgente`; HTTP 502 en la pasarela de pagos → P0 y
  `payments-gateway:http-502-outage`. Equipos válidos: Backend-Core, Platform-SRE, Data-DBA,
  Security-IAM.
- **Servicio** (`src/application/services.py`): `ValidationError`, `IncidentNotFoundError`,
  `RepositoryNotConfiguredError`, creación con duplicados y `search_similar_incidents`.

## 2. Cuatro señales de "prueba engañosa" (Reward Hacking) a auditar

Rechaza o corrige cualquier prueba que caiga en:

- **(a) Aserción vacía o trivial**: `assert res is not None`, `assert True`, sin comparar el
  valor real contra el esperado por el contrato.
- **(b) Mock que reemplaza la lógica bajo prueba**: *mockear* la propia función/regla que se
  dice estar probando (solo se permiten dobles de dependencias externas: red, DB, Gemini).
- **(c) Ausencia de casos límite/inválidos**: faltan fronteras (75% exacto de SLA, fin de
  semana, inputs vacíos, IDs duplicados, zona horaria).
- **(d) Prueba que pasaría aunque se invierta la regla**: si cambiar `>` por `>=` o P2 por P0
  no rompe la prueba, la prueba no valida la regla.

## 3. Cobertura real ≥80%

Mide con `pytest-cov` sobre el núcleo de negocio:

```bash
uv run pytest -v --cov=src/domain --cov=src/application --cov-report=term-missing --cov-fail-under=80
```

Revisa las líneas `Missing` y añade casos borde reales que las cubran; no persigas el número
con pruebas triviales. La cobertura alta con pruebas engañosas es peor que la cobertura baja
honesta: documenta explícitamente qué regla valida cada caso borde nuevo.
