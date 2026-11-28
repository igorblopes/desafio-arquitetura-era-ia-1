# Checkpoint do Passo 15 (entrada do Passo 16)

| Item | Estado |
|---|---|
| Aplicação | `main` desacoplada, resiliente e governada; F1 e F4 síncronas, F2 em streaming SSE, **F3 em Asynchronous Request-Reply** ([ADR 0011](../adr/0011-execution-modes.md), as quatro seções completas) |
| Arquitetura | borda nginx (30 s) → FastAPI (1 processo, rotas `def`) → feature → `ports` → `adapters.gateway` → LiteLLM `v1.102.1` (chave virtual, orçamento, RPM, retry, fallback) → provider-fake; F3: rotas → `jobs.JobRunner` (thread pool de 2) + `jobs.JobStore` (memória) → `report.topics` |
| Decisão da F3 | ninguém espera, o mês (335,6 s) não cabe nos 30 s da borda, agregado parcial engana → assíncrono com polling (painel sem callback) |
| Armazenamento | memória do processo, dicionário + `threading.Lock`, cópias na leitura; 100 terminais retidos; sem durabilidade ([ADR 0012](../adr/0012-in-process-report-jobs.md)) |
| Execução | `ThreadPoolExecutor(max_workers=2)` próprio, separado do pool de 40 das requisições; `lifespan` encerra e marca não terminais como `failed` |
| Estados | `pending` → `running` → `done` \| `failed`; `pending` → `failed`; terminais imutáveis; `done` e resultado na mesma transição; só um executor assume |
| Contratos | `POST /reports/topics` → `202` + `Location: /reports/topics/status/{uuid}` + `Retry-After: 5` + `{"job_id","state"}`; `422` (sem tarefa); `503 report_capacity_exceeded` + `Retry-After: 30`. Status: `200` pending / running (`progress`) / failed (`progress`, `reason`, `code`), `303` done, `404`. Resultado: `200` `TopicsReport` da v1, `409 report_not_done`, `404` |
| Polling | `Retry-After: 5` (~meio lote); consultas de 2–6 ms, sem chamar o modelo |
| Concorrência | 2 executando + 4 esperando = 6 não terminais; a 7ª é recusada; admissão atômica |
| Lotes | 150 tickets (janela de 8.000 tokens; lote cheio 6.711 de entrada); mês = 34 lotes (33 × 150 + 50); sequencial |
| Agregação | soma por tema, 3 exemplos, ordenação `(-count, topic)`; saída de cada lote validada (`ModelOutputError`); publica só depois do último lote; `total_tickets = len(selected)` |
| Falhas | o 1º lote que esgota a cadeia encerra o job; lotes feitos não são refeitos; nenhum lote novo começa; nada parcial é publicado; `code` estáveis (`model_*`, `job_*`, `report_error`) |
| Timeouts | 12 s por tentativa (gateway); conexão app → gateway 2 s |
| Deadlines | 25 s por lote (app); 40 s sem lote concluído → `job_stalled`; lotes × 25 s + 30 s → `job_deadline_exceeded` (mês 880 s); 30 min em `pending` → `job_not_started` |
| Retry | só no gateway, primário 1× em `500`/`503`; o executor não repete |
| Fallback | por lote, `claude-fake-large` → `gpt-fake-large`; **sem mini** (nenhuma chamada ao mini com os dois large fora) |
| Governança | 1 relatório = até 34 requisições ao gateway com a chave `helpdesk-app`; recusa (orçamento, RPM, credencial) encerra o job em `failed` sem chegar ao provider, sem fallback e sem trocar de chave; status e resultado não consomem tokens |
| Tempo de aceite | 4,6 ms (mês, provider normal); 4,2–5,1 ms (1 dia) |
| Tempo total do mês | 335,6 s até o `303` visível (34 lotes, 9,74 s em média) |
| Tempo até falha visível | 2,48 s (polling 0,25 s) / 5,21 s (polling 5 s), dois providers inteiros em `error_500` |
| Evidência dos 5.000 | `evidencias/04-mensal.json`: `total_tickets: 5000`, 15 temas, progresso em passos de 150, 2ª leitura igual sem chamadas |
| `/admin/calls` | mês: 34 × `anthropic/claude-fake-large` `topics` `200`, 13:50:25,7 → 13:55:48,8 UTC, 222.114 / 12.162 tokens; falha total: 3 (claude 500 ×2, gpt 500); larges fora: 3, nenhuma no mini; falha a partir do 2º lote: 4 |
| Custo | mês US$ 0,848772 (gateway = tokens do provider × preço); igual à v1 |
| Testes | caracterização 32, resiliência 33, fallback 42, governança 33, execução **162 passed + 1 skipped** (91 anteriores + 71 da F3; o skipped é o mês, opt-in com `RUN_MONTHLY_REPORT=1`, validado pelo `validar_relatorio.py mensal`) — `evidencias/40-todas-as-suites.txt` |
| Métricas | `metricas/async-execution-step-15.csv`: 24 arestas (+2: `main → jobs`, `main → config`); `jobs` na Zona de Dor com Ca = 1 (exceção candidata); não é a medição oficial |
| ADRs | 0011 (concluído), 0012 (novo), revisões do Passo 15 em 0005, 0006 e 0010 |
| Integridade | `evidencias/42-integridade.txt` (diffs e greps vazios, tags intactas); subida numa cópia limpa com `cp .env.example .env && docker compose up -d --build --wait`: 29 s, F3 `202` → `303` → `200` (`evidencias/43-ambiente-limpo.txt`); Mermaid dos documentos novos validado com `mermaid-cli` (16 diagramas) |
| Commits | partida `2ca9462` (Passo 14); alterações deste passo **na árvore de trabalho, sem commit** (a pedido); mensagem sugerida `feat: implement asynchronous request-reply for topics reports` |

## Para o Passo 16 (consolidação e homologação)

1. Medição oficial da `main` e decisão das exceções candidatas (`config`, `schemas`, `jobs`).
2. Repetir a inicialização limpa no fim do Passo 16 (feita no 15 com a cópia da árvore: 29 s, `43-ambiente-limpo.txt`).
3. Corrigir o link do README para `docs/streaming/checkpoint-passo-14.md` (o arquivo não existe).
4. Rodar todas as suítes em sequência (~25 min) e o mês uma vez (`validar_relatorio.py mensal`, ~US$ 0,85).
5. Matriz de rastreabilidade de requisitos: seção 30 do [relatório](relatorio-assincrono.md).

## Limitações

1. Tarefas e resultados se perdem ao reiniciar a app.
2. Um processo só; várias réplicas exigiriam estado compartilhado e worker externo.
3. Sem retomada do lote que falhou; novo pedido refaz e repaga.
4. Marcar `failed` não cancela a chamada em andamento no gateway/provider.
5. Capacidade fixa (2 + 4).
6. Recusa de orçamento pode vir um lote depois do teto (gasto gravado em lote no gateway).
7. Medições num único host, simulador determinístico.

## Conhecimentos

Ver [relatório](relatorio-assincrono.md) (32 seções, 15 perguntas de fixação), [glossário](glossario.md) e [handoff](handoff-assincrono.md).
