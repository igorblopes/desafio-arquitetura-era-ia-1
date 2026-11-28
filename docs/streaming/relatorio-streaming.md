# Passo 14: streaming (SSE) de ponta a ponta na F2

Este relatório responde às duas perguntas do passo: **como reduzir a espera percebida pelo atendente sem necessariamente reduzir o tempo total de processamento?** e **como recuperar uma falha quando parte da resposta já foi entregue e não pode mais ser desfeita?** Ele cobre a fundamentação (streaming, geração progressiva, métricas de latência, HTTP streaming, SSE, generators, `StreamingResponse`), a decisão da F2 (ADR 0011), a investigação do provider e do gateway, a implementação incremental, 20 experimentos pela borda e em cada fronteira, os testes e a preparação do Passo 15.

> **Legenda de cores dos diagramas:** 🟦 Consumidor, borda e app · ⬜ Gateway · 🟩 Provider e sucesso · 🟥 Falha ou recusa · 🟨 Decisão e tempo

**Conclusão curta.** A F2 passou a entregar a sugestão em Server-Sent Events, com o texto repassado trecho a trecho desde o provider até o atendente. Pela borda, o **1º trecho chega em 0,815–0,844 s** (requisito: 1,5 s), **5 % do tempo total** (requisito: menos de 50 %), e o texto continua chegando a ~40 trechos por segundo até completar em ~16,1 s. O tempo total **não** mudou (16,0 → 16,1 s): o ganho é de latência percebida (−94,9 %), não de performance. Antes do 1º trecho, retry e fallback continuam no gateway e uma falha total vira `503` JSON; depois dele, nenhuma nova geração: o fluxo termina com `event: error`. Os experimentos acharam e corrigiram dois defeitos que só aparecem em streaming: o custo do fallback estimado pelo gateway (+11,6 %) e a geração que continuava no provider quando o atendente desistia.

## Sumário

1. [Mapa das subetapas](#1-mapa-das-subetapas)
2. [Contexto recuperado (4.1)](#2-contexto-recuperado-41)
3. [Streaming (4.2)](#3-streaming-42)
4. [Geração progressiva em LLMs (4.3)](#4-geração-progressiva-em-llms-43)
5. [Latência total e percebida (4.4)](#5-latência-total-e-percebida-44)
6. [HTTP Streaming (4.5)](#6-http-streaming-45)
7. [Server-Sent Events (4.6)](#7-server-sent-events-46)
8. [SSE, WebSockets e polling (4.7)](#8-sse-websockets-e-polling-47)
9. [Decisão da F2 e requisitos (4.8, 4.9)](#9-decisão-da-f2-e-requisitos-48-49)
10. [Baseline síncrona (4.10)](#10-baseline-síncrona-410)
11. [Streaming nativo dos providers (4.11)](#11-streaming-nativo-dos-providers-411)
12. [Streaming pelo gateway (4.12)](#12-streaming-pelo-gateway-412)
13. [Iterators e generators (4.13, 4.14)](#13-iterators-e-generators-413-414)
14. [StreamingResponse (4.15)](#14-streamingresponse-415)
15. [Arquitetura de streaming (4.16)](#15-arquitetura-de-streaming-416)
16. [Contrato abstrato e adapter (4.17 a 4.19)](#16-contrato-abstrato-e-adapter-417-a-419)
17. [Contrato SSE e consumo via POST (4.20, 4.21)](#17-contrato-sse-e-consumo-via-post-420-421)
18. [Buffering e backpressure (4.22, 4.23)](#18-buffering-e-backpressure-422-423)
19. [Estados do fluxo e falhas (4.24 a 4.27)](#19-estados-do-fluxo-e-falhas-424-a-427)
20. [Timeouts, heartbeat, retry e fallback (4.28 a 4.30)](#20-timeouts-heartbeat-retry-e-fallback-428-a-430)
21. [Governança e custo (4.31)](#21-governança-e-custo-431)
22. [Handoff e implementação incremental (4.32, 4.33)](#22-handoff-e-implementação-incremental-432-433)
23. [Experimentos 01 a 11 (4.34 a 4.44)](#23-experimentos-01-a-11-434-a-444)
24. [Desconexão, concorrência e consumidor lento (4.45, 4.46)](#24-desconexão-concorrência-e-consumidor-lento-445-446)
25. [Antes e depois (4.47)](#25-antes-e-depois-447)
26. [Testes (4.48 a 4.50)](#26-testes-448-a-450)
27. [Revisão arquitetural e métricas (4.51)](#27-revisão-arquitetural-e-métricas-451)
28. [ADRs, README, integridade e versionamento (4.52 a 4.56)](#28-adrs-readme-integridade-e-versionamento-452-a-456)
29. [Preparação para o Passo 15 (4.57)](#29-preparação-para-o-passo-15-457)
30. [Limitações](#30-limitações)
31. [Perguntas de fixação](#31-perguntas-de-fixação)

## 1. Mapa das subetapas

| Bloco | Subetapas | Saída |
|---|---|---|
| Recuperar | 4.1 | matriz de artefatos, ambiente e tags confirmados |
| Fundamentar | 4.2 a 4.7 | streaming, geração autoregressiva, métricas, HTTP chunked, SSE, comparação de protocolos |
| Decidir e medir antes | 4.8 a 4.10 | árvore de decisão, requisitos, baseline síncrona (6 execuções) |
| Investigar as camadas | 4.11, 4.12 | formatos nativos, normalização do gateway, cabeçalhos tardios, ausência de fallback depois do texto, `stream_timeout` |
| Fundamentar o código | 4.13 a 4.15 | generators, async generators e `StreamingResponse` (com exercício próprio) |
| Projetar | 4.16 a 4.31 | arquitetura, contratos, SSE, buffering, estados, timeouts, retry, fallback, governança |
| Implementar | 4.32, 4.33 | handoff, plano revisado, 15 incrementos |
| Experimentar | 4.34 a 4.47 | 20 evidências em `evidencias/`, tabela antes e depois |
| Testar e registrar | 4.48 a 4.57 | 34 testes novos, suítes antigas adaptadas, ADRs 0005/0006/0010/0011, README, checkpoint |

Execução contínua, como nos Passos 10 a 13: as perguntas de fixação estão na seção 31.

## 2. Contexto recuperado (4.1)

| Artefato | Informação relevante | Utilização nesta etapa |
|---|---|---|
| Diagnóstico da v1 (Dor 2) | o atendente esperava ~16 s sem ver nada; o provider já gerava aos poucos | problema a resolver |
| Comparativo dos modelos ([model-comparison.md](../model-comparison.md)) | `large`: 0,8 s até o 1º token e 40 tokens/s; `mini`: 0,3 s e 150 tokens/s; mini da F2 com ~44 % do texto | orçamento do 1º trecho e dos timeouts |
| Gateway Adapter (`adapters/gateway.py`) | um cliente `OpenAI` síncrono, `max_retries=0`, tradução de erros e log de fallback | evoluído com `stream()` no mesmo componente |
| Gateway (`gateway/config.yaml`) | LiteLLM `v1.102.1`; F2: `claude-fake-large` → `gpt-fake-large` → `claude-fake-mini`, `timeout: 20` | transporte progressivo; `stream_timeout` novo |
| Nginx (`edge/nginx.conf`) | `proxy_read_timeout 30s` (sem bytes), `proxy_http_version 1.1`, `proxy_buffering` no padrão (ligado), sem `gzip` | validação pela borda; não pode mudar |
| Fallback ([ADR 0006](../adr/0006-fallback-policy.md)) | mini aprovado só para F1 e F2; F2 travada: `503` aos 25 s (limitação aceita "até o streaming") | política preservada; limitação resolvida |
| Governança ([ADR 0010](../adr/0010-gateway-governance.md)) | chave `helpdesk-app`, preço por destino, orçamento, RPM; recusa antes do router | verificar que streaming não contorna |
| ADR de execução ([0011](../adr/0011-execution-modes.md)) | F2 = streaming como hipótese | completado com a decisão validada |
| Testes | caracterização 32, resiliência 34, fallback 40, governança 33, execução 57 | regressão; F2 adaptada ao contrato novo |

Confirmações (todas verificadas, nada presumido):

| Item | Estado |
|---|---|
| Tags | `v1-coupled` → `8028305`, `v2-decoupled` → `b637c5a`, intactas; partida `a7650bc` (Passo 13 commitado pelo Igor) |
| F2 atual | `200 application/json`, 15,97–16,04 s, `/admin/calls` com `stream: false` (`01-baseline-sincrona.json`) |
| Comunicação só pelo gateway | `grep` de modelos e chaves em `app/` vazio (seção 28) |
| Streaming nos providers | os dois formatos fazem SSE (`provider-fake/README.md` e `02-provider-nativo.json`) |
| Streaming no gateway | LiteLLM repassa `stream: true` normalizado (`03b-gateway-stream-stream-timeout-4.json`) |
| Capacidade, primário, técnico, inferior | `reply-suggestion`; `claude-fake-large`; `gpt-fake-large`; `claude-fake-mini` (aprovado) |
| Tentativas | primário 2 em `500`/`503`, 1 nos demais; equivalente 1; mini 1 (máx. 4) |
| Governança | recusas de orçamento e RPM antes do router, sem retry nem fallback |

## 3. Streaming (4.2)

**Objetivo:** entender o que muda quando o resultado é consumido enquanto é produzido.

Streaming é processamento **incremental**: um produtor gera dados em partes e um consumidor usa cada parte assim que ela chega, sem esperar o conjunto. O fluxo é **finito** (a sugestão termina) ao contrário de um fluxo contínuo (um log, uma cotação). Entre produtor e consumidor há uma conexão de longa duração e uma transferência incremental; em cada camada pode existir um **buffer**, que acumula partes antes de repassar, e **backpressure**, o mecanismo pelo qual um consumidor lento freia o produtor (Kleppmann, *Designing Data-Intensive Applications*, cap. 11).

```mermaid
flowchart LR
    subgraph RR["Resposta tradicional"]
        direction TB
        A1["Solicitação"]:::c --> A2["Geração completa<br/>(16 s, nada visível)"]:::p --> A3["Resposta integral"]:::o
    end
    subgraph ST["Streaming"]
        direction TB
        B1["Solicitação"]:::c --> B2["1º trecho (0,82 s)"]:::o --> B3["2º trecho (+25 ms)"]:::o --> B4["... 606 trechos"]:::o --> B5["Finalização: event: end"]:::o
    end
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef p fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef o fill:#dcfce7,stroke:#15803d,color:#14532d
```

| Vantagem | Na F2 |
|---|---|
| Menor espera percebida | o atendente lê "Olá! Sinto muito pelo transtorno..." em 0,82 s em vez de 16 s |
| Consumo antecipado | ele já decide o tom da resposta e começa a editar |
| Leitura durante o processamento | 606 trechos ao longo de 15,3 s |
| Menos acúmulo | a app nunca guarda o texto inteiro (o adapter repassa cada trecho com `yield`) |
| Melhor experiência em geração | o texto "sendo escrito" mostra progresso real |

| Limitação | Na F2 |
|---|---|
| Conexão aberta | ~16 s por atendente, com uma thread ocupada (seção 24) |
| Erros mais difíceis | depois do 1º byte o status já é `200`; falha vira evento (seção 19) |
| Resposta incompleta possível | `midstream_error`: 604 de 2.424 caracteres e `event: error` |
| Ciclo de vida | concluído, falhou, desconectado: cada caminho precisa liberar a conexão (seção 24) |
| Proxies | o nginx podia acumular; foi testado (seção 18) |
| Repetir depois de entregar | impossível sem duplicar ou misturar texto (seção 19) |

## 4. Geração progressiva em LLMs (4.3)

Um LLM real gera de forma **autoregressiva**: a entrada é tokenizada (input tokens) e processada inteira de uma vez no **prefill**; depois, no **decode**, cada token de saída é calculado a partir de todos os anteriores, um por vez, até um token de fim ou o limite (`max_tokens`). Por isso o 1º token existe muito antes do último: o **TTFT** (time to first token) é dominado pelo prefill e pela fila; cada token seguinte custa o **TPOT** (time per output token), e o intervalo observado entre eles é a **inter-token latency**. Tempo total ≈ TTFT + (tokens de saída − 1) × TPOT. Tudo isso precisa caber na **context window** (8.000 tokens nos modelos simulados).

```mermaid
flowchart LR
    E["Entrada<br/>19 tokens"]:::c -->|"prefill<br/>(simulado: espera de 800 ms)"| T1["Token 1<br/>0,806 s"]:::o
    T1 -->|"25 ms"| T2["Token 2"]:::o -->|"25 ms"| T3["Token 3"]:::o -->|"..."| TN["Token 606<br/>~16,1 s"]:::o --> F["fim: end_turn"]:::d
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef o fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef d fill:#fef3c7,stroke:#b45309,color:#78350f
```

| Conceito | LLM real | provider-fake (só o que ele faz) |
|---|---|---|
| Tokenização | tokenizador do modelo (BPE etc.) | `ceil(caracteres / 4)`; cada delta tem ~4 caracteres |
| Prefill | cálculo sobre a entrada, cresce com ela | **espera fixa** de 800 ms (large) ou 300 ms (mini); não depende da entrada |
| Decode | um passo de inferência por token | uma pausa de 25 ms (large) ou ~6,7 ms (mini) por delta; o texto é determinístico |
| TTFT | varia com fila, entrada, modelo | 0,806 s medido no provider |
| TPOT | varia com carga | 25 ms; 606 tokens em ~15,3 s |
| `slow` | — | multiplica por 10 o TTFT e o intervalo (8 s e 250 ms) |

O simulador **não** executa inferência: ele imita os tempos. Nada neste relatório atribui a ele mecanismos internos que não implementa; os tempos são os da documentação, confirmados nas medições.

## 5. Latência total e percebida (4.4)

| Métrica | Significado | Na F2 |
|---|---|---|
| TTFB | até o 1º byte HTTP | provider Anthropic: 5 ms (cabeçalhos + `message_start`, **sem texto**); borda: 0,82 s |
| TTFT | até o 1º token, na fronteira medida | provider 0,806 s; gateway 0,814 s |
| Time to First Content | até o 1º trecho **utilizável** | 0,815–0,844 s pela borda |
| Inter-Chunk Latency | intervalo entre trechos | 23–26 ms |
| Tokens por segundo | velocidade de geração | ~40 |
| Tempo total | até concluir | 16,1 s |

**TTFB pode vir antes de qualquer conteúdo útil.** O provider Anthropic manda `200`, cabeçalhos, `message_start` e `content_block_start` em 5 ms; o 1º texto só chega aos 806 ms (`02-provider-nativo.json`). Uma app que mandasse os cabeçalhos na hora teria "TTFB de 5 ms" e o atendente ainda olharia uma tela vazia: receber cabeçalhos rápido **não** comprova o requisito.

**Exercício (1º conteúdo em 1 s, geração em 8 s):**

| Cenário | O atendente começa a usar | Tempo total |
|---|---|---|
| Resposta tradicional | aos 8 s (tudo de uma vez) | 8 s |
| Resposta progressiva | ao 1 s (e lê enquanto o resto chega) | 8 s |

Ganho de **experiência** (7 s a menos de espera inútil), não de **performance** (o modelo continua levando 8 s e consumindo os mesmos tokens). Streaming não deixa o modelo mais rápido; no helpdesk, o total até subiu 0,1 s (seção 25).

## 6. HTTP Streaming (4.5)

O HTTP permite enviar o corpo aos poucos porque a resposta tem duas partes independentes: **status e cabeçalhos** (enviados primeiro) e o **corpo** (enviado depois, em qualquer número de escritas). Sem `Content-Length`, o HTTP/1.1 usa **`Transfer-Encoding: chunked`**: cada bloco leva o próprio tamanho e um bloco de tamanho 0 encerra a resposta. No HTTP/2 o mesmo efeito vem de frames `DATA` numa stream multiplexada (sem chunked). A conexão é **persistente** (`keep-alive`), e cada camada decide quando dar **flush** (empurrar o que tem) ou **bufferizar**. **Compressão** é inimiga do streaming: um compressor acumula para comprimir melhor (a borda não tem `gzip`).

Medido na borda (`11-curl-N-normal.txt`):

```text
HTTP/1.1 200 OK
Server: nginx/1.27.5
Content-Type: text/event-stream; charset=utf-8
Transfer-Encoding: chunked
Connection: keep-alive
cache-control: no-cache
```

Cinco unidades que **não** correspondem uma a uma:

| Unidade | Quem define | Exemplo na F2 |
|---|---|---|
| Chunk de transporte | HTTP/1.1 chunked (ou frame HTTP/2) | um bloco pode ter um evento ou vários |
| Fragmento lido pelo cliente | o tamanho que o socket entregou numa leitura | pode cortar um evento ao meio ou um `ã` (2 bytes) ao meio |
| Evento SSE | o protocolo: campos até uma linha vazia | `data: {"chunk": " Sin"}` + `\n\n` |
| Token do modelo | o tokenizador | 1 token ≈ 4 caracteres no simulador |
| Trecho de texto | o que a aplicação entrega | `" Sin"` (o delta do provider) |

Tratar cada leitura de rede como um evento completo quebraria o parser (JSON truncado), duplicaria ou perderia eventos (dois num bloco) e corromperia acentos. O `httpx` resolve isso sem parser manual complexo: `iter_lines()` usa um decodificador UTF-8 incremental e só entrega linhas inteiras; o agrupamento em eventos é a regra simples do SSE (seção 7). O SDK `openai` já faz o mesmo no adapter (`SSEBytesDecoder`).

## 7. Server-Sent Events (4.6)

SSE (WHATWG HTML Standard, seção *Server-sent events*; MDN) é um formato de texto UTF-8 sobre uma resposta HTTP comum com `Content-Type: text/event-stream`: o servidor empurra eventos numa só direção, pela conexão que fica aberta.

| Campo | Função | Usado na F2? |
|---|---|---|
| `data:` | conteúdo do evento (várias linhas `data` são unidas com `\n`) | sim: uma linha de JSON por evento |
| `event:` | nome do evento (padrão `message`) | sim: só nos terminais `end` e `error` |
| `id:` | identificador para retomar com `Last-Event-ID` | não: uma geração não pode ser retomada de um ponto |
| `retry:` | quanto o `EventSource` espera para **reconectar** | não: não há reconexão automática |
| `: comentário` | ignorado pelo cliente; serve de heartbeat | não (seção 20) |
| linha vazia | **encerra** o evento e o despacha | sim, depois de cada evento |

A linha vazia é a delimitação: sem ela o cliente acumula campos e não despacha nada (o evento final "fica preso" até a conexão fechar). No exemplo do enunciado, `event: end` só vale para o `data` seguinte, e o evento só existe depois da linha vazia. **O `retry` do SSE não tem nada a ver com o retry do provider:** ele diz ao navegador quanto esperar para reabrir a conexão inteira (uma nova requisição, uma nova geração); o retry do gateway repete uma chamada ao modelo antes de qualquer texto.

## 8. SSE, WebSockets e polling (4.7)

| Característica | SSE | WebSocket | Long Polling | Request-Response | Async Request-Reply |
|---|---|---|---|---|---|
| Direção | servidor → cliente | as duas | servidor → cliente, uma resposta por pedido | pedido → resposta | pedido → aceite; consulta → resultado |
| Conexão persistente | sim, durante o fluxo | sim, sem fim definido | uma por espera | não | não |
| Entrega progressiva | sim | sim | em saltos (uma requisição por parte) | não | não (resultado no fim) |
| Complexidade | baixa: HTTP comum | alta: upgrade, frames, ciclo de vida | média: reenvio, estado de cursor | mínima | alta: job, armazenamento, consulta |
| Compatibilidade com HTTP e proxies | total (é uma resposta HTTP) | precisa `Upgrade` (a borda não tem) | total | total | total |
| Adequação à geração de texto | alta | alta, mas o canal de volta não é usado | baixa | baixa (espera tudo) | baixa para quem lê agora |

A F2 precisa receber dados aos poucos (o atendente lê enquanto o modelo escreve), mas **não** precisa enviar nada durante a geração: o pedido inteiro (ticket e texto) vai no corpo do `POST`. Um canal bidirecional seria tecnologia sem uso, com custo de operação (o nginx da borda nem repassa `Upgrade`). Polling transformaria uma resposta em dezenas de requisições, exigiria guardar a geração em andamento no servidor e atrasaria cada trecho pelo intervalo de consulta. SSE é o menor mecanismo que resolve: uma requisição, uma resposta HTTP, eventos em ordem.

## 9. Decisão da F2 e requisitos (4.8, 4.9)

| Pergunta da árvore | F2 |
|---|---|
| 1. Alguém está esperando agora? | sim: o atendente, na tela |
| 2. Cabe no orçamento de latência? | não: 16 s até qualquer texto; com o primário travado, `503` aos 25 s |
| 3. O resultado é consumível aos poucos? | sim: um começo de sugestão já orienta a resposta e pode ser editado |

| Alternativa | Benefício | Limitação |
|---|---|---|
| Síncrono | contrato simples | o atendente espera o texto todo; timeout e fallback só limitam o pior caso, não antecipam o começo |
| **Streaming** | entrega progressiva, 1º trecho em 0,82 s | conexão aberta, erros como eventos |
| Assíncrono | desacoplamento temporal | não favorece a leitura imediata; exige job e consulta |

Manter a F2 síncrona, mesmo com os timeouts e o fallback dos Passos 10 e 11, não resolve o problema de experiência: aqueles mecanismos fazem a resposta **terminar** de forma previsível, mas o atendente continua sem ver nada até o fim.

Requisitos (enunciado): 1º trecho ≤ 1,5 s com o provider normal; 1º trecho < metade do total; texto chegando aos poucos até completar; medido na borda (`localhost:8000`); `text/event-stream`; falha no meio como `event: error` seguido do fim do fluxo; nenhum `504` da borda; resultado lógico preservado; só pelo gateway. Só o **primeiro trecho de texto real** conta: não os cabeçalhos, não o primeiro byte, não um evento administrativo, não um heartbeat, não um chunk vazio (o gateway manda o papel `assistant` junto com o 1º texto; o provider OpenAI manda um delta vazio antes, e o adapter o descarta).

## 10. Baseline síncrona (4.10)

`01-baseline-sincrona.json` e `00-curl-baseline.txt`, commit `a7650bc`, provider resetado, pela borda:

| Execução | TTFB | Primeiro conteúdo utilizável | Tempo total | Tokens (entrada → saída) | Stream |
|---|---|---|---|---|---|
| TK-00042 #1 | 15,994 s | 15,994 s | 15,994 s | 19 → 606 | `false` |
| TK-00042 #2 | 15,966 s | 15,966 s | 15,966 s | 19 → 606 | `false` |
| TK-00042 #3 | 15,965 s | 15,965 s | 15,965 s | 19 → 606 | `false` |
| TK-00100 #1 | 16,041 s | 16,041 s | 16,041 s | 16 → 609 | `false` |
| TK-00100 #2 | 16,044 s | 16,044 s | 16,044 s | 16 → 609 | `false` |
| TK-00100 #3 | 16,041 s | 16,041 s | 16,041 s | 16 → 609 | `false` |

`200`, `application/json`, sugestão de 2.424 (TK-00042) e 2.435 (TK-00100) caracteres, idêntica ao golden master, 1 chamada ao `claude-fake-large` por execução, custo US$ 0,009147 (19 × 3 + 606 × 15 por milhão). Sem streaming, TTFB = 1º conteúdo = total: os bytes só existem no fim.

## 11. Streaming nativo dos providers (4.11)

Experimento direto no provider, só para entender os contratos (`02-provider-nativo.json`, `TASK: suggest`, mesma entrada):

| Característica | OpenAI Fake | Anthropic Fake |
|---|---|---|
| Endpoint | `POST /openai/v1/chat/completions` | `POST /anthropic/v1/messages` (`anthropic-version`, `max_tokens` obrigatório) |
| Ativação | `"stream": true` (+ `stream_options.include_usage` para o consumo) | `"stream": true` |
| Conteúdo | `data: {... "choices":[{"delta":{"content":"Olá!"}}]}`; o 1º chunk traz `role` e conteúdo vazio | `event: content_block_delta` + `{"delta":{"type":"text_delta","text":"Olá!"}}`, antes `message_start` e `content_block_start` sem texto |
| Conclusão | chunk com `finish_reason: "stop"`, chunk de `usage` (com `include_usage`) e `data: [DONE]` | `message_delta` com `stop_reason: "end_turn"` e `usage.output_tokens: 606`, depois `message_stop` |
| Consumo | `usage`: 19 / 606 (só com `include_usage`) | `message_start.usage.input_tokens: 19`, `message_delta.usage.output_tokens: 606` |
| Erro antes do texto | `500` HTTP na hora (JSON) | `500` HTTP na hora |
| Erro no meio (`midstream_error`) | `data: {"error": {"message": "Falha simulada no meio do stream.", "type": "server_error"}}` e fim, sem `[DONE]` | `event: error` + `{"type":"error","error":{"type":"api_error",...}}` e fim, sem `message_stop` |
| Medido | cabeçalhos 5 ms; 1º texto 0,807 s; 606 deltas; total 16,16 s | cabeçalhos 5 ms; 1º texto 0,806 s; 606 deltas; total 16,15 s |

`/admin/calls`: `stream: true`; no `midstream_error`, status `500` e `output_tokens: null` aos ~4,6 s (151 deltas entregues). Formatos de evento, nomes e erros diferem completamente: é exatamente o que **não** pode chegar às features.

## 12. Streaming pelo gateway (4.12)

LiteLLM `v1.102.1` (`03a-gateway-stream-timeout-20.json`, `03b-gateway-stream-stream-timeout-4.json`), capacidade `reply-suggestion`, chave `helpdesk-app`:

| Camada | Formato recebido | Formato entregue | Responsabilidade |
|---|---|---|---|
| Provider | pedido nativo | SSE nativo (Messages ou Chat Completions) | gerar aos poucos |
| Gateway | SSE nativo do destino escolhido | SSE Chat Completions normalizado (`model: "reply-suggestion"`, nunca o físico); `finish_reason` e `usage` (com `include_usage`) no fim | rotear, retry e fallback antes do texto, normalizar, contabilizar |
| Gateway Adapter | SSE do gateway, via SDK `openai` | `Iterator[str]` de trechos; `LanguageModelError` em falha | traduzir sem acumular, identificar conclusão, liberar a conexão |
| Aplicação | `Iterator[str]` | eventos SSE do contrato da F2 | serializar, decidir status antes do 1º trecho, terminal único |

Fatos medidos e lidos no código (`router.py::_acompletion_streaming_iterator`, `_get_stream_timeout`):

1. **O gateway segura os cabeçalhos até o 1º trecho** (0,81 s), mesmo com o provider Anthropic mandando cabeçalhos em 5 ms. Consequência: falhas antes do texto (cadeia esgotada, recusa de governança) chegam à app como status HTTP de erro, não como fluxo.
2. **Encaminhamento progressivo real:** 606 eventos espalhados por 15,33 s, não todos no fim.
3. **Retry e fallback só antes do texto:** primário `500` → 500, 500, `gpt-fake-large` 200 (1º texto aos 2,8–3,5 s); primário travado → equivalente.
4. **Depois do texto, nenhuma recuperação:** `midstream_error` → 151 eventos e `data: {"error": {"message": "litellm.InternalServerError: AnthropicException - Falha simulada no meio do stream...", "code": "500"}}`, sem `[DONE]`, **uma** chamada no provider. O código confirma: `MidStreamFallbackError` só aciona fallback quando `is_pre_first_chunk` ou não houve conteúdo gerado; caso contrário, relança o erro original.
5. **Timeout do fluxo:** `stream_timeout` (por destino) é o limite de **silêncio** da leitura; sem ele, vale o `timeout`. Com `timeout: 20`, o primário travado só migrava aos 20,8 s; com `stream_timeout: 4`, aos 4,8 s, e uma geração normal de 16 s continuou inteira (prova de que não é limite de duração).
6. **Governança e custo:** recusas acontecem antes (seção 21); o custo é calculado no fim, com o `usage` do destino.

## 13. Iterators e generators (4.13, 4.14)

| Conceito | Definição | No helpdesk |
|---|---|---|
| Iterable | objeto com `__iter__` | uma lista de trechos |
| Iterator | objeto com `__next__`; termina com `StopIteration` | o `Stream` do SDK |
| `iter()` / `next()` | obtêm o iterador / pedem o próximo valor | `next(chunks, None)` na rota, para o 1º trecho |
| Generator | função com `yield`; devolve um iterador preguiçoso que guarda o estado entre `next()` | `GatewayLanguageModel.stream`, `sse.reply_events` |
| Lazy evaluation | nada é calculado antes de ser pedido | o adapter só lê o próximo evento do gateway quando o Starlette pede o próximo evento SSE |
| Generator expression | `(x for x in ...)` | não usado |
| `close()` | lança `GeneratorExit` no ponto suspenso; executa os `finally` | fecha a conexão com o gateway |

Exercício (`exemplo_generators.py`, `30-exemplo-generators.txt`, 5 trechos de 0,2 s):

```text
lista (return)                     1º trecho  1.00 s | total  1.00 s | 5 trechos
falso streaming (acumula e fatia)  1º trecho  1.00 s | total  1.00 s | 8 trechos
streaming real (yield ao receber)  1º trecho  0.20 s | total  1.00 s | 5 trechos
async generator + async for        1º trecho  0.22 s | total  1.05 s | outra task rodou 16 vezes no meio
```

`return [...]` produz tudo antes, guarda tudo na memória, executa a função inteira numa chamada e entrega no fim. `yield` produz sob demanda, guarda só o estado atual, suspende entre os valores e entrega cada um assim que existe. **`yield` sobre uma resposta já acumulada não ajuda**: o "falso streaming" tem 8 trechos, mas o 1º só sai depois do total (1,0 s); o consumidor recebe "vários eventos" e espera o mesmo tanto. É o padrão que o enunciado pede para questionar.

**Async generators:** `async def` com `yield`, consumido com `async for` (que chama `__anext__` e `await`); a coroutine suspende no `await` e o event loop roda outras tasks no meio (16 ticks de outra task durante 1 s no exercício); `aclose()` é o `close()` assíncrono; cancelar a task lança `CancelledError` no `await` pendente. **Escolha no projeto: generator síncrono.** O cliente do adapter é síncrono (SDK `openai` com `httpx2`), as rotas são `def` (ADR 0011, Passo 13), e o Starlette consome um iterador síncrono no thread pool, um `next()` por evento. Um async generator exigiria um segundo cliente (`AsyncOpenAI`), dois pools e duas traduções de erro; e uma chamada bloqueante dentro de um async generator congelaria o event loop (demonstrado no Passo 13). Revisar só se a concorrência medida pedir (seção 24).

## 14. StreamingResponse (4.15)

FastAPI 0.115.6 / Starlette 0.41.3 (lidos na imagem da app): `StreamingResponse(content, media_type, headers, background)` aceita um iterável síncrono ou assíncrono. Em `__call__`, ela abre um task group com duas tarefas: `stream_response` envia `http.response.start` (status e cabeçalhos) e depois um `http.response.body` com `more_body=True` por item; `listen_for_disconnect` espera `http.disconnect`. Para um iterável síncrono, cada item vem de `iterate_in_threadpool` (`anyio.to_thread.run_sync(next, ...)`). Ao fim, envia o corpo vazio com `more_body=False`; depois, roda a `background`.

**Quando o status é enviado?** Na 1ª iteração do conteúdo (`http.response.start` vai antes do 1º item). Depois disso, o `200` está no fio e **não pode mais mudar**: uma exceção dentro do generator, aos 4,6 s, acontece com o status já entregue. O Starlette então só consegue cortar a conexão (o cliente vê um fluxo truncado, sem explicação). Por isso: (a) a rota consome o 1º trecho **antes** de criar a `StreamingResponse` (falhas iniciais ainda viram status de erro); (b) o generator `sse.reply_events` captura a falha e a transforma no evento `error`, o único jeito de dizer "falhou" depois do `200`; (c) `end` só sai depois do último trecho e da conclusão confirmada.

## 15. Arquitetura de streaming (4.16)

| Componente | Responsabilidade | Onde |
|---|---|---|
| Provider | produzir o conteúdo aos poucos | provider-fake |
| Gateway | rotear, normalizar, retry e fallback antes do texto, contabilizar | LiteLLM |
| Adapter | consumir o fluxo do gateway e traduzir em trechos e erros | `adapters/gateway.py` |
| Contrato abstrato | representar o fluxo sem tecnologia | `ports.StreamingLanguageModel` |
| F2 | orquestrar a geração (capacidade e prompt) | `suggestion.py` |
| Camada HTTP | decidir o status antes do 1º trecho; serializar SSE; fechar | `main.py`, `sse.py` |
| Nginx | encaminhar | `edge/` (inalterado) |
| Consumidor | interpretar `data`, `end`, `error` | `curl -N`, `medir_sse.py`, `fetch` |

**1. Fluxo de execução** (quem chama quem, em tempo de execução):

```mermaid
flowchart TB
    CL["Consumidor<br/>curl -N / fetch"]:::c --> NG["Nginx :8000<br/>proxy_read_timeout 30 s"]:::c
    NG --> RT["FastAPI: suggest_reply<br/>StreamingResponse"]:::c
    RT --> SSE["sse.reply_events<br/>serializa eventos"]:::c
    RT --> F2["suggestion.suggest<br/>(F2)"]:::c
    F2 --> AD["GatewayLanguageModel.stream<br/>(generator)"]:::c
    AD -->|"POST stream=true<br/>chave helpdesk-app"| GW["LiteLLM<br/>reply-suggestion"]:::g
    GW --> PR["claude-fake-large<br/>(ou equivalente / mini)"]:::p
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef g fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef p fill:#dcfce7,stroke:#15803d,color:#14532d
```

**2. Direção das dependências de código** (quem importa quem; diferente do fluxo):

```mermaid
flowchart BT
    MAIN["main<br/>(composition root)"]:::c --> SUG["suggestion"]:::c
    MAIN --> SSEM["sse"]:::c
    MAIN --> ADP["adapters.gateway"]:::g
    SUG --> PORTS["ports<br/>LanguageModel<br/>StreamingLanguageModel"]:::d
    SSEM --> PORTS
    ADP --> PORTS
    ADP --> CFG["config"]:::g
    ADP -.->|"SDK openai (externo)"| EXT["gateway HTTP"]:::g
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef g fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef d fill:#fef3c7,stroke:#b45309,color:#78350f
```

A F2 depende só do contrato; só `main` conhece o adapter. O fluxo vai da rota ao provider; as setas de código apontam para a abstração.

**3. Sequência temporal dos chunks** (tempos medidos em `12-fronteiras.json`):

```mermaid
sequenceDiagram
    autonumber
    participant C as Consumidor
    participant N as Nginx
    participant A as App
    participant G as Gateway
    participant P as Provider
    C->>N: POST /tickets/reply-suggestion
    N->>A: POST (HTTP/1.1)
    A->>G: POST /v1/chat/completions stream=true
    G->>P: POST /v1/messages stream=true
    P-->>G: 200 + message_start (5 ms, sem texto)
    Note over P: espera do 1º token (0,8 s)
    P-->>G: delta "Olá!" (0,806 s)
    G-->>A: 200 + chunk "Olá!" (0,814 s)
    Note over A: 1º trecho recebido: só agora a app responde
    A-->>N: 200 text/event-stream + data {"chunk":"Olá!"}
    N-->>C: idem (0,817 s na borda)
    loop 605 vezes, a cada ~25 ms
        P-->>G: delta
        G-->>A: chunk
        A-->>N: data {"chunk": ...}
        N-->>C: data {"chunk": ...}
    end
    P-->>G: message_delta end_turn + usage 606
    G-->>A: finish_reason stop, usage, [DONE]
    A-->>N: event: end
    N-->>C: event: end (16,13 s)
```

**4. Ciclo de vida da conexão** e **5. tratamento de falhas**: seção 19.

## 16. Contrato abstrato e adapter (4.17 a 4.19)

O contrato anterior (`LanguageModel.complete -> str`) só representa respostas inteiras.

| Critério | A: contrato único (`complete` + `stream`) | **B: contrato específico de streaming** |
|---|---|---|
| Simplicidade | uma interface, duas operações | duas interfaces de uma operação |
| Interface Segregation | F1, F3 e F4 passariam a depender de `stream` sem usar | cada feature depende só do que usa |
| Reutilização | — | o mesmo adapter cumpre as duas |
| Impacto nas features existentes | contrato delas muda | nenhum |
| Testes | um fake precisa implementar as duas | fakes pequenos e específicos |
| Evolução | interface cresce a cada modo | um modo novo é um contrato novo |

A alternativa C (reorganizar contratos) coincide com B aqui: não havia outra responsabilidade escondida. **Escolhido B.**

```python
class StreamingLanguageModel(Protocol):
    def stream(self, capability: str, prompt: str) -> Iterator[str]: ...
```

`Iterator[str]` basta para os quatro casos: **conteúdo** (cada string), **conclusão normal** (o iterador termina; só acontece com `finish_reason`), **falha** (`LanguageModelError` durante a iteração, antes ou depois do 1º trecho, com o mesmo vocabulário de motivos) e **consumo** (fica no gateway, onde mora a governança; a feature não decide nada com tokens). Uma hierarquia de eventos (`Content`, `Done`, `Failed`) seria uma abstração sem segundo uso.

**Adapter** (`GatewayLanguageModel`, o mesmo e único componente concreto que fala com o gateway):

| Item | Implementação |
|---|---|
| Requisição | `chat.completions.with_raw_response.create(model=capability, stream=True, stream_options={"include_usage": True})` |
| Capacidade | o nome lógico; o físico nunca aparece |
| Autenticação | a mesma chave virtual e o mesmo cliente (`max_retries=0`) |
| Conexão | o mesmo pool; `timeout=openai.Timeout(15, connect=2)`: com streaming, o de leitura é o limite de silêncio |
| Leitura incremental | o `Stream` do SDK decodifica SSE de forma incremental; cada `delta.content` não vazio sai num `yield` |
| Conclusão | `finished = True` ao ver `finish_reason`; se o fluxo acabar sem ele → `LanguageModelError("unavailable")` |
| Prazos | a cada chunk: total (60 s) e, sem texto ainda, 1º trecho (15 s) → `LanguageModelError("timeout")` |
| Erros | `openai.APIError` (antes: status HTTP; durante: `{"error": ...}` vira `APIError`; silêncio vira `APITimeoutError`) → `_translate` (a mesma tradução de `complete`), com log de "depois do 1º trecho" |
| Recursos | `finally: chunks.close()`: devolve a conexão em sucesso, falha ou abandono |
| O que não faz | não acumula texto, não repete, não troca de destino, não decide regra de negócio |

**Preservação de F1, F3 e F4:** seus contratos, rotas, prazos (`GATEWAY_DEADLINE_SECONDS` 14/14/25 s) e o caminho `complete` não mudaram; a F2 saiu desse dicionário e ganhou três limites próprios (`GATEWAY_STREAM_*`). Um único `OpenAI` atende os dois modos (mesmo pool, mesma tradução). Suítes de F1 e F4 sem alteração passando (seção 26). Nada da aplicação virou streaming além da F2.

## 17. Contrato SSE e consumo via POST (4.20, 4.21)

| Regra | Implementação | Evidência |
|---|---|---|
| Rota e entrada iguais | `POST /tickets/reply-suggestion`, `TicketInput`; inválida → `422` JSON sem chamar o modelo | `test_entrada_invalida_continua_422_json_sem_chamar_o_modelo` |
| `Content-Type` | `text/event-stream; charset=utf-8` | `test_contrato_sse` |
| Conteúdo | `data: {"chunk": "..."}` + `\n\n`; `json.dumps(ensure_ascii=False)`: uma linha, `\n` e aspas escapados, acentos em UTF-8 | `test_evento_de_conteudo_e_uma_linha_de_json_terminada_por_linha_vazia` |
| Ordem e integridade | um `yield` por trecho recebido, sem reordenar | concatenação = golden (`13-integridade.json`) |
| Espaços e quebras | o trecho vai como veio (`" Sin"`, `".\n\n"`) | 30 trechos com quebra de linha e 160 com espaço na ponta no TK-00042 |
| `end` | `event: end` + `{"ticket_id"}` só após `finish_reason` | `test_eof_sem_conclusao_nao_e_sucesso` |
| `error` | `event: error` + `{"ticket_id", "message": "A geração foi interrompida"}` | `16-midstream.json` |
| Terminal único | `return` depois do `error`; `end` fora do `try` | `test_falha_depois_de_trechos_vira_error_e_nunca_end` |
| Sem eventos extras | nem `id`, `retry`, heartbeat, `start` ou `usage` | — |

A mudança do JSON integral para SSE é uma **evolução deliberada do contrato de entrega**; o **resultado de negócio** (a sugestão) é preservado. Quem consumia o JSON precisa mudar o cliente; por isso a decisão está no ADR 0011 e o README documenta o novo formato.

**Streaming via POST.** O `EventSource` do navegador só abre GET sem corpo; isso não obriga a mudar a rota. Consumidores possíveis: `curl -N` (desliga o buffer de saída do curl, que de outro modo pode segurar o texto até encher um bloco), `httpx.stream()` (o `medir_sse.py`), bibliotecas de SSE que aceitam POST, ou no navegador:

```javascript
const resp = await fetch("/tickets/reply-suggestion", {
  method: "POST", headers: {"Content-Type": "application/json"},
  body: JSON.stringify({ticket_id: "TK-00042", text: "..."}),
});
const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
let buffer = "";
for (;;) {
  const {value, done} = await reader.read();
  if (done) break;
  buffer += value;
  let i;
  while ((i = buffer.indexOf("\n\n")) >= 0) {   // só eventos completos
    const block = buffer.slice(0, i); buffer = buffer.slice(i + 2);
    // "event: ..." opcional + "data: {...}" -> mostrar chunk, ou tratar end / error
  }
}
```

Colocar o texto do ticket na URL para usar `EventSource` vazaria conteúdo em logs e históricos e mudaria a rota: descartado. Nenhum front-end foi implementado.

## 18. Buffering e backpressure (4.22, 4.23)

| Camada | Possível causa de buffering | Como investigar | Resultado |
|---|---|---|---|
| Provider | gerar tudo e mandar no fim | 1º texto e espalhamento direto no provider | 0,806 s; 606 eventos em 15,31 s |
| Gateway | juntar chunks; esperar o fim | o mesmo, direto no gateway | 0,814 s; 15,33 s de espalhamento; só segura os **cabeçalhos** até o 1º texto |
| Cliente HTTP do adapter | ler o corpo inteiro (`.read()`) | adapter real em processo | 0,833 s; 606 trechos em 15,32 s |
| Generator da app | acumular numa lista | código: só `yield`; exercício do falso streaming | nenhum acúmulo |
| Servidor ASGI (uvicorn) | escrita só no fim | app direto (`app:8080`) | 0,825 s; 15,31 s |
| Nginx | `proxy_buffering on` (padrão), `gzip` | borda com e sem `X-Accel-Buffering: no` | com: 0,817 s; **sem: 0,840 s, ~40 eventos/s** (`26-buffering-sem-x-accel-*.json`) |
| Cliente | buffer de saída do curl | `curl -N` | sem `-N` o curl pode segurar até encher o buffer |

**O que o experimento sem `X-Accel-Buffering: no` mostrou:** nesta borda (nginx 1.27, HTTP/1.1 para o upstream, sem `gzip`), o buffering de proxy **não** atrasou o SSE: com `proxy_buffering on`, o nginx lê do upstream para os buffers e repassa ao cliente assim que pode escrever; ele não espera o buffer encher quando o cliente está pronto. O efeito do buffering aparece com cliente lento (o nginx continuaria lendo do upstream para a memória e para arquivo temporário, escondendo o backpressure) e em outras configurações (`gzip`, `proxy_buffer_size` maior, outros proxies). O cabeçalho foi mantido como garantia barata, documentada como não necessária nesta borda; o nginx o consome (não aparece na resposta ao cliente). `Cache-Control: no-cache` impede cache e transformação por intermediários. Nenhum cabeçalho `Connection` foi enviado pela app: no HTTP/1.1 ele é de salto a salto e o nginx já o controla.

```mermaid
flowchart LR
    P["Provider<br/>gera a 40 tokens/s"]:::p -->|"TCP"| G["Gateway<br/>buffer do socket"]:::g -->|"TCP"| A["App<br/>generator: 1 trecho por vez<br/>uvicorn: buffer limitado"]:::c -->|"TCP"| N["Nginx<br/>X-Accel-Buffering: no<br/>(buffer de 4–8 KB)"]:::c -->|"TCP"| C["Consumidor<br/>lento: 100 ms por evento"]:::c
    C -. "backpressure: janela TCP enche, escrita espera" .-> N
    N -. "para de ler" .-> A
    A -. "o generator não é chamado" .-> G
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef g fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef p fill:#dcfce7,stroke:#15803d,color:#14532d
```

**Backpressure** é o produtor ser freado pelo consumidor. Com o generator, ele existe por construção: o adapter só lê do gateway quando o Starlette pede o próximo evento, e o Starlette só pede depois de o uvicorn aceitar o anterior (que espera o socket drenar acima de um limite). Riscos evitados: nenhum buffer ilimitado ou fila intermediária foi criado; a memória por fluxo é um trecho mais os buffers fixos do uvicorn, do nginx e do kernel. Limite real medido: com um consumidor 4× mais lento que a geração (`25-consumidor-lento.json`), a leitura levou 61,7 s, mas a geração terminou em 16,1 s: os ~16 KB de eventos cabem nos buffers do caminho, então o backpressure **não** chega ao provider neste tamanho de texto. Para textos muito maiores, o freio chegaria ao gateway e ao provider (e o limite de silêncio do gateway, 4 s, poderia cortar um consumidor parado por mais tempo). **Connection pool** e **file descriptors**: cada fluxo segura uma conexão app → gateway do pool do SDK e uma thread; os `finally` devolvem a conexão em qualquer desfecho (seção 24).

## 19. Estados do fluxo e falhas (4.24 a 4.27)

```mermaid
stateDiagram-v2
    [*] --> INITIALIZING: POST válido
    INITIALIZING --> WAITING_FIRST_CONTENT: pedido ao gateway (stream=true)
    WAITING_FIRST_CONTENT --> STREAMING: 1º trecho recebido → envia 200 + data
    WAITING_FIRST_CONTENT --> REJECTED: recusa / cadeia esgotada / 15 s → 503/502 JSON
    STREAMING --> STREAMING: data {"chunk"}
    STREAMING --> COMPLETED: finish_reason → event: end
    STREAMING --> FAILED: erro, silêncio 15 s, total 60 s, EOF sem conclusão → event: error
    STREAMING --> DISCONNECTED: consumidor fechou → fecha upstream
    COMPLETED --> [*]
    FAILED --> [*]
    REJECTED --> [*]
    DISCONNECTED --> [*]
```

| Estado | Retry permitido? | Fallback permitido? | Comunicação de erro |
|---|---|---|---|
| Antes do 1º conteúdo (cabeçalhos ainda não enviados) | sim, no gateway, pela política | sim, no gateway, pela política | status HTTP + JSON `{"detail", "code"}` |
| Conteúdo sendo entregue | **não** transparentemente | **não** transparentemente | `event: error` |
| Concluído | não | não | `event: end` |
| Falha terminal | não | não | já comunicada; conexão encerrada |
| Desconectado | não | não | ninguém para avisar; liberar recursos |

Dois marcos diferentes: **(1) envio dos cabeçalhos** (a partir daqui o status é imutável) e **(2) entrega do 1º trecho** (a partir daqui o atendente tem texto que não pode ser desfeito). Na F2 eles coincidem **por decisão**: a rota só cria a resposta depois de ter o 1º trecho. Se a app enviasse os cabeçalhos antes (como o provider Anthropic faz), haveria uma janela em que a falha já teria de ser um evento, mas o atendente ainda não teria nada.

**Falhas antes do 1º conteúdo (4.25):** `500`/`429` do provider, timeout de conexão ou de 1º token, primário fora: o gateway repete e troca de destino; a app espera sem ter enviado nada. Recusa de governança e credencial inválida: recusadas antes do router. Gateway indisponível: `APIConnectionError` → `503 model_unavailable`. **Consumir o 1º trecho antes de responder**: permite recuperar em outro destino e devolver erro HTTP real; custo: nenhuma latência a mais, porque o gateway já só manda bytes com o 1º trecho; o trecho consumido é o primeiro evento enviado (`sse.reply_events(ticket_id, first, rest)`), sem perda nem duplicação (`13-integridade.json`). A app não espera a geração completa para começar.

**Falhas depois do 1º conteúdo (4.26):** se uma nova geração começasse depois de "Olá! Sinto muito", o atendente receberia o começo duas vezes (duplicação); um modelo diferente escreveria outro texto (mudança de contexto, mistura, contradição); o fluxo terminaria com `end` como se a sugestão costurada fosse uma só (incompleta apresentada como completa); a primeira geração já foi paga (consumo extra); e o consumidor não teria como separar as duas. **O gateway não faz isso** (seção 12, item 4, confirmado com `midstream_error` no primário e no equivalente). A app também não. A falha vira `event: error` e o fluxo termina; uma nova sugestão é decisão do atendente.

```mermaid
sequenceDiagram
    participant C as Atendente
    participant A as App
    participant G as Gateway
    participant P as claude-fake-large
    A->>G: stream=true
    G->>P: stream=true
    P-->>G: 151 deltas (0,8 a 4,6 s)
    G-->>A: 151 chunks
    A-->>C: 200 + 151 × data {"chunk"}
    P--xG: event: error (midstream_error)
    G-->>A: data {"error": ...} (sem [DONE], sem fallback)
    Note over A: APIError durante a iteração → LanguageModelError
    A-->>C: event: error {"ticket_id","message"}
    Note over C,A: fluxo encerrado; nenhum end; 1 chamada no provider
```

```mermaid
sequenceDiagram
    participant C as Atendente
    participant A as App
    participant G as Gateway
    participant P1 as claude-fake-large
    participant P2 as gpt-fake-large
    A->>G: stream=true
    G->>P1: tentativa 1
    P1--xG: 500
    Note over G: backoff 0,5 s + jitter
    G->>P1: tentativa 2
    P1--xG: 500
    G->>P2: fallback técnico (stream=true)
    P2-->>G: 1º delta
    G-->>A: 200 + 1º chunk (2,6–3,8 s)
    A-->>C: 200 + data {"chunk"} ... event: end (texto idêntico)
```

**Conclusão normal e encerramento inesperado (4.27):** o gateway sinaliza a conclusão com `finish_reason` (`stop`; `length` se `max_tokens` cortar), depois `usage` e `data: [DONE]`. O fim do iterador **não** prova sucesso: um EOF sem `finish_reason` é texto truncado (a conexão caiu, um proxy cortou). O adapter só termina normalmente se viu `finish_reason`; caso contrário levanta `LanguageModelError` e a app envia `error` (`test_eof_sem_conclusao_nao_e_sucesso`). Exceções na iteração e silêncio além do limite seguem o mesmo caminho. Limitação: `finish_reason: "length"` é aceito como conclusão, como na versão síncrona (que já devolvia o texto cortado); com `max_tokens` 2.000 e saídas de ~610 tokens, não ocorre. Nenhum marcador foi inventado: só os que o protocolo do gateway envia.

**Encerramentos** (normal × erro), resumidos:

```mermaid
flowchart LR
    S["STREAMING"]:::c --> Q{"como o fluxo<br/>do gateway acabou?"}:::d
    Q -->|"finish_reason recebido"| E["event: end<br/>{ticket_id}"]:::o
    Q -->|"APIError / silêncio / total"| R["event: error<br/>{ticket_id, message}"]:::f
    Q -->|"EOF sem finish_reason"| R
    E --> X["fim da resposta<br/>chunk 0 do HTTP"]:::c
    R --> X
    X --> B["BackgroundTask: close()<br/>libera a conexão com o gateway"]:::c
    classDef c fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef d fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef o fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef f fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
```

## 20. Timeouts, heartbeat, retry e fallback (4.28 a 4.30)

| Timeout | Responsabilidade | Valor atual (Passo 13) | Valor adotado |
|---|---|---|---|
| Conexão | abrir TCP app → gateway | 2 s | 2 s (igual) |
| Primeiro conteúdo | não esperar para sempre o 1º texto | — (25 s totais) | gateway: 4 s de silêncio por tentativa (mini 2 s); app: 15 s |
| Inatividade entre dados | detectar travamento no meio | — | gateway 4 s; app 15 s (timeout de leitura) |
| Operação completa | impedir fluxo eterno | 25 s (resposta inteira) | 60 s (só um teto; normal 16 s) |
| Borda | o nginx corta após 30 s **sem bytes** | 30 s | 30 s (inalterado; nunca atingido) |

Valores derivados do simulador: 1º token 0,8 s (large) e 0,3 s (mini), intervalo de 25 ms; 4 s = 5× o TTFT; a cadeia inteira travada custa 4 + 4 + 2 = 10 s sem bytes, abaixo dos 15 s da app, abaixo dos 30 s da borda. `max_tokens` 2.000 a 40 tokens/s ≈ 51 s → total de 60 s nunca corta uma geração legítima. **Um timeout só de tempo total** cortaria uma geração saudável (os 16 s normais estouram os antigos 14 s de F1/F4; uma resposta longa legítima passaria de 25 s). **Receber dados não pode manter a operação aberta para sempre**: o teto de 60 s e o prazo do 1º trecho cobrem um fluxo que manda bytes sem fim (`test_fluxo_que_nunca_termina_e_cortado_pelo_prazo_total`). O requisito de 15 s do enunciado é das features síncronas travadas: não foi imposto à duração do fluxo.

**Heartbeat** (`: ping` + linha vazia) mantém a conexão viva diante de proxies que fecham conexões ociosas e ajuda a detectar desconexão. Na F2 **não é necessário**: o maior silêncio legítimo é ~10 s (cadeia antes do 1º trecho; e nesse intervalo a app nem respondeu ainda), e durante a geração há um evento a cada 25 ms. Pior: com heartbeat, uma operação travada pareceria viva para a borda e para o cliente, e as métricas de 1º byte ficariam enganosas. Não implementado.

| Cenário | Retry | Fallback | Comportamento final (medido) |
|---|---|---|---|
| Erro antes do 1º conteúdo (`500`) | primário 1× (backoff) | equivalente, depois mini | `200` + texto + `end` (1º trecho 2,6–3,8 s) |
| Timeout inicial (primário travado) | não (timeout não repete) | equivalente | `200` + `end` (1º trecho 4,83 s) |
| Falha após entrega parcial | não | não | `event: error` (151 trechos) |
| Budget esgotado | não | não | `503 model_budget_exceeded`, 0 chamadas |
| Rate limit do gateway | não | não | `503 model_throttled` + `Retry-After: 60`, 0 chamadas |
| Conclusão normal | — | — | `event: end` |

Sem amplificação: o SDK tem `max_retries=0`, a app não repete, o gateway repete só o primário e só antes do texto; nenhum cenário passou de 4 chamadas. A decisão de produto do Passo 11 (mini aprovado para a F2) é usada só depois dos dois `large` (`17-larges-500.json`), e o mini também entrega em streaming (267 trechos em 1,9 s). A política de degradação não mudou.

## 21. Governança e custo (4.31)

| Unidade | Quantidade num fluxo normal | Conta para |
|---|---|---|
| Requisição lógica | 1 | RPM da chave (1) |
| Chamadas físicas | 1 (até 4 numa cadeia) | `/admin/calls` |
| Tokens | 19 entrada + 606 saída | custo |
| Trechos (chunks) | 606 | nada |
| Eventos SSE | 607 (606 + `end`) | nada |

Autenticação, autorização (capacidades da chave), orçamento e RPM são decididos no gateway **antes** de qualquer byte, então streaming não os contorna: as três recusas chegam como JSON, sem abrir fluxo (`21-governanca-roteiro.txt`). O custo é calculado **no fim** do fluxo, uma vez, com o `usage` do destino que respondeu e o preço declarado dele (`22-custo.json`):

| Cenário | Tokens (provider) | Modelo | Custo estimado | Custo registrado no gateway |
|---|---|---|---|---|
| Normal | 19 / 606 | `claude-fake-large` | US$ 0,009147 | US$ 0,009147 |
| Fallback técnico | 19 / 606 | `gpt-fake-large` | US$ 0,0061075 | US$ 0,0061075 (antes do ajuste: 0,006815) |
| Modelo inferior | 19 / 267 | `claude-fake-mini` | US$ 0,0010832 | US$ 0,0010832 |
| Falha intermediária | 19 / ~151 gerados (provider: `null`) | `claude-fake-large` | ~US$ 0,0023 se o provider cobrasse o gerado | US$ 0,000072 (entrada + 1 token), status `failure` |

Tokens **não** foram calculados contando chunks: os números vêm do `/admin/calls` e do log de gasto do gateway (`/spend/logs`). **Achado e ajuste:** sem `stream_options.include_usage`, o LiteLLM não recebia o consumo do destino no formato OpenAI e **estimava** 30/674 tokens com o próprio tokenizador (+11,6 %). O adapter passou a pedir `include_usage` (parâmetro da API compatível com OpenAI do próprio gateway; nada de provider na app). **Limitação:** fluxo interrompido (falha no meio ou desconexão) fica subcontado: o gateway registra só a entrada e 1 token de saída (do `message_start`). Um provider real cobraria o gerado; o orçamento fica otimista nesses casos (ADR 0010, revisão do Passo 14). Tentativas que falharam com `500` antes de gerar custam 0, como no Passo 12.

```mermaid
sequenceDiagram
    participant A as App (chave helpdesk-app)
    participant G as Gateway
    participant DB as gateway-db
    participant P as Provider
    A->>G: stream=true, Authorization
    G->>DB: chave válida? orçamento? RPM?
    alt recusa (orçamento / RPM / credencial)
        G-->>A: 429 / 401 JSON (antes de qualquer byte)
        A-->>A: LanguageModelError
        Note over A: 503/502 JSON ao atendente; 0 chamadas ao provider
    else autorizado
        G->>P: stream=true
        P-->>G: trechos ... usage
        G-->>A: chunks ... finish_reason, usage
        G->>DB: custo do destino que respondeu (lote de ~15 s)
    end
```

## 22. Handoff e implementação incremental (4.32, 4.33)

Handoff completo em [handoff-streaming.md](handoff-streaming.md): contexto, tarefa, escopo autorizado, restrições, o plano do agente e a revisão (4 propostas rejeitadas: `stream()` no contrato existente, eventos tipados, `AsyncOpenAI` + `async def`, heartbeat) e os dois ajustes que vieram dos experimentos.

| # | Incremento | Responsabilidade | Validação |
|---|---|---|---|
| 1 | Streaming no provider | entender os formatos | `02-provider-nativo.json` |
| 2 | Streaming no gateway | normalização, cabeçalhos tardios, sem fallback depois do texto | `03a`, `03b` |
| 3 | Contrato `StreamingLanguageModel` | fluxo sem tecnologia | revisão (ISP) |
| 4 | `GatewayLanguageModel.stream` | consumir e traduzir sem acumular | adapter em processo: 606 trechos em 15,3 s |
| 5 | Consumo incremental no adapter | 1º trecho 0,833 s | `12-fronteiras.json` |
| 6 | F2 devolve o iterador | orquestração | — |
| 7 | `sse.py` | serialização | testes de serialização |
| 8 | `StreamingResponse` + 1º trecho antecipado | status antes do 1º trecho | `503` JSON com tudo fora |
| 9 | Pela app (`app:8080`) | 0,825 s | `12-fronteiras.json` |
| 10 | Pela borda | 0,817 s; `curl -N` | `11-curl-N-normal.txt` |
| 11 | `event: end` | só com `finish_reason` | `test_eof_sem_conclusao_nao_e_sucesso` |
| 12 | `event: error` | `midstream_error` | `16-midstream.json` |
| 13 | Resiliência | `stream_timeout` 4/4/2 s; limites da app | `15-timeout.json` (4,83 s) |
| 14 | Governança e custo | recusas antes do fluxo; `include_usage` | `21-*`, `22-custo.json` |
| 15 | Regressão | 5 suítes | `40-todas-as-suites.txt` |

Diff de código (`git diff --stat` de `app/` e `gateway/`): `ports.py` (+contrato), `adapters/gateway.py` (+`stream`, `_translate` extraído de `complete`), `suggestion.py` (devolve iterador), `sse.py` (novo, 61 linhas), `main.py` (rota SSE), `config.py` (limites do fluxo), `schemas.py` (−`ReplySuggestion`), `gateway/config.yaml` (+`stream_timeout` nos 3 destinos da F2).

## 23. Experimentos 01 a 11 (4.34 a 4.44)

Sonda: [`sondas_streaming.py`](sondas_streaming.py) (um subcomando por experimento, JSON com a linha do tempo, os eventos por tipo e o `/admin/calls`); instrumento: [`medir_sse.py`](medir_sse.py). Ambiente: Docker Desktop no Windows; sondas num container na rede do compose; borda por `host.docker.internal:8000` (a porta publicada `localhost:8000`).

### Experimento 01: normal com `curl -N` (`11-curl-N-normal.txt`)

`200`, `text/event-stream; charset=utf-8`, `Transfer-Encoding: chunked`, `cache-control: no-cache`; 606 eventos `data` em ordem e `event: end` com `TK-00042`; conexão encerrada. `/admin/calls`: 1 chamada, `task: suggest`, `anthropic`/`claude-fake-large`, **`stream: true`**, `200`, 19 → 606 tokens, 16,09 s. O `-N` desliga o buffer de saída do curl: sem ele, o terminal pode mostrar o texto em blocos e dar a impressão de buffering no servidor.

### Experimento 02: medição do 1º conteúdo (`10-normal.json`, 13 execuções)

| Evento | Tempo desde o início | Conteúdo recebido |
|---|---|---|
| Headers | 0,8255 s | `200 text/event-stream` |
| 1º chunk útil | 0,8256 s | `"Olá!"` |
| 2º chunk | 0,8485 s | `" Sin"` |
| Demais chunks | 0,874 … 16,094 s | 604 trechos, 23–26 ms de intervalo |
| Evento end | 16,1326 s | `{"ticket_id": "TK-00042"}` |
| Encerramento | 16,1329 s | — |

| | Mínimo | Mediana | Máximo |
|---|---|---|---|
| 1º trecho | 0,815 s | 0,818 s | 0,844 s |
| Total | 16,113 s | 16,130 s | 16,208 s |
| Proporção | 5,04 % | 5,07 % | 5,23 % |

1º trecho ≤ 1,5 s ✅; < metade do total ✅; entrega progressiva: 606 (ou 609) eventos espalhados por 15,26–15,34 s em todas as execuções ✅. O tempo até os headers é o que o `httpx` expõe ao devolver a resposta, não o 1º byte no socket; aqui os dois coincidem com o 1º trecho porque o gateway só manda bytes com ele. `%{time_starttransfer}` do curl **não** foi usado como evidência do texto.

### Experimento 03: integridade (`13-integridade.json`)

`"".join(chunks)` = golden master da caracterização, byte a byte, em TK-00042 (2.424 caracteres, 606 trechos) e TK-00100 (2.435, 609): nada perdido, duplicado ou fora de ordem; 30 trechos com quebra de linha e 160 com espaço nas pontas preservados (TK-00042); acentos (`à á ã ç é ê í ú`) intactos; `end` com o `ticket_id` correto. Preservou-se o resultado de negócio (a sugestão), não o formato de transporte (o JSON integral virou eventos).

### Experimento 04: ponta a ponta por fronteira (`12-fronteiras.json`)

| Fronteira | 1º conteúdo | Tempo total | Entrega progressiva? |
|---|---|---|---|
| Provider (`claude-fake-large`, nativo) | 0,806 s | 16,14 s | sim: 606 eventos em 15,31 s |
| AI Gateway | 0,814 s | 16,20 s | sim: 606 em 15,33 s |
| Gateway Adapter (em processo) | 0,833 s | 16,19 s | sim: 606 em 15,32 s |
| Aplicação (`app:8080`, sem a borda) | 0,825 s | 16,18 s | sim: 606 em 15,31 s |
| Borda (`localhost:8000`) | 0,817 s | 16,13 s | sim: 606 em 15,27 s |

Cada camada acrescenta milissegundos, não segundos; nenhuma acumula. (As fronteiras foram medidas em execuções separadas, por isso a borda pode aparecer abaixo da app.)

```mermaid
xychart-beta
    title "1º conteúdo por fronteira (s), mesma entrada"
    x-axis ["Provider", "Gateway", "Adapter", "App", "Borda"]
    y-axis "segundos" 0 --> 1.5
    bar [0.806, 0.814, 0.833, 0.825, 0.817]
```

### Experimento 05: fallback técnico antes do conteúdo (`14-fallback-500.json`, 3 execuções)

Primário `claude-fake-large` em `error_500`. `/admin/calls`: `claude` 500 (stream), `claude` 500 (stream, depois de 0,5 s + jitter), `gpt-fake-large` 200 (**stream: true**, 606 tokens): outro provider, modelo `large`, 2 tentativas no primário e 1 no equivalente. Pela borda: `200`, 1º trecho 2,62–3,83 s, total 17,9–19,1 s, texto idêntico ao golden, `end`. Sem duplicação: as tentativas falharam antes de qualquer texto. O limite de 1,5 s não se aplica a cenário de falha.

### Experimento 06: timeout antes do 1º conteúdo (`15-timeout.json`, `15b-slow.json`)

Primário em `timeout` (segura 300 s sem bytes): o gateway corta por 4 s de silêncio, sem retry (timeout migra), e o equivalente responde: 1º trecho **4,83 s**, total 20,14 s, `200` + `end`, nenhum `504`. `/admin/calls`: `claude` 504 (registrado no recebimento; a conexão foi abandonada) e `gpt` 200. `slow` (1º token em 8 s): mesmo caminho, 1º trecho 4,84 s. Sem o `stream_timeout`, o mesmo cenário levava 20,8 s até o 1º trecho (`03a`). Antes dos cabeçalhos a falha seria status HTTP (seção 23, experimento 09); depois, evento.

### Experimento 07: falha no meio do streaming (`16-midstream.json`, 3 execuções)

```text
HTTP/1.1 200 OK
Content-Type: text/event-stream; charset=utf-8

data: {"chunk": "Olá!"}
... (151 trechos, 604 caracteres, até "Reforçando o ponto 2: ")
event: error
data: {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}

```

Conteúdo real antes da falha (1º trecho 0,82 s) ✅; `error` aos 4,64 s ✅; `ticket_id` correto ✅; mensagem explícita ✅; fluxo encerrado, nada depois ✅; nenhum `end` ✅; o texto é prefixo do golden, sem duplicação ✅; **1 chamada** no provider, nenhuma ao equivalente ou ao mini ✅; sem `504` ✅. O status continua `200` porque foi enviado aos 0,82 s, junto do 1º trecho: o HTTP não tem como mudar um status já transmitido; o estado final da operação está no evento terminal. Variante: primário `500` + equivalente `midstream_error` (`20-...json`): 1º trecho aos 2,66 s pelo `gpt`, `error` aos 6,48 s, o mini **não** é chamado.

### Experimento 08: indisponibilidade dos `large` (`17-larges-500.json`)

`claude` 500, 500, `gpt` 500, `claude-fake-mini` 200 (stream, 267 tokens): o mini aprovado no ADR 0006 entra só depois dos dois `large`, e também entrega aos poucos (1º trecho 2,62–2,73 s, 267 trechos em 1,9 s, total 4,5–4,7 s, `end`, 1.066 caracteres, texto utilizável). Conforme a política do Passo 11.

### Experimento 09: indisponibilidade completa (`18-tudo-500.json`, `19-tudo-timeout.json`)

| Estágio da falha | Exemplo | Resposta |
|---|---|---|
| Antes de iniciar a resposta HTTP | os 4 modelos em `500`; os 3 da cadeia travados | `503 model_unavailable` (2,08–2,36 s, 4 chamadas) / `503 model_timeout` (10,06 s, 3 chamadas), JSON, nenhum `end` |
| Depois dos cabeçalhos, antes do texto | não ocorre: a app só envia cabeçalhos com o 1º trecho | — |
| Depois de conteúdo | experimento 07 | `event: error` |

Cadeia finita (`max_fallbacks: 2`), sem ciclo, sem chamada depois da resposta (o gateway encerra a cadeia em 10 s, antes dos 15 s de silêncio da app: a cadeia órfã do Passo 11 deixou de existir na F2), nenhum `504`.

### Experimento 10: recusas de governança (`21-governanca-*.json`, `21-governanca-roteiro.txt`)

App recriada com uma chave efêmera por cenário (orçamento US$ 0,0004 esgotado; RPM 3 esgotado; credencial inexistente), com o primário da F2 em `500` para provar que o fallback não contorna, e restaurada no fim com a chave normal (F1 `200` em 1,11 s); chaves apagadas.

| Cenário | Chamadas antes → depois | Status | Corpo | Tempo |
|---|---|---|---|---|
| Orçamento esgotado | +0 | `503` | `{"detail": "O orçamento de uso de IA deste serviço está esgotado.", "code": "model_budget_exceeded"}` | 10 ms |
| RPM esgotado | +0 | `503` + `Retry-After: 60` | `model_throttled` | 13 ms |
| Credencial inválida | +0 | `502` | `model_rejected` | 20 ms |

Recusa explícita, nenhuma chamada ao provider, nenhum fallback, nenhum conteúdo fictício, nenhum `end`. Também cobertos em processo por `test_streaming_governance.py`.

### Experimento 11: contabilização (`22-custo.json`)

Seção 21. Normal, fallback e mini: custo registrado = consumo do provider × preço do modelo que respondeu; falha intermediária: subcontada (limitação).

## 24. Desconexão, concorrência e consumidor lento (4.45, 4.46)

**Desconexão do consumidor** (cliente lê 20 trechos e fecha):

| Versão | O que aconteceu atrás da borda | Evidência |
|---|---|---|
| Primeira implementação | o nginx fechou a conexão com a app e o Starlette cancelou o envio, mas o generator síncrono **não** foi fechado (o `iterate_in_threadpool` não chama `close()`); a conexão app → gateway ficou aberta e o provider gerou os 606 tokens (16 s) | `23a-desconexao-antes-do-fechamento.json` |
| Direto no gateway (controle) | fechar a conexão com o gateway faz o LiteLLM fechar a do provider: geração parada em 1,29 s | `23b-desconexao-direto-no-gateway.json` |
| Correção | `StreamingResponse(..., background=BackgroundTask(events.close))`: a tarefa de fundo roda depois do fim **ou** da desconexão; o `close()` executa os `finally` do `sse.reply_events` e do adapter | `23-desconexao.json`: provider parou em **1,31 s**, `output_tokens: null` |

Quatro coisas diferentes: **encerrar a resposta ao consumidor** (o nginx/uvicorn fecham o socket), **cancelar a operação local** (parar de pedir trechos e fechar o generator), **fechar a conexão upstream** (`chunks.close()` devolve a conexão do pool) e **interromper a geração no provider** (o gateway, ao perder o cliente, fecha a dele). A app faz as três primeiras; a quarta é efeito do comportamento do LiteLLM, sem mecanismo distribuído de cancelamento (não exigido). O custo dessa geração parcial é subcontado (seção 21).

**Concorrência** (`24-concorrencia.json`, todos no mesmo instante, um processo cliente):

| Cenário | Streams simultâneos | 1º conteúdo (mediana / máx.) | Tempo total (máx.) | Resultado |
|---|---|---|---|---|
| Um | 1 | 0,826 s | 16,13 s | 1 `end` |
| Poucos | 5 | 0,840 / 0,841 s | 16,33 s | 5 `end` |
| Vários | 20 | 0,998 / 1,009 s | 16,81 s | 20 `end` |
| Acima do pool | 45 | 1,014 / **1,844 s** | 17,66 s | 45 `end`, nenhum erro |

Cada fluxo prende uma thread enquanto espera o próximo trecho (`next()` bloqueante no pool de 40 do AnyIO) e uma conexão do pool do SDK. Até 20, o 1º trecho fica abaixo de 1,01 s; com 45, os excedentes esperam thread e o pior 1º trecho passa de 1,5 s. O RPM da chave (600) não foi atingido. O enunciado não fixa concorrência para a F2; se fixar, as alavancas são o tamanho do pool ou rota `async def` com cliente assíncrono, sem mudar o contrato (ADR 0011).

**Consumidor lento** (100 ms por evento, `25-consumidor-lento.json`): 1º trecho 0,83 s, leitura até 61,7 s, `end` normal; o provider terminou em 16,1 s. Sem `504` (bytes chegando sempre). A diferença ficou nos buffers limitados do caminho (seção 18).

## 25. Antes e depois (4.47)

| Métrica | Antes: síncrono (6 execuções) | Depois: streaming (13 execuções) | Variação |
|---|---|---|---|
| TTFB | 15,97–16,04 s (mediana 16,00) | 0,815–0,844 s (mediana 0,818) | −94,9 % |
| Primeiro conteúdo útil | 15,97–16,04 s (mediana 16,00) | 0,815–0,844 s (mediana 0,818) | **−94,9 %** |
| Tempo total | 15,97–16,04 s (mediana 16,00) | 16,11–16,21 s (mediana 16,13) | +0,8 % |
| Tokens consumidos | 19 → 606 | 19 → 606 | 0 |
| Custo | US$ 0,009147 | US$ 0,009147 | 0 |
| Chamadas ao provider | 1 (`stream: false`) | 1 (`stream: true`) | 0 |
| Complexidade operacional | resposta única; status = resultado | fluxo de ~16 s; terminal decide o resultado; limites de silêncio; consumidor precisa ler eventos | maior |

Redução do 1º conteúdo: (16,00 − 0,818) ÷ 16,00 × 100 = **94,9 %** (medianas).

```mermaid
xychart-beta
    title "F2 pela borda: medianas (s). Antes = síncrono (n=6), depois = streaming (n=13)"
    x-axis ["1º conteúdo antes", "1º conteúdo depois", "Total antes", "Total depois"]
    y-axis "segundos" 0 --> 18
    bar [16.00, 0.818, 16.00, 16.13]
```

| Dimensão | Efeito |
|---|---|
| Latência percebida | melhorou 94,9 %: o atendente começa a ler em 0,82 s |
| Latência total | igual (+0,1 s de overhead de eventos e camadas) |
| Consumo financeiro | igual no normal e no fallback (com `include_usage`); subcontado em fluxo interrompido |
| Complexidade | um módulo novo (`sse.py`), um contrato novo, três limites novos, eventos terminais no consumidor |
| Atendente | lê e decide o tom enquanto o texto chega; com o primário travado, texto em 4,8 s em vez de `503` aos 25 s; em falha no meio, fica com o começo e um aviso |

## 26. Testes (4.48 a 4.50)

| Teste existente | Destino | Motivo |
|---|---|---|
| `characterization/test_reply_suggestion.py` (golden) | **adaptado** | mesma comparação byte a byte, agora da concatenação dos `chunk` + `ticket_id` do `end`; goldens intactos |
| `characterization/test_rejeita_entrada_invalida` | preservado | `422` igual |
| `resilience` e `fallback` com `response.json()` da F2 | adaptados pelo `StreamedReply` (conftest) | o "corpo" comparado é o resultado lógico reconstruído dos eventos |
| `resilience/test_timeout.py` F2 tudo travado | **mudança deliberada** | antes 2 chamadas e 25 s (prazo da app, cadeia órfã); agora 3 chamadas e ~10 s (silêncio de 4 + 4 + 2 s) |
| `fallback/test_fallback_budget.py` | adaptado e complementado | F2 saiu do prazo global; testes estáticos do orçamento de silêncio e do teto total; "F2 travada = 503 aos 25 s" virou "F2 travada recupera no equivalente" |
| F1, F3, F4, governança | preservados | sem mudança |

`git diff v1-coupled v2-decoupled -- tests/characterization/` continua **vazio**: as tags são marcos imutáveis do histórico (o que a v1 fazia e o que a v2 preservou); a `main` evolui, e um contrato mudado de propósito precisa de testes que o reflitam. Alterar os testes dentro das tags apagaria a prova de que a refatoração preservou o comportamento.

Novos em `tests/execution/` (34):

| Arquivo | Cobre | Tipo |
|---|---|---|
| `test_streaming_suggestion.py` (8) | golden por concatenação (2 entradas), contrato SSE, bytes bem delimitados, `stream: true` com 1 chamada, desconexão libera a cadeia, `422` | borda |
| `test_streaming_latency.py` (4) | 1º trecho ≤ 1,5 s e < metade (2 entradas), progressivo (texto em todo segundo da geração, metade do texto > 5 s antes do fim), cabeçalhos ≠ conteúdo | borda |
| `test_streaming_failures.py` (8) | `500` → equivalente, travado → equivalente, `slow` → equivalente, dois `large` → mini em streaming, tudo `500` → `503` JSON, tudo travado → `503` sem cadeia órfã, `midstream_error` → `error` sem nova geração, equivalente `midstream_error` → mini não chamado | borda |
| `test_streaming_governance.py` (4) | orçamento, RPM, credencial: recusa sem fluxo e sem provider; custo do equivalente = consumo do provider | app em processo + gateway real |
| `test_streaming_units.py` (10) | serialização, `end`/`error` únicos, fechar o generator fecha o upstream, EOF sem conclusão, silêncio no meio, fluxo sem fim, gateway mudo → `503` | em processo, gateway falso |

Isolamento: cada teste de borda começa e termina com `/admin/reset`; chamadas lidas antes do reset; chaves efêmeras criadas e apagadas por teste; fluxos sempre lidos até o fim ou fechados (`with client.stream`); relógio `perf_counter`; nenhuma tolerância afrouxada (o 1,5 s do enunciado está em `F2_FIRST_CONTENT_LIMIT`). Condições: Docker Desktop, execução sequencial (o provider é estado global). Resultado das 5 suítes em `40-todas-as-suites.txt` e `41-suite-*.txt`.

## 27. Revisão arquitetural e métricas (4.51)

| Garantia | Verificação |
|---|---|
| Desacoplada dos providers | `grep` de modelos e chaves em `app/` vazio; o adapter vê só `reply-suggestion` |
| Features sem modelos físicos | `suggestion.py` conhece a capacidade e o contrato |
| Credenciais isoladas | app recebe só `GATEWAY_URL` e a chave virtual |
| Um único componente concreto de comunicação | `GatewayLanguageModel` faz `complete` e `stream` com o mesmo cliente |
| Só a composição conhece o adapter | `main.py` |
| Sem abstração artificial | 2 Protocols de uma operação cada; nenhuma hierarquia de eventos; `sse.py` é serialização (camada HTTP), não abstração |
| Fallback no lugar certo | só no gateway e só antes do texto; a app não repete |
| F1 e F4 | inalteradas, suítes passando |

Métricas (`metricas/streaming-step-14.csv`, mesma ferramenta e mesma régua; não é a medição definitiva da `main`):

| Componente | Passo 13 (Ca / Ce / I / A / D) | Passo 14 | Leitura |
|---|---|---|---|
| `ports` | 6 / 0 / 0,00 / 0,50 / 0,50 | 7 / 0 / 0,00 / **0,67** / **0,33** | mais abstrato (2 Protocols + 1 erro concreto), mais perto da sequência principal |
| `main` | 0 / 7 / 1,00 | 0 / 8 / 1,00 | +1 dependência (`sse`): é a composição |
| `sse` (novo) | — | 1 / 1 / 0,50 / 0,00 / 0,50 | depende só de `ports`; usado só por `main` |
| `schemas` | 5 / 0 / 0,00 / 0,00 / 1,00 (7 classes) | 5 / 0 / 0,00 / 0,00 / 1,00 (6 classes) | `ReplySuggestion` removido |
| demais | iguais | iguais | — |

Arestas: 20 → 22 (`main → sse`, `sse → ports`). `v2-decoupled` tinha `ports` com A = 1,00 (só o Protocol) e `main` com Ce = 6.

## 28. ADRs, README, integridade e versionamento (4.52 a 4.56)

- **ADR 0011** (único, nível solução): seção da F2 completa (contexto, contrato original, problema, alternativas, árvore, SSE, comparação com WebSocket e assíncrono, contrato novo, resiliência por estado, resultados, requisitos, consequências e limitações); F1 e F4 preservadas; F3 continua preliminar.
- **ADR 0005** (revisão do Passo 14): silêncio em vez de duração; `stream_timeout`; limites da app; sem heartbeat.
- **ADR 0006** (revisão do Passo 14): fronteira do 1º trecho; proibição de recuperação transparente depois dela; limitação da F2 travada resolvida.
- **ADR 0010** (revisão do Passo 14): streaming não contorna a governança; `include_usage`; subcontagem de fluxo interrompido.
- **README:** visão geral, como rodar (seção 10), tabela de capacidades, tabela de fallback por momento da falha, política de resiliência, fluxo SSE com contrato, `curl -N`, `midstream_error`, evidências de latência e comparação, mapa de decisões.

Integridade (`42-integridade.txt`): `git diff v2-decoupled -- provider-fake/ edge/ data/` vazio; `git diff v1-coupled v2-decoupled -- tests/characterization/` vazio; `grep -rE "gpt-fake|claude-fake" app/` vazio; `grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` vazio; tags apontando para os mesmos commits. Inicialização reproduzível com `docker compose up -d --build --wait` (o `.env` local foi preservado: `cp .env.example .env` sobrescreveria as chaves locais; os valores do exemplo são os mesmos nomes e o compose falha cedo se faltar algum). Healthcheck pela borda `200`; provider restaurado ao modo normal.

**Versionamento:** a pedido, **sem commit**. As alterações estão na árvore de trabalho da `main` (partida `a7650bc`) para revisão. Mensagem sugerida: `feat: implement end-to-end SSE streaming for reply suggestions`. Nenhuma tag criada ou alterada.

## 29. Preparação para o Passo 15 (4.57)

| Dimensão | Streaming: F2 | Assíncrono: F3 |
|---|---|---|
| Consumidor espera | sim, lendo o conteúdo progressivo | não precisa esperar conectado |
| Conexão mantida | sim, ~16 s | não durante o processamento |
| Resultado | entregue em partes | recuperado após a conclusão |
| Estado | ciclo de vida do fluxo (na memória do processo) | estado do job (persistido, consultável) |
| Principal métrica | 1º conteúdo útil | tempo de aceite + tempo até concluir |
| Falhas | erro HTTP inicial ou evento terminal | estado `failed` consultável |
| Recuperação | nova requisição (nova geração) | reprocessar o job; resultado continua disponível |
| Processamento | dentro da requisição | em background (worker) |

Por que streaming **não** resolve a F3: o relatório do mês são 34 lotes de ~10 s em série (~5 min), muito além do que uma conexão deve ficar aberta; ninguém lê um relatório pela metade (um agregado parcial engana); um travamento no lote 20 perderia 19 lotes já pagos sem lugar para guardar; e a borda corta 30 s sem bytes (precisaria de heartbeat para mascarar a espera, exatamente o uso proibido na seção 20). O Passo 15 precisa decidir: onde o job roda e é guardado (sem serviço novo sem justificativa), `202` + recurso de status, estados terminais (`completed`, `failed`), prazo do job, recusa de governança no meio dos lotes, idempotência e reprocessamento. Nada disso foi implementado aqui.

## 30. Limitações

1. Fluxo interrompido (falha no meio, desconexão) é subcontado no gateway: entrada + 1 token, não o que o provider gerou.
2. Texto parcial não é retomado: uma falha no meio deixa o atendente com o começo e um aviso; nova sugestão = nova requisição e nova cobrança.
3. Concorrência limitada pelo thread pool: 45 fluxos simultâneos levaram o pior 1º trecho a 1,84 s.
4. `finish_reason: "length"` conta como conclusão, como no síncrono (não ocorre com `max_tokens` 2.000).
5. A liberação na desconexão depende de comportamentos do Starlette 0.41.3 (tarefa de fundo após cancelamento) e do LiteLLM 1.102.1 (fechar o upstream quando o cliente fecha): atualizar qualquer um exige repetir `23-desconexao`.
6. O `X-Accel-Buffering: no` não se mostrou necessário nesta borda; continua como proteção contra outras configurações, sem evidência de efeito aqui.
7. Medições num único host (Docker Desktop), com o simulador determinístico: TTFT e velocidade fixos; um LLM real varia com fila e carga.
8. Consumidores que esperavam o JSON integral precisam mudar (mudança deliberada de contrato de entrega).
9. A reserva de orçamento durante um fluxo longo não foi medida (ADR 0010).

## 31. Perguntas de fixação

1. O provider Anthropic manda `200` e cabeçalhos em 5 ms e o 1º texto em 806 ms. Se a app fizesse o mesmo, qual seria o TTFB e por que ele **não** provaria o requisito de 1,5 s?
2. No exercício do "falso streaming", o consumidor recebeu 8 trechos. Por que o 1º trecho ainda chegou em 1,0 s, e como identificar esse padrão olhando só para o código?
3. Uma leitura de rede trouxe `data: {"chunk": "n\xc3` e a próxima trouxe `\xa3o"}\n\n`. O que quebraria se cada leitura fosse tratada como um evento, e quem resolve isso no `medir_sse.py` e no adapter?
4. Por que a rota consome o 1º trecho **antes** de criar a `StreamingResponse`? O que mudaria no contrato de erro se ela não fizesse isso?
5. Em `midstream_error`, o status foi `200` e o resultado foi falha. Onde está o "resultado real" da operação e por que o HTTP não permite corrigir o status?
6. Liste três consequências de o gateway iniciar uma nova geração no equivalente depois de "Olá! Sinto muito pelo".
7. Qual é a diferença entre o `retry:` do SSE e o `InternalServerErrorRetries: 1` do gateway?
8. Por que um timeout de duração total de 15 s seria errado para a F2, e por que, mesmo assim, existe um teto de 60 s?
9. Com o primário travado, o 1º trecho saiu aos 20,8 s com `timeout: 20` e aos 4,8 s com `stream_timeout: 4`. O que exatamente cada parâmetro mede num fluxo?
10. Por que a F2 não precisa de heartbeat, e que problema um heartbeat criaria no cenário "tudo travado"?
11. O consumidor lento leu por 61,7 s e o provider terminou em 16,1 s. Onde ficou a diferença, e o que mudaria com uma sugestão 100 vezes maior?
12. Antes da correção, o atendente que fechava a aba deixava o provider gerando por 16 s. Que peça não era fechada, e por que fechar o generator foi suficiente para parar o provider?
13. Uma sugestão normal gera 607 eventos SSE. Quantas unidades consome do RPM da chave, quantas chamadas físicas e quanto custa? E se o fallback para o `gpt-fake-large` acontecer sem `include_usage`?
14. Por que o contrato de streaming é um Protocol separado (`StreamingLanguageModel`) e não uma segunda operação em `LanguageModel`? Que princípio isso preserva para F1, F3 e F4?
15. Por que streaming não serve para o relatório mensal da F3, mesmo que o modelo também gere o relatório aos poucos?
