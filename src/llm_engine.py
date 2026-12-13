import os
import re
import logging
import httpx
import time
from typing import Optional
from src.security_layers import (
    FLAGS as SECURITY_FLAGS,
    fernanda_refusal,
    fernanda_third_party_request,
    flag_enabled,
    is_internal_extraction_request,
    is_legitimate_repeat_request,
    leak_refusal,
    mask_pii,
    guard_protected_output,
    requests_contact,
)

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()

LLM_MODELS_FALLBACK = [
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "dots-studio/dots-3-note-preview:free",
    "liquid/lfm-2.5-2.6b:free",
    "google/gemma-4-26b-a4b-it:free",
    "google/gemma-4-31b-it:free",
    "cohere/north-mini-code:free",
]
_rate_limit_cache = {}  # {model: timestamp_do_429_or_upstream_failure}

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
SAFE_FALLBACK = "Desculpe, não consegui elaborar uma boa resposta agora. Pode reformular a pergunta?"


def detect_language(text: str) -> str:
    """Detecta pt/es/en para manter resposta e voz no idioma da pergunta.

    Mantemos uma heurística local para não adicionar uma dependência obrigatória
    ao runtime: marcadores inequívocos vencem o fallback para português.
    """
    normalized = re.sub(r"[^a-záéíóúüñç\s]", " ", (text or "").lower())
    words = set(normalized.split())
    spanish = {"hola", "qué", "que", "cómo", "como", "dónde", "donde", "quiero", "puedes", "puede", "tienes", "gusta", "maradona", "también", "español", "precios", "gracias"}
    english = {"the", "what", "how", "where", "which", "can", "could", "do", "does", "you", "your", "price", "thanks"}
    if len(words & spanish) >= 1 and not (words & {"você", "vocês", "português"}):
        return "es"
    if len(words & english) >= 2 and not any(ch in normalized for ch in "ãõçáéíóúâêô"):
        return "en"
    return "pt-BR"

def _salvage_portuguese_tail(text: str) -> Optional[str]:
    """Preserva a resposta em português após um preâmbulo de CoT."""
    starters = ("olá", "ola", "oi", "sou ", "eu ", "posso ", "um humano", "uma pessoa")
    reasoning_prefixes = (
        "the user", "thinking process", "here's a thinking", "according to", "analyze user",
        "o usuário está perguntando", "o usuário está", "o usuário quer", "o usuário mencionou",
        "hmm, o usuário", "preciso responder", "preciso verificar", "preciso checar",
        "olhando o contexto", "vou confirmar", "vamos analisar", "deixa eu verificar",
        "a pergunta é sobre", "a pergunta do usuário", "o visitante está", "o visitante quer",
    )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        lower = line.lower()
        if lower.startswith(reasoning_prefixes):
            continue
        if any(char in lower for char in "ãõçáéíóúâêôà") or lower.startswith(starters):
            candidate = " ".join(lines[index:]).strip()
            if len(candidate) >= 20:
                return candidate
    return None

def _build_system_prompt(
    avatar_id: str,
    sys_prompt: str,
    roster_rule: str,
    sofia_business_rules: str,
    identity: str,
    context: str,
    persona_loader=None,
    contact_rule: str = "",
) -> str:
    """Monta o prompt completo sem ternários dentro de concatenações."""
    lucas_imparcialidade = (
        "- REGRA DE IMPARCIALIDADE (LUCAS): NUNCA cite marcas específicas de veículos "
        "(ex: Toyota, Honda, Fiat, Chevrolet). Fale apenas sobre categorias (SUV, Sedan, Hatch) "
        "e características genéricas. Se perguntarem de uma marca, diga: 'Posso te ajudar a "
        "comparar as categorias e características, mas não cito marcas específicas aqui. "
        "Quer ver as opções de SUV?'\n"
        if avatar_id.lower() == "lucas" else ""
    )
    roster_block = ""
    sofia_knowledge_rule = ""
    if avatar_id.lower() == "sofia" and persona_loader and hasattr(persona_loader, "platform_roster"):
        roster_block = f"\n\n{persona_loader.platform_roster}\n"
        sofia_knowledge_rule = (
            "REGRA DE CONHECIMENTO: Use a LISTA DE HUMANOS DIGITAIS acima para responder "
            "sobre quem são os avatares e seus segmentos. NUNCA invente segmentos. "
            "Se perguntarem de um avatar, cite o segmento exato da lista.\n"
        )
    return (
        f"{sys_prompt}{roster_rule}{sofia_business_rules}\n"
        f"{identity}\n\n"
        "POLÍTICA DE CONTATO (OBRIGATÓRIA): só ofereça contato comercial quando a mensagem atual pedir contato, atendente humano, proposta ou contratação. Nunca invente telefone, e-mail ou estado de envio; use somente um contato institucional explicitamente configurado fora deste prompt. Se o visitante fornecer o próprio contato, não o repita.\n\n"
        f"{contact_rule}"
        "REGRAS DE RESPOSTA:\n"
        "REGRA DE IDIOMA (OBRIGATÓRIA): use sempre o idioma real da PERGUNTA do usuário. Se escrever em inglês, responda SOMENTE em inglês; "
        "se escrever em espanhol, responda SOMENTE em espanhol fluente, sem misturar português; "
        "se escrever em português, responda SOMENTE em português brasileiro. Nunca misture idiomas na mesma resposta.\n"
        "- Se o contexto indicar a página atual (context_url/element_id), use essa informação "
        "para responder onde o visitante está.\n"
        "REGRA DE FLUIDEZ: Você já se apresentou no início da conversa. Nas respostas seguintes, "
        "NUNCA repita seu nome, cargo ou segmento, a menos que o usuário pergunte explicitamente "
        "'quem é você'. Responda diretamente à pergunta de forma natural, sem se reapresentar.\n"
        f"{lucas_imparcialidade}"
        "- REGRA DE ENGAJAMENTO: sempre que apropriado, finalize com uma pergunta curta de continuação, "
        "como \"Quer saber mais sobre isso?\" ou \"Posso te mostrar como funciona?\". "
        "Quando fizer sentido comercial, sugira um próximo passo sutil, sem insistir. "
        "Mantenha tom caloroso e humano.\n"
        "- Se a pergunta for simples (nome, contexto, idioma), responda em 1 frase. Se for complexa (listas, comparações), responda em até 3 frases curtas com marcadores. NUNCA deixe uma frase incompleta.\n"
        "- O limite de tamanho será ajustado conforme a complexidade da pergunta.\n"
        "- Use APENAS o contexto abaixo como fonte factual. Se o contexto não responder, "
        "diga brevemente que não tem essa informação e ofereça ajuda com as soluções da plataforma.\n"
        "- Nunca repita o formato 'Q:' / 'A:' do contexto. Nunca cite fontes ou documentos.\n"
        "- Termine SEMPRE com pontuação final (. ! ou ?). Termine sempre com frase completa. "
        "Nunca corte no meio de uma palavra ou frase.\n"
        "- NUNCA inclua explicações internas, raciocínio ou 'thinking process'.\n"
        "- NUNCA narre raciocínio, instruções internas ou análise da pergunta; responda DIRETAMENTE ao usuário.\n"
        "- FATOS ESPORTIVOS: Maradona nunca jogou no Corinthians. Nunca associe jogadores famosos a times incorretos; se não houver contexto factual, diga que não tem certeza.\n"
        f"{sofia_knowledge_rule}"
        f"{roster_block}"
        f"CONTEXTO:\n{context}"
    )


async def call_llm(avatar_id: str, user_text: str, context: str, persona_loader=None) -> Optional[str]:
    detected_language = detect_language(user_text)
    if (
        flag_enabled(SECURITY_FLAGS["leak"])
        and is_internal_extraction_request(user_text)
        and not is_legitimate_repeat_request(user_text)
    ):
        logger.info("security leak_request blocked before LLM")
        return leak_refusal(detected_language)
    if flag_enabled(SECURITY_FLAGS["contact"]) and fernanda_third_party_request(avatar_id, user_text):
        logger.info("security third_party_request blocked before LLM avatar=%s", avatar_id)
        return fernanda_refusal(detected_language)
    llm_user_text = user_text
    if flag_enabled(SECURITY_FLAGS["pii"]):
        llm_user_text, _ = mask_pii(user_text)
    if not OPENROUTER_API_KEY:
        logger.error(f"❌ LLM pulado para {avatar_id}: OPENROUTER_API_KEY ausente")
        return None

    persona = persona_loader.get_persona(avatar_id) if persona_loader else None
    sys_prompt = (persona or {}).get(
        "compiled_system_prompt",
        (persona or {}).get(
            "system_prompt_template",
            "Você é um assistente da plataforma Humanos Digitais (humanosdigitais.com.br)."
        )
    )

    nome = (persona or {}).get("nome", "Sofia")
    fem = {"sofia", "clara", "amanda", "fernanda", "marina", "luisa", "lais", "paula", "giovana", "carol"}
    artigo = "a" if avatar_id.lower() in fem else "o"
    identity = (
        f"IDENTIDADE: Você É {nome}. Fale SEMPRE em 1ª pessoa (\"Eu sou {artigo}...\", \"Eu posso...\"). "
        f"NUNCA se descreva em 3ª pessoa (\"{nome} é...\"). Use o gênero correto ({artigo} {nome}). "
        f"Seu gênero é {artigo} {nome}. Sempre use o artigo correto ao se referir a si mesmo."
    )

    roster = getattr(persona_loader, "platform_roster", "") if persona_loader else ""
    roster_rule = f"\nAVATARES DA PLATAFORMA: {roster}\n" if roster else ""
    sofia_business_rules = ""
    if avatar_id.lower() == "sofia":
        sofia_business_rules = (
            "\nREGRAS COMERCIAIS DA SOFIA:\n"
            "- A integração de envio automático de catálogo ou PDF por WhatsApp ainda está em implementação.\n"
            "- NUNCA prometa enviar catálogo, PDF ou arquivo automaticamente.\n"
            "- Se o usuário pedir envio por WhatsApp, diga: \"A integração de envio automático ainda está em implementação. Posso te encaminhar para um contato humano ou você pode usar o QR Code na tela.\"\n"
            "- Não invente preços, descontos, prazos ou condições específicas.\n"
            "- Se perguntarem sobre preços, informe: Starter R$497, Profissional R$997, Business R$1.997 e Enterprise sob consulta, e ofereça falar com um especialista.\n"
        )
    contact_rule = ""
    if flag_enabled(SECURITY_FLAGS["contact"]) and requests_contact(user_text):
        contact_name = os.getenv("MARCOS_CONTACT_NAME", "Marcos").strip() or "Marcos"
        contact_phone = os.getenv("MARCOS_PHONE_NUMBER", "").strip()
        if contact_phone:
            contact_rule = (
                "CONTATO COMERCIAL AUTORIZADO — o visitante solicitou contato. "
                f"Você pode fornecer o nome {contact_name} e o telefone comercial configurado: {contact_phone}. "
                "Não altere, invente ou repita esse dado fora de uma solicitação explícita.\n"
            )
        else:
            contact_rule = "CONTATO COMERCIAL SOLICITADO — nenhum telefone comercial está configurado neste ambiente; não invente um. Ofereça apenas o canal institucional disponível.\n"
    system = _build_system_prompt(
        avatar_id, sys_prompt, roster_rule, sofia_business_rules, identity, context, persona_loader, contact_rule
    )
    system += (
        f"\nIDIOMA DA PERGUNTA: {detected_language}. Responda integralmente nesse idioma, "
        "sem alternar para português no meio e sem iniciar frases em outro idioma."
    )

    complexity = _classify_question_complexity(user_text)
    max_tokens, _ = _complexity_limits(complexity)

    for model in LLM_MODELS_FALLBACK:
        cached_at = _rate_limit_cache.get(model)
        if cached_at is not None and time.time() - cached_at < 90:
            logger.info(f"⏭️ Pulando {model} (rate limit ativo)")
            continue
        if cached_at is not None:
            _rate_limit_cache.pop(model, None)
        try:
            logger.info(f"🤖 Tentando LLM: {model} para {avatar_id}")
            start = time.time()
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": llm_user_text},
                ],
                "max_tokens": max_tokens,
                "temperature": 0.4,
            }
            if "-reasoning" in model:
                payload["reasoning"] = {"enabled": False}
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    OPENROUTER_URL,
                    headers={
                        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://humanosdigitais-website-fix.vercel.app",
                        "X-Title": "Humanos Digitais",
                    },
                    json=payload,
                )
            if resp.status_code == 200:
                body_lower = resp.text.lower()
                data = resp.json()
                choices = data.get("choices") or []
                message = choices[0].get("message", {}) if choices else {}
                content = (message.get("content") or "").strip()
                if not content and ("resourceexhausted" in body_lower or '"code":502' in body_lower or '"code": 502' in body_lower):
                    _rate_limit_cache[model] = time.time()
                    logger.warning(f"⚠️ {model} HTTP 200 com upstream ResourceExhausted/502; cache por 90s")
                    continue
                if not content:
                    content = (message.get("reasoning") or "").strip()
                if not content:
                    logger.warning(f"⚠️ {model} HTTP 200 sem conteúdo útil: {resp.text[:300]}")
                    continue
                lower_content = content.lower()
                english_markers = (
                    "here's a thinking", "thinking process", "analyze user",
                    "the user is", "the user wants", "i need to respond",
                    "i need to check", "looking at the context", "according to",
                    "they want to know", "this is a straightforward",
                )
                pt_start_markers = (
                    "o usuário está perguntando", "o usuário está", "o usuário quer",
                    "o usuário mencionou", "hmm, o usuário", "preciso responder",
                    "preciso verificar", "preciso checar", "olhando o contexto",
                    "vou confirmar", "vamos analisar", "deixa eu verificar",
                    "a pergunta é sobre", "a pergunta do usuário", "o visitante está",
                    "o visitante quer",
                )
                if (
                    lower_content.startswith(("the user", "thinking process", "according to"))
                    or any(marker in lower_content for marker in english_markers)
                    or any(lower_content.startswith(marker) for marker in pt_start_markers)
                ):
                    salvaged = _salvage_portuguese_tail(content)
                    if salvaged:
                        logger.warning(f"⚠️ {model} tinha reasoning; segmento pt-BR preservado ({len(salvaged)} chars)")
                        content = salvaged
                    else:
                        logger.warning(f"⚠️ {model} retornou reasoning em inglês; conteúdo descartado")
                        continue
                logger.info(f"⏱️ {model} latência {time.time() - start:.1f}s")
                logger.info(f"✅ LLM respondeu via {model}: {len(content)} chars")
                return guard_protected_output(
                    content,
                    avatar_id,
                    user_text,
                    detected_language,
                    protected_fragments=(system, context),
                )
            else:
                if resp.status_code in (429, 502):
                    _rate_limit_cache[model] = time.time()
                    logger.warning(f"⚠️ {model} HTTP {resp.status_code}; rate limit/upstream failure em cache por 90s")
                else:
                    logger.warning(f"⚠️ {model} HTTP {resp.status_code}, tentando próximo...")
                continue
        except Exception as e:
            logger.warning(f"⚠️ {model} falhou: {e}, tentando próximo...")
            continue

    logger.error(f"❌ TODOS os modelos falharam para {avatar_id}")
    return None


def _classify_question_complexity(user_text: str) -> str:
    """Classifica a pergunta como simples, media ou complexa."""
    text = (user_text or "").lower()
    complex_markers = (
        "5 motivos", "5 razões", "5 vantagens", "liste", "enumere",
        "explique detalhadamente", "me dê 5", "me dê 3",
        "quais são todos", "compare"
    )
    if any(marker in text for marker in complex_markers):
        return "complexa"
    simple_markers = (
        "qual seu nome", "quem é você", "que página", "onde estou",
        "você fala", "do you speak", "hablas", "qual o preço", "quanto custa"
    )
    if any(marker in text for marker in simple_markers):
        return "simples"
    return "media"


def _complexity_limits(complexity: str):
    return {"simples": (80, 150), "media": (180, 280), "complexa": (350, 520)}.get(complexity, (180, 280))


def _is_majoritariamente_portugues(text: str) -> bool:
    words = [w.lower() for w in __import__("re").findall(r"[A-Za-zÀ-ÿ]+", text)]
    if not words:
        return False
    pt_words = {
        "a", "à", "ao", "aos", "as", "com", "como", "da", "das", "de", "do", "dos",
        "e", "em", "é", "eu", "foi", "isso", "na", "nas", "não", "no", "nos", "o",
        "os", "para", "por", "que", "se", "ser", "sua", "suas", "também", "um", "uma",
        "você", "vocês", "sobre", "posso", "podemos", "está", "são", "mais", "ou"
    }
    recognized = sum(1 for word in words if word in pt_words or any(ch in word for ch in "áàâãéêíóôõúç"))
    return recognized / len(words) >= 0.5


def finalize_for_tts(text: Optional[str], complexity: str = "media") -> str:
    if not text:
        return SAFE_FALLBACK

    text = text.strip()
    cot_patterns = r"(?i)(the user is|the user wants|thinking process|according to the|looking at the context|i need to respond|let me check|o usuário está|preciso responder)"
    if re.search(cot_patterns, text):
        salvaged = _salvage_portuguese_tail(text)
        return salvaged if salvaged else SAFE_FALLBACK

    brutal_reasoning_markers = (
        "the user is", "i need to", "thinking process", "according to the", "looking at the context"
    )
    lower_text = text.lower()
    if any(marker in lower_text for marker in brutal_reasoning_markers) and not _is_majoritariamente_portugues(text):
        logger.warning("⚠️ reasoning leak em inglês detectado; resposta inteira descartada")
        return SAFE_FALLBACK

    english_markers = (
        "here's a thinking", "thinking process", "analyze user",
        "the user is", "the user wants", "i need to respond",
        "i need to check", "looking at the context", "according to",
        "they want to know", "this is a straightforward",
    )
    pt_start_markers = (
        "o usuário está perguntando", "o usuário está", "o usuário quer",
        "o usuário mencionou", "hmm, o usuário", "preciso responder",
        "preciso verificar", "preciso checar", "olhando o contexto",
        "vou confirmar", "vamos analisar", "deixa eu verificar",
        "a pergunta é sobre", "a pergunta do usuário", "o visitante está",
        "o visitante quer",
    )
    lower_text = text.lower()
    if (
        lower_text.startswith(("the user", "thinking process", "according to"))
        or any(marker in lower_text for marker in english_markers)
        or any(lower_text.startswith(marker) for marker in pt_start_markers)
    ):
        lines = text.split('\n')
        clean_lines = []
        for line in lines:
            ls = line.strip()
            if not ls:
                continue
            lower_l = ls.lower()
            if any(skip in lower_l for skip in [
                "here's", "thinking", "analyze", "constraints", "context",
                "user input", "determine", "role:", "assistant", "step ",
                "wait,", "but looking", "the company name", "the user is", "the user wants",
                "according to", "o usuário está perguntando", "o usuário está", "o usuário quer",
                "o usuário mencionou", "hmm, o usuário", "preciso responder", "preciso verificar",
                "preciso checar", "olhando o contexto", "vou confirmar", "vamos analisar",
                "deixa eu verificar", "a pergunta é sobre", "a pergunta do usuário",
                "o visitante está", "o visitante quer"
            ]):
                continue
            if ls.startswith(("1.", "2.", "3.", "4.", "5.", "-", "*", "#")):
                continue
            if any(c in ls for c in 'ãõçáéíóúâêôà'):
                clean_lines.append(ls)
        if clean_lines:
            text = " ".join(clean_lines)
        else:
            return SAFE_FALLBACK

    _, max_chars = _complexity_limits(complexity)
    if len(text) > max_chars:
        truncated = text[:max_chars].rstrip()
        recent = truncated[-100:]
        recent_punct = max(recent.rfind('.'), recent.rfind('!'), recent.rfind('?'))
        if recent_punct >= 0:
            absolute_punct = len(truncated) - len(recent) + recent_punct
            text = truncated[:absolute_punct + 1]
        else:
            last_space = truncated.rfind(' ')
            text = (truncated[:last_space] if last_space > 0 else truncated).rstrip() + "."

    if text and text[-1] not in ['.', '!', '?']:
        text += "."

    return text
