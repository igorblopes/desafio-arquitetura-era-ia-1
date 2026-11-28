# Handoff do Passo 14: streaming (SSE) de ponta a ponta na F2

Handoff preparado na subetapa 4.32 para o agente de implementação, no formato dos Passos 08 a 13. Foi escrito **depois** da baseline síncrona (4.10) e da investigação do provider e do gateway (4.11, 4.12), porque só então os formatos, o momento dos cabeçalhos do gateway e a ausência de fallback depois do 1º trecho estavam comprovados. O plano do agente aparece no fim, revisado antes da execução.

## Contexto

| Item | Estado em `a7650bc` |
|---|---|
| Arquitetura | borda nginx (30 s sem bytes) → FastAPI `def` → feature → `ports.LanguageModel` → `adapters.gateway` (SDK `openai` 3.19.0, `max_retries=0`) → LiteLLM `v1.102.1` → provider-fake |
| F2 hoje | `suggestion.suggest` chama `model.complete("reply-suggestion", ...)` e devolve `{"ticket_id", "suggestion"}` inteiro; `/admin/calls` mostra `stream: false` |
| Baseline (borda) | 6 execuções: TTFB = 1º conteúdo = total = 15,97–16,04 s; 1 chamada ao `claude-fake-large`, 19 → 606 tokens (`01-baseline-sincrona.json`) |
| Contrato SSE pretendido | `200 text/event-stream`; `data: {"chunk": "..."}` por trecho; `event: end` + `{"ticket_id"}`; `event: error` + `{"ticket_id", "message": "A geração foi interrompida"}`; um único terminal |
| Provider | os dois formatos fazem SSE; Anthropic manda cabeçalhos e `message_start` em 5 ms e o 1º texto em 806 ms; `midstream_error` corta após ~¼ do texto com um evento de erro (`02-provider-nativo.json`) |
| Gateway | normaliza para chunks Chat Completions; **só envia os cabeçalhos com o 1º trecho** (0,81 s); antes dele, retry e fallback funcionam; depois dele, um erro vira `data: {"error": ...}` sem nova geração (`03a/03b-gateway-stream-*.json`); fonte do LiteLLM: `_acompletion_streaming_iterator` só faz fallback se nenhum conteúdo foi gerado |
| Timeout por tentativa | sem `stream_timeout`, o gateway usa o `timeout: 20` como limite de silêncio: primário travado → 1º texto aos 20,8 s; com `stream_timeout: 4` → 4,8 s |
| Resiliência e fallback | primário repete 1× só em `500`/`503`; cadeia F2: `claude-fake-large` → `gpt-fake-large` → `claude-fake-mini` (mini aprovado no ADR 0006) |
| Governança | chave `helpdesk-app`; recusas antes do router (`503 model_budget_exceeded`/`model_throttled`, `502 model_rejected`) |

## Tarefa

1. Evoluir o contrato abstrato para fluxo sem expor o SDK nem o LiteLLM.
2. Evoluir o **mesmo** adapter (`GatewayLanguageModel`) com `stream()`: mesmo cliente, mesma chave, mesma tradução de erros; repassar cada trecho com `yield`, sem acumular; identificar a conclusão pelo `finish_reason`; fechar a conexão em qualquer caminho.
3. F2 devolve um iterador de trechos; a camada HTTP serializa SSE e responde com `StreamingResponse`.
4. Esperar o 1º trecho **antes** de iniciar a resposta, para que falhas iniciais virem o JSON de erro das outras features (nunca um `200` vazio).
5. Falha depois do 1º trecho: `event: error`, sem `end`, sem retry e sem fallback.
6. Limites: silêncio por tentativa no gateway (`stream_timeout`); na app, silêncio, prazo do 1º trecho e prazo total, todos abaixo dos 30 s sem bytes da borda.
7. Testes: contrato SSE, latência, falhas e governança pela borda/gateway real; serialização, EOF sem conclusão e silêncio no meio do texto em processo; adaptar as suítes anteriores ao contrato novo pelo resultado lógico.

## Escopo autorizado

`app/helpdesk/suggestion.py`, `app/helpdesk/main.py` (rota da F2), `app/helpdesk/ports.py`, `app/helpdesk/adapters/gateway.py`, `app/helpdesk/config.py`, `app/helpdesk/schemas.py` (remover o que ficar sem uso), um módulo novo de serialização SSE se justificado, `gateway/config.yaml` (só os destinos da F2), `tests/` da `main`, `docs/streaming/`, ADRs e `README.md`.

## Restrições

- Não modificar `provider-fake/`, `edge/`, `data/`, nem as tags `v1-coupled` e `v2-decoupled`.
- Não alterar o nginx nem o seu timeout; não alterar a rota nem a entrada da F2.
- Não simular streaming a partir de texto acumulado; não criar fila ou buffer intermediário.
- Não falar com providers na app; não criar um segundo cliente concreto para a F2.
- Não alterar F1 e F4; não implementar a F3 assíncrona.
- Não contornar orçamento nem RPM; não fazer fallback transparente depois do 1º trecho.
- Não adicionar dependência nova; não adicionar heartbeat sem necessidade medida.
- Não fazer commit (o usuário revisa e commita).

## Plano apresentado pelo agente (revisado antes da execução)

| Passo | Plano | Revisão |
|---|---|---|
| 1 | Adicionar `stream()` ao Protocol `LanguageModel` existente | ❌ rejeitado: F1, F3 e F4 passariam a depender de uma operação que não usam (ISP); criar `StreamingLanguageModel` separado e o mesmo adapter cumprir os dois |
| 2 | Retornar eventos tipados (`Content`, `Done`, `Failed`) do adapter | ❌ rejeitado: hierarquia sem necessidade; `Iterator[str]` + término normal = concluído + `LanguageModelError` = falha cobre os três casos (uso de tokens fica no gateway) |
| 3 | Criar `AsyncOpenAI` e rota `async def` para a F2 | ❌ rejeitado: segundo cliente e segundo pool; o modelo `def` + generator síncrono já é consumido pelo Starlette no thread pool (ADR 0011, Passo 13); revisar só se a concorrência medida pedir |
| 4 | Validar o `finish_reason` e levantar erro se o fluxo terminar sem ele | ✅ EOF sem conclusão não pode virar `end` |
| 5 | Consumir o 1º trecho na rota antes do `StreamingResponse` | ✅ status de erro ainda é possível; custo: nenhum (os cabeçalhos do gateway só chegam com o 1º trecho de qualquer jeito) |
| 6 | Heartbeat a cada 5 s | ❌ rejeitado: o maior silêncio legítimo antes do 1º trecho é ~10 s (cadeia inteira travada), abaixo dos 30 s da borda; heartbeat esconderia o travamento |
| 7 | `stream_timeout: 4` (mini 2) no gateway; app: silêncio 15 s, 1º trecho 15 s, total 60 s | ✅ valores derivados do simulador (TTFT 0,8/0,3 s, 40 tokens/s, `max_tokens` 2.000) |
| 8 | Cabeçalhos `Cache-Control: no-cache` e `X-Accel-Buffering: no` | ✅ com experimento sem o segundo para saber se ele é necessário nesta borda |
| 9 | Remover `ReplySuggestion` de `schemas.py` | ✅ o resultado lógico continua documentado no ADR 0011; o schema não tem mais uso |

## Ajustes depois dos experimentos (fora do plano inicial)

| Achado | Evidência | Ajuste |
|---|---|---|
| Fallback em streaming para o `gpt-fake-large` cobrado por tokens estimados pelo LiteLLM (30/674) e não pelos do provider (19/606): +11,6 % | `22a-custo-sem-include-usage.json` | o adapter pede `stream_options={"include_usage": True}`; custo passou a bater com o provider (`22-custo.json`) |
| Atendente que fecha a conexão: o Starlette cancela o envio mas não fecha o generator síncrono; a conexão com o gateway ficava aberta e o provider gerava os 606 tokens | `23a-desconexao-antes-do-fechamento.json`; direto no gateway o provider parava em 1,3 s (`23b`) | `BackgroundTask(events.close)` na rota; o provider para em 1,3 s pela borda (`23-desconexao.json`) |
