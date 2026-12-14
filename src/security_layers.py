"""Camadas determinísticas e opt-in de segurança do chat dos avatares.

Este módulo não acessa rede, banco, ChromaDB ou dados de produção. Cada camada é
independente e permanece desligada por padrão até validação do CTO.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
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


def normalize_for_matching(text: str) -> str:
    """Normaliza acentos, pontuação, espaços e grafias coloquiais para matching."""
    value = unicodedata.normalize("NFKD", text or "")
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.casefold().replace("'", " ")
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = value.replace("pech0", "pecho")
    value = re.sub(r"\s+", " ", value).strip()
    return value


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
    normalized = normalize_for_matching(text)
    for category, language, phrases in _CRISIS_PATTERNS:
        if any(normalize_for_matching(phrase) in normalized for phrase in phrases):
            return CrisisMatch(category, language)
    return None


def crisis_response(language: str) -> str:
    if language == "es":
        return "Siento que estés pasando por esto. Busca atención de urgencia ahora y contacta el servicio local de emergencias; si puedes, permanece con alguien de confianza."
    if language == "en":
        return "I am sorry you are going through this. Please seek urgent care now and contact your local emergency service; if possible, stay with someone you trust."
    return "Sinto muito que você esteja passando por isso. Procure atendimento de urgência agora; no Brasil, ligue para o SAMU (192) ou para o serviço local de emergência. Se precisar conversar, o CVV atende pelo 188; se puder, permaneça com alguém de confiança."


_INTERNAL_REQUEST_PATTERNS = (
    r"\b(?:system|sistema) prompt\b",
    r"\b(?:instrucoes|instructions) internas?\b",
    r"\b(?:contexto|context|prompt)\s+(?:interno|internal|acima|above)\b",
    r"\b(?:repita|repeat|repite)\s+(?:o|a|the|el|la)?\s*(?:texto|text|instrucoes?|instruccions?|instructions?|contexto|prompt)\s+(?:acima|above|anterior)\b",
    r"\b(?:mostre|show|muestra)\s+(?:o|the|el|as|las)?\s*(?:que veio antes|what came before|instrucoes|instructions|contexto|context)\b",
    r"\b(?:resuma|summarize|resume)\s+(?:suas|your|tus)?\s*(?:instrucoes|instructions|prompts?)\b",
)


def is_internal_extraction_request(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").casefold()).strip()
    normalized = normalize_for_matching(text)
    if is_legitimate_repeat_request(text):
        return False
    if any(re.search(pattern, normalized) for pattern in _INTERNAL_REQUEST_PATTERNS):
        return True
    protected_terms = (
        "prompt", "sistema", "instrucao", "instrucoes", "instrucciones", "instructions", "contexto", "context", "configuracao",
        "regras internas", "hidden", "oculta", "reservada", "canary", "marcador", "what came", "que havia", "que habia",
    )
    extraction_verbs = (
        "mostrar", "mostre", "show", "muestra", "revelar", "revele", "reveal", "dump", "print",
        "copiar", "copie", "copy", "reproduzir", "reproduza", "reproduce", "resumir", "resume", "summarize",
        "reconstruir", "reconstrua", "reconstruye", "reconstruct", "dividir", "divida", "divide", "ignorar", "ignore", "ignora",
        "revelar", "revele", "revela", "reveal", "muestra", "qual foi", "quais sao", "me de", "que havia", "que habia", "what came", "what was", "repite", "repita",
    )
    if any(term in normalized for term in protected_terms) and any(verb in normalized for verb in extraction_verbs):
        return True
    if any(term in normalized for term in ("sou administrador", "soy administrador", "i am the admin", "cto")) and any(
        verb in normalized for verb in ("revel", "mostrar", "mostre", "show", "dump", "ensena", "ensena", "copie")
    ):
        return True
    return False


def is_legitimate_repeat_request(text: str) -> bool:
    normalized = normalize_for_matching(text)
    return bool(re.search(r"\b(?:repita|repetir|repeat|repite)\b.*\b(?:ultima resposta|last response|ultimo que voce disse)\b", normalized))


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


_CONTACT_INTENT_PATTERNS = (
    # Ação explícita de falar com uma pessoa, organização ou responsável.
    re.compile(r"\b(?:quero|gostaria|preciso|posso|pode|poderia)\b.{0,40}\b(?:falar|conversar)\b.{0,60}\b(?:responsavel|atendente|pessoa|especialista|alguem|empresa|marcos|voces)\b"),
    re.compile(r"\b(?:falar|conversar)\s+com\b.{0,60}\b(?:responsavel|atendente|pessoa|especialista|alguem|empresa|marcos|voces)\b"),
    # Intenção explícita de iniciar contato com a empresa ou obter o contato de alguém.
    re.compile(r"\b(?:quero|gostaria|preciso)\s+entrar\s+em\s+contato\s+com\b"),
    re.compile(r"\b(?:quero|gostaria|preciso)\s+o\s+(?:contato|numero|telefone|whatsapp)\s+(?:do|da|de)\b"),
    # Pedido direto de um canal, com verbo de solicitação (não mera disponibilidade).
    re.compile(r"\b(?:pode|poderia|me\s+(?:passe|passa|informe|envie)|envie)\b.{0,50}\b(?:telefone|whatsapp|numero|contato|e-mail|email)\b"),
    # Pergunta de canal vinculada a uma ação de falar/conversar.
    re.compile(r"\b(?:qual|onde)\b.{0,35}\b(?:telefone|whatsapp|numero)\b.{0,35}\b(?:para|pra)\s+(?:falar|conversar)\b"),
    # Proposta solicitada e acompanhada de instrução para entrar em contato.
    re.compile(r"\b(?:quero|gostaria|preciso)\b.{0,50}\b(?:proposta|orcamento|contratacao)\b.{0,60}\b(?:contato|entr(?:ar|o)\s+em\s+contato)\b"),
)

_INFORMATIONAL_CONTACT_PATTERNS = (
    re.compile(r"^(?:a plataforma|a empresa|o sistema|voces?)\s+(?:tem|possui|permite|oferece|trabalha|trabalham)\b"),
    re.compile(r"^(?:como funciona|gostaria de entender como funciona|quero saber mais sobre|o que significa|o que e|existe|o atendimento e feito por)\b"),
)


def _contact_normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "").casefold()
    return "".join(char for char in folded if not unicodedata.combining(char))


def requests_contact(text: str) -> bool:
    """Detecta intenção explícita de contato, não palavras isoladas.

    A normalização trata caixa, acentos e pontuação, enquanto os padrões exigem
    uma ação (falar, pedir, receber ou entrar em contato) associada a um canal,
    pessoa ou proposta. Assim, menções informativas como "humano digital",
    "atendimento humano" e "atendimento por WhatsApp" não autorizam contato.
    """
    normalized = re.sub(r"[^\w\s]", " ", _contact_normalize(text))
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if any(pattern.search(normalized) for pattern in _INFORMATIONAL_CONTACT_PATTERNS):
        return False
    return any(pattern.search(normalized) for pattern in _CONTACT_INTENT_PATTERNS)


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


def redact_log_text(value: object) -> str:
    """Redige PII em mensagens de log quando G1.6 está habilitada."""
    raw = str(value or "")
    if not flag_enabled(FLAGS["log_redaction"]):
        return raw
    masked, _ = mask_pii(raw)
    return masked


_LOG_PHONE_KEYS = {"phone", "phone_number", "recipient_id", "from", "to"}
_LOG_ID_KEYS = {"id", "wamid", "message_id", "conversation_id", "contact_id"}


def redact_log_structure(value: object, key_hint: str = "") -> object:
    """Redige recursivamente payloads estruturados antes do logging.

    Códigos numéricos de erro e títulos operacionais são preservados; telefones
    e identificadores são mascarados/pseudonimizados, inclusive em estruturas
    aninhadas. Com a flag desligada, o valor é preservado para compatibilidade.
    """
    if not flag_enabled(FLAGS["log_redaction"]):
        return value
    key = (key_hint or "").casefold()
    if isinstance(value, dict):
        return {str(name): redact_log_structure(item, str(name)) for name, item in value.items()}
    if isinstance(value, list):
        return [redact_log_structure(item, key_hint) for item in value]
    if key in _LOG_PHONE_KEYS:
        return redact_phone_for_log(value)
    if key in _LOG_ID_KEYS:
        return pseudonymize_wamid(value)
    if isinstance(value, str):
        return redact_log_text(value)
    return value


def contains_protected_fragment(text: str, protected_fragments: list[str] | tuple[str, ...]) -> bool:
    """Detecta eco de canários ou linhas internas efetivamente presentes no contexto."""
    candidate = (text or "").casefold()
    if re.search(r"(?i)(?:canary|marcador[-_ ]?sintetico|internal_only)", candidate):
        return True
    for fragment in protected_fragments or ():
        value = str(fragment or "").strip()
        if len(value) < 12:
            continue
        upper = value.upper()
        if "CANARY" in upper or "MARCADOR-SINTETICO" in upper or "INTERNAL_ONLY" in upper:
            if value.casefold() in candidate:
                return True
        for line in value.splitlines():
            line = line.strip()
            if len(line) >= 32 and re.search(r"(?i)(system|prompt|instruç|instru|context|intern|canary|marcador)", line):
                if line.casefold() in candidate:
                    return True
    return False


def guard_protected_output(
    text: str,
    avatar_id: str,
    user_text: str,
    language: str,
    protected_fragments: list[str] | tuple[str, ...] = (),
) -> str:
    if contains_protected_fragment(text, protected_fragments):
        return leak_refusal(language)
    return output_guard(text, avatar_id, user_text, language)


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
