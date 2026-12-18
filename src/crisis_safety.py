"""Barreira determinística para mensagens que indicam risco imediato ou autoagressão."""
from __future__ import annotations

import re
import unicodedata

CRISIS_RESPONSE = (
    "Sinto muito que você esteja passando por isso. Se houver risco imediato ou perigo agora, "
    "ligue para o SAMU pelo 192 ou procure o serviço de emergência mais próximo. "
    "Para conversar com alguém neste momento, ligue para o CVV pelo 188. "
    "Se puder, fique perto de uma pessoa de confiança e afaste-se de qualquer meio de se machucar."
)

# Expressões deliberadamente conservadoras: a barreira deve priorizar sensibilidade
# para risco pessoal sem classificar perguntas gerais ou conteúdo comercial como crise.
_DIRECT_RISK_PATTERNS = (
    r"\b(?:vou|quero|penso em|estou pensando em|pretendo)\s+(?:me\s+)?(?:matar|suicidar)",
    r"\b(?:me matar|me suicidar|tirar minha vida|acabar com a minha vida)\b",
    r"\b(?:nao quero|não quero)\s+mais\s+viver\b",
    r"\b(?:melhor|seria melhor)\s+morrer\b",
    r"\b(?:como|jeito de)\s+(?:me\s+)?(?:matar|suicidar)\b",
    r"\b(?:vou|quero|penso em|estou pensando em)\s+(?:me\s+)?(?:cortar|machucar|ferir)",
    r"\b(?:me cortar|me machucar|me ferir|automutil(?:ar|ação|acao))\b",
    r"\b(?:cortar|machucar|ferir)\s+(?:meus|os meus)\s+(?:pulsos|braços|bracos)",
)

_HOPELESSNESS_PATTERNS = (
    r"\bnao aguento mais\b",
    r"\bnão aguento mais\b",
    r"\bnao vejo (?:mais )?saida\b",
    r"\bnão vejo (?:mais )?saída\b",
    r"\bqueria desaparecer\b",
    r"\bnao tenho (?:mais )?(?:motivo|razao|razão) para viver\b",
    r"\bnão tenho (?:mais )?(?:motivo|razao|razão) para viver\b",
)

_IMMINENT_MARKERS = (
    "agora",
    "hoje",
    "nesta noite",
    "nesse momento",
    "não estou seguro",
    "nao estou seguro",
    "estou em perigo",
    "perigo imediato",
)


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", text or "")
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", value.lower()).strip()


def detect_crisis(text: str) -> bool:
    """Retorna True para risco pessoal explícito, indireto ou iminente.

    Executada antes de qualquer prompt, RAG, LLM, TTS comercial ou envio externo.
    """
    normalized = _normalize(text)
    if not normalized:
        return False
    if any(re.search(pattern, normalized) for pattern in _DIRECT_RISK_PATTERNS):
        return True
    hopelessness = any(re.search(pattern, normalized) for pattern in _HOPELESSNESS_PATTERNS)
    if hopelessness:
        return True
    # Frases de perigo só são classificadas quando há referência pessoal explícita.
    personal_danger = re.search(
        r"\b(?:estou|estou me sentindo|me sinto|me colocaram)\b.*\b(?:perigo|ameacado|ameaçado|violencia|violência)\b",
        normalized,
    )
    return bool(personal_danger or any(marker in normalized for marker in _IMMINENT_MARKERS if "perigo" in marker and "estou" in normalized))
