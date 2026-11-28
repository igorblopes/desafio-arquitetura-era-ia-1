# 0012. Executar os relatórios em background dentro do processo da app, com estado em memória e capacidade limitada

- Status: aceita
- Data: 2026-11-28
- Nível: solução
- Observação: o desenho das classes em `app/helpdesk/jobs.py` é decisão de software
- Relaciona: [0011](0011-execution-modes.md) (F3 em Asynchronous Request-Reply), [0005](0005-resilience-policy.md), [0006](0006-fallback-policy.md), [0010](0010-gateway-governance.md)
- Evidências: [`docs/assincrono/evidencias/`](../assincrono/evidencias/) · Relatório: [`docs/assincrono/relatorio-assincrono.md`](../assincrono/relatorio-assincrono.md)

> **Legenda de cores:** 🟦 Consumidor, borda e app · 🟨 Tarefa (job) · ⬜ Gateway · 🟩 Sucesso · 🟥 Falha

## Contexto

O [ADR 0011](0011-execution-modes.md) decidiu que a F3 é Asynchronous Request-Reply: o `POST` devolve `202` e o relatório é gerado depois. Isso cria três perguntas que a execução síncrona não tinha: **onde a tarefa vive** (estado e resultado), **quem a executa** fora da requisição e **quantas cabem ao mesmo tempo**.

| Fato | Fonte | Consequência |
|---|---|---|
| O enunciado não exige que tarefas sobrevivam a uma reinicialização | enunciado; prompt do Passo 15 | não há requisito de durabilidade |
| A app roda num único processo (`uvicorn helpdesk.main:app`, sem `--workers`) e numa única réplica | `app/Dockerfile`, `compose.yaml` | estado em memória é visto por todas as requisições |
| O relatório é código **síncrono** que bloqueia em I/O (SDK `openai` síncrono, ~10 s por lote) | `report.py`, `adapters/gateway.py` | precisa de uma thread, não de uma corrotina, para não congelar o event loop |
| O mês são 34 lotes em série, ~5,6 min (medido: 335,6 s) | `docs/assincrono/evidencias/04-mensal.json` | uma tarefa ocupa um executor por minutos |
| Cada lote já tem prazo próprio (25 s na app; 12 s por tentativa no gateway) | `config.py`, `gateway/config.yaml` | o tempo de uma tarefa é limitado por construção |
| O compose já tem um Postgres, mas ele é do gateway (chaves e gasto) | [ADR 0007](0007-gateway-governance-database.md) | compartilhar as tabelas dele acoplaria app e gateway |

## Opções consideradas

**Armazenamento do estado**

| Critério | Memória do processo | PostgreSQL | Redis |
|---|---|---|---|
| Simplicidade | ✅ um dicionário e um lock | ⚠️ esquema, migração, driver, conexões | ⚠️ cliente, serialização, expiração |
| Durabilidade | ❌ perde tudo ao reiniciar | ✅ | ⚠️ depende da configuração de persistência |
| Compartilhamento entre processos | ❌ | ✅ | ✅ |
| Consistência estado + resultado | ✅ uma seção crítica | ✅ uma transação | ⚠️ exige script/transação (`MULTI`) |
| Complexidade operacional | nenhuma | um serviço a mais (ou tabelas no banco do gateway) | um serviço a mais |
| Atendimento ao desafio | ✅ (não exige durabilidade) | ✅, com custo sem requisito | ✅, com custo sem requisito |

**Execução em background**

| Critério | FastAPI `BackgroundTasks` | Tasks do `asyncio` | `ThreadPoolExecutor` próprio | Fila + worker externo (Celery, RQ, Arq) |
|---|---|---|---|---|
| Simplicidade | ✅ | ⚠️ exige cliente assíncrono ou `to_thread` | ✅ | ❌ broker + worker + imagem |
| Controle de execução | ❌ roda depois da resposta, preso ao ciclo da requisição | ⚠️ referência da task precisa ser guardada | ✅ `submit`, `Future`, `shutdown` | ✅ |
| Controle de concorrência | ❌ usa o pool de 40 threads das requisições, sem limite próprio | ⚠️ semáforo manual | ✅ `max_workers` | ✅ número de workers |
| Tratamento de falhas | ⚠️ exceção só vai ao log | ⚠️ task sem referência falha em silêncio | ✅ `try/except` + callback no `Future` | ✅, com reentrega |
| Durabilidade | ❌ | ❌ | ❌ | ✅ (com broker persistente) |
| Dependências adicionais | nenhuma | nenhuma | nenhuma (biblioteca padrão) | Redis ou RabbitMQ + worker |
| Adequação ao desafio | ❌ um relatório de 5,6 min ocuparia uma thread das requisições | ⚠️ reescrita do adapter sem ganho medido | ✅ | ❌ resolve durabilidade e escala, que não são requisitos |

## Decisão

**Tarefas em memória, executadas por um `ThreadPoolExecutor` próprio do processo da app, com admissão limitada.** Nenhum serviço novo no compose.

```mermaid
flowchart LR
    API["🟦 Rotas F3<br/>main.py"]:::app --> RUN["🟨 JobRunner<br/>admite e executa"]:::job
    API --> STORE["🟨 JobStore<br/>estado + resultado<br/>(memória, lock)"]:::job
    RUN --> STORE
    RUN -->|"work(period, progress)"| REP["🟦 report.topics<br/>lotes + agregação"]:::app
    REP --> PORT["ports.LanguageModel"]:::app
    PORT --> AD["adapters.gateway"]:::app --> GW["⬜ AI Gateway"]:::gw
    classDef app fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef job fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef gw fill:#f3f4f6,stroke:#4b5563,color:#111827
```

| Item | Decisão | Valor e fundamento |
|---|---|---|
| Identificador | UUID v4 gerado na admissão | não deriva do período (o enunciado não pede deduplicação); não é adivinhável |
| Estados | `pending` → `running` → `done` \| `failed`; `pending` → `failed` | terminais sem saída; transição testada e trocada sob o mesmo lock |
| Consistência | `finish()` grava resultado e `done` na mesma seção crítica; leitura devolve cópia | nunca existe `done` sem resultado; o lock nunca é mantido durante a chamada ao modelo |
| Executor | `ThreadPoolExecutor(max_workers=2)`, threads `report-job_N` | separado do pool de 40 threads das requisições: F1, F2, F4, status e health não disputam com o relatório (medido: status 2 ms e F1 1,09 s durante dois relatórios) |
| Capacidade | 6 tarefas não terminais (2 executando + 4 esperando); a 7ª recebe `503 report_capacity_exceeded` + `Retry-After: 30`, **sem** tarefa | a fila interna do executor é ilimitada; quem limita é a admissão, atômica no `JobStore` |
| Retenção | 100 tarefas terminais; as mais antigas saem; ativas nunca | memória limitada: ~100 relatórios de poucos KB |
| Prazos | sem progresso por 40 s → `failed` (`job_stalled`); limite do job = lotes × 25 s + 30 s (mês: 880 s) → `job_deadline_exceeded`; `pending` por 30 min → `job_not_started` | aplicados a cada leitura e a cada transição (vigia passivo), e o worker verifica antes de cada lote |
| Encerramento | `lifespan`: `shutdown(cancel_futures=True)` e toda tarefa não terminal vira `failed` (`job_interrupted`) | nada fica `running` na memória; o lote em andamento termina pelo próprio timeout e é descartado |
| Fronteira | `jobs.py` não importa relatório, modelo nem gateway; recebe `work(request, progress)` | o relatório não sabe que roda em background; o executor não conhece modelos físicos |

**Por que não um serviço novo.** Cada requisito do enunciado (aceite em 1 s, status, resultado, falha em 60 s, nunca preso em `running`) é atendido no processo, medido pela borda. Um broker ou banco resolveria durabilidade e várias réplicas, que não são requisitos; traria um serviço a inicializar, credenciais, novos modos de falha (broker fora, mensagem reentregue duas vezes, worker sem a mesma versão do código) e um ADR de infraestrutura a mais, sem mudar nenhum número exigido.

## Consequências

✅ **Benefícios**
- O consumidor deixa de segurar a conexão: aceite em ~5 ms; o mês conclui em background em 335,6 s, sem `504`.
- Zero serviço, credencial ou porta nova; `docker compose up` continua sem passo manual.
- Toda falha (modelo, governança, saída inválida, exceção inesperada, encerramento) termina em `failed` com `code` e `reason`; nenhuma tarefa abandonada em silêncio.
- Capacidade explícita: no máximo 2 relatórios gerando custo ao mesmo tempo (≤ 2 × US$ 0,85 em voo) e 4 esperando.

⚠️ **Custos e limitações**
- **Sem durabilidade:** reiniciar a app perde tarefas e resultados. O consumidor que consultar um id antigo recebe `404` e precisa pedir de novo (novo custo).
- **Um processo só:** com `uvicorn --workers N` ou várias réplicas, o `POST` e o `GET` podem cair em processos diferentes e o status daria `404`. Escalar horizontalmente exige estado compartilhado (Postgres próprio da app ou Redis) e um worker externo; **essa é a condição de revisão desta decisão**.
- **Sem reentrega:** se o processo morrer no meio, a tarefa não é retomada; não há fila persistente nem DLQ.
- **Encerramento local não é cancelamento remoto:** quando um job falha por prazo ou encerramento, a chamada ao gateway em andamento continua até o timeout dela; o resultado é descartado. Só os lotes **seguintes** deixam de começar.
- **Métrica:** `jobs` aparece na Zona de Dor (I = 0, A = 0, D = 1) com Ca = 1 (só `main` depende dele). É um componente concreto e estável por natureza, como `config` e `schemas`; criar uma interface só para mover o ponto seria abstração artificial (ADR 0001).

## Evidência

```bash
curl -s -i -X POST http://localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-01"}'          # 202, Location, Retry-After: 5
docker compose exec app python -c "import threading; print([t.name for t in threading.enumerate()])"
                                                             # report-job_0 enquanto um relatório roda
```

- Capacidade: 7 pedidos de uma vez → `202` × 6 e `503` com `Retry-After: 30` (`12b-capacidade.json`; `tests/execution/test_report_failures.py`).
- Estados, transições, prazos e disputa de executores: `tests/execution/test_job_lifecycle.py` (relógio controlado, 30 threads disputando 6 vagas, 8 executores disputando a mesma tarefa).
- Encerramento: `test_encerrar_a_app_marca_tarefas_nao_terminais_como_failed`.

## Revisão

Revisar quando: houver mais de uma réplica ou processo da app; o produto exigir que um relatório aceito sobreviva a deploys; o volume de pedidos simultâneos passar da capacidade (recusas `report_capacity_exceeded` frequentes); ou o relatório precisar ser retomado do lote em que parou.
