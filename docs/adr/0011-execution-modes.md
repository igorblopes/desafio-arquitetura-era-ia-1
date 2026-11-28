# 0011. Escolher o modo de execução de cada feature pelo consumidor: síncrono na F1 e F4, streaming na F2, Asynchronous Request-Reply na F3

- Status: aceita para as quatro features: F1 e F4 (validadas no Passo 13), F2 (Passo 14) e F3 (Passo 15)
- Data: 2026-11-28 (F1 e F4); 2026-11-28 (F2, Passo 14); 2026-11-28 (F3, Passo 15)
- Nível: solução
- Depende de: [0003](0003-ai-gateway.md), [0005](0005-resilience-policy.md), [0006](0006-fallback-policy.md), [0010](0010-gateway-governance.md); a execução da F3 está no [0012](0012-in-process-report-jobs.md)
- Evidências: [`docs/execucao/evidencias/`](../execucao/evidencias/) (F1, F4) · [`docs/streaming/evidencias/`](../streaming/evidencias/) (F2) · [`docs/assincrono/evidencias/`](../assincrono/evidencias/) (F3) · Relatórios: [`docs/execucao/relatorio-execucao.md`](../execucao/relatorio-execucao.md), [`docs/streaming/relatorio-streaming.md`](../streaming/relatorio-streaming.md), [`docs/assincrono/relatorio-assincrono.md`](../assincrono/relatorio-assincrono.md)

> **Legenda de cores:** 🟦 Consumidor, borda e app · ⬜ Gateway · 🟩 Provider e sucesso · 🟥 Falha ou recusa · 🟨 Decisão

Este ADR é o registro **único** dos modos de execução do helpdesk, com uma seção por feature, como o enunciado exige. A seção da F2 foi concluída no Passo 14 e a da F3 no Passo 15; onde a tarefa da F3 vive e quem a executa está no [ADR 0012](0012-in-process-report-jobs.md), sem duplicar esta decisão.

## Contexto

| Fato | Fonte | Consequência para o modo de execução |
|---|---|---|
| A borda (nginx) encerra com `504` se o upstream passar **30 s** sem mandar byte | `edge/nginx.conf` (`proxy_read_timeout 30s`) | qualquer resposta síncrona precisa terminar antes; não podemos mudar a borda |
| Sem streaming, o provider só manda bytes **no fim** da geração | `provider-fake/README.md` ("a resposta chega inteira no fim") | o tempo de uma chamada é TTFT + tokens de saída ÷ velocidade |
| `large`: 800 ms até o 1º token, 40 tokens/s | `provider-fake/README.md` | F1 e F4 (~11 a 17 tokens) ~1,1 s; F2 (~600 tokens) ~16 s; F3 ~10 s por lote de 150 tickets |
| Retry, backoff e fallback no gateway; prazo global na app | ADRs 0005 e 0006; `app/helpdesk/config.py` | uma requisição síncrona pode atravessar até 4 chamadas; o prazo não reinicia |
| Recusa de governança antes do router | ADR 0010 | recusa é imediata, não consome provider |
| Rotas `def` no FastAPI 0.115.6, SDK `openai` síncrono com `max_retries=0` | `app/helpdesk/main.py`, `adapters/gateway.py` | cada requisição em espera ocupa **uma thread** do pool (40 por padrão) |

As quatro features têm consumidores diferentes: o cliente na abertura do ticket (F1), o atendente lendo uma sugestão longa (F2), a gestão que pede o relatório do mês (F3) e uma automação de troca e devolução sem revisão humana (F4). Um único modo para todas seria escolher pela tecnologia, não pelo consumidor.

## Alternativas consideradas

| Critério | Request-Response síncrono | Streaming (SSE) | Asynchronous Request-Reply |
|---|---|---|---|
| O consumidor recebe | o resultado completo na resposta | partes enquanto são geradas | um identificador; o resultado vem depois (polling ou callback) |
| Métrica principal | tempo total | tempo até o 1º trecho | tempo até o job concluir + atraso de consulta |
| Contrato HTTP | o da v1 (sem mudança) | muda (`text/event-stream`, eventos) | muda (`202` + recurso de status) |
| Estado no servidor | nenhum | conexão aberta | job persistido, com ciclo de vida |
| Erro | status + corpo | só antes do 1º byte; depois, evento de erro | estado `failed` no job |
| Acoplamento temporal | total: cliente, app, gateway e provider vivos ao mesmo tempo | total, mas o cliente já consome | desacoplado: o pedido termina antes do trabalho |
| Complexidade | menor | média (cliente e proxy precisam entender fluxo) | maior (fila ou worker, armazenamento, consulta) |

Nenhuma é superior em geral. As três perguntas abaixo organizam a escolha.

## Árvore de decisão

A árvore é um instrumento de análise do contexto, não uma regra automática: cada resposta precisa vir do negócio e das medições.

```mermaid
flowchart TD
    Q1{"1. Alguém está esperando agora?<br/>(pessoa ou sistema bloqueado no resultado)"}:::d
    Q2{"2. A operação cabe no orçamento de latência?<br/>(requisito do consumidor e 30 s da borda, já com falhas)"}:::d
    Q3{"3. O resultado é consumível aos poucos?<br/>(um pedaço já tem valor sozinho)"}:::d
    S["Síncrono<br/>Request-Response"]:::p
    ST["Streaming<br/>SSE"]:::e
    A["Asynchronous<br/>Request-Reply"]:::g
    Q1 -- "não" --> A
    Q1 -- "sim" --> Q2
    Q2 -- "sim, com folga" --> S
    Q2 -- "não" --> Q3
    Q3 -- "sim" --> ST
    Q3 -- "não" --> A
    F1["F1 classificação"]:::e -.-> S
    F4["F4 extração"]:::e -.-> S
    F2["F2 sugestão"]:::e -.-> ST
    F3["F3 relatório"]:::e -.-> A
    classDef d fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef p fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef e fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef g fill:#f3f4f6,stroke:#4b5563,color:#111827
```

Duas ressalvas: (a) "cabe no orçamento" inclui o pior caso de falha, não só a latência normal; (b) "consumível aos poucos" é uma pergunta sobre o **consumidor**, não sobre o modelo: todo LLM gera tokens aos poucos, mas uma classificação pela metade não serve para nada.

## Decisão

| Feature | Q1 Alguém esperando? | Q2 Cabe no orçamento? | Q3 Consumível aos poucos? | Modo | Situação |
|---|---|---|---|---|---|
| F1 classificação | sim, o cliente na tela | sim: ~1,1 s normal; ≤ 8,1 s no pior caso do gateway; teto de 14 s | não: 2 valores de enum | **síncrono** | ✅ validado |
| F4 extração | sim, uma automação bloqueada | sim: ~1,1 s normal; ≤ 6,1 s no pior caso do gateway; teto de 14 s | não: a automação precisa do par pedido + produto | **síncrono** | ✅ validado |
| F2 sugestão | sim, o atendente | não: 16,0 s até qualquer texto; primário travado não cabia (503 aos 25 s) | sim: texto lido e editado enquanto é escrito | **streaming (SSE)** | ✅ validado (Passo 14) |
| F3 relatório | não: o painel pede e volta depois; ninguém fica na tela | não: o mês leva 335,6 s (34 lotes de ~9,7 s), 11× os 30 s da borda | não: um agregado parcial engana | **Asynchronous Request-Reply** | ✅ validado (Passo 15) |

**Internamente, as rotas continuam `def`** (F2 e F3 inclusive; na F3 o trabalho longo nem roda na rota, e sim num thread pool próprio, ADR 0012: o generator síncrono do fluxo é consumido pelo Starlette no thread pool, um `next()` por evento). **F1 e F4 continuam como estão:** rotas `def` (o FastAPI as executa no thread pool), cliente HTTP síncrono, uma única chamada ao gateway com prazo global de 14 s. O modo de comunicação percebido pelo consumidor (síncrono) é independente do modelo de execução interno (thread bloqueada); trocar para `async def` + cliente assíncrono não mudaria o contrato nem os tempos medidos, só a forma de esperar, e não resolve nenhum problema observado (seção "Consequências").

### 🟦 F1: classificação de tickets

- **Negócio:** a classificação acontece na abertura do ticket; o cliente espera a confirmação na tela.
- **Contrato** (inalterado): `POST /tickets/classification`, entrada `{"ticket_id", "text"}`, saída `{"ticket_id", "category", "priority"}` com `category` ∈ `delivery`, `payment`, `exchange_return`, `product_defect`, `other` e `priority` ∈ `low`, `medium`, `high`.
- **Por que não streaming:** a saída tem ~11 tokens; o primeiro token chega em 0,8 s e o último em ~1,1 s. Entregar `{"category": "deliv` não ajuda ninguém, e o cliente precisaria entender eventos.
- **Por que não assíncrono:** o cliente está esperando agora; um `202` exigiria polling na tela, um recurso de job e estado no servidor para economizar ~1 s que já cabe no requisito.
- **Requisitos:** resultado completo em até **3 s** em modo normal; sucesso via fallback ou erro explícito em até **15 s** com o provider travado; tudo medido pela borda.
- **Resultados:**

| Cenário | Status | Tempo pela borda | Chamadas | Evidência |
|---|---|---|---|---|
| Normal, 9 entradas × 3 + 20 repetições | `200` | 1,062–1,163 s (mediana 1,088); 0 acima de 3 s | 1, primário | `02-normal-f1.json` |
| Primário travado (`timeout`) | `200` pelo `claude-fake-large` | 4,10 s (3×) | 2 | `05-primario-timeout.json` |
| Primário `500` | `200` pelo equivalente | 2,66–3,85 s | 3 | `04-primario-500.json` |
| Dois `large` em `500` | `200` pelo `gpt-fake-mini` (aprovado no ADR 0006) | 2,46–2,57 s | 4 | `08-larges-500.json` |
| Tudo travado | `503 model_timeout` | 8,05 s | 3 | `10-providers-timeout.json` |
| Gateway congelado | `503 model_timeout` (prazo da app) | 14,02 s | 0 | `13-gateway-congelado-deadline.json` |

- **Consequências:** a F1 depende de o gateway e um provider estarem vivos no instante da abertura do ticket (acoplamento temporal); com indisponibilidade total, o cliente recebe um erro explícito em segundos, e o ticket pode ser aberto sem classificação pelo cliente da API (decisão do produto, fora do escopo).

### 🟦 F2: sugestão de resposta (streaming SSE, validado no Passo 14)

- **Negócio:** o atendente está na tela, lê e edita a sugestão antes de enviar ao cliente. A saída é longa (2.424 caracteres, 606 tokens no `large` para o ticket do enunciado) e, ao contrário de F1 e F4, **um começo já tem valor**: dá para ler a saudação e o primeiro ponto enquanto o resto é escrito.
- **Contrato original (v1 a Passo 13):** `POST /tickets/reply-suggestion`, entrada `{"ticket_id", "text"}`, saída `200 application/json` `{"ticket_id", "suggestion"}` inteira.
- **Problema da espera integral (baseline, `01-baseline-sincrona.json`, 6 execuções):** TTFB = 1º conteúdo = tempo total = **15,97–16,04 s**. O provider já gerava aos poucos, mas sem streaming entregava tudo no fim; o atendente olhava 16 s de tela vazia. Timeout e fallback (Passos 10 e 11) não mudam isso: eles limitam o pior caso, não fazem o começo chegar antes. E com o primário travado a F2 síncrona respondia `503` aos 25 s, sem tempo para o equivalente (limitação aceita no ADR 0006).
- **Árvore de decisão:** Q1 sim (o atendente espera agora); Q2 não (16 s até qualquer texto, e o pior caso com fallback passava da borda); Q3 **sim** (texto consumível aos poucos) → streaming.

| Alternativa | Benefício | Limitação | Veredito |
|---|---|---|---|
| Síncrono (manter) | contrato simples, já validado | 16 s de espera sem nada na tela; primário travado não cabe | ❌ não resolve a experiência |
| **Streaming SSE** | 1º trecho em 0,82 s; o atendente lê enquanto o modelo escreve | conexão aberta ~16 s; erro depois do `200` só como evento; cliente precisa ler fluxo | ✅ escolhido |
| WebSocket | bidirecional | o atendente não envia nada durante a geração; upgrade, ciclo de vida próprio, a borda não tem `Upgrade` configurado | ❌ complexidade sem uso |
| Assíncrono (`202` + consulta) | desacopla no tempo | o atendente quer ler já; polling atrasaria cada pedaço e exigiria estado de job | ❌ é o padrão da F3, não da F2 |

- **Por que SSE:** comunicação de uma via (servidor → atendente), texto, sobre o HTTP comum que a borda já repassa, com delimitação de eventos padronizada (WHATWG). Não exige mudar a rota para GET: o consumidor lê o corpo do `POST` com `fetch` + `ReadableStream` (o `EventSource` do navegador só faz GET e não é necessário).
- **Contrato novo (mudança deliberada do formato de entrega; rota e entrada iguais):**

```text
HTTP/1.1 200 OK
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache

data: {"chunk": "Olá!"}

data: {"chunk": " Sin"}

event: end
data: {"ticket_id": "TK-00042"}

```

| Situação | Resposta |
|---|---|
| Trecho de texto | `data: {"chunk": "<texto>"}` + linha vazia, em ordem; JSON numa linha (quebras de linha, aspas e acentos escapados dentro do JSON) |
| Geração concluída | `event: end` + `data: {"ticket_id"}`; só com `finish_reason` recebido do gateway |
| Falha depois do 1º trecho | `event: error` + `data: {"ticket_id", "message": "A geração foi interrompida"}`; nenhum `end`; fluxo encerrado |
| Falha antes do 1º trecho | **não abre fluxo**: o mesmo JSON de erro das outras features (`503 model_unavailable`/`model_timeout`/`model_budget_exceeded`/`model_throttled`, `502 model_rejected`) |
| Entrada inválida | `422` JSON, sem chamar o modelo (como antes) |

Resultado lógico preservado: a concatenação dos `chunk` é o texto do golden master da caracterização, byte a byte (`13-integridade.json`, TK-00042 e TK-00100). Sem `id`, `retry`, heartbeat nem reconexão: retomar uma geração não é possível (o modelo não continua de um ponto) e nenhum requisito pede.

- **Implementação (nível software, sem ADR separado):** contrato `ports.StreamingLanguageModel.stream(capability, prompt) -> Iterator[str]` (término normal = concluído; `LanguageModelError` durante a iteração = falha); o **mesmo** `GatewayLanguageModel` cumpre `LanguageModel` e `StreamingLanguageModel` (um cliente, um pool, uma tradução de erros); `suggestion.suggest` devolve o iterador; `sse.py` serializa; a rota consome o 1º trecho **antes** do `StreamingResponse` (para ainda poder devolver erro HTTP), envia `X-Accel-Buffering: no` e `Cache-Control: no-cache` e fecha o generator numa tarefa de fundo que roda também quando o atendente desconecta.

- **Resiliência no fluxo** (ADRs 0005 e 0006 revisados):

| Estado | Timeout | Retry | Fallback | Erro comunicado como |
|---|---|---|---|---|
| Antes do 1º trecho | gateway: silêncio de 4 s por tentativa (`stream_timeout`; mini 2 s); app: 15 s sem bytes e 15 s até o 1º texto | primário 1× em `500`/`503` (gateway) | equivalente, depois `claude-fake-mini` (aprovado) | status HTTP + JSON (`503`/`502`) |
| Depois do 1º trecho | gateway 4 s de silêncio; app 15 s de silêncio e 60 s de total | **não** | **não** (nem o gateway faz: só há fallback sem conteúdo gerado) | `event: error`, fluxo encerrado, `200` mantido |
| Concluído | — | — | — | `event: end` |
| Consumidor desconectou | — | — | — | nada a enviar; a app fecha a conexão com o gateway |

- **Resultados (pela borda, `docs/streaming/evidencias/`):**

| Cenário | Status | 1º trecho | Total | Chamadas (`/admin/calls`, todas `stream: true`) | Evidência |
|---|---|---|---|---|---|
| Normal, 10 × TK-00042 + 3 × TK-00100 | `200` + `end` | **0,815–0,844 s** | 16,11–16,21 s | 1, `claude-fake-large` 19 → 606 tokens | `10-normal.json` |
| Primário `500` | `200` + `end`, texto idêntico | 2,62–3,83 s | 17,9–19,1 s | `claude` 500, 500, `gpt-fake-large` 200 | `14-fallback-500.json` |
| Primário travado | `200` + `end`, texto idêntico | 4,83 s | 20,14 s | `claude` 504, `gpt-fake-large` 200 | `15-timeout.json` |
| Primário `slow` | `200` + `end` | 4,84 s | 20,16 s | `claude` (cortado aos 4 s), `gpt` 200 | `15b-slow.json` |
| `midstream_error` no primário | `200`, 151 trechos (604 car.) + `error` | 0,82 s | 4,64 s | 1, `claude` 500; nenhuma nova geração | `16-midstream.json` |
| Dois `large` em `500` | `200` + `end` pelo mini (1.066 car.) | 2,62–2,73 s | 4,5–4,7 s | 500, 500, 500, `claude-fake-mini` 200 | `17-larges-500.json` |
| Primário `500` + equivalente `midstream_error` | `200`, 151 trechos + `error` | 2,66 s | 6,48 s | 500, 500, `gpt` 500; mini **não** chamado | `20-primario-500-equivalente-midstream.json` |
| Tudo em `500` | `503 model_unavailable` (JSON) | — | 2,08–2,36 s | 4 | `18-tudo-500.json` |
| Tudo travado | `503 model_timeout` (JSON) | — | 10,06 s | 3, sem cadeia órfã | `19-tudo-timeout.json` |

Requisitos do enunciado: 1º trecho ≤ 1,5 s (máx. 0,844 s ✅); 1º trecho < metade do total (proporção máx. 0,052 ✅); entrega progressiva (606 eventos espalhados por 15,3 s, ~40 por segundo, em todas as fronteiras ✅); `text/event-stream` ✅; falha no meio = `event: error` e fim do fluxo ✅; nenhum `504` da borda em nenhum cenário ✅.

- **Consequências:**
  - ✅ Latência percebida de 16,0 s para 0,82 s (−94,9 %); o tempo total não muda (+0,9 %): streaming não acelera o modelo.
  - ✅ O primário travado passou a ser recuperável (1º trecho aos 4,83 s): o limite que importa virou o **silêncio**, não a duração.
  - ✅ Custo e tokens iguais aos do síncrono (mesma geração; a contabilização é por requisição, não por evento): US$ 0,009147 no normal. O adapter pede `include_usage` ao gateway para que o fallback em streaming seja cobrado pelos tokens do provider (ADR 0010, revisão do Passo 14).
  - ✅ Se o atendente fecha a conexão, a app fecha o generator e a conexão com o gateway, e o gateway encerra a geração no provider (1,3 s em vez de 16 s, `23-desconexao.json`), sem mecanismo de cancelamento distribuído.
  - ⚠️ Um `200` não significa mais "sucesso": só o evento terminal diz como a geração acabou. O consumidor precisa tratar `end` e `error`.
  - ⚠️ Texto parcial não é recuperado: depois de uma falha no meio, o atendente tem um começo e um aviso; uma nova sugestão é uma nova requisição, decidida por ele.
  - ⚠️ Conexão e uma thread ocupadas durante toda a geração (~16 s por atendente; cada `next()` bloqueia uma thread do pool de 40 até o trecho chegar). 20 fluxos simultâneos: 1º trecho máx. 1,01 s; 45: máx. 1,84 s, acima do 1,5 s (`24-concorrencia.json`). O enunciado não fixa concorrência; se fixar, a alavanca é o tamanho do pool ou `async def` com cliente assíncrono, sem mudar o contrato.
  - ⚠️ Fluxo interrompido (falha no meio ou desconexão) é subcontado pelo gateway: entrada + 1 token de saída, não o que o provider gerou (ADR 0010, revisão do Passo 14).
  - ⚠️ A correção da desconexão depende de o Starlette rodar a tarefa de fundo depois do cancelamento (Starlette 0.41.3) e de o LiteLLM fechar o upstream quando o cliente fecha (v1.102.1); uma atualização de qualquer um exige repetir `23-desconexao`.

### 🟦 F3: relatório de temas (Asynchronous Request-Reply, validado no Passo 15)

- **Negócio:** a gestão pede, num painel interno do navegador, o relatório de temas de um período (o mês tem 5.000 tickets). Ninguém precisa dele em segundos; precisa dele **correto** e disponível depois. O painel não expõe callback. Um agregado errado ou incompleto induz decisões erradas sem avisar ninguém.
- **Diagnóstico original (Dor 1, README):** o `POST` processava 34 lotes em série dentro da requisição: `504` da borda aos 30,03 s, e a thread seguiu chamando o modelo por ~5 min (30 chamadas e US$ 0,75 **depois** do `504`), em silêncio. Baseline deste passo (`00-baseline-sincrona.json`): 1 dia 9,9 s, 2 dias 19,7 s, **3 dias 29,6 s**; três lotes é o máximo que cabe na borda.
- **Processamento:** `tickets.in_period` (datas inclusivas) → lotes de 150 (`TICKETS_PER_CALL`, imposto pela janela de 8.000 tokens: ~6.700 tokens de entrada por lote cheio) → 1 chamada `topics-report` por lote, em série → soma das contagens por tema, até 3 exemplos, ordenação por contagem e nome. O mês: **34 lotes (33 × 150 + 1 × 50)**. Mantido sequencial: o requisito é o aceite, não a conclusão; paralelizar multiplicaria RPM e custo simultâneo sem requisito que o justifique.
- **Alternativas:** síncrono (contrato simples, mas o mês não cabe: aumentar o timeout da borda só desloca o problema, mantém conexão e thread presas por minutos, e `edge/` não pode mudar); streaming (mantém a conexão os mesmos 5,6 min, sem entrega parcial útil: o valor está no agregado final); **assíncrono** (desacopla o tempo do consumidor do tempo do trabalho, ao custo de estado de tarefa no servidor).
- **Decisão:** Asynchronous Request-Reply com **polling** (o painel não tem endpoint para webhook; long polling e SSE manteriam conexões abertas). Tarefa em memória, executada por um thread pool de 2 workers no processo da app, capacidade de 6 tarefas não terminais ([ADR 0012](0012-in-process-report-jobs.md)).

```mermaid
stateDiagram-v2
    [*] --> pending: POST admitido (UUID, 202)
    pending --> running: worker assume
    pending --> failed: não começou em 30 min, app encerrando
    running --> done: todos os lotes ok e agregação (resultado gravado na mesma transição)
    running --> failed: lote falhou após retry e fallback, recusa de governança, saída inválida, sem progresso, limite do job, app encerrando
    done --> [*]
    failed --> [*]
```

- **Contrato HTTP:**

| Operação | Requisição | Resposta |
|---|---|---|
| Pedir | `POST /reports/topics` `{"start","end"}` (inalterado) | `202` + `Location: /reports/topics/status/{id}` + `Retry-After: 5` + `{"job_id","state":"pending"}`; `422` para período inválido (sem tarefa); `503 report_capacity_exceeded` + `Retry-After: 30` sem vaga (sem tarefa) |
| Acompanhar | `GET /reports/topics/status/{id}` | `200 {"state":"pending"}` · `200 {"state":"running","progress":"1800/5000"}` + `Retry-After: 5` · `200 {"state":"failed","progress","reason","code"}` · `303` + `Location: /reports/topics/{id}` · `404 report_not_found` |
| Recuperar | `GET /reports/topics/{id}` | `200` + o relatório da v1 (`start`, `end`, `total_tickets`, `topics`) · `409 report_not_done` (pending, running ou failed) + `Location` do status · `404` |

  `progress` = tickets de lotes **concluídos** / tickets do período (nunca adiantado; retry e fallback não contam em dobro). `reason` começa com "Não foi possível concluir o relatório." e `code` é estável (`model_unavailable`, `model_timeout`, `model_budget_exceeded`, `model_throttled`, `model_rejected`, `model_invalid_output`, `job_stalled`, `job_deadline_exceeded`, `job_not_started`, `job_interrupted`, `report_error`). Consultas não chamam o modelo nem refazem a soma.
- **Resiliência:** retry e fallback continuam **por chamada, no gateway** (primário `claude-fake-large` 2× em `500`; equivalente `gpt-fake-large` 1×; **sem mini**, ADR 0006). O executor não repete nada. Um lote que esgota a cadeia encerra o job em `failed`: os lotes já feitos não são refeitos, os seguintes não começam e nada é publicado. Prazos: 12 s por tentativa (gateway), 25 s por lote (app), 40 s sem progresso, limite do job = lotes × 25 s + 30 s.
- **Governança:** cada lote é uma requisição ao gateway com a chave `helpdesk-app`; orçamento e RPM podem recusar o 1º lote ou um do meio. A recusa não chega ao provider, não dispara fallback nem troca de chave, e o job termina `failed` (`model_budget_exceeded`, `model_throttled`). Status e resultado não consomem tokens.
- **Resultados (pela borda, `docs/assincrono/evidencias/`):**

| Cenário | Aceite | Estado terminal | Tempo até o terminal visível | Chamadas `topics` | Evidência |
|---|---|---|---|---|---|
| Mês, normal | `202` em 4,6 ms | `done`, `total_tickets: 5000`, 15 temas | 335,6 s (polling no `Retry-After`) | 34 × `claude-fake-large 200`; 222.114 / 12.162 tokens; US$ 0,848772 | `04-mensal.json`, `04b-mensal-custo-gateway.json` |
| Dois providers inteiros em `error_500`, mês | `202` em 4,8 ms | `failed`, `model_unavailable`, `progress 0/5000` | **2,48 s** (polling 0,25 s); 5,21 s no `Retry-After` | 3 (claude 500 ×2, gpt 500); nenhum lote depois | `06-falha-total-60s.json`, `06b-falha-total-60s-resolucao.json` |
| Primário `500`, 2 dias | `202` | `done`, igual ao normal | 24,0 s | por lote: claude 500 ×2 + gpt 200 | `05-fallback-500.json` |
| Primário travado, 1 dia | `202` | `done` | 22,0 s | claude 504 + gpt 200 | `07a-timeout-primario.json` |
| Tudo travado, 1 dia | `202` | `failed`, `model_timeout` | 24,3 s | claude 504 + gpt 504 | `07c-tudo-timeout.json` |
| Dois large `500`, mini no ar | `202` | `failed`, `model_unavailable` | 2,8 s | 3; **nenhuma no mini** | `08-larges-500.json` |
| Falha a partir do 2º lote, 3 dias | `202` | `failed`, `progress 150/443` | 12,4 s | lote 1 `200` uma vez; lote 2 a cadeia inteira; lote 3 nunca | `09-falha-intermediaria.json` |
| 2 relatórios + F1, F2, F4, health e status | `202` × 2 | `done` × 2, isolados | — | 3 | `12-concorrencia.json` (status 2 ms; F1 1,09 s; F2 1º trecho 0,82 s) |

- **Consequências:** ✅ o consumidor espera ~5 ms em vez de receber `504`; o trabalho em background tem identidade, estado, progresso real e fim garantido (`done` ou `failed`); nenhum relatório parcial é publicado. ⚠️ Estado de tarefa no servidor (perdido ao reiniciar, ADR 0012); o consumidor precisa fazer polling e tratar `failed`; o tempo total do relatório **não** diminuiu (335,6 s, contra ~5,4 min da v1) e o custo é o mesmo (US$ 0,85): o que mudou é que ninguém fica esperando e o trabalho deixou de ser órfão.
- **Limitações:** sem retomar a partir do lote que falhou (um novo pedido refaz tudo); sem deduplicação de pedidos iguais (não exigida); encerrar o job localmente não cancela a chamada em andamento no gateway e no provider.

### 🟦 F4: extração de dados do pedido

- **Negócio:** alimenta uma automação de troca e devolução **sem revisão humana**. Dado errado vira troca indevida, frete, estoque e prejuízo; uma falha explícita é melhor que um resultado errado.
- **Contrato** (inalterado): `POST /tickets/extraction`, saída `{"ticket_id", "order_number", "product"}`; `order_number` é `#` + 6 dígitos ou `null`; `product` é texto ou `null`. `null` significa "o processamento terminou e o ticket não cita o dado"; falha operacional nunca vira `null`.
- **Por que não streaming:** a automação não consegue agir só com o número do pedido; entregar o par em duas partes só adiciona estado no cliente.
- **Por que não assíncrono:** a extração leva ~1,1 s e o pior caso cabe com folga no prazo; um job exigiria armazenamento e consulta sem nenhum problema demonstrado para resolver. Se no futuro o volume da automação exigir processamento em lote, a decisão deve ser revista.
- **Requisito:** timeout explícito e sucesso via fallback ou erro explícito em até **15 s** com o provider travado. O enunciado não fixa 3 s para a F4; não adotamos objetivo interno de latência (não há consumidor humano para justificá-lo), só registramos o observado.
- **Resultados:**

| Cenário | Status | Tempo pela borda | Chamadas | Evidência |
|---|---|---|---|---|
| Normal, 7 entradas × 3 + 20 repetições | `200`, nulos legítimos preservados | 1,062–1,237 s (mediana 1,088) | 1, primário | `02-normal-f4.json` |
| Primário travado | `200` pelo `claude-fake-large`, mesmos valores | 4,25 s (3×) | 2 | `05-primario-timeout.json` |
| Dois `large` em `500` (mini no ar) | `503 model_unavailable`, **nenhuma chamada ao mini** | 2,25–2,35 s | 3 | `08-larges-500.json` |
| Tudo travado | `503 model_timeout` | 6,05 s | 2 | `10-providers-timeout.json` |
| Saída do modelo sem um dos campos | `502` (antes: `200` com `null` fictício) | — | 1 | `15-contrato-saida-antes.txt`, `tests/execution` |

- **Consequências:** a disponibilidade da F4 é deliberadamente menor que a da F1 (sem modelo inferior): o `mini` erra o pedido em 150/1.000 tickets e omite o produto em 192/1.000 (ADR 0006). Aumentar a disponibilidade com ele trocaria falhas visíveis por erros silenciosos na automação.

### Contrato de saída (complemento desta decisão)

Num fluxo síncrono, o consumidor confia que `200` significa "resultado utilizável". Por isso o Passo 13 fechou um defeito herdado da v1: saída do modelo fora do contrato virava `500` genérico (JSON inválido, tipo errado) ou, na F4, `200` com `null` fictício (campo ausente) ou com número inválido (`"#481516\n"`, dígitos não ASCII). Agora toda saída fora do contrato vira `502` explícito (`{"detail": ...}`), o `ticket_id` é sempre o da requisição e a F4 exige os dois campos presentes (mesmo nulos) e o número com `fullmatch` de `#[0-9]{6}`. Detalhes no relatório, seções 17 a 19.

## Consequências gerais

Os três padrões convivem porque cada um responde a um consumidor diferente: o síncrono (F1, F4) devolve tudo na mesma conexão; o streaming (F2) mantém a conexão mas entrega desde o 1º trecho; o assíncrono (F3) encerra a conexão em milissegundos e transfere a espera para consultas curtas. As consequências abaixo são das features síncronas (F1, F4); as da F2 e da F3 estão nas seções delas.

✅ **Benefícios**
- Contrato HTTP da v1 preservado em F1 e F4 (e nas entradas de F2 e F3); só a forma de entrega da F2 e da F3 mudou, de propósito.
- Operação simples nas síncronas: nenhum estado de job, nenhuma fila. Nenhum serviço novo em nenhuma das quatro (a F3 usa memória e um thread pool do próprio processo, ADR 0012).
- Resultado disponível no fim da mesma requisição; erros explícitos com status e `code`.
- Tempos limitados por construção: timeout por tentativa e cadeia finita no gateway, prazo global de 14 s na app, abaixo dos 15 s exigidos e dos 30 s da borda.

⚠️ **Custos e limitações**
- **Acoplamento temporal:** cliente, borda, app, gateway e um provider precisam estar vivos ao mesmo tempo. O desacoplamento tecnológico dos Passos 06 a 09 não elimina isso.
- **Trabalho órfão:** quando a app desiste (gateway congelado), o gateway ainda processa a requisição depois e o provider cobra (`13b-chamadas-apos-despausar.json`). Geração em `slow` continua no provider depois do timeout.
- **Concorrência limitada por threads:** cada requisição em espera ocupa uma thread; acima de 40 simultâneas, as excedentes esperam (60 simultâneas: máximo 2,42 s, `12-concorrencia.json`). Não há requisito de throughput no enunciado; se aparecer, a alavanca é o tamanho do pool ou `async def` + cliente assíncrono, sem mudar o contrato.
- **Margem curta entre prazo e requisito:** 14 s de prazo contra 15 s exigidos (observado 14,02 s). Qualquer mudança no prazo precisa de nova medição.
- **Validação estrutural não é correção semântica:** `#123456` bem formado pode não ser o pedido do cliente.

## Revisão

Revisar quando: o enunciado fixar latência para a F4; aparecer requisito de throughput ou de atendentes simultâneos na F2; o volume da automação da F4 pedir lote; a borda mudar de prazo ou de configuração de buffering; o LiteLLM passar a fazer fallback depois do 1º trecho (o `MidStreamFallbackError` existe no código e hoje só age sem conteúdo gerado); ou a F3 precisar de durabilidade, várias réplicas ou retomada a partir do lote que falhou (ADR 0012).
