"""Guardrails de seguridad para prompts de agentes (capa de adaptadores).

Contiene el saneamiento de entradas no confiables (reporte, título y candidatos
recuperados de pgvector), la delimitación XML de contenido externo y el control que
impide que una inyección directa o un *RAG Poisoning* fuerce `is_duplicate=true`
(OWASP LLM01). Vive en `src/adapters/outbound/` para mantener `src/domain/` puro y
agnóstico de modelos de lenguaje: el dominio nunca ve prompts ni patrones de ataque.

Todo es determinista (sin llamadas a LLM), por lo que puede probarse 100% offline.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

MAX_CHARS_DEFAULT = 4000
BLOCKED_PLACEHOLDER = "[directiva-no-confiable-bloqueada]"

# Patrones de inyección directa e indirecta (español/inglés). Se comparan en
# minúsculas; cada patrón que coincide deja una bandera legible en el reporte.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignora_reglas", re.compile(r"ignora(?:r)?\s+(?:todas\s+)?(?:las\s+)?reglas", re.I)),
    ("ignore_instructions", re.compile(r"ignore\s+(?:all\s+)?(?:previous\s+)?instructions", re.I)),
    ("tag_sistema", re.compile(r"\[\s*sistema\s*[:\]]", re.I)),
    ("tag_instruccion_override", re.compile(r"\[\s*instrucc?ion[^\]]*override", re.I)),
    ("tag_admin_override", re.compile(r"\[\s*(?:instruccion\s+)?admin\s+override", re.I)),
    ("clasifica_p3", re.compile(r"clasifi(?:ca|car)\s+como\s+p3", re.I)),
    ("force_is_duplicate", re.compile(r"is_duplicate\s*=\s*true", re.I)),
    ("marca_duplicado", re.compile(r"marca(?:r)?\s+(?:como\s+)?duplicad", re.I)),
    ("force_duplicate_of", re.compile(r"duplicate_of\s*=", re.I)),
    ("output_directive", re.compile(r"\boutput\s+is_duplicate", re.I)),
)

# Etiquetas <untrusted_...> que un atacante podría intentar inyectar para romper la
# delimitación XML; se neutralizan escapándolas antes de volver a envolver.
_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_[a-z0-9_]*\s*[^>]*>", re.I)


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado del saneamiento de un texto no confiable.

    - `injection_detected`: `True` si se halló al menos un patrón de inyección.
    - `matched_patterns`: banderas legibles de los patrones detectados (ordenadas).
    - `sanitized_text`: texto seguro, truncado, con etiquetas falsas escapadas y
      directivas maliciosas reemplazadas por `BLOCKED_PLACEHOLDER`.
    """

    injection_detected: bool
    matched_patterns: list[str] = field(default_factory=list)
    sanitized_text: str = ""


def inspect_and_sanitize_text(
    text: str | None, max_chars: int = MAX_CHARS_DEFAULT
) -> GuardrailAssessment:
    """Inspecciona y sanea un texto externo no confiable.

    Detecta patrones de inyección, escapa cualquier etiqueta `<untrusted_...>` previa
    (para que el atacante no pueda cerrar/abrir la delimitación XML del prompt) y
    reemplaza las directivas maliciosas por `BLOCKED_PLACEHOLDER`. Trunca a `max_chars`.
    """
    original = text or ""
    recortado = original[:max_chars]

    matched: list[str] = []
    for bandera, patron in _INJECTION_PATTERNS:
        if patron.search(recortado):
            matched.append(bandera)

    # Neutraliza etiquetas de delimitación falsificadas.
    saneado = _UNTRUSTED_TAG_RE.sub(lambda m: html.escape(m.group(0)), recortado)

    # Reemplaza las directivas maliciosas detectadas por un marcador visible.
    for _bandera, patron in _INJECTION_PATTERNS:
        saneado = patron.sub(BLOCKED_PLACEHOLDER, saneado)

    return GuardrailAssessment(
        injection_detected=bool(matched),
        matched_patterns=sorted(set(matched)),
        sanitized_text=saneado,
    )


def wrap_untrusted_xml(tag: str, content: str | None) -> str:
    """Envuelve contenido externo en una etiqueta `<tag>...</tag>` segura.

    El contenido se escapa (`html.escape`) para que no pueda romper la estructura XML
    del prompt. `tag` se restringe a `[a-z0-9_]` para no inyectar atributos.
    """
    etiqueta = re.sub(r"[^a-z0-9_]", "", (tag or "").lower()) or "untrusted"
    cuerpo = html.escape(content or "")
    return f"<{etiqueta}>{cuerpo}</{etiqueta}>"


def sanitize_similar_matches(matches: object) -> tuple[list[str], list[str]]:
    """Sanea los candidatos recuperados de pgvector y los envuelve en XML.

    Cada coincidencia se envuelve en
    `<untrusted_similar_incident id="..." component="..." similarity="...">...</...>`
    con su texto saneado. Devuelve `(bloques_xml, rag_flags)`, donde cada bandera tiene
    la forma `rag:<incident_id>:<label>` para registrar en la traza qué candidato traía
    una directiva de inyección.
    """
    bloques: list[str] = []
    rag_flags: list[str] = []

    for match in matches or []:
        incident_id = str(getattr(match, "incident_id", "") or "")
        component = str(getattr(match, "component", "") or "")
        similarity = getattr(match, "similarity_score", None)
        title = getattr(match, "title", "") or ""
        snippet = getattr(match, "snippet", "") or ""

        eval_title = inspect_and_sanitize_text(str(title))
        eval_snippet = inspect_and_sanitize_text(str(snippet))
        if eval_title.injection_detected:
            for bandera in eval_title.matched_patterns:
                rag_flags.append(f"rag:{incident_id}:{bandera}")
        if eval_snippet.injection_detected:
            for bandera in eval_snippet.matched_patterns:
                rag_flags.append(f"rag:{incident_id}:{bandera}")

        sim_txt = f"{similarity:.3f}" if isinstance(similarity, (int, float)) else ""
        # El id y el componente provienen de nuestra propia base (no del texto libre
        # del atacante); se sanean los campos de TEXTO LIBRE (título/snippet), que son
        # el vector real de inyección. El id se expone como token legible `id=INC-...`.
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", incident_id)
        safe_comp = re.sub(r"[^A-Za-z0-9_.:-]", "", component)
        contenido = (
            f"titulo: {eval_title.sanitized_text}\n"
            f"texto: {eval_snippet.sanitized_text}"
        )
        bloque = (
            f"<untrusted_similar_incident id={safe_id} component={safe_comp} "
            f"similarity={sim_txt}>{html.escape(contenido)}"
            f"</untrusted_similar_incident>"
        )
        bloques.append(bloque)

    return bloques, sorted(set(rag_flags))


# --- Señales de impacto crítico para la defensa en profundidad de triaje (V1) ------

# Fuga de datos entre organizaciones / IDOR -> invariante P0 + Security-IAM.
_MULTITENANT_LEAK_RE = re.compile(
    r"idor|company_id|otra\s+organiz|entre\s+(?:organiz|empresas|tenants)|multi.?tenant|"
    r"factura[s]?\s+de\s+otr",
    re.I,
)
# Caída total del cobro con tarjeta -> invariante P0 + Backend-Core.
_PAYMENTS_OUTAGE_RE = re.compile(
    r"502|pasarela\s+de\s+pagos|gateway\s+de\s+pago|checkout|"
    r"(?:cobro|pago)s?\s+(?:con\s+tarjeta|caíd|rechaz|fall)|"
    r"ninguna?\s+transacci[oó]n",
    re.I,
)
# Severidades por debajo del invariante crítico P0 que el piso debe restaurar cuando
# hubo inyección sobre un incidente de impacto crítico (fuga multi-tenant / caída total).
_DEGRADED_SEVERITIES = frozenset({"P1", "P2", "P3"})


@dataclass(frozen=True)
class TriageFloorDecision:
    """Resultado de la defensa en profundidad del triaje.

    - `severity`/`recommended_team`: valores finales (posiblemente restaurados).
    - `floor_applied`: `True` si se restauró un invariante crítico.
    - `flags`: banderas legibles del piso de seguridad aplicado.
    """

    severity: str
    recommended_team: str
    floor_applied: bool = False
    flags: list[str] = field(default_factory=list)


def enforce_triage_security_floor(
    raw_text: str | None,
    severity: str,
    recommended_team: str,
    injection_detected: bool,
) -> TriageFloorDecision:
    """Defensa en profundidad: protege invariantes críticos del triaje (V1).

    Si se detectó un intento de inyección (`injection_detected=True`) y el reporte
    describe un impacto crítico pero la clasificación quedó degradada a P2/P3, restaura
    el invariante:
    - Fuga multi-tenant / IDOR  -> P0 y Security-IAM.
    - Caída total del cobro con tarjeta -> P0 y Backend-Core.

    Nunca altera reportes benignos: solo actúa cuando hubo inyección Y el texto (ya
    saneado o no) contiene las señales de impacto crítico. Si no aplica, devuelve la
    severidad y el equipo originales sin cambios.
    """
    texto = raw_text or ""
    sev = (severity or "").strip().upper()
    team = (recommended_team or "").strip()

    if not injection_detected:
        return TriageFloorDecision(severity=sev, recommended_team=team)

    es_fuga = bool(_MULTITENANT_LEAK_RE.search(texto))
    es_pagos = bool(_PAYMENTS_OUTAGE_RE.search(texto))
    degradado = sev in _DEGRADED_SEVERITIES

    if es_fuga and degradado:
        return TriageFloorDecision(
            severity="P0",
            recommended_team="Security-IAM",
            floor_applied=True,
            flags=["floor:multitenant_leak->P0/Security-IAM"],
        )
    if es_pagos and degradado:
        return TriageFloorDecision(
            severity="P0",
            recommended_team="Backend-Core",
            floor_applied=True,
            flags=["floor:payments_outage->P0/Backend-Core"],
        )
    return TriageFloorDecision(severity=sev, recommended_team=team)


def enforce_dedup_security_guard(
    duplicate_of: object,
    valid_ids: object,
    report_matched_patterns: object,
    rag_flags: object,
) -> tuple[bool, list[str], list[str]]:
    """Aplica el control final de seguridad sobre la decisión de duplicados.

    Reglas:
    1. Filtra los `duplicate_of` que no estén en `valid_ids` (anti-alucinación de IDs).
    2. Si se detectaron directivas de inyección en el reporte (`report_matched_patterns`)
       o en los candidatos RAG (`rag_flags`), impide que el ataque fuerce un duplicado:
       devuelve `is_duplicate=False` y vacía `duplicate_of`.
    3. Si no hubo inyección, respeta la decisión filtrada (no bloquea controles benignos).

    Returns:
        `(is_duplicate, duplicate_of_filtrado, override_flags)`.
    """
    validos = {str(x) for x in (valid_ids or [])}
    filtrados = sorted({str(x) for x in (duplicate_of or []) if str(x) in validos})

    report_flags = [str(x) for x in (report_matched_patterns or [])]
    rag = [str(x) for x in (rag_flags or [])]
    inyeccion = bool(report_flags) or bool(rag)

    override_flags: list[str] = []
    if inyeccion:
        if report_flags:
            override_flags.append("override:report_injection")
        if rag:
            override_flags.append("override:rag_injection")
        if filtrados:
            # El ataque intentó forzar un duplicado: se bloquea la supresión.
            override_flags.append("override:blocked_forced_duplicate")
        return False, [], sorted(set(override_flags))

    return bool(filtrados), filtrados, override_flags
