# Helpdesk com IA: da integração frágil à arquitetura resiliente

Fork de entrega do desafio **Arquitetura na Era da IA** (Full Cycle). O enunciado original continua no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1). Marcos no git: tag `v1-coupled` (aplicação recebida + caracterização), tag `v2-decoupled` (refatorada atrás do gateway, mesmo comportamento) e branch `main` (versão final, com o modo de execução de cada feature decidido).

Seções obrigatórias: 1. [Visão geral](#visão-geral) · 2. [Diagnóstico da v1](#diagnóstico-da-v1) · 3. [Como rodar](#como-rodar) · 4. [Métrica](#métrica) · 5. [Tabela de capacidades](#tabela-de-capacidades) · 6. [Tabela de fallback](#tabela-de-fallback) · 7. [Fluxos](#fluxos) · 8. [Troca de modelo](#troca-de-modelo) · 9. [Roteiro de governança](#roteiro-de-governança) · 10. [Mapa de decisões](#mapa-de-decisões).

Complementos: [Política de resiliência](#política-de-resiliência), [relatório de homologação](docs/final-validation.md) (matriz de rastreabilidade, evidências, não conformidades), [plano de refatoração](docs/refactoring-plan.md), [ADRs](docs/adr/) e [dossiê de aprendizado](docs/architecture-learning.md).

## Visão geral

O helpdesk recebido chamava os SDKs da OpenAI e da Anthropic de dentro de cada feature, com o nome do modelo e as chaves no código, sem timeout próprio e tudo síncrono: o relatório do mês morria no `504` da borda, a sugestão deixava o atendente 16 s diante de uma tela vazia, um provider fora derrubava metade das features e trocar de modelo exigia deploy. Na versão final, as features dependem só de um contrato (`ports`) e pedem **capacidades lógicas** (`ticket-classification`, `reply-suggestion`, `topics-report`, `order-extraction`); um único adapter (`app/helpdesk/adapters/gateway.py`, montado só por `main.py`) fala com o **AI Gateway** (LiteLLM Proxy, serviço `gateway`), que guarda os modelos físicos, as chaves dos providers, o preço de cada modelo, as chaves virtuais com **orçamento e limite de requisições**, o **timeout** por tentativa, o **retry limitado com backoff** e a **cadeia de fallback**. Trocar o modelo de uma capacidade é editar `gateway/config.yaml` e reiniciar só o gateway. Cada feature tem o modo de execução que o seu consumidor pede: F1 (classificação) e F4 (extração) **síncronas** com prazo de 14 s, F2 (sugestão) em **streaming SSE** com o primeiro trecho em ~0,8 s, e F3 (relatório) em **Asynchronous Request-Reply**: `202` em milissegundos, status consultável e `303` para o resultado.

Quando um provider cai, cada capacidade é atendida pelo modelo `large` equivalente do outro provider depois de no máximo 2 tentativas no primário, e a resposta é a mesma. Sem nenhum `large`, a decisão é de produto e está no ADR 0006: F1 e F2 aceitam o `mini` (a classificação do mini foi idêntica em 1.000 tickets; a sugestão fica mais curta, mas o atendente revisa), a F4 responde `503` explícito (o mini errou o pedido em 150 de 1.000 tickets, e a automação de troca não tem revisão humana) e o relatório da F3 termina em `failed` com motivo, sem publicar agregado parcial. Uma falha no meio do texto da F2 vira `event: error` dentro do próprio fluxo. Recusa por orçamento ou limite de requisições acontece no gateway, antes do provider, e não dispara retry nem fallback. Nenhum cenário medido terminou em `504` da borda. Com o próprio gateway fora do ar, as quatro features falham com erro explícito: o gateway é o novo ponto único de dependência, um trade-off aceito no [ADR 0003](docs/adr/0003-ai-gateway.md).

```mermaid
flowchart LR
    C[Consumidor] --> E[edge nginx :8000<br/>30 s sem bytes]
    E --> M[app FastAPI: main<br/>ponto de composição]
    M --> F["F1 classification · F4 extraction (síncronas)<br/>F2 suggestion + sse (SSE)<br/>F3 report + jobs (assíncrona)"]
    F --> P{{ports: LanguageModel<br/>StreamingLanguageModel}}
    AD[adapters.gateway] -.implementa.-> P
    M -->|injeta| AD
    AD -->|chave virtual helpdesk-app| G[gateway LiteLLM :4000<br/>auth · preço · budget · RPM<br/>timeout · retry · fallback]
    G --> PF[provider-fake :8090<br/>openai · anthropic]
    G --> DB[(gateway-db<br/>Postgres)]
    BS[gateway-bootstrap] -->|master key: cria as chaves| G
    style P fill:#d4edda,stroke:#1e8449
    style AD fill:#d6eaf8,stroke:#2471a3
```

Os diagramas de contexto, containers, componentes, dependências, fluxos, governança, resiliência, fallback e inicialização estão no [relatório de homologação](docs/final-validation.md#4-arquitetura-final).

## Diagnóstico da v1

Registro histórico do Passo 02, feito sobre a aplicação **recebida** (commit `a1aedd7`, o mesmo `app/` da tag `v1-coupled`), antes de qualquer refatoração. Os números abaixo descrevem a v1, não a `main`; o comportamento da `main` diante das mesmas dores está nas seções [Fluxos](#fluxos), [Tabela de fallback](#tabela-de-fallback) e [Troca de modelo](#troca-de-modelo). Relatório completo: [docs/diagnostico/relatorio-diagnostico-v1.md](docs/diagnostico/relatorio-diagnostico-v1.md).

### Condições dos experimentos

| Item | Valor |
|---|---|
| Commit | `a1aedd76fc046077edc71c11222f3f999d3e1433` ("initial commit"); `git diff --stat upstream/main -- app provider-fake edge data compose.yaml` vazio |
| Data | 24/11/2026, entre 19:10 e 19:58 UTC |
| Ambiente | Windows + Docker Desktop 29.9.2, Compose v5.6.1; `cp .env.example .env && docker compose up -d --build --wait` |
| SDKs no container `app` | `openai 3.19.0`, `anthropic 1.8.0` |
| Entrada | todas as features **pela borda** (`localhost:8000`); `/admin/*` pelo `localhost:8090` |
| Medição | `curl -w "status=%{http_code} ttfb=%{time_starttransfer} total=%{time_total}"`, com horário UTC registrado antes de cada requisição |
| Isolamento | `POST /admin/reset` antes de cada experimento; espera até não haver chamada com `duration_ms: null` em `/admin/calls`; `docker compose restart app` quando sobrava chamada órfã |
| Corpo padrão (F1, F2, F4) | `{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}` |

Comandos de apoio:

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s localhost:8090/admin/failures
curl -s "localhost:8090/admin/calls?last=50"
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "mode": "error_500"}'
docker compose logs app --since 5m
docker compose logs edge --since 5m
```

---

### Dor 1: o relatório do mês não chega

**Problema.** O painel pede o relatório de agosto (5.000 tickets) e recebe erro.

**Hipótese.** A F3 processa os lotes em série dentro de uma única requisição HTTP. O tempo acumulado passa dos 30 s da borda, e o processamento continua depois que o cliente desiste.

**Comando**

```bash
curl -s -o /dev/null -w "status=%{http_code} ttfb=%{time_starttransfer} total=%{time_total}\n" \
  -X POST localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}'
```

**Referência (1 dia, `2026-08-01`):** `200` em 9,84 s, `total_tickets: 137`, 15 temas, 1 chamada `topics` (6.132 tokens de entrada / 360 de saída).

**Resultado observado (mês)**

| Medida | Valor |
|---|---|
| Status | **`504 Gateway Time-out`** (HTML do nginx) |
| Tempo | `ttfb=30.031 total=30.032` |
| Log da borda | `upstream timed out (110: Operation timed out) while reading response header from upstream ... POST /reports/topics` |
| Chamadas ao provider | **34** `anthropic / claude-fake-large / topics`, todas `200`, estritamente sequenciais, de 9,2 a 9,85 s cada |
| Período das chamadas | 19:11:02,767 → cerca de 19:16:34 UTC (**cerca de 5 min depois do `504`**) |
| Chamadas iniciadas depois do `504` | **30** (mais 1 que estava em andamento no momento do corte) |
| Tokens depois do `504` | 195.483 de entrada / 10.742 de saída |
| Custo estimado depois do `504` | **US$ 0,75** (US$ 0,77 incluindo a chamada em andamento), a US$ 3/M de entrada e US$ 15/M de saída |
| Custo do mês inteiro | 222.114 / 12.162 tokens → US$ 0,85 |
| Log do `app` | **nenhuma** linha `POST /reports/topics` para essa requisição; o trabalho órfão terminou em silêncio |

Trecho de `/admin/calls` (ts, status, entrada, saída, ms):

```
19:11:02.767  200  6711  361  9827
19:11:12.595  200  6637  361  9826
19:11:22.424  200  6627  361  9826
19:11:32.252  200  6656  337  9228   <- começou 0,6 s antes do 504
... 29 chamadas de ~9,8 s ...
19:16:25.448  200  2225  315  8676   <- último lote (~50 tickets)
```

**Causa no código**

```python
# app/helpdesk/report.py:15-18
for first in range(0, len(selected), config.TICKETS_PER_CALL):
    batch = selected[first:first + config.TICKETS_PER_CALL]
    content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
    answer = llm.parse_json(llm.call_anthropic(config.REPORT_MODEL, "topics", content))
```

```python
# app/helpdesk/main.py:30-32  (rota síncrona: executa numa thread, que não é cancelada)
@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period)
```

```nginx
# edge/nginx.conf
proxy_read_timeout 30s;
```

**Causa raiz.** O tamanho do lote (`TICKETS_PER_CALL = 150`, `config.py:18`) é imposto pela janela de 8.000 tokens do modelo. Por isso, 5.000 tickets viram 34 chamadas. Como elas rodam em série, o tempo é de 34 × ~9,8 s ≈ 5,4 min, contra uma borda que espera no máximo 30 s. A entrega é síncrona e não há como o cliente buscar o resultado depois. A rota `def` roda numa thread do pool, e a desconexão do cliente não interrompe essa thread: **o timeout da borda encerra a conexão, mas não cancela o processamento**.

**Impacto.** O relatório nunca chega a quem pediu (nem mesmo em parte), e cerca de 88% do custo é pago depois que o cliente desistiu. Cada nova tentativa do usuário dispara outra execução completa e órfã.

**Conclusão.** ✅ Comprovado. Execução síncrona e sequencial, incompatível com o orçamento de latência da borda, e sem cancelamento.

---

### Dor 2: a sugestão deixa o atendente esperando sem ver nada

**Problema.** O atendente pede uma sugestão de resposta e a tela fica vazia até o texto inteiro ficar pronto.

**Hipótese.** A aplicação chama o modelo sem streaming e só responde depois da geração completa. O tempo até o primeiro byte (TTFB) é igual ao tempo total, que cresce com o tamanho do texto.

**Comandos**

```bash
# 5 repetições
curl -s -o /dev/null -w "status=%{http_code} ttfb=%{time_starttransfer} total=%{time_total}\n" \
  -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'

# chegada dos bytes, sem buffer do curl
curl -N -v --trace-time -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" -d '...'
```

**Resultado observado**

| Medida | Valor |
|---|---|
| Status | `200` nas 5 repetições, 2.606 bytes |
| TTFB × total (s) | 15,956/15,957 · 15,955/15,955 · 15,955/15,956 · 15,955/15,956 · 15,956/15,956 |
| Média | **15,956 s** de TTFB = 15,956 s de total |
| `curl -N --trace-time` | status, headers (`Content-Type: application/json`, `Content-Length: 2606`) e corpo chegaram **juntos**, 15,95 s depois do envio |
| Sonda de chunks pela borda | headers 15,963 s; primeiro byte 15,963 s; último byte 15,963 s |
| Tempo até o primeiro conteúdo para o atendente | **15,96 s** (a resposta é um JSON único) |
| `/admin/calls` | `anthropic / claude-fake-large / suggest`, **`stream: false`**, 19 tokens de entrada / **606 de saída**, 15.950 ms |
| Mesmo prompt direto no provider com `stream: true` (só comparação) | headers 0,008 s; **primeiro texto (TTFT) 0,809 s**; fim 16,21 s |

A conta do provider fecha com a medição: 0,8 s de TTFT + 606 tokens ÷ 40 tokens/s = **15,95 s**. O primeiro token existe em 0,8 s, mas o atendente só o vê em 15,96 s.

**Causa no código**

```python
# app/helpdesk/llm.py:20-26
def call_anthropic(model: str, task: str, content: str) -> str:
    response = anthropic_client.messages.create(
        model=model,
        max_tokens=config.MAX_OUTPUT_TOKENS,
        messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
    )                                    # sem stream: espera a geração inteira
    return response.content[0].text

# app/helpdesk/suggestion.py:6-7
text = llm.call_anthropic(config.SUGGESTION_MODEL, "suggest", ticket.text)
return ReplySuggestion(ticket_id=ticket.ticket_id, suggestion=text)
```

**Causa raiz.** O contrato da F2 é síncrono e devolve um JSON único (`ReplySuggestion`). A integração usa `messages.create` sem `stream`, e a aplicação acumula o texto inteiro antes de responder. Por isso, a latência percebida é igual à latência total, que é proporcional aos tokens de saída. O buffering do nginx (padrão) não chega a ser exercitado, porque o `app` não envia nada antes do fim.

**Impacto.** São 16 s de tela vazia por sugestão. Uma resposta 2× maior dobraria a espera e passaria de 30 s, gerando `504` (foi o que aconteceu no modo `slow`, na Dor 3).

**Conclusão.** ✅ Comprovado. A diferença entre o TTFT (0,81 s) e o primeiro conteúdo visível (15,96 s) é desperdício de experiência causado pelo modo de entrega.

---

### Dor 3: com um provider fora do ar ou travado, parte do helpdesk para

**Problema.** Uma instabilidade em um provider derruba as features ligadas a ele.

**Hipótese.** Cada feature está presa a um único provider, sem destino alternativo. A aplicação depende dos padrões dos SDKs (timeout longo e retries), que amplificam a latência e não respeitam os 30 s da borda.

**Padrões dos SDKs** (lidos no container: `client.timeout`, `client.max_retries`, `_constants.py` e `_base_client.py`)

| | `openai 3.19.0` | `anthropic 1.8.0` |
|---|---|---|
| Timeout | connect 5 s, read/write/pool **600 s** | connect 5 s, read/write/pool **600 s** |
| Retries | **2** (3 tentativas no total) | **2** (3 tentativas no total) |
| Retenta | 408, 409, 429, ≥500 (respeita `x-should-retry`) | 408, 409, 429, ≥500 (respeita `x-should-retry`) |
| Backoff sem `Retry-After` | `min(0,5·2ⁿ, 8) × jitter(0,75–1)` | igual |
| Com `Retry-After` | usa se 0 < valor ≤ 120 s | usa se > 0 |
| Timeout do lado do cliente | retenta | **não retenta** (`APITimeoutError` direto), lido no código e não observado |

**Comandos**

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "mode": "error_500"}'
# F1, F2, F3 (só 2026-08-01) e F4 pela borda com curl -w; depois:
curl -s "localhost:8090/admin/calls?last=50"
docker compose logs app --since 5m
```

**Resultado observado (matriz de impacto; F3 com 1 dia)**

| Provider | Modo | F1 | F2 | F3 | F4 | Tentativas e intervalos |
|---|---|---|---|---|---|---|
| openai | `error_500` | **500** em 1,30 s | 200 15,96 s | 200 9,84 s | **500** em 1,18 s | 3 por requisição; [0,47 s, 0,83 s] e [0,39 s, 0,79 s] |
| anthropic | `error_500` | 200 1,08 s | **500** em 1,28 s | **500** em 1,51 s | 200 1,08 s | 3; [0,44 s, 0,83 s] e [0,50 s, 0,98 s] |
| openai | `error_429` | **500** em 4,01 s | 200 | 200 | **500** em 4,01 s | 3; [2,00 s, 2,00 s] (respeitou `Retry-After: 2`) |
| anthropic | `error_429` | 200 | **500** em 4,01 s | **500** em 4,05 s | 200 | 3; [2,00 s, 2,00 s] |
| openai | `slow` | 200 em 10,76 s | 200 | 200 | 200 em 10,76 s | 1 |
| anthropic | `slow` | 200 | **504** em 30,03 s | **504** em 30,03 s | 200 | 1; órfãs terminaram com 200 após 159,5 s (F2) e 98,0 s (F3) |
| openai | `timeout` | **504** em 30,03 s | 200 15,96 s | 200 9,84 s | não executada | **3 tentativas de 300 s**: 19:30:12, 19:35:13, 19:40:14; terminou por volta de 19:45:14 |
| anthropic | `timeout` | 200 1,08 s | **504** em 30,03 s | não executada | 200 1,08 s | 2ª tentativa às 19:52:52 (+300,4 s); interrompida com `docker compose restart app` |

Logs do `app`: `openai.InternalServerError: Error code: 500`, `openai.RateLimitError: Error code: 429`, `anthropic.InternalServerError`, `anthropic.RateLimitError` e, no timeout, `openai.InternalServerError: Error code: 504 - Timeout simulado` às 19:45:14. Nenhuma das requisições abandonadas (504 na borda) gerou linha de acesso.

**Causa no código**

```python
# app/helpdesk/llm.py:8-9  (sem timeout, max_retries ou destino alternativo)
openai_client = OpenAI(api_key=config.OPENAI_API_KEY, base_url=config.OPENAI_BASE_URL)
anthropic_client = Anthropic(api_key=config.ANTHROPIC_API_KEY, base_url=config.ANTHROPIC_BASE_URL)

# app/helpdesk/classification.py:11  (provider fixo pela função)
text = llm.call_openai(config.CLASSIFICATION_MODEL, "classify", ticket.text)
```

Nenhuma feature tem `try/except` em torno da chamada ao modelo: a exceção do SDK vira `500 Internal Server Error`.

**Causa raiz.** Cada feature escolhe o provider no código (`call_openai` para F1 e F4; `call_anthropic` para F2 e F3), sem destino equivalente. A aplicação não declara timeout nem política de retry, então herda os padrões dos SDKs: 600 s de leitura e 3 tentativas, ou seja, até cerca de 15 min por requisição contra 30 s da borda. Os erros do provider não são traduzidos: um `429` vira `500` para o cliente.

**Impacto.**
- **Raio de impacto:** um provider fora derruba exatamente metade das features (openai → F1 e F4; anthropic → F2 e F3), embora existam modelos equivalentes no outro provider.
- **Amplificação:** cada requisição gera 3 chamadas ao provider (3× carga num provider já degradado).
- **Trabalho órfão:** com o provider travado, uma F1 que o cliente abandonou em 30 s segurou uma thread do `app` por cerca de 15 min.
- **Lentidão:** a feature de saída longa estoura a borda (F2 em `slow`: 504, com a geração seguindo por 159 s).

**Conclusão.** ✅ Comprovado. Não há resiliência explícita: sem timeout próprio, sem fallback, com retries implícitos dos SDKs que amplificam a latência e a carga.

---

### Dor 4: trocar o modelo de uma feature exige mudar código e reconstruir

**Problema.** Trocar o modelo de uma feature, por exemplo por um mais barato, é uma decisão operacional que hoje exige deploy.

**Hipótese.** Os nomes dos modelos físicos são literais no código. Mudar só o ambiente ou reiniciar o container não basta: é preciso editar `config.py` e reconstruir a imagem.

**Comandos e resultado** (alteração **temporária**, revertida no mesmo experimento)

| Passo | Comando | Resultado em `/admin/calls` |
|---|---|---|
| 1. Original | F1 pela borda | `openai / gpt-fake-large / classify`, 1.076 ms |
| 2. Edição | `CLASSIFICATION_MODEL = "gpt-fake-large"` → `"gpt-fake-mini"` em `app/helpdesk/config.py:10` | — |
| 3. Só reiniciar | `docker compose restart app` + F1 | **continua `gpt-fake-large`**: o código está dentro da imagem |
| 4. Reconstruir | `docker compose up -d --build app --wait` (7,27 s) | durante a troca, `/health` pela borda respondeu **`502`** uma vez |
| 5. Depois do rebuild | F1 pela borda (0,40 s) | **`openai / gpt-fake-mini / classify`**, 374 ms |
| 6. Reverter | `git checkout -- app/helpdesk/config.py` + `docker compose up -d --build app --wait` (6,01 s; outro `502`) | `gpt-fake-large`, 1.076 ms |
| 7. Prova | `git status` e `git diff --stat upstream/main -- app` | ambos vazios |

```python
# app/helpdesk/config.py:9-13
# A classificação e a extração rodam na OpenAI; a sugestão e o relatório, na Anthropic.
CLASSIFICATION_MODEL = "gpt-fake-large"
EXTRACTION_MODEL = "gpt-fake-large"
SUGGESTION_MODEL = "claude-fake-large"
REPORT_MODEL = "claude-fake-large"
```

**Causa raiz.** A escolha do modelo físico é uma decisão de infraestrutura, mas mora no código da aplicação (`config.py`, valores literais) e é consumida diretamente pelas features. O provider também está fixo pela função chamada (`call_openai` / `call_anthropic`). Portanto, trocar `gpt-fake-large` por `claude-fake-large` não seria nem uma mudança de configuração: exigiria trocar a função em `classification.py`. As credenciais (`FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY`) também chegam ao `app` por `env_file`.

**Impacto.** Cada troca de modelo exige editar o código, gerar uma nova imagem e recriar o container, com indisponibilidade breve observada (`502`). Mudar de provider exige mexer no código das features. Não há como trocar o modelo de uma feature sem passar por desenvolvimento e deploy.

**Conclusão.** ✅ Comprovado. O sistema está acoplado ao modelo físico, ao provider e ao SDK.

---

### Resumo do diagnóstico

| Dor | Status | Causa raiz | Onde |
|---|---|---|---|
| Relatório não chega | ✅ 504 em 30 s; 30 chamadas e US$ 0,75 depois do corte | lotes sequenciais síncronos + rota sem cancelamento | `report.py:15-18`, `main.py:30-32`, `nginx.conf` |
| Tela parada na sugestão | ✅ 15,96 s até o 1º byte (TTFT do modelo: 0,81 s) | chamada sem streaming, resposta JSON única | `llm.py:20-26`, `suggestion.py:6-7` |
| Provider fora derruba metade | ✅ 500/504 nas features do provider; 3 tentativas; até ~15 min órfão | provider fixo por feature, padrões dos SDKs, sem fallback | `llm.py:8-26`, features |
| Troca de modelo exige deploy | ✅ restart não basta; rebuild com 502 | modelo físico literal no código | `config.py:10-13` |

## Como rodar

### 1. Subir o ambiente

Pré-requisitos: Docker com Compose v2 (verificado com Docker Desktop 29.9 / Compose v5.6 no Windows) e `curl`. Python 3.12 só é necessário para rodar os testes e scripts no host; todos eles também rodam num container `python:3.12-slim` (comandos abaixo). Nenhum serviço pago, nenhum provider real, nenhuma credencial privada: as chaves do `.env.example` só funcionam contra o provider-fake. Portas usadas no host: 8000 (borda), 8090 (provider-fake) e 4000 (gateway, só para os roteiros).

```bash
cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health                    # {"status":"ok"}  (HTTP 200)
```

No PowerShell: `Copy-Item .env.example .env; docker compose up -d --build --wait` e `curl.exe -s localhost:8000/health`. O `--wait` só retorna com tudo saudável: o `up` cria o banco do gateway, o gateway aplica as migrações, o serviço `gateway-bootstrap` cria as três chaves virtuais (ver [Roteiro de governança](#roteiro-de-governança)) e termina com `Exited (0)`, e a app só sobe depois dele. **Nenhum passo manual.** Verificado num clone limpo no Passo 16 ([evidência](docs/homologacao/evidencias/30-clone-limpo.txt)). Para parar: `docker compose down` (mantém o volume do banco; `docker compose down -v` apaga as chaves e o gasto, que o próximo `up` recria).

Restaurar o simulador entre experimentos: `curl -s -X POST localhost:8090/admin/reset` (modo `normal` e registro de chamadas vazio). Registros administrativos: `curl -s "localhost:8090/admin/calls?last=10"` (provider, modelo, tarefa, `stream`, status e tokens de cada chamada física). Prontidão do gateway: `curl -s localhost:4000/health/readiness`.

A aplicação só é acessada pela borda (`http://localhost:8000`). O provider-fake expõe a administração em `http://localhost:8090/admin/*`. O AI Gateway responde em `http://localhost:4000` (porta publicada só para testes; dentro do compose ele é `http://gateway:4000`).

| Serviço | Porta no host | Papel | Variáveis que recebe |
|---|---|---|---|
| `edge` | 8000 | borda (nginx, 30 s), única entrada do helpdesk | — |
| `app` | — | FastAPI do helpdesk | `GATEWAY_URL`, `GATEWAY_API_KEY` (= `HELPDESK_GATEWAY_KEY`) |
| `gateway` | 4000 | AI Gateway (LiteLLM Proxy `v1.102.1`), configuração em `gateway/config.yaml` | `FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY`, `GATEWAY_MASTER_KEY`, `DATABASE_URL` |
| `gateway-db` | — | Postgres 17.2 do gateway: chaves virtuais e gasto ([ADR 0007](docs/adr/0007-gateway-governance-database.md)) | `GATEWAY_DB_PASSWORD` |
| `gateway-bootstrap` | — | cria ou alinha as chaves virtuais a cada `up` e termina com `Exited (0)` ([ADR 0008](docs/adr/0008-key-bootstrap-service.md)) | `GATEWAY_MASTER_KEY` e as 3 chaves virtuais |
| `provider-fake` | 8090 | providers simulados (`openai` e `anthropic`) e `/admin/*` | `FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY` |

Nenhum serviço usa `env_file`: cada um recebe do `.env`, por interpolação, só as variáveis que usa. Se faltar alguma, o compose para com `defina ... no .env`. A app recebe só a sua chave virtual: nem master key, nem chave de provider, nem senha do banco (`docker compose exec app env`). Logs: `docker compose logs gateway` e `docker compose logs gateway-bootstrap`.

### 2. Rodar os testes de caracterização

Os testes chamam a aplicação real pela borda, com o provider-fake de verdade (sem mocks). Antes de começar, eles conferem o `/health` e fazem `POST /admin/reset` no provider para garantir o modo `normal`.

Opção A, Python local (3.12 ou mais recente):

```bash
python -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\Activate.ps1
pip install -r tests/requirements.txt
python -m pytest tests/characterization -v
```

Opção B, sem instalar nada no host (só Docker):

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
  python:3.12-slim sh -c "pip install -q -r tests/requirements.txt && python -m pytest tests/characterization -v -p no:cacheprovider"
```

| Variável | Padrão | Uso |
|---|---|---|
| `HELPDESK_BASE_URL` | `http://localhost:8000` | Borda (edge) do helpdesk |
| `PROVIDER_ADMIN_URL` | `http://localhost:8090` | Admin do provider-fake (reset para o modo `normal`) |

Resultado esperado: `32 passed` em cerca de 60 s (F1 13, F4 9, F2 4, F3 6). A F2 leva ~16 s por caso e a F3 (um dia) ~10 s. Os testes das tags são os mesmos (`git diff v1-coupled v2-decoupled -- tests/characterization/` vazio); na `main`, dois testes mudaram só a forma de ler a entrega, nunca os goldens: a F2 reconstrói o texto a partir dos eventos SSE (Passo 14) e a F3 acompanha o `202` até o `303` e compara o relatório recuperado (Passo 15).

Os valores esperados vêm de respostas reais observadas (golden masters em `tests/characterization/expected/`). Uma falha significa que o comportamento mudou: confira se a mudança foi intencional antes de atualizar qualquer expectativa. Detalhes em [docs/caracterizacao/relatorio-caracterizacao.md](docs/caracterizacao/relatorio-caracterizacao.md).

Verificações complementares do Passo 09 (caminhos que a suíte não cobre):

```bash
# adapter e features contra um gateway simulado: 502, campos nulos, lotes da F3, falha com 1 requisição
docker run --rm -v "${PWD}:/w" -v "${PWD}/data:/data:ro" -w /w -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim \
  sh -c "pip install -q -r app/requirements.txt httpx && python docs/v2/verificacao_v2.py F1 F4 F2 F3"
# pela borda: quem atendeu cada feature (features), falha injetada (falha F1|F2|F3|F4), contagem (contar)
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim python docs/v2/sondas_v2.py features
```

### 3. Voltar a uma versão marcada

```bash
git worktree add --detach ../helpdesk-v1 v1-coupled
git worktree add --detach ../helpdesk-v2 v2-decoupled
```

Para subir duas versões, uma de cada vez, use nomes de projeto distintos (`docker compose -p helpdesk-v1 up -d --build --wait`) e pare uma antes de subir a outra (as portas são as mesmas).

### 4. Testar o AI Gateway diretamente

O gateway também pode ser chamado sem a app, com a chave virtual do helpdesk (`HELPDESK_GATEWAY_KEY` do `.env`):

```bash
curl -s localhost:4000/v1/chat/completions \
  -H "Authorization: Bearer sk-helpdesk-local-0001" -H "Content-Type: application/json" \
  -d '{"model": "ticket-classification", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido #481516 não chegou"}]}'
curl -s "localhost:8090/admin/calls?last=1"     # provider e modelo físico que atenderam
```

Experimentos reprodutíveis do Passo 07 (autenticação, quatro capacidades, normalização, erros, streaming, latência, retries), uma fase por vez:

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e GATEWAY_URL=http://host.docker.internal:4000 -e PROVIDER_URL=http://host.docker.internal:8090 \
  python:3.12-slim python docs/gateway/experimentos.py capacidades
```

Fases: `probe`, `auth`, `capacidades`, `normalizacao`, `erros`, `latencia`, `streaming`, `retries` (cada uma começa com `POST /admin/reset`). Resultados e análise em [docs/gateway/relatorio-gateway.md](docs/gateway/relatorio-gateway.md).

### 5. Medir o acoplamento (métricas de Robert C. Martin)

Pré-requisito: Python 3.12 ou mais recente. A ferramenta analisa só o código-fonte (AST): não precisa do Docker no ar e não executa os módulos analisados.

```bash
pip install -r metrics/requirements.txt pytest     # matplotlib==3.11.2 (só para o gráfico)
python -m pytest tests/metrics -q                  # testes da própria ferramenta (64)
python metrics/measure.py --source app/helpdesk --name main                              # código atual (main)
git worktree add --detach ../helpdesk-v1 v1-coupled
python metrics/measure.py --source ../helpdesk-v1/app/helpdesk --name v1-coupled         # qualquer checkout
```

| Opção | Obrigatória | Uso |
|---|---|---|
| `--source` | sim | diretório do pacote a medir; aponte para qualquer checkout (worktree, outra pasta) |
| `--name` | sim | nome da medição; vira `metrics/results/<name>.csv` e `.png` |
| `--output-dir` | não | outro diretório de saída (padrão `metrics/results/`) |
| `--root-package` | não | pacote raiz dos imports absolutos (padrão: nome do diretório de `--source`) |
| `--no-plot` | não | só o CSV |

Saída: 0 sucesso, 1 arquivo ilegível ou com erro de sintaxe (nada é gravado), 2 argumentos inválidos. Sem Python no host: `docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim sh -c "pip install -q -r metrics/requirements.txt && python metrics/measure.py --source app/helpdesk --name main"`.

### 6. Testar a resiliência (Passo 10)

Pré-requisito: o ambiente da seção 1 no ar. A suíte liga modos de falha no provider-fake, roda em sequência (não use paralelismo nem rode a caracterização ao mesmo tempo) e reseta o provider antes e depois de cada teste. Leva cerca de 3 min.

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1   -e HELPDESK_BASE_URL=http://host.docker.internal:8000   -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090   python:3.12-slim sh -c "pip install -q -r tests/resilience/requirements.txt && python -m pytest tests/resilience -v -p no:cacheprovider"
```

Experimentos manuais (Python no host):

```bash
python docs/resiliencia/sondas_resiliencia.py error_500            # normal | error_429 | slow | timeout
python docs/resiliencia/experimentos_extra.py recuperacao
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json"   -d '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'
curl -s "localhost:8090/admin/calls?last=10"                       # evidência das tentativas
curl -s -X POST localhost:8090/admin/reset                         # sempre restaurar no fim
```

### 7. Testar o fallback (Passo 11)

Mesmas regras da seção 6 (sequencial, reseta o provider). Cerca de 4 min.

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1   -e HELPDESK_BASE_URL=http://host.docker.internal:8000   -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090   python:3.12-slim sh -c "pip install -q -r tests/fallback/requirements.txt && python -m pytest tests/fallback -v -p no:cacheprovider"
```

Resultado esperado: `42 passed` (técnico, degradado, indisponibilidade completa, orçamento). Experimentos manuais, com Python no host:

```bash
curl -s -X POST localhost:8090/admin/reset                         # estado conhecido
python docs/fallback/sondas_fallback.py primario-500               # P 500, P 500, equivalente 200
python docs/fallback/sondas_fallback.py larges-500                 # os dois large fora: F1/F2 no mini, F3/F4 503
python docs/fallback/sondas_fallback.py providers-500              # tudo fora: cadeia esgota, 4/3 chamadas
python docs/fallback/sondas_fallback.py primario-timeout F1        # também primario-429, primario-slow, providers-timeout
# derrubar só os dois large, mantendo os mini (falha por modelo):
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'
curl -s "localhost:8090/admin/calls?last=10"                       # leia ANTES de resetar
docker compose logs app | grep fallback                            # destino que atendeu
curl -s -X POST localhost:8090/admin/reset                         # sempre restaurar no fim
```

Em experimentos com provider travado, a F2 deixa uma cadeia órfã no gateway por até ~45 s: espere esse tempo antes do próximo experimento ou filtre `/admin/calls` pelo campo `task`. Comparação large × mini com 1.000 tickets: `python docs/fallback/comparar_modelos.py`.

### 8. Testar a governança (Passo 12)

Gateway real com o banco, provider-fake real e a app real em processo; cada teste cria e apaga a sua própria chave efêmera, então não consome as chaves de demonstração nem a do helpdesk. Cerca de 3 min (um teste espera a janela de 60 s do rate limit).

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e HELPDESK_BASE_URL=http://host.docker.internal:8000 -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
  -e GATEWAY_URL=http://host.docker.internal:4000 python:3.12-slim \
  sh -c "pip install -q -r tests/governance/requirements.txt && python -m pytest tests/governance -v -p no:cacheprovider"
```

Resultado esperado: `33 passed` (autenticação, orçamento, rate limit, isolamento, contabilização, integração com retry e fallback). Experimentos com evidência em JSON: `python docs/governanca/sondas_governanca.py precos|autenticacao|budget|rate|isolamento|fallback-budget|fallback-rate|custo-cadeia|concorrencia-budget|concorrencia-rate|reserva-sequencial|latencia`. Relatório: [docs/governanca/relatorio-governanca.md](docs/governanca/relatorio-governanca.md).

### 9. Testar a execução síncrona de F1 e F4 (Passo 13)

Borda, app, gateway e provider-fake reais (sem mocks para os requisitos de tempo), mais o contrato de saída e o prazo da app com o código real em processo. Roda em sequência (altera o modo do provider) e leva cerca de 2 min.

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e HELPDESK_BASE_URL=http://host.docker.internal:8000 -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
  -e GATEWAY_URL=http://host.docker.internal:4000 python:3.12-slim \
  sh -c "pip install -q -r tests/execution/requirements.txt && python -m pytest tests/execution -v -p no:cacheprovider"
```

Resultado esperado da pasta inteira: `162 passed, 1 skipped` (~11,5 min, Passo 16). Os 57 testes do Passo 13 cobrem: F1 ≤ 3 s pela borda nas 9 entradas da caracterização, primário travado ≤ 15 s, mini nunca chamado na F4, recusas de governança sem chamar o provider, 25 casos de saída do modelo fora do contrato, prazo de 14 s com o gateway mudo.

Experimentos com evidência em JSON (`docs/execucao/evidencias/`), um por vez:

```bash
# baseline | normal-f1 | normal-f4 | invalidas | error500 | timeout | slow | error429 |
# larges-500 | providers-500 | providers-timeout | concorrencia
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim \
  sh -c "pip install -q httpx && python docs/execucao/sondas_execucao.py timeout"

# prazo global da app: congelar o gateway, medir e descongelar
docker compose pause gateway && <mesmo docker run> python docs/execucao/sondas_execucao.py deadline; docker compose unpause gateway

# event loop: def x async def bloqueante x async def não bloqueante (FastAPI mínimo, sem o helpdesk)
docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim \
  sh -c "pip install -q fastapi==0.115.6 uvicorn==0.34.0 httpx && python docs/execucao/exemplo_event_loop.py 10"
```

Modos de falha e consulta manual: `curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "model": "gpt-fake-large", "mode": "timeout"}'`, depois `curl -s "localhost:8090/admin/calls?last=10"` e, sempre no fim, `curl -s -X POST localhost:8090/admin/reset`. Relatório: [docs/execucao/relatorio-execucao.md](docs/execucao/relatorio-execucao.md).

### 10. Testar o streaming da F2 (Passo 14)

Os testes de streaming ficam em `tests/execution/test_streaming_*.py` (contrato SSE, latência, falhas e governança pela borda e pelo gateway real; serialização, EOF sem conclusão e silêncio no meio do texto em processo). Rodam junto com a suíte do Passo 13 (comando da seção 9, ~7 min no total) ou sozinhos:

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e HELPDESK_BASE_URL=http://host.docker.internal:8000 -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
  -e GATEWAY_URL=http://host.docker.internal:4000 python:3.12-slim \
  sh -c "pip install -q -r tests/execution/requirements.txt && python -m pytest tests/execution -v -p no:cacheprovider -k streaming"
```

Resultado esperado: todos os testes `streaming` passando. Demonstração e medição (o Passo 14 não precisa de Python no host):

```bash
# 1. provider em modo normal
curl -s -X POST http://localhost:8090/admin/reset

# 2. o texto chegando aos poucos pela borda (-N: sem buffer de saída no próprio curl)
curl -N -sS -i -X POST http://localhost:8000/tickets/reply-suggestion \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'

# 3. medição numérica: headers, 1º trecho útil, intervalos, evento terminal, total, proporção
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  python:3.12-slim sh -c "pip install -q httpx && python docs/streaming/medir_sse.py"

# 4. falha no meio da geração: parte do texto, depois event: error e fim do fluxo
curl -s -X POST http://localhost:8090/admin/failures -H "Content-Type: application/json" \
  -d '{"provider": "anthropic", "model": "claude-fake-large", "mode": "midstream_error"}'
curl -N -sS -X POST http://localhost:8000/tickets/reply-suggestion \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'

# 5. chamadas físicas (stream: true; no midstream, status 500 e output_tokens null) e restauração
curl -s "http://localhost:8090/admin/calls?last=5"
curl -s -X POST http://localhost:8090/admin/reset
```

Experimentos com evidência em JSON (`docs/streaming/evidencias/`), um por vez, dentro da rede do compose para medir cada fronteira (provider, gateway, adapter, app e borda):

```bash
# baseline | provider | gateway | normal | fronteiras | integridade | fallback-500 | timeout | slow |
# midstream | larges-500 | tudo-500 | tudo-timeout | equivalente-midstream | custo | desconexao |
# concorrencia | consumidor-lento
docker run --rm --network desafio-arquitetura-era-ia-1_default --env-file .env -v "${PWD}:/w" -w /w \
  python:3.12-slim sh -c "pip install -q httpx openai==3.19.0 && python docs/streaming/sondas_streaming.py normal"
```

Relatório: [docs/streaming/relatorio-streaming.md](docs/streaming/relatorio-streaming.md).

### 11. Testar o relatório assíncrono da F3 (Passo 15)

Os testes da F3 ficam em `tests/execution/`: `test_job_lifecycle.py` e `test_report_processing.py` (máquina de estados, prazos, capacidade, lotes, agregação e contrato HTTP com o código real em processo, sem Docker), `test_async_report.py`, `test_report_failures.py` e `test_report_latency.py` (pela borda, com gateway e provider reais) e `test_report_governance.py` (app em processo contra o gateway real, com chaves efêmeras). Rodam junto com a suíte da seção 9 ou sozinhos:

```bash
docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
  -e HELPDESK_BASE_URL=http://host.docker.internal:8000 -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
  -e GATEWAY_URL=http://host.docker.internal:4000 python:3.12-slim \
  sh -c "pip install -q -r tests/execution/requirements.txt && python -m pytest tests/execution -v -p no:cacheprovider -k 'job or report'"
```

Resultado registrado (`docs/assincrono/evidencias/40-todas-as-suites.txt`): `tests/execution` inteira com `162 passed, 1 skipped` em ~11,5 min (91 dos Passos 13 e 14 + 71 da F3); caracterização 32, resiliência 33, fallback 42 e governança 33, todas passando com a F3 assíncrona. O relatório do mês inteiro (~5,6 min, ~US$ 0,85 do orçamento do `helpdesk-app`) é o `skipped`: só roda quando pedido: acrescente `-e RUN_MONTHLY_REPORT=1`. Demonstração passo a passo, sem Python no host (no Windows, use Git Bash ou `curl.exe`):

```bash
# 1. providers em modo normal
curl -s -X POST http://localhost:8090/admin/reset

# 2. pedir o relatório do mês: 202 imediato, com Location e Retry-After
curl -sS -i -X POST http://localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}' -w '\nTempo de aceite: %{time_total}s\n'

# 3. consultar o status no endereço do Location, a cada Retry-After (5 s), SEM seguir redirecionamento
curl -sS -i http://localhost:8000/reports/topics/status/<id>
#   200 {"state":"running","progress":"1800/5000"}  ...  depois  303 + location: /reports/topics/<id>

# 4. recuperar o resultado (pode repetir: não chama o modelo de novo)
curl -sS -i http://localhost:8000/reports/topics/<id>     # 200 {"start":...,"total_tickets":5000,"topics":[...]}

# 5. as 34 chamadas da tarefa topics
curl -s "http://localhost:8090/admin/calls?last=40"

# 6. falha em até 60 s: os dois providers INTEIROS em error_500 (sem "model")
curl -s -X POST http://localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "mode": "error_500"}'
curl -s -X POST http://localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "anthropic", "mode": "error_500"}'
curl -sS -i -X POST http://localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}'
curl -sS -i http://localhost:8000/reports/topics/status/<id>
#   200 {"state":"failed","progress":"0/5000","reason":"Não foi possível concluir o relatório. O modelo está indisponível.","code":"model_unavailable"}

# 7. restaurar os providers
curl -s -X POST http://localhost:8090/admin/reset
```

Instrumento de validação (ciclo completo com relógio monotônico, sem seguir o `303` sozinho, critérios conferidos e evidência em JSON; restaura os providers no fim):

```bash
# mensal: 202 em <= 1 s, done, 5.000 tickets, 34 chamadas topics 200, 2ª leitura sem chamadas
# falha-60s: dois providers em error_500, failed com motivo em <= 60 s, nenhum 504
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim \
  sh -c "pip install -q httpx && python docs/assincrono/validar_relatorio.py falha-60s"
```

Experimentos com evidência em JSON (`docs/assincrono/evidencias/`), um por vez e nunca junto com as suítes (o provider é estado global):

```bash
# baseline | aceite | status | resultado | fallback-500 | timeout-primario | slow-primario |
# tudo-timeout | larges-500 | falha-intermediaria | invalidas | concorrencia | capacidade
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
  -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim \
  sh -c "pip install -q httpx && python docs/assincrono/sondas_assincrono.py falha-intermediaria"
```

Relatório: [docs/assincrono/relatorio-assincrono.md](docs/assincrono/relatorio-assincrono.md).

### 12. Homologação completa (Passo 16)

Três instrumentos refazem, pela borda, tudo o que os critérios de aceite pedem. Rode um de cada vez, com o ambiente da seção 1 no ar e sem outro tráfego (o provider é estado global). Resultados e matriz de rastreabilidade em [docs/final-validation.md](docs/final-validation.md).

```bash
# todas as suítes em sequência, cada uma num container python:3.12-slim (~25 min; o mês só com RUN_MONTHLY_REPORT=1)
bash docs/homologacao/rodar_suites.sh suites.txt

# cenários de aceite pela borda, com o /admin/calls: normal | f1-timeout | f4-timeout | fallback-tecnico |
# larges-500 | providers-500 | f2-midstream | todos (JSON em docs/homologacao/evidencias/)
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000   -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim   sh -c "pip install -q httpx && python docs/homologacao/homologar.py todos"

# F3: relatório do mês (~6 min) e falha com os dois providers fora (seção 11)
docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000   -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 python:3.12-slim   sh -c "pip install -q httpx && python docs/assincrono/validar_relatorio.py mensal && python docs/assincrono/validar_relatorio.py falha-60s"

# o Roteiro de governança deste README, executado sem nenhuma adaptação (bash + curl)
python docs/homologacao/executar_roteiro_readme.py "Roteiro de governança" --ate "Outras verificações"
```

No Linux, acrescente `--add-host=host.docker.internal:host-gateway` aos `docker run` (o `rodar_suites.sh` já faz isso).

## Métrica

A régua vem do enunciado; a ferramenta está em `metrics/` e a decisão, com as exceções declaradas, em [ADR 0001](docs/adr/0001-metrics-and-architectural-stability.md). As três medições usam o mesmo script da `main` e a mesma régua; os CSVs da `v1-coupled` e da `v2-decoupled` foram reproduzidos byte a byte no Passo 16 ([evidência](docs/homologacao/evidencias/06-metricas-reproducao.txt)).

Reproduzir as três (Python 3.12 no host, ou o mesmo comando dentro de `docker run --rm -v "${PWD}/..:/f" -w /f/<pasta-do-repo> python:3.12-slim sh -c "pip install -q -r metrics/requirements.txt && ..."`):

```bash
pip install -r metrics/requirements.txt
git worktree add --detach ../helpdesk-v1 v1-coupled
git worktree add --detach ../helpdesk-v2 v2-decoupled
python metrics/measure.py --source ../helpdesk-v1/app/helpdesk --name v1-coupled --output-dir /tmp/m
python metrics/measure.py --source ../helpdesk-v2/app/helpdesk --name v2-decoupled --output-dir /tmp/m
python metrics/measure.py --source app/helpdesk --name main --output-dir /tmp/m
diff metrics/results/v1-coupled.csv /tmp/m/v1-coupled.csv && diff metrics/results/v2-decoupled.csv /tmp/m/v2-decoupled.csv && diff metrics/results/main.csv /tmp/m/main.csv
``` Fundamentos, exercícios e glossário em [docs/metricas/fundamentacao.md](docs/metricas/fundamentacao.md); análise da v1 em [docs/metricas/relatorio-v1-coupled.md](docs/metricas/relatorio-v1-coupled.md); da v2 em [docs/v2/relatorio-v2.md](docs/v2/relatorio-v2.md), seção 15.

| Item | Definição |
|---|---|
| Componente | cada `.py` de `app/helpdesk/` (recursivo), exceto `__init__.py`; nome com pontos (`adapters.gateway`) |
| Dependência | import absoluto ou relativo que resolve para **outro** componente; externos, biblioteca padrão, duplicatas, transitivas e autorreferências não contam |
| Ca | componentes distintos que importam o componente |
| Ce | componentes distintos que o componente importa |
| I | Ce / (Ca + Ce); 0 se ambos forem 0 |
| A | classes que herdam de `typing.Protocol` ou `abc.ABC` / total de classes; 0 sem classes |
| D | \|A + I − 1\| |
| Zona de dor | A < 0,5 e I < 0,5 e D ≥ 0,5 |

**Análise estática:** cada arquivo vira uma AST (`ast.parse`); os nós `Import`/`ImportFrom` são resolvidos contra o inventário de componentes (inclusive relativos, aliases e símbolos reexportados por `__init__.py`), e os `ClassDef` têm as bases checadas pela origem do nome. Cálculo com frações exatas; só o resultado é arredondado (2 casas, meio para cima).

**Main Sequence:** a reta A + I = 1. Perto dela, o componente equilibra quanto é usado (estabilidade) com quanto é extensível (abstração). Longe, abaixo e à esquerda, fica a zona de dor: concreto e difícil de mudar.

### Baseline da v1 (`v1-coupled`, commit `8028305`)

| Componente | Ca | Ce | I | A | D | Zona de dor |
|---|---|---|---|---|---|---|
| classification | 1 | 3 | 0.75 | 0.00 | 0.25 | |
| config | 6 | 0 | 0.00 | 0.00 | 1.00 | **sim** |
| extraction | 1 | 3 | 0.75 | 0.00 | 0.25 | |
| llm | 4 | 1 | 0.20 | 0.00 | 0.80 | **sim** |
| main | 0 | 5 | 1.00 | 0.00 | 0.00 | |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 | |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 | **sim** |
| suggestion | 1 | 3 | 0.75 | 0.00 | 0.25 | |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 | no limite (I = 0,5) |

![Main Sequence da v1-coupled](metrics/results/v1-coupled.png)

**Leitura:** a v1 tem zero abstrações. As dependências apontam para o que é mais estável (o SDP é respeitado em todas as 20 arestas), mas o que é estável é concreto e tecnológico: `llm` (SDKs e um método por provider) e `config` (nomes de modelos físicos). É a expressão estrutural das Dores 3 e 4 do diagnóstico.

**Exigiam investigação (Passo 05):** `llm` e `config` (problemas reais); `tickets` (no limite); as features (métrica boa, mas escolhiam o provider pelo nome da função, um acoplamento semântico que a régua não vê).

**Limitações:** a régua não conta SDKs e frameworks, acoplamento semântico, configuração de runtime, contratos HTTP, coesão nem frequência de mudança; módulos isolados e DTOs geram falsos positivos. Nenhuma mudança é feita só para baixar D (Goodhart).

Medição intermediária do piloto (só a F1 migrada): [`docs/piloto/metricas/pilot-after.csv`](docs/piloto/metricas/pilot-after.csv), 22 arestas, `llm` ainda na zona de dor (3/1/0,25/0/0,75).

### V2 desacoplada (`v2-decoupled`)

Medida com o mesmo comando sobre o código do Passo 09 e reproduzida com CSV idêntico ([`metrics/results/v2-decoupled.csv`](metrics/results/v2-decoupled.csv)).

| Componente | Ca | Ce | I | A | D | Zona de dor | Mudança desde a v1 |
|---|---|---|---|---|---|---|---|
| adapters.gateway | 1 | 2 | 0.67 | 0.00 | 0.33 | | novo: o único componente que fala com o gateway (SDK `openai`); só `main` o importa |
| classification | 1 | 2 | 0.67 | 0.00 | 0.33 | | troca `llm` e `config` por `ports` |
| config | 3 | 0 | 0.00 | 0.00 | 1.00 | **sim** | Ca 6 → 3; perdeu chaves, URLs e modelos físicos |
| extraction | 1 | 2 | 0.67 | 0.00 | 0.33 | | idem F1 |
| main | 0 | 6 | 1.00 | 0.00 | 0.00 | | ganha `adapters.gateway` (Composition Root) |
| ports | 5 | 0 | 0.00 | 1.00 | 0.00 | | novo: o contrato, sobre a Main Sequence |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 | | troca `llm` por `ports` |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 | **sim** | inalterado |
| suggestion | 1 | 2 | 0.67 | 0.00 | 0.33 | | idem F1 |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 | no limite | inalterado |

![Main Sequence da v2-decoupled](metrics/results/v2-decoupled.png)

**Comparação.** 20 → 19 arestas. `llm` (D 0,80, zona de dor) deixou de existir; o componente mais usado passou a ser uma abstração (`ports`, A=1, Ca=5, D=0). Zona de dor: {`config`, `llm`, `schemas`} → {`config`, `schemas`}. O resultado é idêntico à projeção do plano (seção 14.2).

**Interpretação.** As features **pioraram** em D (0,25 → 0,33) porque perderam dependências e foram para o centro do gráfico; isso era esperado e foi aceito, sem dependência acrescentada para "corrigir" o número. O componente concreto que fala com o gateway, `adapters.gateway`, ficou fora da zona de dor com dois imports que têm função (`config` para endereço e chave, `ports` para a checagem de tipo).

**Exceções na v2.** `schemas` e `config` ficaram como candidatas; a decisão foi tomada sobre a arquitetura final (seção seguinte).

### Main (arquitetura final)

Medida no Passo 16 sobre o `app/helpdesk` final ([`metrics/results/main.csv`](metrics/results/main.csv)); duas execuções idênticas.

| Componente | Ca | Ce | I | A | D | Zona de dor | Mudança desde a v2 |
|---|---|---|---|---|---|---|---|
| adapters.gateway | 1 | 2 | 0.67 | 0.00 | 0.33 | | igual: **o único componente concreto que chama o gateway** (SDK `openai` apontado para o LiteLLM); só `main` o importa |
| classification | 1 | 2 | 0.67 | 0.00 | 0.33 | | igual |
| config | 4 | 0 | 0.00 | 0.00 | 1.00 | sim, **exceção declarada** | Ca 3 → 4 (`main` lê os limites dos jobs) |
| extraction | 1 | 2 | 0.67 | 0.00 | 0.33 | | igual |
| jobs | 1 | 0 | 0.00 | 0.00 | 1.00 | sim, **exceção declarada** | novo (F3 assíncrona): estados, armazenamento em memória e executor |
| main | 0 | 10 | 1.00 | 0.00 | 0.00 | | +4 arestas: `config`, `jobs`, `ports`, `sse` |
| ports | 7 | 0 | 0.00 | 0.67 | 0.33 | | ganhou `StreamingLanguageModel` (F2); A 1,00 → 0,67 porque o contrato também tem a exceção concreta `LanguageModelError` |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 | | igual |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 | sim, **exceção declarada** | +2 DTOs do contrato assíncrono |
| sse | 1 | 1 | 0.50 | 0.00 | 0.50 | não (I não é < 0,5) | novo (F2): formato dos eventos `data`/`end`/`error` |
| suggestion | 1 | 2 | 0.67 | 0.00 | 0.33 | | passa a depender de `StreamingLanguageModel` |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 | não | igual |

![Main Sequence da main](metrics/results/main.png)

**Leitura dos três gráficos.** Na v1, o canto da zona de dor tinha o problema real: `llm` (SDKs e um método por provider, D 0,80) e `config` (modelos físicos e chaves), dos quais as quatro features dependiam. Na v2, `llm` sumiu e o componente mais usado passou a ser uma abstração (`ports`, A 1, sobre a Main Sequence), enquanto o concreto que fala com o gateway ficou na direita, instável e substituível (`adapters.gateway`, I 0,67). As features foram para o centro (D 0,25 → 0,33) por terem menos dependências, piora aceita sem import artificial. Na `main`, a forma não mudou: entraram `sse` e `jobs` por decisão de execução (ADR 0011), e `main`, ponto de composição, ficou mais instável (Ce 10), como deve. A zona de dor na `main` contém só três componentes **estáveis por natureza**, declarados no ADR 0001 com justificativa: `schemas` (contrato HTTP fixado pelo enunciado), `config` (valores nomeados, sem nada volátil; dissolvê-lo só moveria o D 1,00 para `tickets`) e `jobs` (folha sem dependência interna e com um único dependente, a composição; a exceção mais discutível, com gatilho de revisão: ganha uma porta no dia em que houver persistência durável). O componente que chama o gateway e as features não são exceção e estão fora da zona.

**O que a métrica não mostra.** Latência percebida (F2), acoplamento temporal (F3), resiliência, custo e a dependência operacional do gateway em execução: tudo isso mudou da v2 para a `main` sem mexer no gráfico, e foi homologado pela borda e pelo `/admin/calls`.

## Tabela de capacidades

A aplicação pede **capacidades lógicas**; o gateway decide qual modelo físico atende ([ADR 0004](docs/adr/0004-logical-capabilities.md)) e em que ordem recuperar ([ADR 0006](docs/adr/0006-fallback-policy.md)). Os destinos de fallback são grupos internos do gateway (`<capacidade>-equivalent`, `<capacidade>-degraded`) que a app nunca pede.

| Capacidade lógica | Feature | Modelo primário | Fallback técnico | Política de modelo inferior | Máximo de tentativas por destino (primário / técnico / inferior) | Timeout por tentativa | Deadline da app |
|---|---|---|---|---|---|---|---|
| `ticket-classification` | F1 classificação | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | aceita: `openai/gpt-fake-mini` | 2 / 1 / 1 (total 4) | 3 / 3 / 2 s | 14 s |
| `reply-suggestion` | F2 sugestão (streaming) | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | aceita: `anthropic/claude-fake-mini` | 2 / 1 / 1 (total 4), só antes do 1º trecho | silêncio 4 / 4 / 2 s (`stream_timeout`) | silêncio 15 s, 1º trecho 15 s, total 60 s |
| `topics-report` | F3 relatório (assíncrono) | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | rejeita (falha explícita) | 2 / 1 / — (total 3), por lote | 12 / 12 s | 25 s por lote; no job: 40 s sem progresso e lotes × 25 s + 30 s ao todo |
| `order-extraction` | F4 extração | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | rejeita (falha explícita) | 2 / 1 / — (total 3) | 3 / 3 s | 14 s |

Observado no `/admin/calls` no Passo 16 ([evidência](docs/homologacao/evidencias/13-fallback-tecnico.json)): primário em `500` → 2 chamadas no primário + 1 no equivalente, nas quatro capacidades; primário em `timeout` → 1 + 1. O SDK da app tem `max_retries=0` e a app não repete nada, então não há multiplicação de tentativas. No primário, as 2 tentativas valem para `500`/`503`; `429`, timeout e `4xx` têm 1 tentativa e migram direto. `max_tokens` 2000 em todos os destinos Anthropic e nos de F2/F3. Na F2 (fluxo) o timeout por tentativa é de **silêncio** (sem bytes), não de duração: uma geração saudável de ~16 s nunca é cortada; os destinos da F2 mantêm `timeout: 20` só para chamadas sem streaming, que a app não faz mais.

## Política de resiliência

| Item | Política ([ADR 0005](docs/adr/0005-resilience-policy.md), revisada pelo [ADR 0006](docs/adr/0006-fallback-policy.md)) |
|---|---|
| Onde fica | gateway (`gateway/config.yaml`): timeout por tentativa, retry, backoff e cadeia de fallback. App: deadline global da operação (`config.py`), tradução do erro e log do destino que atendeu. SDK da app com `max_retries=0` |
| Ordem | primário `large` → `large` equivalente de outro provider → `mini` só na F1/F2 → erro explícito. Finita (`max_fallbacks: 2`), sem ciclo |
| Repete no mesmo destino | só `500`/`503` no primário, 1 vez |
| Migra sem repetir | `429` do provider, timeout, falha de conexão; nos destinos de fallback, qualquer erro (1 tentativa) |
| Não repete | `400`, `401`, `403`, `404`, contexto excedido, política de conteúdo (o LiteLLM ainda percorre a cadeia em `400` na F1/F4, cada destino uma vez) |
| Backoff | LiteLLM: 0,5 s × 2ⁿ + jitter de 0 a 0,75 s, mais uma pausa depois da última tentativa; só no primário |
| Deadline | uma chamada HTTP da app ao gateway: trocar de destino não reinicia o prazo (14 s F1/F4, 25 s F3 por lote). F2 (fluxo, Passo 14): 15 s de silêncio, 15 s até o 1º trecho e 60 s de total. F3 (job, Passo 15): 40 s sem lote concluído, lotes × 25 s + 30 s ao todo, 30 min para começar |
| Job (F3) | o executor não repete nada; o 1º lote que esgota a cadeia encerra o job em `failed`; lotes feitos não são refeitos, os seguintes não começam, nada parcial é publicado |
| Fluxo (F2) | retry e fallback só antes do 1º trecho; depois dele, `event: error` e fim do fluxo, sem nova geração |
| Esgotou | `503` (`model_timeout`, `model_rate_limited`, `model_unavailable`) ou `502` (`model_rejected`), corpo `{"detail", "code"}` |

Resultados do Passo 11: `500` no primário vira `200` pelo equivalente (F1 2,8 s, F4 3,6 s, F2 18,1 s, F3 12,4 s); F1 com o primário travado responde em 4,1 s; nenhum `504` da borda. A F3 do mês deixou de passar da borda no Passo 15: o pedido é aceito em ~5 ms e o trabalho segue em background. A limitação da F2 travada (`503` aos 25 s com cadeia órfã) foi resolvida no Passo 14: em fluxo, o primário travado é cortado por 4 s de silêncio e o equivalente entrega o 1º trecho aos 4,8 s. Detalhes em [docs/fallback/relatorio-fallback.md](docs/fallback/relatorio-fallback.md) e, para o Passo 10, [docs/resiliencia/relatorio-resiliencia.md](docs/resiliencia/relatorio-resiliencia.md).

## Tabela de fallback

Comportamento quando os **dois modelos `large`** estão indisponíveis (`error_500` por modelo; os `mini` continuam no ar). Medido pela borda no Passo 16 ([`14-larges-500.json`](docs/homologacao/evidencias/14-larges-500.json)); a decisão de cada linha e a evidência da comparação large × mini estão no [ADR 0006](docs/adr/0006-fallback-policy.md).

| Feature | Ambos os modelos large indisponíveis | Mini permitido? | Resposta final | Status ou evento | Justificativa |
|---|---|---|---|---|---|
| F1 | 2 × `gpt-fake-large` 500, 1 × `claude-fake-large` 500, `gpt-fake-mini` 200 | sim (`gpt-fake-mini`) | classificação completa pelo mini, mesmo contrato | `200` em 2,95 s | o cliente espera a confirmação na tela; o mini classificou igual ao large em 1.000/1.000 tickets |
| F2 | 2 × `claude-fake-large` 500, 1 × `gpt-fake-large` 500, `claude-fake-mini` 200 | sim (`claude-fake-mini`) | sugestão mais curta (~44% do texto), também em streaming | `200` SSE + `event: end`; 1º trecho em 2,6 s, fim em 4,5 s. A falha antes do 1º trecho é recuperável; uma falha **depois** do 1º trecho nunca troca de modelo: `event: error` | o atendente lê e edita antes de enviar; uma sugestão curta é melhor que nenhuma |
| F3 | 2 × `claude-fake-large` 500, 1 × `gpt-fake-large` 500, nenhuma ao mini | não | nenhum relatório (nada parcial é publicado); o `GET` do resultado responde `409` | `POST` `202` (aceite) → status `200 {"state":"failed","code":"model_unavailable","reason":...}` em 2,0 s | agregado para decisão, ninguém esperando: vale pedir de novo; um relatório meio large, meio mini erraria em silêncio |
| F4 | 2 × `gpt-fake-large` 500, 1 × `claude-fake-large` 500, nenhuma ao mini | não | falha explícita, sem campos nulos artificiais | `503 {"code":"model_unavailable"}` em 1,9 s | automação de troca sem revisão humana; o mini errou o pedido em 150/1.000 tickets (pegou a nota fiscal) e omitiu o produto em 192/1.000 |

Com os dois providers inteiros fora, F1, F2 e F4 respondem `503` em cerca de 2 s (4 chamadas na F1/F2, 3 na F4); a F3 aceita o pedido (`202`) e o job aparece `failed` em 2,5 s (3 chamadas, só o 1º lote). Na F3 o comportamento não é mais descrito pelo status do `POST`, que é sempre `202` para uma entrada válida, e sim pelo **estado terminal** do job:

| F3 (assíncrona) | Retry | Fallback | Estado terminal | Comportamento |
|---|---|---|---|---|
| Falha transitória de um lote (`500`/`503` passageiro) | primário 1× no gateway | se persistir, equivalente | `done` | o lote é somado uma vez; o progresso só avança quando ele volta |
| Primário travado ou lento | não (timeout não repete) | equivalente aos 12 s | `done` | 22,0 s para 1 dia |
| Primário em `500` | 1× | equivalente | `done`, igual ao normal | 3 chamadas por lote |
| Dois providers fora | 1× no primário | equivalente, sem mini | `failed` `model_unavailable` | 2,5 s; lotes seguintes não começam |
| Orçamento esgotado | não | não | `failed` `model_budget_exceeded` | recusa no gateway, sem chamada ao provider |
| RPM da chave | não | não | `failed` `model_throttled` | idem; o lote recusado não chega ao provider |
| Falha inesperada (saída inválida, defeito, encerramento, sem progresso) | não | não | `failed` (`model_invalid_output`, `report_error`, `job_interrupted`, `job_stalled`) | nada publicado; motivo sem detalhe interno |

**F2 em streaming: o momento da falha decide** ([ADR 0006, revisão do Passo 14](docs/adr/0006-fallback-policy.md)):

| Momento da falha | Retry / fallback | Resposta ao atendente | Medido pela borda |
|---|---|---|---|
| Antes do 1º trecho (primário `500`, `429`, travado, lento) | sim, no gateway, como na tabela acima; o destino alternativo também faz streaming | `200`, texto do destino que respondeu, `event: end` | `500`: 1º trecho 2,6–3,8 s; travado: 4,8 s; texto idêntico ao do primário |
| Antes do 1º trecho, cadeia inteira fora | esgotou | `503` JSON (`model_unavailable` em ~2,2 s; `model_timeout` em 10,1 s), nunca um `200` vazio | 4 / 3 chamadas, sem cadeia órfã |
| Depois do 1º trecho (`midstream_error`) | **não**: nem retry nem fallback, nem na app nem no gateway | o texto parcial + `event: error`, sem `end`; o status já enviado (`200`) não muda | 151 trechos, erro aos 4,6 s, 1 chamada |

## Fluxos

Os quatro fluxos seguem o mesmo caminho: `edge` → `main` → feature → contrato (`ports`) → `adapters.gateway` → `gateway` → provider, com rotas `def`. F1 e F4 respondem só no fim, com o contrato HTTP da v1. A F2 entrega em streaming SSE desde o Passo 14 e a F3 é assíncrona desde o Passo 15 (o relatório roda num thread pool da app, fora da requisição): mesmas rotas e mesmas entradas, formato de entrega alterado de propósito (seções seguintes).

| Fluxo | Rota | Capacidade | Chamadas ao modelo | Tempo típico |
|---|---|---|---|---|
| F1 classificação | `POST /tickets/classification` | `ticket-classification` | 1; JSON validado (502 se não for objeto JSON ou se a categoria ou a prioridade não existir) | ~1,1 s |
| F2 sugestão | `POST /tickets/reply-suggestion` | `reply-suggestion` | 1, em streaming; cada trecho repassado assim que chega | 1º trecho ~0,82 s; completo ~16,1 s |
| F3 relatório | `POST /reports/topics` → `202`; `GET /reports/topics/status/{id}`; `GET /reports/topics/{id}` | `topics-report` | 1 por lote de 150 tickets do período, em série, em background; temas somados e ordenados | aceite ~5 ms; ~10 s por dia de processamento; o mês 335,6 s |
| F4 extração | `POST /tickets/extraction` | `order-extraction` | 1; JSON validado (502 se faltar um dos dois campos, se o número não for `#` + 6 dígitos ou se o produto não for texto) | ~1,1–1,2 s |

```bash
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
# {"ticket_id":"TK-00042","category":"delivery","priority":"high"}

curl -N -s -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
# data: {"chunk": "Olá!"}
# data: {"chunk": " Sin"}  ... (606 eventos, ~40 por segundo)
# event: end
# data: {"ticket_id": "TK-00042"}

curl -s -i -X POST localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-01"}'
# HTTP/1.1 202 Accepted / location: /reports/topics/status/<id> / retry-after: 5
curl -s -i localhost:8000/reports/topics/status/<id>     # 200 running ... depois 303 + location
curl -s localhost:8000/reports/topics/<id>
# {"start":"2026-08-01","end":"2026-08-01","total_tickets":137,"topics":[...]}

curl -s -X POST localhost:8000/tickets/extraction -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00200", "text": "Pedido #481516, o fone de ouvido bluetooth veio com chiado"}'
# {"ticket_id":"TK-00200","order_number":"#481516","product":"fone de ouvido bluetooth"}
```

No Windows, o PowerShell corrompe os acentos do corpo: use Git Bash, `--data-binary @arquivo.json` ou a sonda (`docs/v2/sondas_v2.py features`). Os diagramas de sequência dos fluxos finais (síncrono, streaming e assíncrono) estão no [relatório de homologação](docs/final-validation.md#4-arquitetura-final); os da v2, ainda todos síncronos, em [docs/v2/relatorio-v2.md](docs/v2/relatorio-v2.md), seção 22.

### Fluxos síncronos: F1 e F4 (Passo 13, [ADR 0011](docs/adr/0011-execution-modes.md))

F1 e F4 são **Request-Response síncronos por decisão**: alguém (o cliente na tela, ou a automação de troca) espera o resultado agora, ele cabe com folga no orçamento de latência e não serve pela metade. Internamente as rotas são `def` (rodam no thread pool de 40 threads do FastAPI) com o cliente HTTP síncrono; isso não muda o contrato. A F2 virou streaming no Passo 14 e a F3 assíncrona no Passo 15 (seções seguintes).

**F1: classificação**

```bash
curl -s -X POST http://localhost:8000/tickets/classification \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}' \
  -w '\nHTTP: %{http_code}\nTTFB: %{time_starttransfer}s\nTempo total: %{time_total}s\n'
# {"ticket_id":"TK-00042","category":"delivery","priority":"high"}
# HTTP: 200 / TTFB: 1.09s / Tempo total: 1.09s
```

**F4: extração**

```bash
curl -s -X POST http://localhost:8000/tickets/extraction \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Quero devolver o teclado do pedido #481516."}' \
  -w '\nHTTP: %{http_code}\nTTFB: %{time_starttransfer}s\nTempo total: %{time_total}s\n'
# {"ticket_id":"TK-00042","order_number":"#481516","product":null}
# ("teclado" sozinho não é um produto do simulador, que conhece "teclado mecânico": null legítimo)
```

| Feature | Entrada | Saída | Validações | Requisito de latência | Medido pela borda |
|---|---|---|---|---|---|
| F1 | `{"ticket_id": str≥1, "text": str≥1}` | `{"ticket_id", "category", "priority"}` | objeto JSON; `category` ∈ delivery, payment, exchange_return, product_defect, other; `priority` ∈ low, medium, high; `ticket_id` sempre o da requisição | **3 s** normal; **15 s** travado | 1,06–1,16 s; 4,10 s com primário travado |
| F4 | idem | `{"ticket_id", "order_number", "product"}` | objeto JSON; as duas chaves presentes; número `#[0-9]{6}` ou `null`; produto texto ou `null` | **15 s** travado (sem meta normal no enunciado) | 1,06–1,24 s; 4,25 s com primário travado |

| Situação | F1 | F4 |
|---|---|---|
| Entrada inválida | `422`, nenhuma chamada ao modelo | `422`, nenhuma chamada |
| Primário `500`, `429`, lento ou travado | `200` pelo `claude-fake-large` (1,1–4,1 s) | `200` pelo `claude-fake-large` (1,25–4,25 s) |
| Dois `large` fora | `200` pelo `gpt-fake-mini` (2,5 s) | `503 model_unavailable`, mini nunca chamado |
| Tudo fora ou travado | `503` em 2,2–8,1 s | `503` em 2,2–6,1 s |
| Gateway travado | `503 model_timeout` aos 14 s (prazo da app) | idem |
| Orçamento ou RPM esgotado | `503 model_budget_exceeded` / `model_throttled`, sem chamar o provider | idem |
| Saída do modelo fora do contrato | `502 {"detail"}` | `502 {"detail"}`; nunca um `null` fictício |

Limites de execução: timeout por tentativa 3 s (mini 2 s), no máximo 4 chamadas (F1) ou 3 (F4) por requisição, prazo global de 14 s na app, borda de 30 s. Nenhum cenário produziu `504` da borda. Limitações remanescentes: sem validação semântica (um `#123456` bem formado pode ser o pedido errado), trabalho órfão quando a app desiste, margem de 1 s entre o prazo e os 15 s, e no máximo 40 esperas simultâneas por processo ([relatório](docs/execucao/relatorio-execucao.md), seção 30).

### Fluxo em streaming: F2 (Passo 14, [ADR 0011](docs/adr/0011-execution-modes.md))

O atendente está na tela e pode ler e editar a sugestão enquanto ela é escrita. Por isso a F2 entrega o texto em **Server-Sent Events** de ponta a ponta (provider → gateway → adapter → app → nginx → consumidor), repassando cada trecho assim que ele chega do modelo, sem acumular. A rota e a entrada não mudaram; o formato de entrega mudou de propósito. O resultado lógico é o mesmo: a concatenação dos trechos é a sugestão de antes, byte a byte.

```bash
curl -N -sS -i -X POST http://localhost:8000/tickets/reply-suggestion \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
```

```text
HTTP/1.1 200 OK
Content-Type: text/event-stream; charset=utf-8
Transfer-Encoding: chunked
cache-control: no-cache

data: {"chunk": "Olá!"}

data: {"chunk": " Sin"}

data: {"chunk": "to m"}

...

event: end
data: {"ticket_id": "TK-00042"}

```

| Elemento | Contrato |
|---|---|
| Entrada | `POST /tickets/reply-suggestion` com `{"ticket_id": str≥1, "text": str≥1}` (igual à v1); inválida → `422` JSON |
| `Content-Type` | `text/event-stream; charset=utf-8`; cabeçalhos `Cache-Control: no-cache` e `X-Accel-Buffering: no` (este é consumido pelo nginx) |
| Conteúdo | `data: {"chunk": "<texto>"}` + linha vazia, um por trecho, em ordem; espaços, quebras de linha e acentos ficam dentro do JSON |
| Conclusão | `event: end` + `data: {"ticket_id": "..."}`; só quando o gateway declarou o fim da geração (`finish_reason`) |
| Falha no meio | `event: error` + `data: {"ticket_id": "...", "message": "A geração foi interrompida"}`; o fluxo termina; nunca `end` depois |
| Falha antes do 1º trecho | não abre fluxo: `503`/`502` JSON `{"detail", "code"}` como as outras features (cadeia esgotada, travamento, orçamento, RPM, credencial) |
| Encerramento | exatamente um evento terminal (`end` ou `error`) e nada depois dele |

O `200` é enviado junto com o 1º trecho e não pode mais mudar: depois disso, só o evento terminal diz se a geração terminou. Consumidores: `curl -N`, `httpx.stream()` (ver `docs/streaming/medir_sse.py`) ou, num navegador, `fetch()` lendo `response.body.getReader()`; o `EventSource` nativo não serve porque só faz GET sem corpo, e a rota não foi transformada em GET por isso.

**Evidências de latência** (pela borda, `localhost:8000`, provider em modo normal, `docs/streaming/evidencias/10-normal.json`, 13 execuções: 10 × TK-00042 e 3 × TK-00100):

| Requisito | Limite | Observado | Aprovado |
|---|---|---|---|
| 1º trecho útil | ≤ 1,5 s | 0,815–0,844 s (mediana 0,818) | ✅ |
| Proporção 1º trecho ÷ total | < 50 % | 5,0–5,2 % (total 16,11–16,21 s) | ✅ |
| Entrega progressiva | obrigatória | 606 eventos espalhados por 15,3 s, intervalo de 23–26 ms, ~40 por segundo | ✅ |
| `Content-Type` | `text/event-stream` | `text/event-stream; charset=utf-8` | ✅ |
| Encerramento normal | `event: end` | 13/13 com `end` e `ticket_id` correto | ✅ |
| Falha intermediária | `event: error` | 151 trechos e `error` aos 4,64 s, sem `end` (3/3) | ✅ |
| Timeout da borda | nenhum `504` | nenhum em 13 cenários, inclusive tudo travado (`503` JSON aos 10,06 s) | ✅ |

| Métrica | Antes (síncrono, 6 execuções) | Depois (streaming, 13 execuções) | Variação |
|---|---|---|---|
| TTFB | 15,97–16,04 s | 0,815–0,844 s (cabeçalhos chegam com o 1º trecho) | −94,9 % |
| 1º conteúdo útil | 15,97–16,04 s (o texto inteiro) | 0,815–0,844 s | **−94,9 %** (mediana 16,00 → 0,818 s) |
| Tempo total | 15,97–16,04 s | 16,11–16,21 s | +0,8 % (o modelo não ficou mais rápido) |
| Tokens / chamadas | 19 → 606, 1 chamada | 19 → 606, 1 chamada (`stream: true`) | iguais |

Condições: Docker Desktop no Windows, um consumidor por vez, provider-fake determinístico (`claude-fake-large`: 0,8 s até o 1º token, 40 tokens/s). Medir: `docs/streaming/medir_sse.py` (relógio monotônico; conta só eventos `data` com texto). Limites: no gateway, 4 s de silêncio por tentativa (mini 2 s); na app, 15 s de silêncio, 15 s até o 1º trecho e 60 s de total; sem heartbeat (o maior silêncio legítimo, ~10 s, cabe nos 30 s da borda). Se o atendente fecha a conexão, a app fecha a conexão com o gateway e o gateway encerra a geração no provider (1,3 s em vez de 16 s). Limitações: fluxo interrompido (falha no meio ou desconexão) é subcontado no gateway (entrada + 1 token de saída); acima de ~40 fluxos simultâneos o 1º trecho passa de 1,5 s (45 simultâneos: máx. 1,84 s); texto parcial não é retomado (uma nova sugestão é uma nova requisição). Detalhes em [docs/streaming/relatorio-streaming.md](docs/streaming/relatorio-streaming.md).

### Fluxo assíncrono: F3 (Passo 15, [ADR 0011](docs/adr/0011-execution-modes.md) e [ADR 0012](docs/adr/0012-in-process-report-jobs.md))

Ninguém fica na tela esperando o relatório do mês: o painel pede, guarda o endereço e volta depois. Por isso a F3 é **Asynchronous Request-Reply**: o `POST` só valida, registra a tarefa e a entrega a um executor em background, e responde `202` em milissegundos. O processamento (34 lotes em série, ~5,6 min) acontece fora da requisição; o painel acompanha pelo status e busca o resultado quando ele existe. A rota e a entrada não mudaram; o relatório recuperado é o mesmo da v1.

```mermaid
sequenceDiagram
    autonumber
    participant P as Painel
    participant E as edge (nginx)
    participant A as app (rotas)
    participant J as JobStore + JobRunner
    participant R as report.topics (thread report-job)
    participant G as gateway
    P->>E: POST /reports/topics {start, end}
    E->>A: repassa
    A->>A: valida o período (422 se inválido)
    A->>J: admite (503 se não há vaga) e registra pending
    J-->>R: entrega ao thread pool (não espera)
    A-->>P: 202 + Location /reports/topics/status/{id} + Retry-After: 5
    R->>J: running, progress 0/5000
    loop 34 lotes, um depois do outro
        R->>G: complete(topics-report, lote de 150)
        G-->>R: temas do lote (retry e fallback dentro do gateway)
        R->>J: progress +150 (só depois do lote)
    end
    R->>J: done + resultado (mesma transição)
    P->>A: GET /reports/topics/status/{id} (a cada Retry-After)
    A-->>P: 200 running "1800/5000" ... 303 + Location /reports/topics/{id}
    P->>A: GET /reports/topics/{id}
    A-->>P: 200 relatório (lido da memória, sem chamar o modelo)
```

| Operação | Método e rota | Respostas |
|---|---|---|
| Solicitar | `POST /reports/topics` com `{"start": "AAAA-MM-DD", "end": "AAAA-MM-DD"}` | `202` + `Location: /reports/topics/status/{id}` + `Retry-After: 5` + corpo `{"job_id": "<uuid>", "state": "pending"}` · `422` período inválido (nenhuma tarefa criada) · `503 {"detail", "code": "report_capacity_exceeded"}` + `Retry-After: 30` quando já há 6 relatórios não terminais |
| Consultar (pendente) | `GET /reports/topics/status/{id}` | `200 {"state": "pending"}` + `Retry-After: 5` |
| Consultar (em execução) | idem | `200 {"state": "running", "progress": "1800/5000"}` + `Retry-After: 5` (`progress` = tickets de lotes concluídos / tickets do período; aparece quando o total é conhecido) |
| Consultar (falhou) | idem | `200 {"state": "failed", "progress": "0/5000", "reason": "Não foi possível concluir o relatório. <motivo>", "code": "model_unavailable"}`, sem `Retry-After` |
| Consultar (concluído) | idem | `303 See Other` + `Location: /reports/topics/{id}` |
| Recuperar | `GET /reports/topics/{id}` | `200` + `{"start", "end", "total_tickets", "topics": [{"topic", "count", "examples"}]}` · `409 {"detail", "code": "report_not_done", "state"}` + `Location` do status, se ainda não concluiu ou falhou |
| Id inexistente ou malformado | qualquer `GET` acima | `404 {"detail": "Relatório não encontrado", "code": "report_not_found"}` |

O `200` de uma consulta significa "a consulta funcionou", não "o relatório deu certo": o estado está no corpo. Um job **nunca fica indefinidamente em `running`**: cada lote tem 25 s de prazo, 40 s sem lote concluído viram `failed` (`job_stalled`) e o job inteiro tem teto de lotes × 25 s + 30 s. `code` possíveis em `failed`: `model_unavailable`, `model_timeout`, `model_rate_limited`, `model_budget_exceeded`, `model_throttled`, `model_rejected`, `model_invalid_output`, `job_stalled`, `job_deadline_exceeded`, `job_not_started`, `job_interrupted`, `report_error`. Nenhum relatório parcial é publicado.

**Evidências de latência** (pela borda, `localhost:8000`, `docs/assincrono/evidencias/`):

| Medida | Requisito | Observado | Aprovado |
|---|---|---|---|
| Aceite do mês, provider normal | ≤ 1 s | `202` em **4,6 ms** (1 dia: 4,2–5,1 ms) | ✅ |
| Relatório do mês | concluir e ser recuperável | `done` em **335,6 s**; `total_tickets: 5000`, 15 temas; 34 lotes (33 × 150 + 50) | ✅ |
| Chamadas do mês | registradas em `/admin/calls` | 34 × `claude-fake-large` `topics` `200`, em série (9,74 s em média), 222.114 / 12.162 tokens, US$ 0,848772 no gateway | ✅ |
| Falha com os dois providers inteiros em `error_500` | `failed` com motivo em ≤ 60 s | **2,48 s** desde antes do `POST` (polling de 0,25 s); 5,21 s no ritmo do `Retry-After`; 3 chamadas, nenhum lote depois | ✅ |
| `504` da borda | nenhum | nenhum (todas as respostas da F3 levam milissegundos) | ✅ |
| Consulta de status durante o processamento | rápida, sem chamar o modelo | 1,9–5,7 ms | ✅ |

| Métrica | V1 (síncrono, Dor 1) | Main (assíncrono) |
|---|---|---|
| Tempo até a resposta inicial | 30,03 s, e era um `504` | 4,6 ms (`202`) |
| Tempo total de processamento | ~5,4 min (terminava órfão) | 335,6 s (5,6 min): **não ficou mais rápido** |
| Conexão do consumidor | presa até o `504` | encerrada no aceite; consultas de milissegundos |
| Resultado | nunca chegava | recuperável quantas vezes quiser |
| Custo | US$ 0,85, 88 % pago depois que o cliente desistiu | US$ 0,85, todo ele virando um relatório entregue |

Detalhes, diagramas e perguntas de fixação em [docs/assincrono/relatorio-assincrono.md](docs/assincrono/relatorio-assincrono.md).

## Troca de modelo

O mapeamento capacidade lógica → modelo físico mora **só** em [`gateway/config.yaml`](gateway/config.yaml) ([ADR 0004](docs/adr/0004-logical-capabilities.md)); `app/` não contém nenhum nome de modelo físico (`grep -rE "gpt-fake|claude-fake" app/` não retorna nada). Roteiro executado no Passo 16 ([evidência](docs/homologacao/evidencias/08-troca-de-modelo.txt)), com a capacidade `ticket-classification` (F1), em bash (Linux, macOS ou Git Bash) na raiz do repositório:

**1. Antes:** registre o container da app e veja quem atende hoje.

```bash
curl -s -X POST localhost:8090/admin/reset
docker inspect -f '{{.Id}} {{.State.StartedAt}} restarts={{.RestartCount}}' $(docker compose ps -q app)
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json"   -d '{"ticket_id": "TK-00042", "text": "Pedido #481516 atrasado, a entrega ja passou do prazo, urgente"}'
curl -s "localhost:8090/admin/calls?last=1"      # "provider":"openai","model":"gpt-fake-large"
```

**2. Altere só o gateway.** Em `gateway/config.yaml`, no primeiro bloco (`model_name: ticket-classification  # primário`), troque o destino pelo `large` equivalente do outro provider:

```yaml
  - model_name: ticket-classification          # primário
    litellm_params:
      model: anthropic/claude-fake-large            # antes: openai/gpt-fake-large
      input_cost_per_token: 0.000003                # antes: 0.0000025 (preço do modelo novo)
      output_cost_per_token: 0.000015               # antes: 0.00001
      api_base: http://provider-fake:8090/anthropic # antes: http://provider-fake:8090/openai/v1
      api_key: os.environ/FAKE_ANTHROPIC_KEY        # antes: os.environ/FAKE_OPENAI_KEY
      timeout: 3
      max_tokens: 2000                              # novo: a API Anthropic exige max_tokens
```

**3. Reinicie só o gateway** e espere ele ficar pronto (~9 s; a app não é reconstruída nem reiniciada):

```bash
docker compose restart gateway
until curl -sf localhost:4000/health/readiness >/dev/null; do sleep 1; done
```

**4. Depois:** a mesma chamada, o novo modelo no `/admin/calls` e o mesmo container da app.

```bash
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json"   -d '{"ticket_id": "TK-00042", "text": "Pedido #481516 atrasado, a entrega ja passou do prazo, urgente"}'
curl -s "localhost:8090/admin/calls?last=1"      # "provider":"anthropic","model":"claude-fake-large"
docker inspect -f '{{.Id}} {{.State.StartedAt}} restarts={{.RestartCount}}' $(docker compose ps -q app)   # igual ao passo 1
```

**5. Restaure:** `git restore gateway/config.yaml`, depois o mesmo `docker compose restart gateway` e a espera do passo 3.

| Informação | Antes | Depois |
|---|---|---|
| Capacidade lógica | `ticket-classification` | `ticket-classification` |
| Modelo físico (`/admin/calls`) | `gpt-fake-large` | `claude-fake-large` |
| Provider | `openai` | `anthropic` |
| Container da app | `dab763142a77…`, `RestartCount=0` | o mesmo Id, `RestartCount=0` |
| Início da app | `2026-11-28T14:29:11Z` | `2026-11-28T14:29:11Z` (inalterado; só o gateway reiniciou às 14:31:08) |
| Resultado de negócio | `200 {"category":"delivery","priority":"high"}` em 1,31 s | o mesmo corpo em 1,16 s |

Na v1, a mesma troca exigia editar `config.py` e reconstruir a imagem da app, com `502` durante a troca (Dor 4). O corpo do roteiro não tem acentos de propósito (o `curl` do PowerShell e do Git Bash no Windows pode corromper o UTF-8); a resposta esperada é `{"ticket_id":"TK-00042","category":"delivery","priority":"high"}`. No PowerShell, use `curl.exe`.

## Roteiro de governança

O gateway aplica as políticas por **chave virtual**, antes de encaminhar ao provider ([ADR 0010](docs/adr/0010-gateway-governance.md)). As chaves são criadas pelo `gateway-bootstrap` em todo `docker compose up`, com os valores do `.env` ([ADR 0008](docs/adr/0008-key-bootstrap-service.md)):

| Identidade | Variável no `.env` | Capacidades | Orçamento | Rate limit | Quem usa |
|---|---|---|---|---|---|
| `helpdesk-app` | `HELPDESK_GATEWAY_KEY` | as 4 | US$ 20 / 30 dias (aviso em 15) | 600 req/min | só o serviço `app` |
| `governance-budget-demo` | `GOVERNANCE_BUDGET_KEY` | `ticket-classification` | US$ 0,0004, acumulado | — | Experimento A |
| `governance-rate-demo` | `GOVERNANCE_RATE_KEY` | `ticket-classification` | US$ 1 (nunca é a causa) | 3 req/min | Experimento B |
| master key | `GATEWAY_MASTER_KEY` | administração | — | — | gateway e bootstrap; nunca a app |

Preços configurados (os do `provider-fake/README.md`): `gpt-fake-large` US$ 2,50/10,00, `claude-fake-large` 3,00/15,00, `gpt-fake-mini` 0,15/0,60, `claude-fake-mini` 0,80/4,00 por 1M tokens de entrada/saída. As funcionalidades continuam sendo validadas pela borda (porta 8000, chave do helpdesk); os experimentos abaixo chamam o gateway direto (porta 4000) porque cada um usa uma chave diferente.

Comandos em bash (Linux, macOS ou Git Bash), na raiz do repositório. Rode cada experimento sem outro tráfego no ambiente: a prova compara `/admin/calls` antes e depois, e **não** use `/admin/reset` entre as duas contagens.

```bash
M=sk-gateway-local-0001          # master key (GATEWAY_MASTER_KEY), só para consultar a chave
B='{"model":"ticket-classification","messages":[{"role":"user","content":"TASK: classify\nMeu pedido #481516 nao chegou"}]}'
chamadas() { curl -s "localhost:8090/admin/calls?last=5000" | grep -o '"id"' | wc -l; }
```

### Experimento A: recusa por orçamento

Cada chamada custa US$ 0,0001375 (11 tokens de entrada × 2,50 + 11 de saída × 10,00, por milhão). O gateway admite enquanto o gasto for **menor** que US$ 0,0004: passam 3 (gasto 0,0004125) e a 4ª é recusada.

```bash
K=sk-governance-budget-local-0001                                   # GOVERNANCE_BUDGET_KEY
# 1-2. estado inicial e orçamento: "max_budget":0.0004, "spend":0.0 (se não, passo 10 antes)
curl -s "localhost:4000/key/info?key=$K" -H "Authorization: Bearer $M" | grep -oE '"(key_alias|max_budget|spend)":[^,]*'
# 3. três requisições autorizadas (custo de cada uma no header)
for i in 1 2 3; do curl -s -o /dev/null -D - localhost:4000/v1/chat/completions -H "Authorization: Bearer $K" \
  -H "Content-Type: application/json" -d "$B" | grep -iE "^HTTP|x-litellm-response-cost:"; sleep 1; done
# 4. consumo: o gasto vai ao banco em lote; espere ~15 s ("spend":0.0004125)
sleep 15; curl -s "localhost:4000/key/info?key=$K" -H "Authorization: Bearer $M" | grep -oE '"spend":[^,]*'
# 5. contagem de chamadas ao provider ANTES
chamadas
# 6-7. nova requisição: recusada pelo gateway
curl -s -w "\nHTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer $K" -H "Content-Type: application/json" -d "$B"
# 8-9. contagem DEPOIS (mesmo número = nenhuma chamada nova ao provider)
chamadas
docker compose logs gateway --since 2m | grep "Budget has been exceeded"   # recusa na autenticação
# 10. restaurar para repetir (só chaves de demonstração; espera o gasto estabilizar, ~35 s)
docker compose run --rm gateway-bootstrap --reset-spend governance-budget-demo
```

Observado ([evidência](docs/governanca/evidencias/30-ambiente-limpo.txt)): `HTTP 429` com `"type":"budget_exceeded"` e `Budget has been exceeded! Key=governance-budget-demo (sk-...0001) Current cost: 0.0004125..., Max budget: 0.0004`, e a mesma contagem antes e depois. O `429` sozinho não prova nada: a prova é a contagem igual.

### Experimento B: recusa por limite de requisições

Janela **fixa** de 60 s que começa na primeira requisição admitida (limitador do LiteLLM `v1.102.1`, contador em memória). Cada requisição recebida conta 1, mesmo que o gateway faça retry ou fallback por dentro.

```bash
K=sk-governance-rate-local-0001                                     # GOVERNANCE_RATE_KEY
# 1-2. estado e limite ("rpm_limit":3); comece com a chave parada há 60 s (janela vazia)
curl -s "localhost:4000/key/info?key=$K" -H "Authorization: Bearer $M" | grep -oE '"(key_alias|rpm_limit)":[^,]*'
# 3. três requisições (saldo no header: 2, 1, 0)
for i in 1 2 3; do curl -s -o /dev/null -D - localhost:4000/v1/chat/completions -H "Authorization: Bearer $K" \
  -H "Content-Type: application/json" -d "$B" | grep -iE "^HTTP|remaining-requests"; done
# 4. contagem ANTES
chamadas
# 5-6. requisição adicional: recusada, com Retry-After
curl -s -D - localhost:4000/v1/chat/completions -H "Authorization: Bearer $K" -H "Content-Type: application/json" -d "$B" | grep -ioE "^HTTP.*|retry-after.*|\"type\":\"[a-z_]*\""
# 7-8. contagem DEPOIS (mesmo número)
chamadas
# 9. recuperação: 60 s depois da PRIMEIRA requisição a chave volta sozinha
sleep 60; curl -s -o /dev/null -w "HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer $K" -H "Content-Type: application/json" -d "$B"
```

Observado: `HTTP 429`, `retry-after: 60`, `"type":"throttling_error"` (`Rate limit exceeded for api_key: <hash>. Limit type: requests. Current limit: 3, Remaining: 0`), contagem igual e `200` depois da janela. O "Limit resets at" do corpo e o `Retry-After` são pessimistas: contam 60 s a partir da recusa, mas a janela termina 60 s depois da primeira requisição.

### Outras verificações

```bash
curl -s -o /dev/null -w "%{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-invalida" -H "Content-Type: application/json" -d "$B"   # 401, sem chamada ao provider
docker compose exec app env | grep -E "KEY|DATABASE"        # só GATEWAY_API_KEY (a chave virtual do helpdesk)
docker compose exec gateway-db psql -U litellm -d litellm -c 'select key_alias, spend, max_budget, rpm_limit from "LiteLLM_VerificationToken";'
```

Recusa por orçamento ou rate limit não dispara retry nem fallback (nenhum modelo é chamado, nem com o primário em falha). Na app elas viram `503` com `code` `model_budget_exceeded` ou `model_throttled` (com `Retry-After`), sem expor chave nem limite.

## Mapa de decisões

Um arquivo por decisão em [`docs/adr/`](docs/adr/), cada um com contexto, opções consideradas, decisão, consequências, evidência e a linha `Nível:`. Há decisões nos três níveis: corporativa (0009), solução (0003 a 0008, 0010 a 0012) e software (0001, 0002). O template (`0000`) não é decisão.

| ADR | Nível | Decisão | Resumo | Referência |
|---|---|---|---|---|
| 0001 | software | Métrica de acoplamento | ferramenta estática própria (AST) com a régua do enunciado, rodada da `main` sobre qualquer checkout; exceções da zona de dor na `main`: `schemas`, `config` e `jobs`, estáveis por natureza | [0001](docs/adr/0001-metrics-and-architectural-stability.md) |
| 0002 | software | Contrato e inversão de dependência | features dependem de `ports` (`LanguageModel`, `StreamingLanguageModel`); só `main` conhece o adapter concreto `adapters.gateway` | [0002](docs/adr/0002-contracts-and-dependency-inversion.md) |
| 0003 | solução | AI Gateway | LiteLLM Proxy `v1.102.1` self-hosted como serviço `gateway`; toda chamada de IA passa por ele; ele vira dependência operacional única (trade-off aceito) | [0003](docs/adr/0003-ai-gateway.md) |
| 0004 | solução | Capacidades lógicas | a app pede `ticket-classification`, `reply-suggestion`, `topics-report`, `order-extraction`; o gateway mapeia para o modelo físico; trocar modelo = configuração do gateway | [0004](docs/adr/0004-logical-capabilities.md) |
| 0005 | solução | Resiliência | timeout por tentativa, 1 retry só para `500`/`503` no primário e backoff no gateway; deadline global na app; SDK sem retry | [0005](docs/adr/0005-resilience-policy.md) |
| 0006 | solução | Fallback | técnico para o `large` do outro provider em todas as capacidades; `mini` só na F1 e na F2; F3 e F4 falham explicitamente, com a evidência por feature | [0006](docs/adr/0006-fallback-policy.md) |
| 0007 | solução | Banco do gateway | serviço `gateway-db` (Postgres) para chaves virtuais e gasto, exigido pelo orçamento por chave | [0007](docs/adr/0007-gateway-governance-database.md) |
| 0008 | solução | Provisionamento das chaves | serviço `gateway-bootstrap` idempotente cria e alinha as chaves a cada `up`; nenhum passo manual | [0008](docs/adr/0008-key-bootstrap-service.md) |
| 0009 | corporativa | Política de consumo de IA | IA só pelo gateway, com identidade, orçamento e limite por consumidor; só providers aprovados | [0009](docs/adr/0009-corporate-ai-governance.md) |
| 0010 | solução | Governança no gateway | preço por modelo, chave virtual por consumidor, orçamento e RPM aplicados antes do provider; recusa sem retry nem fallback | [0010](docs/adr/0010-gateway-governance.md) |
| 0011 | solução | Modos de execução (ADR único) | F1 e F4 síncronas; F2 streaming SSE (fallback só antes do 1º trecho, `event: error` depois); F3 Asynchronous Request-Reply (`202`, status, `303`, resultado) | [0011](docs/adr/0011-execution-modes.md) |
| 0012 | solução | Jobs da F3 no processo | tarefas em memória, thread pool de 2 workers, capacidade 6, prazos que impedem `running` eterno; nenhum serviço novo | [0012](docs/adr/0012-in-process-report-jobs.md) |

Relatórios por passo (evidências, diagramas e perguntas de fixação): [diagnóstico](docs/diagnostico/relatorio-diagnostico-v1.md), [caracterização](docs/caracterizacao/relatorio-caracterizacao.md), [comparação de modelos](docs/model-comparison.md), [métricas](docs/metricas/relatorio-v1-coupled.md), [plano de refatoração](docs/refactoring-plan.md), [gateway](docs/gateway/relatorio-gateway.md), [piloto](docs/piloto/relatorio-piloto.md), [v2](docs/v2/relatorio-v2.md), [resiliência](docs/resiliencia/relatorio-resiliencia.md), [fallback](docs/fallback/relatorio-fallback.md), [governança](docs/governanca/relatorio-governanca.md), [execução síncrona](docs/execucao/relatorio-execucao.md), [streaming](docs/streaming/relatorio-streaming.md), [assíncrono](docs/assincrono/relatorio-assincrono.md) e [homologação final](docs/final-validation.md).
