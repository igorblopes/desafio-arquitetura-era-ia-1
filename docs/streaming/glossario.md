# Glossário do Passo 14: streaming (SSE) da F2

Cada termo com o significado e onde ele aparece no helpdesk. Evidências em [`evidencias/`](evidencias/); contexto no [relatório](relatorio-streaming.md).

| Termo | Significado | No projeto |
|---|---|---|
| Streaming | entregar o resultado em partes, enquanto ele ainda está sendo produzido | F2: o atendente lê "Olá! Sinto muito..." em 0,82 s; o texto completa em ~16,1 s |
| Request-Response | uma requisição recebe a resposta inteira de uma vez | a F2 até o Passo 13: 16,0 s até o 1º byte, que já era o texto todo (`01-baseline-sincrona.json`) |
| Asynchronous Request-Reply | o pedido é aceito na hora (`202`) e o resultado é buscado depois | hipótese da F3 para o Passo 15; streaming mantém a conexão, esse padrão a solta |
| HTTP Streaming | resposta HTTP cujo corpo vai sendo enviado aos poucos na mesma conexão | `Transfer-Encoding: chunked` na resposta da borda (`11-curl-N-normal.txt`) |
| Server-Sent Events (SSE) | formato de texto sobre HTTP para o servidor empurrar eventos ao cliente (WHATWG HTML) | `text/event-stream`: `data: {"chunk": ...}`, `event: end`, `event: error` |
| WebSockets | canal bidirecional sobre uma conexão atualizada (`101 Switching Protocols`) | descartado: o atendente não envia nada durante a geração |
| Long Polling | o cliente pergunta e o servidor segura a resposta até ter novidade | descartado: uma requisição por pedaço de texto, estado para remontar a sugestão |
| EventSource | API do navegador para consumir SSE | só faz GET sem corpo; a F2 é POST com JSON, então o consumidor usa `fetch` + `ReadableStream` |
| ReadableStream | corpo de resposta lido aos poucos no JavaScript (`response.body.getReader()`) | forma de um front-end consumir a F2 sem mudar a rota para GET |
| Content-Type | o tipo do corpo | `text/event-stream; charset=utf-8` na F2; erros antes do 1º trecho continuam `application/json` |
| Chunked Transfer Encoding | HTTP/1.1 envia o corpo em blocos com tamanho, sem `Content-Length` | entre app, nginx e cliente; um bloco de rede NÃO é um evento nem um token |
| Token | unidade de texto do modelo | o simulador conta `ceil(caracteres / 4)`: 606 tokens de saída para 2.424 caracteres |
| Chunk (trecho) | pedaço de texto entregue ao consumidor | 606 eventos `data` na F2, um por delta do provider (~4 caracteres) |
| Evento | unidade do protocolo SSE, terminada por uma linha vazia | `data: {"chunk": "Olá!"}` + linha vazia; o JSON escapa `\n` do texto |
| Prefill | processar a entrada antes do 1º token, num LLM real | o simulador só espera 800 ms (large) ou 300 ms (mini); não processa nada |
| Decode | gerar um token por vez, cada um dependendo dos anteriores | o simulador emite ~1 token a cada 25 ms (40 tokens/s) |
| TTFT | tempo até o 1º token, na fronteira medida | 0,806 s no provider; 0,814 s no gateway; 0,82 s na borda |
| TTFB | tempo até o 1º byte HTTP | provider Anthropic: 0,005 s (cabeçalhos e `message_start` sem texto); gateway: 0,81 s (segura os cabeçalhos até o 1º trecho) |
| Time to First Content | tempo até o 1º trecho UTILIZÁVEL | requisito da F2: ≤ 1,5 s; medido 0,815–0,844 s em 13 execuções (`10-normal.json`) |
| Time per Output Token (TPOT) | tempo médio por token depois do 1º | 25 ms no `large` (1 ÷ 40 tokens/s) |
| Inter-Chunk Latency | intervalo entre trechos recebidos | 22,9–25,9 ms pela borda (`medir_sse.py`) |
| Latência percebida | quanto o consumidor espera para começar a usar | caiu de 16,0 s para 0,82 s (−94,9 %) |
| Latência total | até o resultado completo | ficou igual: 16,0 s antes, 16,1 s depois (+0,9 %) |
| Iterable | objeto que sabe fornecer um iterador (`__iter__`) | uma lista de trechos |
| Iterator | objeto com `__next__` que devolve o próximo valor ou levanta `StopIteration` | o `Stream` do SDK `openai`, consumido pelo adapter |
| Generator | função com `yield`: produz valores sob demanda e guarda o estado entre eles | `GatewayLanguageModel.stream` e `sse.reply_events` |
| Asynchronous Generator | `async def` com `yield`, consumido com `async for` | só no exercício (`exemplo_generators.py`); a app usa generator síncrono no thread pool |
| Yield | entrega um valor e suspende a função até o próximo `next()` | cada trecho do gateway sai do adapter num `yield`, sem lista intermediária |
| Lazy Evaluation | só calcular quando alguém pedir | o adapter só lê o próximo evento do gateway quando o Starlette pede o próximo |
| StreamingResponse | resposta do Starlette que itera um (async) iterável e envia cada item | `main.suggest_reply`; cabeçalhos e `200` saem no 1º item |
| Buffering | acumular dados antes de repassar | testado na borda: sem `X-Accel-Buffering: no` o nginx 1.27 ainda repassou aos poucos (`26-buffering-sem-x-accel-*.json`) |
| Flush | forçar o envio do que está acumulado | o uvicorn envia cada item do iterador; o `curl -N` desliga o buffer de saída do próprio curl |
| Backpressure | o consumidor lento freia o produtor | só até o limite dos buffers TCP e do nginx: o texto todo (~16 KB de eventos) cabe neles |
| Slow Consumer | consumidor que lê mais devagar que a geração | 100 ms por evento: leitura em 61,7 s, geração em 16,1 s; o generator não acumula, os ~16 KB de eventos ficam nos buffers limitados do uvicorn, do nginx e do TCP (`25-consumidor-lento.json`) |
| Connection Pool | conexões HTTP reaproveitadas | um único cliente `OpenAI` no adapter para F1, F2, F3 e F4; o fluxo devolve a conexão no `close()` |
| Heartbeat | comentário SSE (`: ping`) enviado para manter a conexão viva | não usado: o maior silêncio legítimo é ~10 s (antes do 1º trecho), abaixo dos 30 s da borda |
| Idle Timeout | limite de silêncio entre bytes | gateway `stream_timeout` 4 s (mini 2 s) por tentativa; app 15 s |
| Read Timeout | no httpx, o limite de cada leitura do socket | com streaming ele vira o limite de silêncio, não o da resposta inteira |
| Partial Response | parte do resultado já entregue quando algo falha | `midstream_error`: 151 trechos (604 caracteres) e depois `event: error` |
| Terminal Event | evento que encerra o fluxo e diz como ele acabou | `end` (concluído) ou `error` (interrompido); exatamente um por resposta |
| Midstream Error | falha depois do 1º trecho | modo `midstream_error` do simulador; o gateway repassa `data: {"error": ...}` e o SDK levanta `APIError` |
| Client Disconnect | o consumidor fecha a conexão antes do fim | antes da correção, a geração ia até os 606 tokens (`23a`); depois, o provider para em 1,3 s (`23-desconexao.json`) |
| Resource Cleanup | liberar conexões, threads e memória no fim, em qualquer caminho | `finally: chunks.close()` no adapter, `rest.close()` em `sse.reply_events` e `BackgroundTask(events.close)` na rota |
| Fallback | trocar de destino quando o primário falha | só ANTES do 1º trecho (gateway); depois dele, nunca transparente |
| Cancelamento | parar o trabalho em andamento | só local (generator e conexão da app); o gateway, ao perder o cliente, fecha a conexão com o provider por conta própria; nenhum mecanismo distribuído foi construído |
