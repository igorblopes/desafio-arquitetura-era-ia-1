# Passo 15: processamento assíncrono da F3 (Asynchronous Request-Reply)

Este relatório responde às duas perguntas do passo: **como executar uma operação de longa duração sem obrigar o consumidor a permanecer conectado durante todo o processamento?** e **como garantir que uma tarefa assíncrona produza um resultado consistente ou alcance um estado explícito de falha, sem permanecer indefinidamente em execução?** Ele cobre a fundamentação (comunicação síncrona e assíncrona, jobs e workers, máquinas de estados, armazenamento, filas, execução em background, consistência, capacidade, contratos HTTP, polling, lotes e agregação), a decisão da F3 (ADRs 0011 e 0012), a implementação incremental, 14 experimentos pela borda, os testes e a preparação do Passo 16.

> **Legenda de cores dos diagramas:** 🟦 Consumidor, borda e app · 🟨 Tarefa (job) e decisão · ⬜ Gateway · 🟩 Provider e sucesso · 🟥 Falha ou recusa

**Conclusão curta.** A F3 passou a ser **Asynchronous Request-Reply**: o `POST /reports/topics` valida o período, registra uma tarefa com UUID, entrega-a a um thread pool de 2 workers da própria app e responde **`202` em 4,6 ms**, com `Location` e `Retry-After`. O relatório do mês (5.000 tickets, 34 lotes) foi gerado em background e ficou pronto em **335,6 s**, recuperável por `303` → `GET` com `total_tickets: 5000`, 34 chamadas `topics` `200` e US$ 0,848772. Com os dois providers inteiros em `error_500`, o job apareceu **`failed` com motivo em 2,48 s** (3 chamadas; os outros 33 lotes nunca começaram). Nenhum serviço novo: tarefas em memória com lock, capacidade de 6 (a 7ª recebe `503`), prazos que impedem `running` eterno. O tempo total do relatório e o custo **não** mudaram em relação à v1; o que mudou é que ninguém espera conectado e o trabalho deixou de ser órfão.

## Sumário

1. [Mapa das subetapas](#1-mapa-das-subetapas)
2. [Contexto recuperado (4.1)](#2-contexto-recuperado-41)
3. [Processamento assíncrono (4.2)](#3-processamento-assíncrono-42)
4. [Asynchronous Request-Reply (4.3)](#4-asynchronous-request-reply-43)
5. [Decisão da F3 e requisitos (4.4, 4.5)](#5-decisão-da-f3-e-requisitos-44-45)
6. [Baseline (4.6)](#6-baseline-46)
7. [Jobs, tasks e workers (4.7)](#7-jobs-tasks-e-workers-47)
8. [Máquina de estados (4.8)](#8-máquina-de-estados-48)
9. [Modelo de dados da tarefa (4.9)](#9-modelo-de-dados-da-tarefa-49)
10. [Gerenciamento de estado (4.10)](#10-gerenciamento-de-estado-410)
11. [Filas (4.11)](#11-filas-411)
12. [Execução em background e novos serviços (4.12, 4.13)](#12-execução-em-background-e-novos-serviços-412-413)
13. [Arquitetura (4.14)](#13-arquitetura-414)
14. [Consistência e concorrência (4.15)](#14-consistência-e-concorrência-415)
15. [Capacidade (4.16)](#15-capacidade-416)
16. [Contratos HTTP (4.17 a 4.20)](#16-contratos-http-417-a-420)
17. [Polling (4.21)](#17-polling-421)
18. [Lotes, contexto e agregação (4.22 a 4.24)](#18-lotes-contexto-e-agregação-422-a-424)
19. [Sequencial x paralelo e progresso (4.25, 4.26)](#19-sequencial-x-paralelo-e-progresso-425-426)
20. [Timeouts, deadlines e tarefas presas (4.27, 4.31)](#20-timeouts-deadlines-e-tarefas-presas-427-431)
21. [Falhas por lote, retry e fallback (4.28 a 4.30)](#21-falhas-por-lote-retry-e-fallback-428-a-430)
22. [Governança e custo (4.32, 4.33)](#22-governança-e-custo-432-433)
23. [Handoff e implementação incremental (4.34 a 4.40)](#23-handoff-e-implementação-incremental-434-a-440)
24. [Experimentos 01 a 12 (4.41 a 4.52)](#24-experimentos-01-a-12-441-a-452)
25. [Instrumento de validação (4.53)](#25-instrumento-de-validação-453)
26. [Antes e depois (4.54)](#26-antes-e-depois-454)
27. [Testes (4.55 a 4.57)](#27-testes-455-a-457)
28. [Revisão arquitetural e métricas (4.58)](#28-revisão-arquitetural-e-métricas-458)
29. [ADRs, README, integridade e versionamento (4.59 a 4.64)](#29-adrs-readme-integridade-e-versionamento-459-a-464)
30. [Preparação para o Passo 16 (4.65)](#30-preparação-para-o-passo-16-465)
31. [Limitações](#31-limitações)
32. [Perguntas de fixação](#32-perguntas-de-fixação)

## 1. Mapa das subetapas

| Bloco | Subetapas | Produto |
|---|---|---|
| Fundamentos | 4.1 a 4.3, 4.7, 4.8, 4.10, 4.11, 4.15, 4.17, 4.21 | seções 2 a 4, 7, 8, 10, 11, 14, 16, 17 e o [glossário](glossario.md) |
| Decisões | 4.4, 4.5, 4.9, 4.12 a 4.14, 4.16, 4.18 a 4.20, 4.22 a 4.33 | ADR 0011 (seção F3), ADR 0012 e as revisões dos ADRs 0005, 0006 e 0010 |
| Implementação | 4.34 a 4.40 | `app/helpdesk/jobs.py` (novo), `report.py`, `main.py`, `config.py`, `schemas.py`; [handoff](handoff-assincrono.md) |
| Evidências | 4.41 a 4.54 | `evidencias/00` a `12b`; `validar_relatorio.py`; `sondas_assincrono.py` |
| Testes | 4.55 a 4.57 | 6 arquivos novos em `tests/execution/`; caracterização, resiliência e fallback adaptados na `main` |
| Fechamento | 4.58 a 4.65 | métricas `async-execution-step-15`, README, [checkpoint](checkpoint-passo-15.md) |

Igor pediu execução completa do roteiro (sem pausar a cada subetapa, como nos Passos 10 a 14); as perguntas de fixação ficam na seção 32.

## 2. Contexto recuperado (4.1)

| Artefato | Informação relevante | Utilização nesta etapa |
|---|---|---|
| Diagnóstico da V1 (README, Dor 1) | mês: `504` aos 30,03 s; 34 chamadas em série, 30 iniciadas **depois** do `504`; US$ 0,75 pagos depois que o cliente desistiu | fundamentação da mudança e baseline do mês (não repetido) |
| `report.py` | lotes de `TICKETS_PER_CALL = 150`, em série; soma por tema, 3 exemplos, ordenação `(-count, topic)` | reutilizado: ganhou `validate`, `batch_count`, o gancho `progress` e a validação da saída de cada lote |
| `tickets.py` | lê `/data/tickets.jsonl` e filtra por data local inclusiva | inalterado; agora roda no worker, não na requisição |
| `schemas.py` | `PeriodInput`, `TopicsReport` | contrato de entrada e resultado preservados; 2 modelos só de documentação (`ReportAccepted`, `ReportStatus`) |
| `data/tickets.jsonl` | 5.000 tickets, todos em agosto de 2026 (137 a 186 por dia) | o maior período possível tem 34 lotes; isso fundamenta o limite do job |
| Contrato de IA e adapter | `LanguageModel.complete(capability, prompt)`; adapter único com deadline de 25 s por chamada na F3 | inalterados: o executor nunca vê modelo nem gateway |
| Ponto de composição (`main.py`) | instancia o adapter e as rotas | passa a instanciar também `JobStore` e `JobRunner` e o `lifespan` |
| `gateway/config.yaml` | `topics-report`: `claude-fake-large` (12 s, 2 tentativas em `500`) → `topics-report-equivalent` `gpt-fake-large` (12 s, 1 tentativa); sem mini | inalterado: retry e fallback por lote continuam lá |
| `compose.yaml` | app com 1 processo uvicorn; `gateway-db` é do gateway | nenhum serviço novo; o Postgres do gateway não é compartilhado |
| `edge/nginx.conf` | 30 s sem bytes → `504` | intocável; o `202` responde em milissegundos |
| `provider-fake/README.md` | contexto 8.000 tokens em todos; `large` 0,8 s + 40 tokens/s; tokens = `ceil(chars/4)`; modos de falha por provider ou modelo; `/admin/calls` guarda 5.000 | planejamento dos lotes, experimentos e prova das chamadas |
| ADRs 0005, 0006, 0010 | 12 s por tentativa, 25 s por lote, F3 sem mini, recusa de governança antes do router | revisados para o job (seção 29) |
| ADR 0011 | F3 assíncrona como hipótese | concluído (seção 5) |
| Testes | 32 caracterização, 33 resiliência, 42 fallback, 33 governança, 91 execução (Passo 14) | adaptados onde a F3 era lida no `POST`; 6 arquivos novos |
| Métricas | `streaming-step-14.csv` (22 arestas) | nova medição intermediária (seção 28) |

Confirmações: tags `v1-coupled` → `8028305` e `v2-decoupled` → `b637c5a` intactas; F1, F2 e F4 funcionando (suítes verdes antes de mudar o código); toda chamada pela capacidade `topics-report`; modelo primário `claude-fake-large`; fallback técnico `gpt-fake-large`; F3 **rejeita** o mini; lote de 150; agregação por soma. A árvore de trabalho estava limpa (Passo 14 commitado como `2ca9462`). Uma pendência herdada: o README aponta `docs/streaming/checkpoint-passo-14.md`, que não existe (fica para o Passo 16).

## 3. Processamento assíncrono (4.2)

- **Comunicação síncrona:** quem pede fica esperando a resposta na mesma interação. **Assíncrona:** o pedido e a resposta acontecem em momentos diferentes, e quem pede pode fazer outra coisa no meio.
- **Processamento em background (deferred processing):** o trabalho é feito fora do ciclo de vida da requisição que o pediu.
- **Desacoplamento temporal:** produtor e consumidor não precisam estar vivos ao mesmo tempo. **Temporal coupling** é o contrário: na v1, painel, borda, app, gateway e provider precisavam ficar de pé juntos por 5,4 min.
- **Message-driven:** componentes se comunicam por mensagens enviadas a um destinatário (um comando "gere o relatório"). **Event-driven:** componentes publicam fatos ("relatório concluído") sem saber quem reage. A F3 é a forma mais simples de message-driven: um comando registrado e um executor que o consome, dentro do mesmo processo.

| Aspecto | A: Síncrono (F1, F4) | B: Streaming (F2) | C: Asynchronous Request-Reply (F3) |
|---|---|---|---|
| Tempo de espera | o processamento inteiro | até o 1º trecho; depois, lendo | o aceite (ms); depois, consultas curtas |
| Conexão | aberta até o fim | aberta até o fim | fecha no aceite; uma por consulta |
| Estado no servidor | nenhum além da requisição | o fluxo em andamento | a tarefa: estado, progresso, resultado ou motivo |
| Complexidade operacional | menor | média (proxy precisa repassar) | maior (ciclo de vida, retenção, capacidade) |
| Recuperação de falhas | erro na resposta | erro antes do 1º byte ou `event: error` | estado `failed` consultável; resultado não depende da conexão |
| Experiência | espera bloqueada | lê enquanto chega | pede, sai, volta |

**`async def` não é processamento assíncrono de negócio.** Uma rota `async def` que faz `await` de 34 lotes antes de responder continua sendo Request-Response: o cliente espera os mesmos 5,6 min e a borda corta aos 30 s. `async def` muda **como o servidor espera** (corrotina no event loop em vez de thread); Asynchronous Request-Reply muda **o contrato com o consumidor** (`202` agora, resultado depois). As rotas da F3 continuam `def`; o trabalho longo roda num thread pool à parte.

## 4. Asynchronous Request-Reply (4.3)

Responsabilidades do padrão (Azure Architecture Center, *Asynchronous Request-Reply pattern*) e onde ficaram:

| # | Responsabilidade | Onde |
|---|---|---|
| 1-2 | receber e validar a entrada | `main.request_topics_report` + `report.validate` (Pydantic + `start <= end`) |
| 3-4 | registrar a operação e gerar o identificador | `JobStore.admit` (UUID v4, `pending`) |
| 5 | aceitar | `202` só depois do registro **e** da entrega ao executor |
| 6 | iniciar o processamento | `JobRunner._run` numa thread `report-job_N` |
| 7 | disponibilizar o estado | `GET /reports/topics/status/{id}` |
| 8 | registrar resultado ou falha | `JobStore.finish` / `JobStore.fail` (atômicos) |
| 9 | permitir a recuperação | `303` → `GET /reports/topics/{id}` |

| Conceito | Significado | No helpdesk |
|---|---|---|
| Solicitação recebida | o servidor recebeu a entrada | a requisição chegou à rota |
| Solicitação aceita | a operação foi admitida para processamento | `202` (tarefa registrada e entregue) |
| Processamento iniciado | um executor assumiu a tarefa | `running` |
| Processamento concluído | o resultado está disponível | `done` + `303` |
| Processamento malsucedido | a tarefa não conseguiu terminar | `failed` + `reason` |

**Aceite não é conclusão:** o `202` diz "assumi a responsabilidade", não "deu certo". **Um `202` sem registro** seria uma promessa sem dono: o cliente consultaria um id que não existe (`404`) ou, pior, um id registrado que nunca será executado e ficaria `pending` para sempre. Por isso a rota só responde depois que `admit` e `pool.submit` deram certo; se o executor já estiver encerrado, a tarefa é removida e a resposta é `503 report_unavailable`. **Não aceitar o que já se sabe que não dá para executar:** período inválido (`422`) e falta de vaga (`503` + `Retry-After`) são recusados **antes** de criar tarefa.

## 5. Decisão da F3 e requisitos (4.4, 4.5)

Árvore de decisão (ADR 0011): (1) **Alguém está esperando agora?** Não: o painel pede e volta. (2) **Cabe no orçamento de latência?** Não: 335,6 s contra 30 s da borda. (3) **É consumível aos poucos?** Não: um agregado parcial engana. As três respostas apontam para Asynchronous Request-Reply.

| Alternativa | Benefício | Limitação |
|---|---|---|
| Síncrono | simplicidade de contrato | o mês leva 11× o limite da borda |
| Streaming | entrega progressiva | conexão aberta 5,6 min; o valor está no agregado final; precisaria de heartbeat só para enganar a borda |
| **Assíncrono** | desacoplamento temporal | exige estado da tarefa, polling e ciclo de vida |

**Aumentar o timeout do Nginx só desloca o problema:** a conexão e uma thread ficariam presas 5,6 min por pedido; um mês com mais tickets ou um provider lento passaria do novo limite; um proxy corporativo, o navegador ou um balanceador no caminho tem o seu próprio limite; e `edge/` não pode mudar.

| Requisito | Limite | Observado |
|---|---|---|
| Aceite do mês, provider normal, pela borda | ≤ 1 s | 4,6 ms |
| Falha visível com os dois providers inteiros em `error_500` | ≤ 60 s desde a solicitação | 2,48 s (5,21 s no ritmo do `Retry-After`) |
| Conclusão do mês | sem prazo no enunciado | 335,6 s |

Os 60 s **não** são prazo de conclusão. Um relatório saudável de 5,6 min nunca é interrompido por isso.

## 6. Baseline (4.6)

Medido **antes** de mudar o código, pela borda, com a F3 ainda síncrona (`evidencias/00-baseline-sincrona.json`):

| Período | Tickets | Lotes | Tempo | Chamadas | Resultado |
|---|---|---|---|---|---|
| 2026-08-01 | 137 | 1 | 9,88 s | 1 × claude 200 | `200` (observado) |
| 2026-08-01 a 02 | 274 | 2 | 19,70 s | 2 | `200` (observado) |
| 2026-08-01 a 03 | 443 | 3 | **29,56 s** | 3 | `200` a 0,44 s do corte (observado) |
| Mês | 5.000 | 34 | `504` aos 30,03 s; trabalho até ~5,4 min | 34 (30 depois do `504`) | README, Dor 1 (observado no Passo 02, não repetido) |
| Mês, projeção | 5.000 | 34 | 34 × 9,74 s ≈ 331 s | 34 | projeção; confirmada no E04 (335,6 s) |

Lote cheio: 6.711 tokens de entrada e 361 de saída, ~9,83 s. Três lotes é o máximo que a forma síncrona aguenta; quatro já dariam `504`.

## 7. Jobs, tasks e workers (4.7)

| Conceito | Definição | No helpdesk |
|---|---|---|
| Job | unidade de trabalho de negócio com identidade e ciclo de vida | um relatório pedido (`Job` em `jobs.py`) |
| Task | a execução concreta (às vezes sinônimo de job; em `asyncio`, uma corrotina agendada) | a chamada de `_run` no thread pool |
| Worker | quem executa jobs | as 2 threads `report-job_N` |
| Producer / Consumer | quem cria trabalho / quem o consome | a rota `POST` / o worker |
| Dispatcher | quem entrega o trabalho a um executor | `JobRunner.submit` → `ThreadPoolExecutor.submit` |
| Scheduler | quem decide **quando** algo roda (cron, atraso, prioridade) | não existe: execução imediata em ordem de chegada |
| Execution context | onde o código roda (processo, thread, event loop) | processo da app, thread do pool próprio |
| Job lifecycle | estados de criação a término | `pending` → `running` → `done`/`failed` |

**Representação** (o `Job`), **mecanismo de início** (`submit`), **executor** (threads), **armazenamento do estado** (`JobStore`) e **armazenamento do resultado** (o campo `result` do mesmo objeto) são cinco responsabilidades lógicas e **três classes num módulo**, não cinco serviços. O que obrigaria a separá-las em serviços seria escala horizontal ou durabilidade, que não são requisitos.

## 8. Máquina de estados (4.8)

Estado inicial: `pending`. Transitórios: `pending`, `running`. Terminais: `done`, `failed`. Eventos: admissão, worker assume, lote concluído, lote falhou, prazo vencido, app encerrando.

```mermaid
stateDiagram-v2
    [*] --> pending: admit (UUID) · 202
    pending --> running: start (só um executor vence)
    pending --> failed: job_not_started (30 min) · job_interrupted
    running --> running: advance (lote concluído, progress real)
    running --> done: finish (resultado gravado na mesma transição)
    running --> failed: lote esgotou retry e fallback · recusa de governança · saída inválida · job_stalled (40 s) · job_deadline_exceeded · job_interrupted · report_error
    done --> [*]
    failed --> [*]
```

| Estado | Significado | Transições permitidas |
|---|---|---|
| `pending` | registrada, aguardando um worker | `running`, `failed` |
| `running` | processamento em andamento | `done`, `failed` |
| `done` | resultado completo disponível | nenhuma |
| `failed` | encerrada sem sucesso, com motivo | nenhuma |

| Invariante | Como é garantida | Teste |
|---|---|---|
| `done` tem resultado completo | `finish` recusa `None` e grava `result` e `done` na mesma seção crítica | `test_transicoes_invalidas_entre_estados_nao_terminais_sao_defeito` |
| `failed` tem motivo | `_fail` recebe `code` e `reason` obrigatórios | `test_failed_sempre_com_motivo` |
| não volta de `done`/`failed` para `running` | `TRANSITIONS[DONE] = TRANSITIONS[FAILED] = ∅`; `start` exige `pending` | `test_estados_terminais_nao_sao_sobrescritos` |
| resultado incompleto não é publicado | `report.topics` só retorna depois do último lote; qualquer falha levanta exceção | `test_falha_num_lote_vira_failed_com_motivo_sem_resultado_parcial` |
| execução tardia não sobrescreve terminal | transições a partir de terminal devolvem `False`; o worker descarta e registra no log | `test_running_sem_progresso_vira_failed_e_lote_tardio_nao_publica` |
| nunca indefinidamente transitório | prazos aplicados a cada leitura e transição (seção 20) | `test_limite_do_job_depende_da_quantidade_de_lotes`, `test_pending_que_nao_comeca_a_tempo_vira_failed` |

Transições inválidas entre estados **não** terminais (ex.: `pending → done`) são defeito de código e levantam `ValueError`; a partir de um terminal, a tentativa é legítima (execução tardia) e só devolve `False`.

## 9. Modelo de dados da tarefa (4.9)

| Campo | Finalidade | Tipo | Preenchido em | Atualizado por | Exposto? |
|---|---|---|---|---|---|
| `id` | identidade e correlation id do job | `str` (UUID v4) | admissão | `JobStore.admit` | sim (`job_id`, URLs) |
| `request` | o período pedido | `PeriodInput` | admissão | — | não (está no resultado) |
| `state` | posição na máquina de estados | `State` | sempre | transições do `JobStore` | sim |
| `created_at`, `started_at`, `finished_at` | prazos e medição | `float` monotônico | admissão / início / terminal | `JobStore` | não (relógio monotônico não é data) |
| `last_activity_at` | detectar falta de progresso | `float` | admissão, início, cada lote | `JobStore` | não |
| `deadline_at` | limite operacional do job | `float` | quando o total é conhecido | `advance` | não |
| `total` | tickets selecionados | `int` | 1º `progress` (no worker) | `advance` | sim, em `progress` |
| `processed` | tickets de lotes concluídos | `int` | cada lote | `advance` (só cresce, ≤ `total`) | sim, em `progress` |
| `result` | o relatório | `TopicsReport` | só em `done` | `finish` | sim, no `GET` do resultado |
| `failure_code`, `failure_reason` | motivo estável e frase | `str` | só em `failed` | `_fail` | sim (`code`, `reason`) |

Modelo interno (`Job`) ≠ modelo de status da API (`state`, `progress`, `reason`, `code`) ≠ modelo do resultado (`TopicsReport`, o mesmo da v1). Informação operacional (instantes, prazos, executor) fica dentro; informação de negócio (período, temas, contagens, motivo legível) sai. **UUID v4** e não um id derivado do período: dois pedidos do mesmo mês são duas tarefas (o enunciado não pede deduplicação) e o id não é adivinhável. **Correlation ID:** o `job_id` aparece nos logs da app em cada falha (`relatório falhou: job=... código=... progresso=...`).

## 10. Gerenciamento de estado (4.10)

| Critério | Memória | PostgreSQL | Redis |
|---|---|---|---|
| Simplicidade | ✅ dicionário + lock | ⚠️ esquema, driver, pool | ⚠️ cliente, serialização |
| Durabilidade | ❌ | ✅ | ⚠️ configurável |
| Compartilhamento de estado | ❌ só o processo | ✅ | ✅ |
| Consistência | ✅ seção crítica | ✅ transação | ⚠️ exige `MULTI`/script |
| Complexidade operacional | nenhuma | +1 serviço (o `gateway-db` é do gateway) | +1 serviço |
| Atendimento ao desafio | ✅ | ✅ sem requisito que justifique | ✅ sem requisito que justifique |

Hipótese confirmada: **memória**. A app tem um processo e uma réplica; o enunciado não exige sobreviver a reinicialização. Compartilhar as tabelas do Postgres do gateway acoplaria app e gateway por banco, contrariando o ADR 0007. A limitação é explícita no ADR 0012: reiniciar perde tarefas; várias réplicas exigiriam estado compartilhado.

## 11. Filas (4.11)

Uma **message queue** guarda mensagens entre um **producer** e um **consumer**, normalmente em ordem **FIFO**. O consumer confirma (**acknowledgment**) depois de processar; sem confirmação dentro do **visibility timeout**, a mensagem volta a ficar visível e é **reentregue** (por isso consumidores de fila precisam ser idempotentes). Mensagens que falham repetidamente vão para a **dead letter queue**. **Queue depth** é quantas esperam; **consumer lag** é o atraso entre produzir e consumir; **backpressure** é o mecanismo que faz o produtor desacelerar ou ser recusado quando o consumidor não acompanha.

| Tipo | Exemplo | Sobrevive a reinício | Entre processos |
|---|---|---|---|
| Em memória | fila interna do `ThreadPoolExecutor` | não | não |
| Persistente | tabela de jobs, Redis com AOF | sim | sim |
| Distribuída / broker | RabbitMQ, Kafka, SQS | sim | sim, com ack, DLQ e reentrega |
| Agendador interno | `asyncio.create_task`, `loop.call_later` | não | não |

**Assíncrono não implica broker.** O que define o padrão é o contrato (`202`, status, resultado), não o transporte. Uma fila externa passa a ser justificável quando o trabalho precisa **sobreviver** à queda de quem o aceitou, quando **vários processos** produzem ou consomem, ou quando o volume pede **escalar workers** independentemente da API. Nenhuma dessas é requisito aqui. A fila interna do executor é ilimitada; o limite está na admissão (seção 15), então não há fila sem fim.

## 12. Execução em background e novos serviços (4.12, 4.13)

| Critério | `BackgroundTasks` | Tasks `asyncio` | Thread pool próprio | Worker externo |
|---|---|---|---|---|
| Simplicidade | ✅ | ⚠️ | ✅ | ❌ |
| Controle de execução | ❌ roda depois da resposta, preso à requisição | ⚠️ guardar a referência | ✅ `Future`, `shutdown` | ✅ |
| Controle de concorrência | ❌ usa o pool de 40 das requisições | ⚠️ semáforo manual | ✅ `max_workers=2` | ✅ |
| Tratamento de falhas | ⚠️ exceção vai só ao log | ⚠️ task sem referência some em silêncio | ✅ `try/except` + `add_done_callback` | ✅ + reentrega |
| Durabilidade | ❌ | ❌ | ❌ | ✅ |
| Dependências adicionais | nenhuma | nenhuma | nenhuma | broker + worker |
| Adequação | ❌ | ⚠️ | ✅ | ❌ sem requisito |

- **`BackgroundTasks`:** o Starlette executa a tarefa **depois** de enviar a resposta, ainda dentro da chamada ASGI daquela requisição; uma função `def` vai para o mesmo pool de 40 threads que atende F1, F2, F4 e status. Um relatório de 5,6 min ocuparia uma dessas threads; não há limite próprio nem estado. Serve para trabalho curto pós-resposta (como o fechamento do fluxo da F2).
- **`asyncio.create_task`:** exige código assíncrono; o adapter é síncrono (SDK `openai` síncrono). Chamar o relatório direto numa corrotina **congelaria o event loop** por 10 s a cada lote (demonstrado no Passo 13, `exemplo_event_loop.py`). Seria `asyncio.to_thread` (threads de novo) ou reescrever o adapter; e uma task sem referência guardada pode ser coletada e falhar em silêncio.
- **`ThreadPoolExecutor`:** threads próprias, número fixo, `Future` para observar, `shutdown(cancel_futures=True)` para encerrar. Compatível com o cliente HTTP síncrono existente.
- **Novos serviços:** nenhum requisito exige worker independente, broker, banco adicional, agendador ou armazenamento compartilhado. Cada um traria inicialização, credenciais e modos de falha novos (broker fora, mensagem duplicada, versão do worker diferente da API) e um ADR de infraestrutura. Decisão: **nenhum serviço novo** ([ADR 0012](../adr/0012-in-process-report-jobs.md)).

## 13. Arquitetura (4.14)

| Componente | Responsabilidade | Código |
|---|---|---|
| API | receber, validar, devolver os contratos HTTP | `main.py` (3 rotas) |
| Gerenciador de tarefas | orquestrar o ciclo de vida (admitir, executar, encerrar) | `jobs.JobRunner` |
| Repositório de tarefas | estado e resultado, transições atômicas, prazos | `jobs.JobStore` |
| Executor | rodar o trabalho em background | `ThreadPoolExecutor` dentro do `JobRunner` |
| Report Service | lotes, chamadas e agregação | `report.topics` |
| Gateway Adapter | falar com o gateway | `adapters.gateway` (inalterado) |
| AI Gateway | roteamento, retry, fallback, governança | LiteLLM (inalterado) |

```mermaid
flowchart TB
    C["🟦 Painel"]:::app --> E["🟦 edge (nginx, 30 s)"]:::app --> M
    subgraph APP["app (um processo uvicorn)"]
      M["main.py<br/>POST · status · resultado"]:::app
      RUN["🟨 JobRunner<br/>ThreadPoolExecutor(2)"]:::job
      ST["🟨 JobStore<br/>dict + lock"]:::job
      REP["report.topics"]:::app
      T["tickets.in_period"]:::app
      P{{"ports.LanguageModel"}}:::app
      AD["adapters.gateway"]:::app
      M -->|submit| RUN
      M -->|get| ST
      RUN -->|start · advance · finish · fail| ST
      RUN -->|"work(period, progress)"| REP
      REP --> T
      REP --> P
      AD -. implementa .-> P
    end
    AD -->|"topics-report (1 por lote)"| G["⬜ gateway"]:::gw --> PF["🟩 provider-fake"]:::ok
    classDef app fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef job fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef gw fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef ok fill:#dcfce7,stroke:#15803d,color:#14532d
```

**Direção das dependências** (imports reais; a seta aponta para quem é usado):

```mermaid
flowchart LR
    main --> jobs
    main --> report
    main --> config
    main --> adapters.gateway
    main --> schemas
    main --> ports
    report --> ports
    report --> tickets
    report --> config
    report --> schemas
    adapters.gateway --> ports
    adapters.gateway --> config
    tickets --> config
    style jobs fill:#fef3c7,stroke:#b45309,color:#78350f
    style report fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
```

`jobs` não importa nada do helpdesk; `report` não importa `jobs`. Só a composição (`main`) junta os dois com uma `lambda`.

**Criação da tarefa:**

```mermaid
sequenceDiagram
    autonumber
    participant P as 🟦 Painel
    participant A as 🟦 main (rota POST)
    participant S as 🟨 JobStore
    participant X as 🟨 ThreadPoolExecutor
    P->>A: POST {start, end}
    A->>A: Pydantic + report.validate
    alt período inválido
        A-->>P: 422 (nenhuma tarefa)
    end
    A->>S: admit(period) [lock: conta ativos, insere pending]
    alt 6 tarefas não terminais
        S-->>A: CapacityExceeded
        A-->>P: 503 report_capacity_exceeded + Retry-After: 30
    end
    A->>X: submit(_run, id)
    alt executor encerrado
        A->>S: discard(id)
        A-->>P: 503 report_unavailable
    end
    A-->>P: 202 + Location + Retry-After: 5 + {job_id, state: pending}
```

**Processamento em background, consulta e recuperação:**

```mermaid
sequenceDiagram
    autonumber
    participant W as 🟨 worker (report-job)
    participant S as 🟨 JobStore
    participant R as 🟦 report.topics
    participant G as ⬜ gateway
    participant P as 🟦 Painel
    W->>S: start(id) pending→running
    W->>R: topics(period, model, progress)
    R->>S: progress(0, 5000) fixa total e limite do job
    loop lote i de 34
        R->>G: complete(topics-report, 150 tickets)
        G-->>R: {"topics": [...]} (retry e fallback lá dentro)
        R->>R: valida e soma o lote
        R->>S: progress(150·i, 5000) [se o job não está running: para]
    end
    R-->>W: TopicsReport
    W->>S: finish(id, resultado) running→done (atômico)
    P->>S: GET status (cópia sob lock)
    S-->>P: 200 running "1800/5000" + Retry-After
    P->>S: GET status
    S-->>P: 303 Location /reports/topics/{id}
    P->>S: GET /reports/topics/{id}
    S-->>P: 200 relatório (sem chamar o modelo)
```

**Tratamento de falhas:**

```mermaid
flowchart TD
    L["lote i"]:::app --> GW{"⬜ gateway:<br/>primário 2× em 500<br/>equivalente 1×"}:::gw
    GW -->|"200"| OK["soma o lote<br/>progress += tamanho"]:::ok --> NEXT{"próximo lote?<br/>job ainda running?"}:::d
    NEXT -->|sim| L
    NEXT -->|"não há mais"| DONE["done + resultado"]:::ok
    NEXT -->|"job já failed (prazo)"| STOP["para sem publicar"]:::bad
    GW -->|"cadeia esgotada / recusa / timeout"| ERR["LanguageModelError"]:::bad
    L -->|"saída fora do contrato"| ERR2["ModelOutputError"]:::bad
    ERR --> F["failed: code + reason<br/>lotes seguintes não começam<br/>nada publicado"]:::bad
    ERR2 --> F
    classDef app fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef gw fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef ok fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef bad fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
    classDef d fill:#fef3c7,stroke:#b45309,color:#78350f
```

## 14. Consistência e concorrência (4.15)

**Shared state:** o dicionário de tarefas é lido pelas threads das requisições (pool de 40) e escrito pelas threads dos workers. **Race condition:** o resultado depende da ordem em que threads intercalam. **Critical section:** o trecho que lê e escreve o estado. **Mutex/lock:** só uma thread por vez entra. **Atomic operation:** visto de fora, acontece inteira ou não acontece. **Thread safety:** correção sob acesso concorrente. **Transação:** a versão de banco do mesmo conceito.

O cenário proibido do enunciado (worker marca `done`, cliente consulta, `303` para um resultado que ainda não foi gravado) é impossível por construção: `finish()` muda `state` e grava `result` **na mesma seção crítica**, e toda leitura devolve uma **cópia** feita sob o mesmo lock. Não existe instante observável com `done` sem resultado.

| Situação | Mecanismo | Teste |
|---|---|---|
| Consulta enquanto o estado é atualizado | leitura sob lock, cópia (`dataclasses.replace`) | `test_leitura_devolve_copia_nunca_o_objeto_interno` |
| Dois executores tentando assumir a mesma tarefa | `start` testa `pending` e troca para `running` sob lock; só um vence | `test_dois_executores_disputando_a_mesma_tarefa_so_um_vence` (8 threads, 1 vence) |
| Falha durante a atualização de progresso | progresso inválido levanta `ValueError` dentro do worker → `failed` (`report_error`) | `test_progresso_so_avanca_e_nunca_passa_do_total` |
| Execução tardia tentando concluir uma tarefa `failed` | `finish` devolve `False`; resultado descartado e logado | `test_running_sem_progresso_vira_failed_e_lote_tardio_nao_publica` |
| 30 pedidos simultâneos para 6 vagas | contagem e inserção sob o mesmo lock | `test_admissao_concorrente_nao_ultrapassa_a_capacidade` (6 admitidos, 24 recusados) |

**O lock nunca é mantido durante uma chamada ao modelo:** cada operação do `JobStore` toca só o dicionário e campos (microssegundos); a chamada de ~10 s acontece no worker, fora de qualquer lock.

## 15. Capacidade (4.16)

Sem limite, cada pedido criaria uma thread ou entraria numa fila sem fim: **concorrência ilimitada** e **resource exhaustion** (memória, conexões, orçamento). As ferramentas: **worker pool** (número fixo de executores), **queue capacity** (quantos esperam), **admission control** (recusar na entrada) e **backpressure** (sinalizar ao produtor para desacelerar, aqui o `503` + `Retry-After`).

| Item | Valor | Fundamento |
|---|---|---|
| Tarefas simultâneas executando | 2 | ≤ 2 × US$ 0,85 em voo; ~12 lotes/min contra RPM 600 da chave; isola o relatório das features interativas |
| Esperando | 4 (6 não terminais no total) | espera máxima de ~2 rodadas do pior caso (30 min, prazo de `pending`) |
| Sem vaga | `503 {"code": "report_capacity_exceeded"}` + `Retry-After: 30`, **sem** tarefa e sem `Location` | não aceitar o que não vai ser processado; `503` porque é o serviço que está cheio, não o cliente que errou |
| Encerramento | `lifespan` → `shutdown(wait=False, cancel_futures=True)` + `failed` (`job_interrupted`) para as não terminais | nada fica `running` na memória |
| Armazenamento | 100 terminais (os mais antigos saem) + até 6 ativos | memória limitada |

Medido pela borda (`12b-capacidade.json`): 7 pedidos de uma vez → `202` × 6 (2,5–50 ms) e `503` em 1,8 ms; depois de as 6 terminarem, um novo pedido voltou a receber `202`. Em processo, com o trabalho bloqueado: 2 `running` + 4 `pending` (`test_capacidade_esgotada_e_503_com_retry_after_e_sem_tarefa`).

## 16. Contratos HTTP (4.17 a 4.20)

- **`202 Accepted`** (RFC 9110, 15.3.3): aceito para processamento, sem afirmar conclusão; o processamento pode até falhar depois.
- **`Location`** (RFC 9110, 10.2.2): onde acompanhar (no `202`) ou para onde ir (no `303`). Caminho relativo, como no exemplo do enunciado.
- **`Retry-After`** (RFC 9110, 10.2.3): em segundos, quando vale consultar de novo (no `202` e nos estados não terminais) ou tentar de novo (no `503`).
- **`200 OK`** na consulta: a **consulta** deu certo; o estado de negócio está no corpo. Por isso uma tarefa `failed` responde `200`: a pergunta "qual o estado?" foi respondida com sucesso. Um `500` ou `503` na consulta diria que a consulta falhou e induziria o cliente a repetir.
- **`303 See Other`** (RFC 9110, 15.4.4): "o que você quer está em outra URL; busque com `GET`". Diferente de `302`, não deixa margem para repetir o método original.
- **`404`**: id inexistente, malformado ou já descartado da retenção (mesmo corpo para não revelar qual).
- **`409 Conflict`** no resultado: o recurso existe, mas o estado da tarefa não permite servi-lo (ainda não `done` ou `failed`); o corpo traz `state` e o `Location` aponta o status.

O contrato completo, com exemplos, está no README ("Fluxo assíncrono: F3") e no ADR 0011. Decisões complementares: corpo do `202` = `{"job_id", "state": "pending"}` (documentado; os headers continuam sendo o contrato); `progress` como `"<processados>/<total>"`, presente quando o total é conhecido; `failed` traz `progress` real, `reason` legível e `code` estável; o resultado é exatamente o `TopicsReport` da v1.

## 17. Polling (4.21)

| Estratégia | Benefício | Limitação | Na F3 |
|---|---|---|---|
| **Polling** | simples para o consumidor; uma conexão curta por consulta | requisições extras; atraso até o próximo intervalo | ✅ escolhido |
| Long polling | menos consultas | conexões abertas até haver novidade (e a borda corta aos 30 s) | ❌ |
| Webhook / callback | notificação ativa | exige endpoint receptor; o painel não tem | ❌ |
| SSE para notificações | atualizações progressivas | conexão aberta por minutos | ❌ |

**Intervalo:** `Retry-After: 5`, cerca de metade de um lote (~10 s): o progresso muda a cada 1–2 consultas; o mês custa ~68 consultas de 2–5 ms (`04-mensal.json`), nada perto de busy waiting. Consultas muito frequentes não aceleram o job e só gastam requisições (todas leem memória, nenhuma chama o modelo). **Encerramento:** ao receber `303` (buscar o resultado) ou `failed` (mostrar o motivo); o painel também deve ter um limite próprio de espera. **Falhas da consulta:** um `5xx` ou erro de rede na consulta não muda o estado do job; repetir é seguro (`GET` é idempotente).

```mermaid
sequenceDiagram
    participant P as 🟦 Painel
    participant A as 🟦 app
    P->>A: POST /reports/topics
    A-->>P: 202 · Location · Retry-After: 5
    loop enquanto 200 pending/running
        Note over P: espera Retry-After
        P->>A: GET Location
        A-->>P: 200 {"state":"running","progress":"150/274"} · Retry-After: 5
    end
    alt done
        A-->>P: 303 · Location /reports/topics/{id}
        P->>A: GET /reports/topics/{id}
        A-->>P: 200 relatório
    else failed
        A-->>P: 200 {"state":"failed","reason","code"} (para de consultar)
    end
```

Exemplo em `curl` no README (seção 11) e em Python no `validar_relatorio.py` (cliente com `follow_redirects=False`, relógio monotônico, intervalo do `Retry-After`).

## 18. Lotes, contexto e agregação (4.22 a 4.24)

`report.topics`: lê o arquivo inteiro e filtra `start <= data local <= end` (inclusivo); fatia `selected[i:i+150]`; monta `TASK: topics` + uma linha `[TK-xxxxx] texto` por ticket; chama o modelo uma vez por lote, **em série**; soma. Confirmado em processo: o mês gera **34 lotes, 33 de 150 e 1 de 50** (`test_mes_inteiro_tem_34_lotes_33_de_150_e_1_de_50`); cada ticket aparece em exatamente um lote. Na borda, as 34 chamadas do mês tiveram 2.225 tokens no último lote (50 tickets).

**Chamadas físicas podem ser mais que 34:** cada lote pode ter até 3 tentativas (primário 2× em `500` + equivalente). Isto é processamento em lotes **da aplicação**: não é a Batch API de um provider (o simulador não tem uma).

| Modelo | Janela | Tokens estimados por lote cheio | Compatibilidade |
|---|---|---|---|
| `claude-fake-large` (primário) | 8.000 | entrada 6.711 (máximo observado) + saída ~361 | ✅ ~1.300 de folga na entrada |
| `gpt-fake-large` (equivalente) | 8.000 | mesma contagem (`ceil(chars/4)`) | ✅ |
| `*-mini` | 8.000 | idem | caberia, mas **não autorizado** na F3 |
| Mês numa chamada | 8.000 | 222.114 de entrada | ❌ `400 context_length_exceeded` |

O lote de 150 não foi alterado: 175 tickets já dariam ~7.800 tokens, colados no limite, sem ganho que o requisito peça.

**Agregação (map/reduce):** cada lote é um *map* que devolve temas parciais; a soma é o *reduce*. Contagens somadas por rótulo; exemplos concatenados na ordem dos lotes e cortados em 3; ordenação `(-count, topic)` determinística; o mesmo tema em vários lotes vira uma linha só. Como o provider é determinístico, o mesmo período dá o mesmo relatório (`resultado` idêntico ao golden em `03-resultado.json`; fallback igual ao normal em `05`). A agregação só publica depois do último lote; `total_tickets` é `len(selected)`, nunca uma constante. A saída de cada lote é validada antes de entrar na soma (`ModelOutputError`): JSON, lista `topics`, `topic` texto, `count` inteiro ≥ 0, exemplos texto.

```mermaid
flowchart LR
    T["5.000 tickets<br/>(agosto)"]:::app --> S["fatiar em 34 lotes<br/>33 × 150 + 1 × 50"]:::app
    S --> L1["lote 1"]:::gw --> P1["temas parciais"]:::ok
    S --> L2["lote 2"]:::gw --> P2["temas parciais"]:::ok
    S --> LN["… lote 34"]:::gw --> PN["temas parciais"]:::ok
    P1 --> R["reduce: soma por tema,<br/>3 exemplos, ordena"]:::job
    P2 --> R
    PN --> R
    R --> OUT["TopicsReport<br/>total_tickets = len(selected)"]:::ok
    classDef app fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef gw fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef ok fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef job fill:#fef3c7,stroke:#b45309,color:#78350f
```

## 19. Sequencial x paralelo e progresso (4.25, 4.26)

| Critério | Sequencial (mantido) | Paralelo limitado |
|---|---|---|
| Simplicidade | ✅ o laço da v1 | ⚠️ pool interno, ordem, cancelamento dos irmãos |
| Tempo total potencial | 335,6 s | ~335,6 / N (com N simultâneos) |
| Consumo simultâneo | 1 lote por job | N lotes por job: N × reserva de orçamento |
| Impacto no RPM | ~6 req/min por job | ~6N req/min |
| Tratamento de falhas | para no 1º lote que falha; nada mais começa | lotes já disparados seguem e são pagos mesmo depois da falha |
| Agregação | ordem natural | precisa reordenar para manter os exemplos determinísticos |

Mantido **sequencial**: o requisito é o aceite em 1 s, não a conclusão; paralelizar só demonstraria performance, multiplicaria custo em voo e complicaria a falha definitiva.

**Progresso** = tickets de lotes concluídos com sucesso ÷ tickets do período. Garantias: só avança **depois** do lote (o `progress` é chamado após a soma); retry e fallback acontecem dentro de uma chamada e não chamam `progress` duas vezes; o último lote soma o tamanho real (50); `advance` recusa recuar ou passar do total; `done` só depois da agregação. Concluir o processamento (último lote) não é concluir a publicação (`finish`): entre os dois, o job continua `running` com `progress` `5000/5000`. Observado no E02: `0/274` → `150/274` → `303`; no mês, 0, 150, 300… em passos de 150.

## 20. Timeouts, deadlines e tarefas presas (4.27, 4.31)

| Dimensão | Responsabilidade | Valor | Justificativa |
|---|---|---|---|
| Timeout por tentativa | cortar uma chamada travada | 12 s (gateway) | lote normal ≤ 9,9 s |
| Limite de retries | não amplificar | primário 2, equivalente 1 (gateway) | ADR 0006; o executor não repete |
| Deadline por lote | limitar tentativas + backoff + fallback | 25 s (app, uma chamada HTTP) | 12 + ~10 s; medido 22,0 s |
| Tempo máximo para iniciar | `pending` não eterno | 30 min | 2 rodadas do pior caso (2 workers, 6 ativos) |
| Detecção de falha | perceber que parou | 40 s sem lote concluído → `job_stalled` | nenhum lote saudável passa de 25 s |
| Limite operacional do job | teto mesmo progredindo | lotes × 25 s + 30 s (mês: 880 s) | todo lote no limite e ainda conclui; saudável: 335,6 s |

Os 15 s das síncronas não foram aplicados (nem ao lote, cujo pior caso legítimo é 22 s, nem ao job). Os 60 s do enunciado são o teto da **falha visível** no cenário obrigatório, não da conclusão.

**Onde uma tarefa poderia ficar presa e o que impede:**

| Cenário | Mecanismo |
|---|---|
| Exceção inesperada (leitura de tickets, serialização, agregação, defeito) | `try/except Exception` em `_run` → `failed` `report_error` (detalhe só no log) |
| Timeout não tratado | o adapter traduz em `LanguageModelError("timeout")` → `failed` `model_timeout` |
| Recusa de governança, falha de todos os providers | `LanguageModelError` → `failed` com o `code` do motivo |
| Saída do modelo fora do contrato | `ModelOutputError` → `failed` `model_invalid_output` |
| Falha ao "armazenar" o resultado | `finish` em memória; se o job já é terminal, descarta e loga |
| Worker que parou de progredir | vigia passivo: `job_stalled` aos 40 s, aplicado a cada consulta e transição |
| Executor indisponível no `POST` | `NotAdmitted` → `503`, tarefa descartada |
| App encerrando | `lifespan` → `failed` `job_interrupted` |
| Exceção que escapasse de `_run` | `add_done_callback` registra no log (rede de segurança) |

O vigia **não é a única proteção**: o prazo de cada chamada (25 s) garante que o worker volta; o ponto de verificação antes de cada lote garante que ele não começa outro depois que o job falhou. **Encerramento local não é cancelamento remoto:** marcar `failed` não interrompe a chamada em andamento no gateway; ela termina no próprio timeout e é descartada. Com `slow`, o provider continuou gerando depois que o gateway desistiu (`07b-slow-primario.json`: chamada ao `claude-fake-large` sem status quando o relatório já tinha concluído pelo equivalente). Nada aqui alega cancelamento remoto.

## 21. Falhas por lote, retry e fallback (4.28 a 4.30)

| Alternativa | Consequência |
|---|---|
| Repetir todo o relatório | repaga os lotes já feitos (até US$ 0,85 por tentativa) e multiplica o tempo |
| Repetir só o lote | é o que o gateway já faz (retry e fallback da chamada) |
| Fallback para o lote | idem, na cadeia do ADR 0006 |
| Ignorar o lote | `total_tickets` e contagens mentiriam; um agregado sem 150 tickets parece completo |
| **Encerrar como falha** | depois que a política da chamada se esgotou: `failed`, nada publicado |

Estratégia: retry e fallback **no nível da chamada** (gateway); lotes concluídos não são refeitos; a falha definitiva de um lote encerra o job; nenhum lote novo começa; nenhuma segunda política de retry no executor.

```mermaid
sequenceDiagram
    autonumber
    participant R as 🟦 report (lote 2)
    participant G as ⬜ gateway
    participant C as 🟩 claude-fake-large
    participant O as 🟩 gpt-fake-large
    R->>G: complete(topics-report)
    G->>C: tentativa 1
    C-->>G: 500
    Note over G: backoff 0,5 s + jitter
    G->>C: tentativa 2
    C-->>G: 500
    G->>O: topics-report-equivalent (1 tentativa)
    alt equivalente responde
        O-->>G: 200 temas
        G-->>R: 200 (lote somado uma vez, progress soma 150)
    else equivalente falha
        O-->>G: 500
        G-->>R: 503 → LanguageModelError(unavailable)
        Note over R: job failed, lote 3 nunca começa
    end
```

**Fallback técnico (E05):** primário `500`, 2 dias → por lote `claude 500, claude 500, gpt 200`; `done` em 24,0 s; relatório igual ao normal. **Modelos inferiores:** a F3 **rejeita** (ADR 0006): temas omitidos ou contagens erradas de um lote se misturariam ao agregado sem marca, e o relatório orienta decisões. Com os dois `large` fora (E08), 3 chamadas, **nenhuma ao mini**, `failed` em 2,8 s. A política não foi relaxada para o job terminar.

## 22. Governança e custo (4.32, 4.33)

| Requisição | Quem | Tokens | RPM |
|---|---|---|---|
| Criação do relatório (`POST`) | painel → app | não | não |
| Status / resultado (`GET`) | painel → app | não | não |
| Requisição ao gateway | app → gateway, 1 por lote, chave `helpdesk-app` | sim | 1 |
| Tentativa física | gateway → provider, até 3 por lote | só a que gera | não |

Uma solicitação HTTP ao helpdesk gera até 34 requisições ao gateway e até 102 tentativas físicas. Recusas (orçamento, RPM, credencial) acontecem no gateway **antes** do roteamento: não chegam ao provider, não disparam fallback e a app não tem outra chave para trocar. O job termina `failed` com o motivo e nada é publicado. Testes com a app real em processo e chaves efêmeras no gateway real (`test_report_governance.py`): orçamento esgotado antes → `failed` `model_budget_exceeded`, `progress 0/137`, 0 chamadas ao provider; RPM 2 num relatório de 3 lotes → lotes 1 e 2 `200`, o 3º recusado, `failed` `model_throttled` com `progress 300/443`; orçamento para ~1 lote → recusa no meio, sem relatório; credencial inválida → `failed` `model_rejected`.

```mermaid
flowchart LR
    W["🟨 worker: lote i"]:::job --> K{"⬜ gateway: chave helpdesk-app<br/>orçamento? RPM? capacidade permitida?"}:::gw
    K -->|"recusa (antes do router)"| X["🟥 429/401 → budget_exceeded,<br/>throttled ou rejected"]:::bad --> F["job failed com code<br/>sem fallback, sem outra chave,<br/>sem relatório parcial"]:::bad
    K -->|autorizado| RT["router: retry e fallback"]:::gw --> PR["🟩 provider"]:::ok --> S["custo do modelo que respondeu<br/>gravado na chave"]:::ok
    classDef job fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef gw fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef ok fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef bad fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
```

Preços (`provider-fake/README.md`): `claude-fake-large` US$ 3 / 15 por 1M; `gpt-fake-large` US$ 2,50 / 10.

| Cenário | Lotes concluídos | Chamadas | Tokens (entrada / saída) | Custo | Tipo |
|---|---|---|---|---|---|
| Operação normal, mês | 34 | 34 | 222.114 / 12.162 | **US$ 0,848772** (gateway = provider × preço) | medido |
| Retry em alguns lotes (`500` passageiro) | 34 | 34 + 1 por lote repetido | iguais | US$ 0,848772 (tentativa `500` sem geração custa 0) | estimado |
| Fallback técnico em todos os lotes | 34 | 102 (2 × 500 + 1 × 200 por lote) | iguais, no `gpt-fake-large` | US$ 0,676905 (mais barato neste simulador) | estimado; 2 lotes medidos: US$ 0,037718 (`05`) |
| Falha parcial (falha a partir do 2º lote, 3 dias) | 1 | 4 | 6.711 / 361 pagos | US$ 0,025548 pagos e sem relatório | medido (`09`) |
| Indisponibilidade completa, mês | 0 | 3 | 20.133 / 0, todas `500` | US$ 0 | medido (`06`) |
| Primário `slow` ou travado | por lote: o equivalente | 2 por lote | o equivalente paga ~US$ 0,019 por lote de 1 dia | gateway: só o equivalente; um provider real **poderia cobrar** a geração lenta que continuou | medido + potencial indeterminado |

**Custo medido** = o que o gateway gravou; **estimado** = tokens × preço de um cenário não executado inteiro; **potencial** = o máximo que a política permite (102 tentativas; 2 jobs em voo = ~US$ 1,70); **indeterminado** = gerações interrompidas que um provider real cobraria e o gateway não conta. O assíncrono **não barateou** o relatório: o mês custa o mesmo da v1. O ganho financeiro é indireto: na v1, 88 % do custo era pago depois que o cliente desistia e cada nova tentativa disparava outra execução órfã completa; agora cada US$ 0,85 vira um relatório recuperável.

## 23. Handoff e implementação incremental (4.34 a 4.40)

O [handoff](handoff-assincrono.md) traz contexto, tarefa, escopo autorizado (`main.py`, `report.py`, `schemas.py`, `config.py`, um módulo novo `jobs.py`, testes, README, ADRs), restrições e o pedido de plano antes do código. O plano foi apresentado antes do código (nesta sessão o Claude fez o papel do agente; nenhum agente separado foi executado) e a revisão recusou: pacote `jobs/` com três arquivos (três módulos com uma classe cada só aumentariam o número de componentes medidos), interface abstrata para o repositório (um só armazenamento, sem segunda implementação prevista), `asyncio.create_task` + `to_thread`, lotes em paralelo e Redis "para o futuro".

Ordem seguida, cada passo validado antes do próximo:

1. **Modelo, estados e transições** (`Job`, `State`, `TRANSITIONS`), sem nenhuma chamada a modelo; testados com relógio controlado (`test_job_lifecycle.py`, 20 testes).
2. **Repositório** (`JobStore`): admissão com capacidade, cópia na leitura, `finish` atômico, retenção, prazos.
3. **Executor** (`JobRunner`) validado com trabalhos didáticos de duração conhecida (eventos `threading.Event` que seguram o "lote"): roda fora do `submit`, falha vira `failed`, job falho não inicia o próximo lote, capacidade 2 + 4, `shutdown`.
4. **Integração com o relatório real** (`report.topics` com o gancho `progress`), com um modelo substituto e os tickets reais: lotes, progresso, agregação, saída inválida (`test_report_processing.py`).
5. **Endpoints**: `POST` (valida, admite, entrega, `202`), status (`200`/`303`/`404`), resultado (`200`/`409`/`404`), em processo com `TestClient`.
6. **Pela borda**, períodos pequenos (1 e 2 dias) antes do mês.

O executor não conhece modelos físicos (só uma função `work`); o relatório não conhece o executor (só um `Callable` opcional); a comunicação com IA continua só no adapter; nada depende da conexão original do cliente.

## 24. Experimentos 01 a 12 (4.41 a 4.52)

Todos pela borda (`localhost:8000`), com `/admin/calls` como prova das chamadas; um por vez; provider restaurado no fim de cada um.

| # | Cenário | Resultado | Evidência |
|---|---|---|---|
| 01 | Aceite, 1 dia | `202` em 4,3 ms; `Location` = `/reports/topics/status/{uuid}`; `Retry-After: 5`; UUID v4 válido; nenhuma chamada antes do aceite; o processamento seguiu depois do fim da requisição e terminou `done` (9,87 s) | `01-aceite.json` |
| 02 | Status no ritmo do `Retry-After`, 2 dias | 5,0 s `running 0/274` → 10,0 s `150/274` → 15,0 s `150/274` → 20,0 s `303`; respostas em 4,7–5,7 ms | `02-status.json` |
| 03 | `303` e resultado | `303` + `Location` do resultado; `200` igual ao golden master da v1; 3 leituras iguais; nenhuma chamada nova; status continua `303` | `03-resultado.json` |
| 04 | Mês, normal | `202` em 4,6 ms; `done` em 335,6 s; 5.000 tickets, 15 temas; 34 × `claude-fake-large 200` em série (13:50:25,7 → 13:55:48,8 UTC); progresso monotônico em passos de 150; 2ª leitura igual, 0 chamadas | `04-mensal.json`, `04b-mensal-custo-gateway.json` |
| 05 | Primário `500`, 2 dias | `done` em 24,0 s, relatório igual ao normal; por lote `claude 500 ×2 + gpt 200` | `05-fallback-500.json` |
| 06 | Dois providers inteiros `error_500`, mês | `failed` `model_unavailable` em 2,48 s (polling 0,25 s) e 5,21 s (polling de 5 s); 3 chamadas; nenhum lote depois; nenhum `504` | `06-falha-total-60s.json`, `06b-…-resolucao.json` |
| 07a | Primário travado, 1 dia | `done` em 22,0 s (`claude 504` + `gpt 200`) | `07a-timeout-primario.json` |
| 07b | Primário `slow`, 1 dia | `done` em 22,0 s pelo equivalente; a chamada lenta ao claude seguia aberta no provider | `07b-slow-primario.json` |
| 07c | Tudo travado, 1 dia | `failed` `model_timeout` em 24,3 s; nunca preso em `running` | `07c-tudo-timeout.json` |
| 08 | Dois `large` `500`, mini no ar | `failed` em 2,8 s; 3 chamadas; nenhuma ao mini | `08-larges-500.json` |
| 09 | Falha a partir do 2º lote, 3 dias | lote 1 `200` (uma vez); lote 2 `claude 500 ×2 + gpt 500`; lote 3 nunca; `failed` com `progress 150/443` aos 12,4 s; resultado `409` | `09-falha-intermediaria.json` |
| 10 | Governança | ver seção 22 (testes com chaves efêmeras; evidência na saída da suíte) | `41-suite-execution.txt` |
| 11 | Entradas e ids inválidos | matriz abaixo | `11-invalidas.json` |
| 12 | Concorrência | 2 relatórios simultâneos com ids distintos, `done` isolados (274 e 137 tickets); durante eles: health 2,7–5,5 ms, status 1,9–2,2 ms, F1 1,09–1,13 s, F4 1,24 s, F2 1º trecho 0,82 s e `end` em 16,1 s | `12-concorrencia.json` |
| 12b | Capacidade | 7 pedidos → `202` × 6 + `503`; vaga volta depois | `12b-capacidade.json` |

**E06, linha do tempo da falha completa** (`06b-falha-total-60s-resolucao.json`; tempos desde antes do `POST`):

| Evento | Tempo | Estado |
|---|---|---|
| Solicitação (`POST` do mês) | 0 s | — |
| Aceite | 0,005 s | `pending` (`202`) |
| Início do processamento | < 0,2 s | `running 0/5000` (1ª consulta) |
| Tentativas (recebimento no provider) | 0,05 s claude `500`; 1,22 s claude `500` (depois do backoff); 2,45 s gpt `500` | `running 0/5000` (consultas até 2,23 s) |
| Esgotamento da cadeia do 1º lote | entre 2,45 e 2,48 s | worker grava `failed` |
| Falha visível ao cliente | **2,48 s** | `200 failed` `model_unavailable` |

```mermaid
sequenceDiagram
    autonumber
    participant P as 🟦 Painel
    participant A as 🟦 app (rotas)
    participant W as 🟨 worker
    participant G as ⬜ gateway
    participant PV as 🟥 providers (tudo em error_500)
    P->>A: POST mês (t = 0)
    A-->>P: 202 + Location (t = 0,005 s)
    W->>G: lote 1 de 34
    G->>PV: claude-fake-large
    PV-->>G: 500
    G->>PV: claude-fake-large (retry após backoff)
    PV-->>G: 500
    G->>PV: gpt-fake-large (equivalente, sem mini)
    PV-->>G: 500
    G-->>W: 503 → LanguageModelError(unavailable)
    W->>W: failed: model_unavailable, progress 0/5000
    Note over W: lotes 2 a 34 nunca começam
    P->>A: GET status (t = 2,48 s)
    A-->>P: 200 {"state":"failed","reason","code"}
```

**E09 é falha intermediária real**, não simulada por mock: o provider decide o modo no recebimento; a sonda espera a 1ª chamada do relatório chegar e então derruba os dois providers. Os casos que o simulador não produz de forma determinística (falha no lote N exato, saída inválida, erro inesperado) estão nos testes em processo (seção 27), identificados como tal.

**E11 (matriz):**

| Cenário | Status esperado | Status observado | Chamadas ao provider |
|---|---|---|---|
| Data inicial inválida (`2026-13-01`) | 422 | 422 | 0 |
| Data final inválida (`2026-08-32`) | 422 | 422 | 0 |
| Campo obrigatório ausente | 422 | 422 | 0 |
| Formato brasileiro | 422 | 422 | 0 |
| Início depois do fim | 422 | 422 | 0 |
| Status de UUID inexistente | 404 | 404 | 0 |
| Status de id malformado (`7f3a`) | 404 | 404 | 0 |
| Resultado de id inexistente | 404 | 404 | 0 |
| Resultado antes da conclusão | 409 | 409 | 1 (o lote do relatório válido) |
| Resultado de tarefa com falha | 409 | 409 | 3 (a cadeia do relatório que falhou) |

**Comportamento deliberado x órfão da v1:** em todos os experimentos o processamento continuou depois que a requisição do `POST` terminou. A diferença para a Dor 1 é que agora o trabalho tem **identidade** (UUID), **estado** consultável, **progresso** e **resultado** recuperável; na v1 a thread seguia sem ninguém saber, e o resultado era jogado fora.

**Event loop, thread pool e gateway não saturaram** no E12: as rotas são `def` (pool de 40 do AnyIO), os relatórios usam 2 threads próprias, e o gateway recebeu ~12 lotes por minuto, longe do RPM 600.

## 25. Instrumento de validação (4.53)

`docs/assincrono/validar_relatorio.py`: POST pela borda com relógio monotônico desde **antes** do envio; valida `202`, `Location` e `Retry-After`; consulta o status sem seguir redirecionamentos, no intervalo do `Retry-After` (ou fixo, `--intervalo-fixo`, só para medir com resolução); para em `303` (busca o resultado e lê de novo para provar que não regenera) ou em `failed`; captura `/admin/calls`; confere os critérios e restaura os providers. Limites do instrumento (30 min no mensal, 120 s na falha) só evitam travar; nunca encerram nem aprovam nada no servidor. Dois roteiros:

| Roteiro | Critérios | Resultado |
|---|---|---|
| `mensal` | `202`, aceite ≤ 1 s, `Location`, `Retry-After`, sem `504`, `done`, `200`, período, 5.000, temas/contagens/exemplos, 34 chamadas `200`, progresso monotônico, 2ª leitura igual sem chamadas | 13/13 ✅ (`04-mensal.json`) |
| `falha-60s` | `202`, aceite ≤ 1 s, `Location`, `Retry-After`, sem `504`, `failed`, ≤ 60 s, motivo, nenhum lote depois da falha | 9/9 ✅ (`06-…`, `06b-…`) |

## 26. Antes e depois (4.54)

| Métrica | V1 — síncrono | Main — assíncrono |
|---|---|---|
| Tempo até resposta inicial | 30,03 s, e a resposta era `504` | 4,6 ms (`202`) |
| Tempo total de processamento | ~5,4 min (até 19:16:34, órfão) | 335,6 s |
| Conexão original mantida | 30 s, até a borda cortar | ~5 ms; depois, 68 consultas de 2–5 ms |
| Ocorrência de `504` | sempre no mês | nenhuma |
| Estado consultável | não | sim (`pending`, `running`, `done`, `failed`) |
| Progresso | não | real, em tickets |
| Recuperação do resultado | impossível | `303` → `GET`, quantas vezes quiser |
| Tratamento de falhas | `504` genérico; trabalho seguia | `failed` com `code` e `reason`; lotes seguintes não começam |
| Chamadas | 34 (30 depois do `504`) | 34 |
| Custo | US$ 0,85, 88 % depois de o cliente desistir | US$ 0,848772, todo virando resultado |
| Complexidade operacional | nenhuma | ciclo de vida, capacidade, retenção, prazos (em memória, sem serviço novo) |

Separando os ganhos: **tempo de aceite** caiu de 30 s (com erro) para 5 ms; **espera obrigatória** do consumidor deixou de existir; **tempo total** ficou igual (335,6 s contra ~331 s de 34 × 9,74 s); **confiabilidade** subiu (resultado sempre entregue ou falha explícita); **impacto financeiro** direto nulo; **complexidade** adicionada: um módulo de 280 linhas e três rotas. O relatório **não** ficou mais rápido.

## 27. Testes (4.55 a 4.57)

**Testes da `main` adaptados** (as tags não mudam; `git diff v1-coupled v2-decoupled -- tests/characterization/` continua vazio):

- `tests/characterization/test_topics_report.py`: segue o `202` até o `303` e compara o relatório recuperado com o **mesmo golden master**; validações de entrada continuam `422` no `POST`.
- `tests/fallback/conftest.py` e `tests/resilience/conftest.py`: `run()` devolve um `AsyncReport` para a F3 (acompanha até o terminal); `explicit_failure()` aceita `503 + code` nas síncronas e `failed + code` na F3. Ajustes pontuais em `test_complete_unavailability`, `test_degraded_fallback`, `test_timeout`, `test_retry`.

**Testes novos (`tests/execution/`):**

| Arquivo | Tipo | Cobre |
|---|---|---|
| `test_job_lifecycle.py` | unitário, relógio controlado | estado inicial, transições válidas e inválidas, terminais, resultado e motivo, disputa de executores, admissão concorrente, retenção, prazos (`stalled`, limite do job, `not_started`), encerramento, executor (fora da chamada, falhas, capacidade, `shutdown`) |
| `test_report_processing.py` | código real em processo, modelo substituto | lotes de 150, 34 lotes no mês, progresso real, agregação, saída inválida, contrato HTTP (`202`, `Location`, `Retry-After`, `303`, `409`, `404`, `422` sem tarefa, `503` de capacidade), falha no meio sem resultado parcial, códigos estáveis, status e health respondendo durante o processamento, encerramento da app |
| `test_async_report.py` | borda | contrato e golden master, leitura sem chamadas, período vazio, inválidos |
| `test_report_failures.py` | borda | **falha em ≤ 60 s com os dois providers em `error_500`**, fallback por lote, falha intermediária, dois `large` sem mini, primário travado, tudo travado, capacidade |
| `test_report_latency.py` | borda | aceite ≤ 1 s, aceite independente do processamento, status rápido; **o mês inteiro** com `RUN_MONTHLY_REPORT=1` |
| `test_report_governance.py` | app em processo + gateway real | orçamento antes e durante, RPM no meio, credencial inválida |

Rápidos x demorados: o mês (~5,6 min, ~US$ 0,85) só roda com `RUN_MONTHLY_REPORT=1` ou pelo `validar_relatorio.py mensal`; o resto da suíte de execução roda em minutos. Isolamento: cada teste de borda começa e termina com `/admin/reset`; as sequências de chamadas são filtradas por instante de início do teste (cadeias órfãs de testes anteriores não contaminam); cada teste espera seu job chegar ao terminal; chaves de governança são efêmeras e apagadas; as suítes rodam em sequência (o provider é estado global); nenhum volume foi apagado.

Resultados (`evidencias/40-todas-as-suites.txt`, detalhe em `41-suite-*.txt`), rodadas em sequência depois da última mudança de código: caracterização **32 passed**, resiliência **33**, fallback **42**, governança **33**, execução **162 passed + 1 skipped** (91 dos Passos 13 e 14 + 71 da F3; o skipped é o mês opt-in, validado à parte pelo instrumento).

## 28. Revisão arquitetural e métricas (4.58)

Medição intermediária `async-execution-step-15` (`metricas/async-execution-step-15.csv`, saída em `evidencias/31-metricas.txt`):

| Componente | Ca | Ce | I | A | D | Passo 14 → 15 |
|---|---|---|---|---|---|---|
| `jobs` (novo) | 1 | 0 | 0,00 | 0,00 | 1,00 | novo; Zona de Dor pela régua |
| `main` | 0 | 10 | 1,00 | 0,00 | 0,00 | Ce 8 → 10 (`jobs`, `config`) |
| `config` | 4 | 0 | 0,00 | 0,00 | 1,00 | Ca 3 → 4 (`main`) |
| `report` | 1 | 4 | 0,80 | 0,00 | 0,20 | inalterado (ganhou 1 classe, `ModelOutputError`) |
| `schemas` | 5 | 0 | 0,00 | 0,00 | 1,00 | +2 classes de documentação |
| demais | — | — | — | — | — | inalterados |

Arestas: 22 → 24 (`main → jobs`, `main → config`). Nenhuma dependência circular.

- **O relatório passou a depender de infraestrutura?** Não: `report` importa as mesmas 4 coisas; o gancho `progress` é um `Callable` da biblioteca padrão.
- **O executor tem responsabilidades demais?** `JobRunner` admite, entrega e traduz o fim do trabalho em transição; prazos e consistência ficam no `JobStore`; o que é relatório fica em `report`.
- **`jobs` na Zona de Dor:** I = 0 (não depende de nada do helpdesk) e A = 0 (só classes concretas), mas **Ca = 1**: só `main` depende dele. A dor da zona é "muitos dependem de algo concreto que precisa mudar"; aqui ninguém mais depende, e o módulo é concreto por natureza (como `config` e `schemas`). Criar uma interface `JobRepository` só para mover o ponto seria manipular a régua (ADR 0001). Fica registrado como exceção candidata para o Passo 16.
- **`main → config`:** a composição lê os limites do executor; é o lugar certo (ponto de composição).
- **Gateway continua centralizado; F1, F2, F4 continuam desacopladas:** nenhum import novo nelas.

A medição oficial da `main` fica para o Passo 16.

## 29. ADRs, README, integridade e versionamento (4.59 a 4.64)

- **ADR 0011** (unificado, nível solução): seção da F3 concluída; as quatro decisões completas; status "aceita para as quatro".
- **ADR 0012** (novo, nível solução): tarefas em memória e thread pool no processo da app; alternativas de armazenamento e execução; capacidade; prazos; limitações (sem durabilidade, um processo); **não** é apresentado como equivalente a uma infraestrutura distribuída durável. Nenhum serviço novo, então nenhum ADR de infraestrutura de compose.
- **Revisões no Passo 15:** ADR 0005 (camadas de prazo do job), ADR 0006 (fallback por lote, sem mini), ADR 0010 (um relatório = até 34 requisições; recusa no meio; custo do mês).
- **README:** visão geral, seção 2 (caracterização), seção 11 nova (como rodar a F3), tabela de capacidades, tabela de fallback (F3 por estado terminal, com a matriz de resiliência assíncrona), política de resiliência, fluxos (contrato, `curl`, evidências de latência, antes e depois) e mapa de decisões.
- **Integridade:** `evidencias/42-integridade.txt` (diff vazio de `provider-fake/`, `edge/`, `data/` contra `v2-decoupled`; diff vazio de `tests/characterization/` entre as tags; `grep` de modelos e chaves em `app/` vazio; tags nos mesmos commits; health `200`).
- **Versionamento:** a pedido de Igor (OBS do prompt), **nenhum commit** foi feito; tudo está na árvore de trabalho da `main`, partindo de `2ca9462`. Mensagem sugerida: `feat: implement asynchronous request-reply for topics reports`.

## 30. Preparação para o Passo 16 (4.65)

| Feature | Modo | Principal requisito | Evidência |
|---|---|---|---|
| F1 — Classificação | Síncrono | resultado completo em ≤ 3 s | 1,062–1,163 s (Passo 13, `docs/execucao/evidencias/02-normal-f1.json`); 1,09 s durante relatórios (E12) |
| F2 — Sugestão | Streaming | 1º trecho ≤ 1,5 s e < metade do total | 0,815–0,844 s, 5 % (Passo 14, `10-normal.json`); 0,82 s durante relatórios |
| F3 — Relatório | Assíncrono | aceite ≤ 1 s; falha visível ≤ 60 s | 4,6 ms; 2,48 s; mês `done` em 335,6 s (`04`, `06`) |
| F4 — Extração | Síncrono | resultado estruturado; espera limitada sob travamento | 1,06–1,24 s; travado 4,25 s; tudo travado 6,05 s (Passo 13) |

| Requisito do desafio | Implementação | Teste | Evidência | ADR | Situação |
|---|---|---|---|---|---|
| Toda IA pelo gateway, sem modelo físico na app | `adapters.gateway`, `gateway/config.yaml` | suítes de borda | `42-integridade.txt` (`grep` vazio) | 0003, 0004 | ✅ |
| Timeout, retry limitado, backoff | gateway + deadlines da app | `tests/resilience` | Passos 10–11 | 0005 | ✅ |
| Fallback técnico; mini só onde aprovado | gateway | `tests/fallback` | Passo 11; E05, E08 | 0006 | ✅ |
| Governança: chave, orçamento, RPM | chaves virtuais + bootstrap | `tests/governance`, `test_report_governance` | Passo 12 | 0007–0010 | ✅ |
| F1 ≤ 3 s; F4 espera limitada | rotas síncronas | `test_sync_*` | Passo 13 | 0011 | ✅ |
| F2 1º trecho ≤ 1,5 s e < 50 % | SSE | `test_streaming_*` | Passo 14 | 0011 | ✅ |
| F3 aceite ≤ 1 s, 202 + Location + Retry-After | `main.py`, `jobs.py` | `test_async_report`, `test_report_latency` | `01`, `04` | 0011, 0012 | ✅ |
| F3 5.000 tickets processados e recuperáveis | `report.py` + executor | `test_relatorio_do_mes_5000_tickets_em_34_lotes` (opt-in) | `04-mensal.json` | 0011 | ✅ |
| F3 `failed` ≤ 60 s com tudo em `error_500` | prazos + falha definitiva | `test_dois_providers_inteiros_em_500_falham_o_mes_em_ate_60s` | `06`, `06b` | 0011, 0005 | ✅ |
| Nenhum `504` da borda | modos de execução | suítes de borda | todos os experimentos | 0011 | ✅ |
| Um ADR por serviço novo no compose | `gateway-db`, `gateway-bootstrap` | — | — | 0007, 0008 | ✅ (nenhum novo no Passo 15) |
| Inicialização reproduzível | compose | — | cópia limpa da árvore, `cp .env.example .env && docker compose up -d --build --wait`: 29 s e F3 `202` → `303` → `200` (`43-ambiente-limpo.txt`) | 0008 | ✅ |
| Métricas finais da `main` | `metrics/` | `tests/metrics` | `async-execution-step-15.csv` (intermediária) | 0001 | ⏳ Passo 16 |

**Pendências e riscos para a homologação:** medição oficial da `main` e decisão sobre as exceções candidatas (`config`, `schemas`, `jobs`); repetir a inicialização limpa depois das correções finais; o README aponta `docs/streaming/checkpoint-passo-14.md`, que não existe; as sondas históricas dos Passos 08 a 11 (`docs/*/sondas*.py`) ainda tratam a F3 como síncrona (são registro do passo em que foram usadas); rodar o mês de novo custa ~US$ 0,85 do orçamento de US$ 20 da chave (gasto atual ~US$ 3); a suíte completa leva ~25 min e precisa rodar em sequência.

## 31. Limitações

1. **Sem durabilidade:** reiniciar a app perde tarefas e resultados (`404` para ids antigos).
2. **Um processo só:** com mais de um worker uvicorn ou réplica, status e resultado podem cair em outro processo. Escalar exige estado compartilhado e worker externo (revisão do ADR 0012).
3. **Sem retomada:** um job que falha no lote 20 não recomeça do 20; um novo pedido refaz e repaga tudo.
4. **Encerramento local não cancela o remoto:** a chamada em andamento quando o job falha por prazo ou encerramento continua no gateway/provider até o próprio timeout; `slow` segue gerando no provider.
5. **Polling tem latência de descoberta:** o painel vê o fim até 5 s depois (2,48 s × 5,21 s na falha total).
6. **Capacidade fixa:** 2 + 4; a 7ª solicitação simultânea é recusada mesmo que fosse barata (período de 1 dia).
7. **Orçamento no meio do job:** o gasto vai ao banco do gateway em lote (10–15 s), então a recusa pode acontecer um lote depois do teto; os lotes já pagos se perdem.
8. **Medições num único host** (Docker Desktop, Windows), com o simulador determinístico; um LLM real varia com fila e carga.
9. **A falha intermediária controlada (E09) derruba os providers a partir do 2º lote;** falha num lote específico arbitrário só está coberta em processo.
10. **Validação estrutural, não semântica:** um lote com temas bem formados mas errados entra na soma.

## 32. Perguntas de fixação

1. A rota `POST /reports/topics` da v1 era `def` e rodava numa thread. Se ela virasse `async def` e fizesse `await` dos 34 lotes com um cliente assíncrono, o mês passaria a funcionar pela borda? Por quê?
2. O `202` do E01 chegou em 4,3 ms e o relatório terminou 9,87 s depois. O que o `202` garante e o que ele **não** garante? Cite os dois casos em que a rota responde `503` em vez de `202`.
3. Desenhe a máquina de estados da F3 e explique por que `pending → failed` precisa existir. Qual transição seria um defeito de código e qual é uma "execução tardia" legítima?
4. Em `JobStore.finish`, o estado e o resultado são gravados juntos sob um lock. Descreva a sequência exata que quebraria o contrato se o resultado fosse gravado **depois** de mudar o estado.
5. Por que o lock do `JobStore` nunca é mantido durante uma chamada ao modelo? O que aconteceria com as consultas de status se fosse?
6. A fila interna do `ThreadPoolExecutor` é ilimitada. Como a F3 evita uma fila sem fim mesmo assim, e por que o `503` da capacidade não cria tarefa nem `Location`?
7. Justifique, com o requisito do enunciado, por que nenhuma fila externa, Redis ou Postgres foi introduzido. Que mudança no ambiente obrigaria a rever isso amanhã?
8. Uma consulta de status de um job `failed` responde `200`. Por que não `500` ou `503`? E por que o resultado de um job `failed` é `409` e não `404`?
9. O `303` aponta para `/reports/topics/{id}`. Por que `303` e não `302` ou `200` com o relatório no corpo do status?
10. O mês tem 34 lotes; quantas chamadas físicas no máximo, e por quê? Em que situação o `progress` poderia mentir se fosse incrementado antes do lote terminar?
11. No E09, o progresso parou em `150/443`. O lote 1 foi refeito? O lote 3 foi iniciado? Que trecho do código garante cada resposta?
12. Por que a F3 continua rejeitando o modelo `mini` mesmo que isso faça o relatório falhar, e por que isso é mais grave num agregado do que numa classificação?
13. Com orçamento para ~1 lote, a recusa pode vir no 2º ou no 3º lote. O que explica essa variação, e o que **nunca** pode acontecer nesse cenário?
14. O tempo total do mês foi 335,6 s antes e depois. Então o que o padrão assíncrono melhorou? Responda com três números das evidências.
15. Compare os três padrões do projeto (F1/F4, F2, F3) em uma frase cada: quem espera, quanto tempo a conexão fica aberta e onde aparece uma falha.
