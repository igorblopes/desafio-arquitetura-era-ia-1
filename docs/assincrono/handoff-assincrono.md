# Handoff para o agente: Asynchronous Request-Reply na F3 (Passo 15)

Mesma estratégia dos Passos 08 a 14: contexto fechado, escopo explícito, restrições verificáveis e **plano antes do código**, revisado por um humano antes de implementar.

## Contexto

- **Arquitetura atual:** borda nginx (30 s sem bytes → `504`) → FastAPI (um processo uvicorn, rotas `def`, pool de 40 threads) → feature → `ports.LanguageModel` → `adapters.gateway` (SDK `openai` síncrono, `max_retries=0`, chave virtual `helpdesk-app`) → LiteLLM `v1.102.1` → provider-fake.
- **F3 hoje:** `POST /reports/topics` com `{"start", "end"}` devolve o `TopicsReport` na resposta. `report.topics` filtra os tickets do período, faz lotes de 150 em série (1 chamada `topics-report` por lote) e soma os temas.
- **Diagnóstico (README, Dor 1):** o mês são 34 lotes de ~9,8 s; a borda devolve `504` aos 30 s e a thread continua por ~5 min, com 30 chamadas e US$ 0,75 depois do `504`. Baseline: 3 dias = 29,6 s.
- **Contrato original:** entrada `PeriodInput`; saída `TopicsReport` (`start`, `end`, `total_tickets`, `topics[{topic, count, examples}]`); `422` para entrada inválida.
- **Contrato pretendido:** `POST` → `202` + `Location: /reports/topics/status/{id}` + `Retry-After`; status `200` (`pending`, `running` com `progress`, `failed` com `reason`) ou `303` + `Location: /reports/topics/{id}`; resultado `200` com o mesmo `TopicsReport`.
- **Execução escolhida:** tarefas em memória (dicionário + lock) e um `ThreadPoolExecutor` próprio, pequeno, no processo da app; admissão limitada. Sem serviço novo.
- **Estados:** `pending` → `running` → `done` | `failed`; `pending` → `failed`; terminais imutáveis.
- **Resiliência:** retry, backoff e fallback por chamada no gateway (primário `claude-fake-large`, equivalente `gpt-fake-large`); deadline de 25 s por chamada na app.
- **Fallback:** a F3 **não** aceita modelo inferior (ADR 0006).
- **Governança:** recusas de orçamento/RPM/credencial no gateway, antes do router; viram `LanguageModelError` com `reason` próprio.

## Tarefa

1. Implementar Asynchronous Request-Reply na F3 preservando rota e entrada.
2. Registrar tarefas com UUID antes de responder `202`.
3. Executar o relatório em background, fora da requisição.
4. Disponibilizar status (com progresso real) e resultado.
5. Implementar os estados terminais e impedir sobrescrita.
6. Garantir consistência entre estado e resultado.
7. Garantir que toda falha termina em `failed` com motivo, e que nenhum job fica `running` para sempre.
8. Preservar a arquitetura: o relatório não conhece o executor; o executor não conhece modelos.

## Escopo autorizado

| Arquivo | O que pode mudar |
|---|---|
| `app/helpdesk/main.py` | rotas da F3, composição do executor, `lifespan` |
| `app/helpdesk/report.py` | validação antes do aceite, gancho de progresso, validação da saída do lote; **sem** duplicar leitura, lotes ou agregação |
| `app/helpdesk/schemas.py` | modelos de documentação do contrato |
| `app/helpdesk/config.py` | parâmetros do executor e dos prazos |
| `app/helpdesk/jobs.py` (novo) | modelo, estados, repositório e executor |
| `tests/` | testes novos da F3; adaptar só os testes da `main` que liam a F3 no `POST` |
| `README.md`, `docs/adr/` | contrato, como rodar, ADRs |

## Restrições

- Não reescrever a aplicação; não mexer em `provider-fake/`, `edge/`, `data/`.
- Não alterar contratos de F1 e F4; não comprometer o streaming da F2.
- Não introduzir serviço no compose sem ADR; **não** compartilhar o Postgres do gateway.
- Não contornar o gateway; não reintroduzir nomes físicos de modelo nem chaves em `app/`.
- Não criar segunda política de retry nem cadeia de fallback no worker.
- Não publicar relatório incompleto; não fixar `total_tickets`; não gerar progresso fictício.
- Não usar `BackgroundTasks` nem task sem referência para trabalho de minutos; não executar chamada bloqueante no event loop.
- Não alterar as tags `v1-coupled` e `v2-decoupled` nem os testes de caracterização delas.

## Plano e revisão

Nesta sessão o Claude fez o papel do agente: apresentou o plano antes do código, e a revisão confrontou cada escolha com as alternativas que um agente costuma propor por padrão (a estrutura sugerida no próprio prompt e soluções "prontas para produção"). Nenhum agente separado foi executado.

| Alternativa considerada | Revisão | Motivo |
|---|---|---|
| Pacote com 3 arquivos | ❌ um módulo `jobs.py` com 3 classes | 3 componentes medidos a mais sem responsabilidade a mais |
| Interface `JobRepository` | ❌ classe concreta | uma implementação, nenhuma segunda prevista; seria abstração para a régua |
| `create_task` + `to_thread` | ❌ `ThreadPoolExecutor` próprio | o trabalho já é síncrono; `to_thread` usaria o pool padrão sem limite próprio e a task precisaria de referência guardada |
| Lotes em paralelo (ex.: 4) | ❌ sequencial | o requisito é o aceite; paralelo multiplica RPM e custo em voo e complica a falha |
| Admissão limitada, `finish` atômico, vigia passivo de prazos | ✅ | atende "nunca indefinidamente em running" sem thread extra |

Implementação incremental validada na ordem: estados → repositório → executor com trabalho didático → relatório real em processo → endpoints → borda com 1 e 2 dias → mês.
