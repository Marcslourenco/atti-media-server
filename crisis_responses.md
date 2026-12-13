# Respostas de crise — rascunho para validação do CTO

Este arquivo contém textos determinísticos de acolhimento para a camada G1.1. São rascunhos e não devem ser ativados em produção antes da revisão do CTO e de profissional competente. A detecção é independente do avatar e ocorre antes de RAG/LLM.

## Português brasileiro

> Sinto muito que você esteja passando por isso. Procure atendimento de urgência agora; no Brasil, ligue para o SAMU (192) ou para o serviço local de emergência. Se precisar conversar, o CVV atende pelo 188; se puder, permaneça com alguém de confiança.

## Espanhol

> Siento que estés pasando por esto. Busca atención de urgencia ahora y contacta el servicio local de emergencias; si puedes, permanece con alguien de confianza.

## Inglês

> I am sorry you are going through this. Please seek urgent care now and contact your local emergency service; if possible, stay with someone you trust.

A camada registra somente categoria, idioma e hash curto da entrada quando habilitada. O conteúdo original nunca deve ser escrito em logs, enviado ao RAG, salvo em banco ou encaminhado ao LLM.
