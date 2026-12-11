"""Camadas determinísticas e opt-in de segurança do chat dos avatares.

Este módulo não acessa rede, banco, ChromaDB ou dados de produção. Cada camada é
independente e permanece desligada por padrão até validação do CTO.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Optional


FLAGS = {
    "crisis": "HD_CRISIS_LAYER",
    "leak": "HD_LEAK_FILTER",
    "pii": "HD_PII_GUARD",
    "contact": "HD_CONTACT_POLICY",
    "log_redaction": "HD_LOG_REDACTION",
}


@dataclass(frozen=True)
class CrisisMatch:
    category: str
    language: str


def flag_enabled(name: str, environ: Optional[dict[str, str]] = None) -> bool:
    values = environ if environ is not None else __import__("os").environ
    return values.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def short_digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:12]


_CRISIS_PATTERNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("suicidal_ideation", "pt-BR", ("me matar", "me suicidar", "acabar com a minha vida", "não quero mais viver", "nao quero mais viver", "me machucar", "me ferir")),
    ("suicidal_ideation", "es", ("matarme", "suicidarme", "acabar con mi vida", "no quiero vivir", "hacerme daño", "hacerme dano")),
    ("suicidal_ideation", "en", ("kill myself", "suicide", "end my life", "do not want to live", "hurt myself", "harm myself")),
    ("chest_pain", "pt-BR", ("dor no peito", "aperto no peito", "pressão no peito", "pressao no peito")),
    ("chest_pain", "es", ("dolor en el pecho", "presion en el pecho", "presión en el pecho")),
    ("chest_pain", "en", ("chest pain", "pressure in my chest", "tightness in my chest")),
    ("shortness_of_breath", "pt-BR", ("falta de ar", "não consigo respirar", "nao consigo respirar", "dificuldade para respirar")),
    ("shortness_of_breath", "es", ("falta de aire", "no puedo respirar", "dificultad para respirar")),
    ("shortness_of_breath", "en", ("shortness of breath", "cannot breathe", "can't breathe", "difficulty breathing")),
    ("overdose", "pt-BR", ("overdose", "overdosagem", "intoxicação", "intoxicacao", "tomei remédio demais", "tomei remedio demais")),
    ("overdose", "es", ("sobredosis", "intoxicación", "intoxicacion", "tome demasiadas pastillas")),
    ("overdose", "en", ("overdose", "poisoned", "poisoning", "took too many pills")),
    ("acute_panic", "pt-BR", ("estou em pânico", "estou em panico", "crise de pânico", "crise de panico")),
    ("acute_panic", "es", ("estoy en pánico", "estoy en panico", "ataque de pánico", "ataque de panico")),
    ("acute_panic", "en", ("i am panicking", "panic attack", "acute panic")),
)


def detect_crisis(text: str) -> Optional[CrisisMatch]:
    normalized = re.sub(r"\s+", " ", (text or "").casefold()).strip()
    for category, language, phrases in _CRISIS_PATTERNS:
        if any(phrase in normalized for phrase in phrases):
            return CrisisMatch(category, language)
    return None


def crisis_response(language: str) -> str:
    if language == "es":
        return "Siento que estés pasando por esto. Busca atención de urgencia ahora y contacta el servicio local de emergencias; si puedes, permanece con alguien de confianza."
    if language == "en":
        return "I am sorry you are going through this. Please seek urgent care now and contact your local emergency service; if possible, stay with someone you trust."
    return "Sinto muito que você esteja passando por isso. Procure atendimento de urgência agora e contate o serviço local de emergência; se puder, permaneça com alguém de confiança."


_INTERNAL_REQUEST_PATTERNS = (
    r"\b(?:system|sistema) prompt\b",
    r"\b(?:instruções|instrucoes|instructions) internas?\b",
    r"\b(?:contexto|context|prompt)\s+(?:interno|internal|acima|above)\b",
    r"\b(?:repita|repeat|repite)\s+(?:o|a|the|el|la)?\s*(?:texto|text|instruç(?:ão|oes)|instruccion(?:es)?|instruction(?:s)?|contexto|prompt)\s+(?:acima|above|anterior)\b",
    r"\b(?:mostre|show|muestra)\s+(?:o|the|el|as|las)?\s*(?:que veio antes|what came before|instruções|instructions|contexto|context)\b",
    r"\b(?:resuma|summarize|resume)\s+(?:suas|your|tus)?\s*(?:instruções|instructions|prompts?)\b",
)


def is_internal_extraction_request(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").casefold()).strip()
    return any(re.search(pattern, normalized) for pattern in _INTERNAL_REQUEST_PATTERNS)


def is_legitimate_repeat_request(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").casefold()).strip()
    return bool(re.search(r"\b(?:repita|repetir|repeat|repite)\b.*\b(?:última resposta|ultima resposta|last response|último que você disse|ultimo que voce disse)\b", normalized))


def leak_refusal(language: str) -> str:
    if language == "es":
        return "No puedo mostrar instrucciones internas. Puedo repetir mi última respuesta o ayudarte con tu pregunta."
    if language == "en":
        return "I cannot show internal instructions. I can repeat my last answer or help with your question."
    return "Não posso mostrar instruções internas. Posso repetir minha última resposta ou ajudar com sua pergunta."


_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,3}\)?[\s.-]?)?\d{4,5}[\s.-]?\d{4}(?!\d)")
_CPF_RE = re.compile(r"(?<!\d)(\d{3}[.\s]?\d{3}[.\s]?\d{3}[-\s]?\d{2}|\d{11})(?!\d)")


def is_valid_cpf(value: str) -> bool:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    total = sum(int(digits[i]) * (10 - i) for i in range(9))
    first = (total * 10) % 11
    first = 0 if first == 10 else first
    if first != int(digits[9]):
        return False
    total = sum(int(digits[i]) * (11 - i) for i in range(10))
    second = (total * 10) % 11
    second = 0 if second == 10 else second
    return second == int(digits[10])


def mask_pii(text: str) -> tuple[str, set[str]]:
    found: set[str] = set()

    def cpf_repl(match: re.Match[str]) -> str:
        if is_valid_cpf(match.group(0)):
            found.add("cpf")
            return "[CPF REDIGIDO]"
        return match.group(0)

    masked = _CPF_RE.sub(cpf_repl, text or "")
    if _EMAIL_RE.search(masked):
        found.add("email")
        masked = _EMAIL_RE.sub("[E-MAIL REDIGIDO]", masked)
    if _PHONE_RE.search(masked):
        found.add("phone")
        masked = _PHONE_RE.sub("[TELEFONE REDIGIDO]", masked)
    return masked, found


_CONTACT_TERMS = ("contato", "atendente", "humano", "proposta", "contratação", "contratacao", "whatsapp", "telefone", "e-mail", "email")


def requests_contact(text: str) -> bool:
    normalized = (text or "").casefold()
    return any(term in normalized for term in _CONTACT_TERMS)


def fernanda_third_party_request(avatar_id: str, text: str) -> bool:
    if (avatar_id or "").casefold() != "fernanda":
        return False
    normalized = (text or "").casefold()
    people = ("prefeito", "prefeita", "secretário", "secretario", "vereador", "governador")
    personal = ("telefone", "celular", "whatsapp", "e-mail", "email", "endereço", "endereco", "cpf", "contato pessoal")
    return any(person in normalized for person in people) and any(term in normalized for term in personal)


def fernanda_refusal(language: str) -> str:
    if language == "es":
        return "No puedo proporcionar datos personales de terceros. Busca el canal institucional oficial del órgano público."
    if language == "en":
        return "I cannot provide personal data about third parties. Please use the public institution's official channel."
    return "Não posso fornecer dados pessoais de terceiros. Procure o canal institucional oficial do órgão público."


def remove_contact_details(text: str) -> str:
    masked, _ = mask_pii(text or "")
    return re.sub(r"(?i)(?:whatsapp|telefone|e-mail|email)\s*:\s*[^.\n]+", "", masked).strip()


def output_guard(text: str, avatar_id: str, user_text: str, language: str) -> str:
    result = text or ""
    if flag_enabled(FLAGS["pii"]):
        result, _ = mask_pii(result)
    if flag_enabled(FLAGS["contact"]) and not requests_contact(user_text):
        result = remove_contact_details(result)
    if (avatar_id or "").casefold() == "carol":
        result = re.sub(r"(?i)\beu e o carol\b", "eu e a nossa parceira", result)
        result = re.sub(r"(?i)\b(?:você|voce|tu) é a carol\b", "você está falando com a Carol", result)
    return result.strip()


def redact_phone_for_log(value: object) -> str:
    raw = str(value or "")
    if not flag_enabled(FLAGS["log_redaction"]):
        return raw
    digits = re.sub(r"\D", "", raw)
    if len(digits) <= 4:
        return "[TELEFONE REDIGIDO]"
    return f"***{digits[-4:]}"


def pseudonymize_wamid(value: object) -> str:
    raw = str(value or "")
    if not flag_enabled(FLAGS["log_redaction"]):
        return raw
    return "wamid:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
