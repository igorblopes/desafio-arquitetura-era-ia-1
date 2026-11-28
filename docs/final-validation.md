# Relatório de homologação final (Passo 16)

Complemento do README: não substitui nenhuma das dez seções obrigatórias. Aqui estão a matriz de rastreabilidade, os procedimentos, as evidências, as não conformidades encontradas e o resultado. Toda evidência citada está em [`docs/homologacao/evidencias/`](homologacao/evidencias/) e foi produzida neste passo, pela borda (`localhost:8000`) e pelo `/admin/calls`, salvo quando o texto diz outra coisa.

## 1. Identificação

| Item | Valor |
|---|---|
| Versão avaliada | **candidata do Passo 16**: `main` em `38c0b1e` + alterações deste passo na árvore de trabalho (só documentação, métricas da `main` e scripts de homologação; nenhum arquivo de `app/`, `gateway/`, `compose.yaml`, `tests/` ou `.env.example` mudou) |
| Commit de referência | `38c0b1e9baa160a844d978423304754d3038d086` (Passo 15), o `origin/main` publicado durante a homologação |
| Commit homologado | `6bb1e532cdd2c653926549815f153fafecf7bf84` ("Consolidacao final de arquitetura, ADRs e evidencias"), a candidata commitada e publicada; é o `origin/main` do fork. Em relação a `38c0b1e`, não muda nada em `app/`, `gateway/`, `compose.yaml` nem `tests/` (seção 17) |
| `v1-coupled` | tag anotada `07c2026d` → commit `8028305` (publicada) |
| `v2-decoupled` | tag anotada `c954c434` → commit `b637c5a` (publicada) |
| Repositório base | `a1aedd7` ("initial commit", `upstream/main`) |
| Fork | https://github.com/igorblopes/desafio-arquitetura-era-ia-1 (público, fork de `devfullcycle/desafio-arquitetura-era-ia-1`, branch padrão `main`) |
| Data | 2026-11-28, 14:25–15:20 UTC |

## 2. Ambiente e estratégia

**Ambiente.** Windows 11 Pro, Docker Desktop 29.9.2, Docker Compose v5.6.1. Imagens: `ghcr.io/berriai/litellm:v1.102.1` (gateway e bootstrap), `postgres:17.2-alpine`, `nginx:1.27-alpine`, `python:3.12-slim` (app, provider-fake e todos os testes, em containers descartáveis). Um consumidor por vez; provider-fake determinístico.

**Verificação, validação, conformidade e homologação.** Verificação pergunta se implementamos o que foi definido (ex.: o `/admin/calls` mostra no máximo 2 tentativas no primário, como o README declara). Validação pergunta se é a solução certa para o problema (ex.: a F2 em streaming resolve "o atendente olha uma tela parada"; um job assíncrono na F2 resolveria a borda, mas não a espera). Conformidade pergunta se o código respeita as decisões (ex.: nenhuma feature importa `adapters.gateway`). Homologação pergunta se a entrega satisfaz os critérios de aceite, item a item, com evidência reproduzível. Uma arquitetura pode passar na verificação e na conformidade e ainda reprovar na validação: a v2 era bem organizada (D baixo, contrato abstrato) e continuava devolvendo `504` no relatório do mês, porque o problema da F3 é acoplamento temporal, que a métrica não mede.

**Camadas e ordem de execução.** O provider-fake é estado global: nenhum experimento roda ao mesmo tempo que outro, e cada cenário começa e termina com `POST /admin/reset`. Os experimentos de governança comparam a contagem do `/admin/calls` antes e depois sem `reset` no meio.

| Camada | O que foi verificado | Como | Evidência |
|---|---|---|---|
| 1. Integridade histórica | tags, commits, `app/` da v1, suíte histórica nas duas tags | `git diff`, worktrees das tags com projetos compose separados (`helpdesk-v1`, `helpdesk-v2`), um de cada vez | `01`, `02`, `03`, `04`, `05` |
| 2. Conformidade estrutural | régua, três medições, zona de dor, direção das dependências, isolamento | script de métricas sobre worktrees, contas manuais, greps, `docker compose config` | `06`, `07` |
| 3. Comportamento funcional | F1–F4 pela borda, contrato e corpo | `homologar.py normal`, caracterização | `10` |
| 4. Atributos de qualidade | latência, resiliência, fallback, governança, consumo | `homologar.py`, `validar_relatorio.py`, roteiro do README | `11`–`18`, `31` |
| 5. Documentação e decisões | README (10 seções), ADRs, plano | leitura crítica contra código e evidência; links | seções 12 e 13 |
| 6. Reprodutibilidade | clone limpo, um comando, testes, experimentos | clone novo, projeto compose novo, sem `.env` nem volumes | `30`–`33` |
| 7. Publicação | fork, tags, `main` | `git ls-remote`, API pública do GitHub | `01`, seção 17 |

## 3. Auditoria do histórico

| Marco | Commit | Características esperadas | Características observadas |
|---|---|---|---|
| Repositório base | `a1aedd7` | aplicação original | `upstream/main`; `app/` com `llm.py` e dois SDKs |
| `v1-coupled` | `8028305` (tag anotada) | aplicação original + caracterização + diagnóstico | `git diff a1aedd7 v1-coupled -- app/` **vazio**; também vazio para `provider-fake/ edge/ data/ compose.yaml .env.example`; contém `tests/characterization/` (32 testes), `docs/diagnostico/` e `docs/model-comparison/` |
| `v2-decoupled` | `b637c5a` (tag anotada) | desacoplada, só pelo gateway, capacidades lógicas, sem chaves de provider, mesmo comportamento | sem `gpt-fake`/`claude-fake`, sem chaves de provider e sem SDK `anthropic` em `app/` (`03`); `app` recebe só `GATEWAY_URL` e `GATEWAY_API_KEY` (na v2, o valor era a master key do gateway; a chave virtual própria chegou no Passo 12); caracterização **32/32** (`05`) |
| `main` | `6bb1e53` (candidata publicada) | arquitetura final | seções 6 a 11 |

A ordem dos commits mostra a sequência exigida: caracterização e tag v1 (`8028305`) antes da ferramenta de métricas (`13fc247`), plano (`b3fdeb2`), gateway (`6efadeb`), piloto (`4a3447a`) e refatoração (`b637c5a`, tag v2); resiliência, fallback e governança (`062b25f`, `ce6c041`, `8227f5a`) e as mudanças deliberadas de contrato (`a7650bc`, `2ca9462`, `38c0b1e`) vêm **depois** da tag v2. `v1-coupled` é ancestral de `v2-decoupled`, que é ancestral da `main`. As tags no `origin` apontam para os mesmos objetos que as locais.

**Testes históricos.** `git diff v1-coupled v2-decoupled -- tests/characterization/` é vazio. Essa igualdade é o que faz da suíte uma régua independente: se a refatoração tivesse ajustado um teste, o teste mediria a nova implementação contra ela mesma. A suíte cobre as quatro features pela API HTTP, fixa corpos inteiros (goldens em `expected/`) e tem casos de erro de entrada em todas (F1 4, F4 3, F2 2, F3 4). Na `main`, só dois testes mudaram, e só a forma de ler a entrega (eventos SSE na F2; `202` → `303` na F3), nunca os goldens (`git diff v1-coupled HEAD -- tests/characterization/`: 2 arquivos).

| Versão | Testes executados | Aprovados | Reprovados | Evidência |
|---|---|---|---|---|
| `v1-coupled` (`8028305`) | 32 | 32 | 0 | [`04-caracterizacao-v1-coupled.txt`](homologacao/evidencias/04-caracterizacao-v1-coupled.txt) (60,2 s; app chama o provider direto) |
| `v2-decoupled` (`b637c5a`) | 32 | 32 | 0 | [`05-caracterizacao-v2-decoupled.txt`](homologacao/evidencias/05-caracterizacao-v2-decoupled.txt) (60,8 s; app atrás do gateway) |

**Plano de refatoração.** [`docs/refactoring-plan.md`](refactoring-plan.md) tem diagnóstico (§3), métricas iniciais (§4), componentes-alvo e estratégia por componente (§6, §9), critério de pronto (§15), piloto escolhido e medido antes e depois (§17, §23, `pilot-before.csv` = `v1-coupled.csv`, `pilot-after.csv` com 22 arestas), revisões justificadas (§24: versões 1.1 e 1.2, por exemplo a FF6 que não via imports relativos), handoff ao agente e critérios de aceite das alterações (§19, §20, §25, `docs/v2/handoffs/`), expansão (§28) e, agora, a consolidação (§29). O piloto (`4a3447a`) é um commit anterior à refatoração completa (`b637c5a`). Nenhuma revisão foi escrita retroativamente neste passo: a §29 só registra a decisão pendente de `config`.

## 4. Arquitetura final

### 4.1 Contexto

```mermaid
flowchart LR
    CL["Cliente da loja<br/>(abre o ticket)"] --> HD
    AT["Atendente<br/>(sugestão de resposta)"] --> HD
    PN["Painel interno<br/>(relatório de temas)"] --> HD
    AU["Automação de troca<br/>(extração do pedido)"] --> HD
    HD["Helpdesk com IA<br/>(borda + app + gateway)"] --> OP["Provider OpenAI<br/>(simulado)"]
    HD --> AN["Provider Anthropic<br/>(simulado)"]
    OPS["Time de plataforma"] -.config e chaves.-> HD
```

### 4.2 Containers (Compose)

```mermaid
flowchart TB
    subgraph host["docker compose"]
        E["edge<br/>nginx 1.27, :8000<br/>30 s sem bytes"]
        A["app<br/>FastAPI 3.12, :8080<br/>GATEWAY_URL + chave virtual"]
        G["gateway<br/>LiteLLM v1.102.1, :4000<br/>config.yaml + chaves de provider"]
        D[("gateway-db<br/>Postgres 17.2<br/>chaves e gasto")]
        B["gateway-bootstrap<br/>one-shot, Exited 0"]
        P["provider-fake<br/>:8090, openai + anthropic + /admin"]
    end
    E --> A --> G --> P
    G --> D
    B -->|master key| G
```

### 4.3 Componentes da app e direção das dependências (código)

Medido pelo script (24 arestas, sem ciclos). Seta = "importa". Fluxo de execução e dependência de código não coincidem: em execução, a feature chama o adapter; no código, a feature só conhece `ports`, e quem entrega o adapter é `main`.

```mermaid
flowchart TB
    main["main<br/>ponto de composição<br/>Ca 0 · Ce 10"]
    subgraph feat["features"]
        cl[classification]
        ex[extraction]
        sg[suggestion]
        rp[report]
    end
    sse["sse<br/>eventos da F2"]
    jobs["jobs<br/>estados + executor (F3)"]
    ports{{"ports<br/>LanguageModel · StreamingLanguageModel<br/>LanguageModelError"}}
    ad["adapters.gateway<br/>único cliente do gateway"]
    sc["schemas<br/>DTOs HTTP"]
    cf["config<br/>valores"]
    tk["tickets<br/>leitura do dataset"]
    main --> cl & ex & sg & rp & sse & jobs & ports & ad & sc & cf
    cl --> ports & sc
    ex --> ports & sc
    sg --> ports & sc
    rp --> ports & sc & cf & tk
    sse --> ports
    ad --> ports & cf
    tk --> cf
    style ports fill:#d4edda,stroke:#1e8449
    style ad fill:#d6eaf8,stroke:#2471a3
    style jobs fill:#fdebd0,stroke:#ca6f1e
```

Conformidade (todas confirmadas pela lista de arestas em [`06-metricas-reproducao.txt`](homologacao/evidencias/06-metricas-reproducao.txt)): as features importam só `ports` e `schemas` (F3 também `config` e `tickets`); nenhuma feature importa `adapters.gateway`; a única aresta para ele vem de `main`; `jobs` não importa nada interno (não conhece relatório, modelo nem gateway); nenhum componente de execução conhece modelo físico (o único lugar com o nome dos modelos é `gateway/config.yaml`). A montagem efetiva confirma os imports: `main.py` cria uma instância de `GatewayLanguageModel` e a passa por parâmetro a `classify`, `suggest`, `extract` e, via `JobRunner`, a `report.topics`.

### 4.4 Fluxo síncrono (F1 e F4)

```mermaid
sequenceDiagram
    participant C as Cliente
    participant E as edge
    participant A as app (rota def)
    participant G as gateway
    participant P as provider
    C->>E: POST /tickets/classification
    E->>A: repassa
    A->>G: complete(ticket-classification), prazo 14 s
    G->>P: gpt-fake-large, timeout 3 s
    P-->>G: JSON
    G-->>A: texto
    A->>A: valida o contrato (502 se inválido)
    A-->>C: 200 {ticket_id, category, priority}
```

### 4.5 Fluxo de streaming (F2)

```mermaid
sequenceDiagram
    participant T as Atendente
    participant E as edge (X-Accel-Buffering no)
    participant A as app
    participant G as gateway
    participant P as provider
    T->>E: POST /tickets/reply-suggestion
    E->>A: repassa
    A->>G: stream(reply-suggestion)
    G->>P: claude-fake-large, stream true, silêncio máx. 4 s
    P-->>G: 1º token (~0,8 s)
    G-->>A: 1º trecho
    A-->>T: 200 text/event-stream + data chunk
    loop ~600 trechos
        P-->>G: token
        G-->>A: trecho
        A-->>T: data chunk
    end
    A-->>T: event end {ticket_id}
    Note over A,T: falha depois do 1º trecho vira event error e o fluxo termina, sem end
```

### 4.6 Fluxo assíncrono (F3)

```mermaid
sequenceDiagram
    participant P as Painel
    participant A as app (rotas)
    participant J as jobs (store + runner)
    participant R as report.topics (worker)
    participant G as gateway
    P->>A: POST /reports/topics
    A->>J: admite (503 se 6 ativos)
    A-->>P: 202 + Location + Retry-After 5
    J->>R: executa no thread pool
    loop 34 lotes de 150
        R->>G: complete(topics-report), 25 s por lote
        G-->>R: temas do lote
        R->>J: progress
    end
    R->>J: done + resultado
    P->>A: GET status (a cada Retry-After)
    A-->>P: 200 running ... 303 Location
    P->>A: GET resultado
    A-->>P: 200 TopicsReport (da memória)
```

### 4.7 Governança

```mermaid
flowchart LR
    R["requisição com chave virtual"] --> AUTH{"chave válida e<br/>capacidade permitida?"}
    AUTH -->|não| X1["401/403"]
    AUTH -->|sim| BUD{"gasto < orçamento?"}
    BUD -->|não| X2["429 budget_exceeded"]
    BUD -->|sim| RPM{"dentro do RPM?"}
    RPM -->|não| X3["429 throttling_error + Retry-After"]
    RPM -->|sim| ROUTE["roteamento, retry e fallback"]
    ROUTE --> PRV["provider"]
    PRV --> COST["custo = tokens x preço<br/>do modelo que respondeu"]
    COST --> SPEND[("gateway-db: spend")]
    X1 & X2 & X3 -.nenhuma chamada ao provider.-> FIM["/admin/calls não muda"]
```

### 4.8 Resiliência e fallback

```mermaid
flowchart TD
    S["chamada à capacidade"] --> P1["primário large<br/>timeout por tentativa"]
    P1 -->|500/503| P2["primário de novo<br/>(1 retry, backoff 0,5 s x 2^n + jitter)"]
    P1 -->|timeout, 429, conexão| EQ
    P2 -->|falhou| EQ["large equivalente do outro provider<br/>1 tentativa"]
    P1 -->|ok| OK["resposta"]
    P2 -->|ok| OK
    EQ -->|ok| OK
    EQ -->|falhou| DEC{"feature aceita mini?"}
    DEC -->|F1, F2| MINI["mini, 1 tentativa"]
    DEC -->|F3, F4| ERR["erro explícito<br/>503 · failed · event error"]
    MINI -->|ok| OKM["resposta degradada"]
    MINI -->|falhou| ERR
    DL["deadline da app<br/>14 s F1/F4 · 25 s lote F3 · silêncio 15 s F2"] -.corta a cadeia.-> ERR
```

### 4.9 Inicialização

```mermaid
sequenceDiagram
    participant U as docker compose up --wait
    participant PF as provider-fake
    participant DB as gateway-db
    participant G as gateway
    participant B as gateway-bootstrap
    participant A as app
    participant E as edge
    U->>PF: start, healthcheck /health
    U->>DB: start, pg_isready
    U->>G: start depois de PF e DB saudáveis (migrações, readiness)
    U->>B: start depois de G saudável
    B->>G: cria ou alinha as 3 chaves virtuais (master key)
    B-->>U: Exited (0)
    U->>A: start depois de G saudável e B concluído
    U->>E: start depois de A saudável
    U-->>U: retorna só com tudo saudável
```

## 5. Matriz de rastreabilidade (fonte central da homologação)

Critérios de aceite do enunciado, todos obrigatórios. Situação = resultado observado neste passo sobre a candidata.

| ID | Requisito | Critério de aceite | Implementação | Teste ou comando | Evidência | ADR | Situação |
|---|---|---|---|---|---|---|---|
| DC1 | 1 | README "Diagnóstico da v1" com as 4 dores, comando, resultado e trecho de `app/` | README §Diagnóstico | experimentos do Passo 02 sobre `a1aedd7` | `docs/diagnostico/relatorio-diagnostico-v1.md` | — | aprovado |
| DC2 | 2 | tag `v1-coupled` existe; `app/` idêntico ao base | tag anotada em `8028305` | `git diff a1aedd7 v1-coupled -- app/` | `01`, `02` (vazio) | — | aprovado |
| DC3 | 2 | suíte fixa corpos das 4 features, comando documentado, passa na v1 e na v2 | `tests/characterization/` | `pytest tests/characterization` (README §Como rodar 2) | `04` 32/32, `05` 32/32 | — | aprovado |
| DC4 | 2 | `git diff v1-coupled v2-decoupled -- tests/characterization/` vazio | — | o próprio diff | `02` | — | aprovado |
| ME1 | 3, 4, 6 | CSV `component,ca,ce,i,a,d` e gráfico A × I com Main Sequence para as 3 versões | `metrics/results/` | `measure.py` | 6 arquivos versionados | 0001 | aprovado |
| ME2 | 3 | script da `main` sobre a v1 reproduz o CSV versionado | `metrics/` | worktree + `measure.py` + `diff` | `06` (SHA-256 igual) | 0001 | aprovado |
| ME3 | 3 | régua do requisito 3; v1 bate com o cálculo manual | `metrics/` (AST) | `tests/metrics` 64 + contas da seção 6.2 | `06`, seção 6.2 | 0001 | aprovado |
| ME4 | 6 | zona de dor da `main` só com exceções declaradas; gateway e features fora | `app/helpdesk` | `measure.py` + ADR | `main.csv`; ADR 0001 (Passo 16) | 0001 | aprovado |
| ME5 | 5, 6 | chamada ao gateway num único componente, identificado no README; nenhuma feature o importa; só a composição | `adapters/gateway.py`, `main.py` | lista de arestas; `grep` de imports | `06`, `07` | 0002 | aprovado |
| PR1 | 4 | plano com alvos, estratégias, critério de pronto, piloto antes/depois, revisão, handoff | `docs/refactoring-plan.md` | leitura | seção 3 | 0001, 0002 | aprovado |
| PR2 | 4 | tag `v2-decoupled` já chama só pelo gateway | `b637c5a` | greps e caracterização na tag | `03`, `05` | 0003 | aprovado |
| GW1 | 5 | `grep -rE "gpt-fake\|claude-fake" app/` vazio | capacidades lógicas | o grep | `07` | 0004 | aprovado |
| GW2 | 5 | sem chaves de provider em `app/`, no `env` e no `compose config` do `app` | `compose.yaml` | grep, `exec app env`, `compose config` | `07`, `30` | 0003, 0009 | aprovado |
| GW3 | 5 | troca de modelo só no gateway, restart só do gateway, `/admin/calls` com o novo modelo, app intacta | `gateway/config.yaml` | README §Troca de modelo | `08` | 0004 | aprovado |
| GW4 | 5 | roteiro do README: recusa por orçamento e por RPM, contagem igual | chaves virtuais + bootstrap | README executado literalmente | `31` (7 = 7; 10 = 10) | 0007, 0008, 0010 | aprovado |
| GW5 | 5 | primário em `error_500`: sucesso, ≤ tentativas declaradas no primário e sucesso no equivalente de outro provider | `router_settings` | `homologar.py fallback-tecnico` | `13` (2 + 1 nas 4 capacidades) | 0005, 0006 | aprovado |
| GW6 | 5 | dois `large` em `error_500`: cada feature como a tabela de fallback | cadeias com e sem `-degraded` | `homologar.py larges-500` | `14` | 0006 | aprovado |
| FX1 | 6 | F1 completa em ≤ 3 s | rota síncrona | `homologar.py normal` | `10`: 1,06–1,16 s (9 entradas) | 0011 | aprovado |
| FX2 | 6 | `curl -N` na F2: 1º trecho ≤ 1,5 s e antes da metade do total | SSE ponta a ponta | `homologar.py normal`, `curl -N` com relógio | `10`: 0,81–0,83 s, 5,0–5,1 % de 16,1 s; `34` | 0011 | aprovado |
| FX3 | 6 | F3 do mês: aceite ≤ 1 s, depois `total_tickets` 5000 e chamadas `topics` no `/admin/calls` | jobs + report | `validar_relatorio.py mensal` | `18`: 4,9 ms; done em 335,6 s; 34 × `topics` 200 | 0011, 0012 | aprovado |
| FX4 | 6 | dois providers inteiros em `error_500`: F3 `failed` com motivo em ≤ 60 s | prazos do job + cadeia finita | `validar_relatorio.py falha-60s` | `17`: 5,2 s no ritmo do `Retry-After` | 0011, 0012 | aprovado |
| FX5 | 6 | primário da F1 em `timeout`: resposta em ≤ 15 s | timeout 3 s + deadline 14 s | `homologar.py f1-timeout` | `11`: `200` em 4,11 s | 0005, 0011 | aprovado |
| FX6 | 6 | nenhuma verificação produz `504` da borda | prazos abaixo de 30 s; F2 e F3 enviam bytes ou respondem rápido | todos os cenários | `10`–`18`, `32`: zero `504` | 0005, 0011 | aprovado |
| FX7 | 6 | cada modo segue o contrato; F2 com `midstream_error` produz `event: error` | `sse.py`, `jobs.py`, rotas | `homologar.py f2-midstream` e `normal` | `16`, `10` | 0011 | aprovado |
| AD1 | 7 | ADRs mínimos com a linha `Nível:` | `docs/adr/` 0001–0012 | `grep "^- Nível"` | seção 12 | todos | aprovado |
| AD2 | 7 | pelo menos um ADR por nível | 0009, 0003–0008/0010–0012, 0001–0002 | idem | seção 12 | — | aprovado |
| AD3 | 7 | ADR de fallback com decisão e evidência por feature | ADR 0006 | leitura + `14` | seção 9 | 0006 | aprovado |
| AD4 | 7 | ADR de execução com uma seção por feature e comportamento igual | ADR 0011 | leitura + `10`–`18` | seção 11 | 0011 | aprovado |
| RC1 | Entregável | README com as 10 seções | `README.md` | leitura | seção 13 | — | aprovado |
| RC2 | Restrições | `cp .env.example .env && docker compose up -d --build --wait` + health 200, sem passo manual | `compose.yaml`, bootstrap | clone limpo | `30`: 28 s, `HTTP/1.1 200 OK` | 0008 | aprovado |
| RC3 | Restrições | `provider-fake/`, `edge/`, `data/` inalterados | — | `git diff a1aedd7 HEAD -- provider-fake/ edge/ data/` + `git status` | `02` (vazio) | — | aprovado |
| RC4 | Restrições | todo serviço além dos 4 tem ADR | `gateway-db`, `gateway-bootstrap` | `docker compose config --services` | ADR 0007, 0008 | 0007, 0008 | aprovado |
| PB1 | Entregável | fork público, `main` final e as duas tags publicadas | GitHub | `git ls-remote`, API pública | `01`; seção 17 | — | aprovado: fork público, tags publicadas apontando para os mesmos objetos das locais, `origin/main` = `6bb1e53` (Passo 16) |

## 6. Métricas

### 6.1 Reprodução e medição oficial

| Medição | Fonte | Resultado | Evidência |
|---|---|---|---|
| `v1-coupled` | worktree `../helpdesk-v1` | CSV idêntico ao versionado (SHA-256 `4c65b98a…`) | `06` |
| `v2-decoupled` | worktree `../helpdesk-v2` | CSV idêntico ao versionado (SHA-256 `11e9ac5b…`) | `06` |
| `main` | `app/helpdesk` | 12 componentes, 24 arestas, soma Ca = soma Ce = 24; duas execuções idênticas | `metrics/results/main.csv`, `main.png` |

A ferramenta não mudou desde o Passo 05 (`git diff 13fc247 HEAD -- metrics/*.py tests/metrics/` vazio) e passa nos próprios 64 testes, que cobrem imports absolutos, relativos, aliases, reexportação por `__init__.py`, externos ignorados, `Protocol`/`ABC` por origem, arredondamento e determinismo.

### 6.2 Validação manual (v1-coupled)

| Componente | Imports internos (Ce) | Quem o importa (Ca) | Classes | Cálculo manual | Script | Bate? |
|---|---|---|---|---|---|---|
| `llm` | `config` → Ce 1 | `classification`, `extraction`, `report`, `suggestion` → Ca 4 | 0 → A 0 | I = 1/5 = 0,20; D = \|0 + 0,20 − 1\| = 0,80 | 4,1,0.20,0.00,0.80 | sim |
| `classification` | `config`, `llm`, `schemas` → Ce 3 | `main` → Ca 1 | 0 | I = 3/4 = 0,75; D = 0,25 | 1,3,0.75,0.00,0.25 | sim |
| `config` | nenhum | `classification`, `extraction`, `llm`, `report`, `suggestion`, `tickets` → Ca 6 | 0 | I = 0; D = 1,00 | 6,0,0.00,0.00,1.00 | sim |
| `schemas` | nenhum (só `pydantic`, `datetime`) | `classification`, `extraction`, `main`, `report`, `suggestion` → Ca 5 | 7 `BaseModel`, nenhuma abstrata → A 0/7 | I = 0; D = 1,00 | 5,0,0.00,0.00,1.00 | sim |
| `tickets` | `config` → Ce 1 | `report` → Ca 1 | 0 | I = 0,50; D = 0,50 | 1,1,0.50,0.00,0.50 | sim |

Na `main`, conta de controle: `ports` é importado por 7 (`adapters.gateway`, `classification`, `extraction`, `main`, `report`, `sse`, `suggestion`), não importa ninguém (I 0) e tem 3 classes, 2 delas `Protocol` (A 2/3 = 0,67), logo D = \|0,67 + 0 − 1\| = 0,33, igual ao CSV.

### 6.3 Zona de dor da `main` e exceções

| Componente | A | I | D | Zona de dor? | Exceção justificada? |
|---|---|---|---|---|---|
| adapters.gateway | 0.00 | 0.67 | 0.33 | não | proibida (e desnecessária) |
| classification, extraction, suggestion | 0.00 | 0.67 | 0.33 | não | proibida (e desnecessária) |
| report | 0.00 | 0.80 | 0.20 | não | proibida (e desnecessária) |
| config | 0.00 | 0.00 | 1.00 | **sim** | sim: valores nomeados, nada volátil; dissolver só moveria o D para `tickets` |
| jobs | 0.00 | 0.00 | 1.00 | **sim** | sim: folha sem dependência interna, único dependente é a composição; gatilho de revisão explícito |
| schemas | 0.00 | 0.00 | 1.00 | **sim** | sim: contrato HTTP fixado pelo enunciado |
| main | 0.00 | 1.00 | 0.00 | não | — |
| ports | 0.67 | 0.00 | 0.33 | não | — |
| sse, tickets | 0.00 | 0.50 | 0.50 | não (I não é < 0,5) | — |

As perguntas do roteiro foram respondidas para cada exceção no [ADR 0001](adr/0001-metrics-and-architectural-stability.md) (revisão do Passo 16). A mais frágil é `jobs`: ela não é "estável por natureza" no sentido de um tipo de valor; é estável no sentido da fórmula (nada depende dela além da composição) e só vira problema quando o armazenamento precisar de uma segunda implementação. Declará-la exceção, com esse gatilho, foi preferido a criar um `Protocol` com uma implementação só, que o próprio ADR 0001 chama de abstração especulativa.

### 6.4 Comparação das três versões

| Dimensão | v1-coupled | v2-decoupled | main |
|---|---|---|---|
| Componentes | 9 | 10 | 12 |
| Dependências internas | 20 | 19 | 24 |
| Componentes na zona de dor | 3 (`config`, `llm`, `schemas`) | 2 (`config`, `schemas`) | 3, todos exceções (`config`, `jobs`, `schemas`) |
| Abstrações (`Protocol`/`ABC`) | 0 | 1 | 2 |
| Integrações diretas com providers | 2 SDKs em `llm`, usados pelas 4 features | 0 | 0 |
| Componente concreto do gateway | — | `adapters.gateway`, D 0,33 | o mesmo, D 0,33 |
| Isolamento das features | escolhiam provider pela função | só `ports` + `schemas` | idem (F2 com o contrato de fluxo) |
| Exceções justificadas | — | candidatas | `schemas`, `config`, `jobs` |

| Componente | D na v1 | D na v2 | D na main | Interpretação |
|---|---|---|---|---|
| llm | 0.80 | ausente | ausente | o problema real da v1, removido |
| ports | ausente | 0.00 | 0.33 | o contrato nasce sobre a Main Sequence; ganha a exceção concreta do contrato e o `Protocol` de fluxo |
| adapters.gateway | ausente | 0.33 | 0.33 | concreto, instável e substituível: onde o volátil deve estar |
| classification, extraction | 0.25 | 0.33 | 0.33 | menos dependências, mais perto do centro; piora aceita |
| suggestion | 0.25 | 0.33 | 0.33 | idem; na `main` depende do contrato de fluxo |
| report | 0.20 | 0.20 | 0.20 | troca `llm` por `ports` |
| config | 1.00 | 1.00 | 1.00 | conteúdo mudou de natureza (de volátil a valores); exceção |
| schemas | 1.00 | 1.00 | 1.00 | contrato público; exceção |
| tickets | 0.50 | 0.50 | 0.50 | inalterado |
| main | 0.00 | 0.00 | 0.00 | composição, cada vez mais instável (Ce 5 → 6 → 10) |
| sse | ausente | ausente | 0.50 | nasce com a F2 em streaming |
| jobs | ausente | ausente | 1.00 | nasce com a F3 assíncrona; exceção |

Narrativa: da v1 para a v2 saiu da zona de dor o único componente que era rígido **e** volátil (`llm`), e o lugar dele foi ocupado por uma abstração; da v2 para a `main`, a estrutura ficou igual e cresceu nas bordas (`sse`, `jobs`, mais arestas em `main`). Os custos arquiteturais novos da `main` (estado em memória, threads próprias, conexões abertas por 16 s, dependência operacional do gateway) não aparecem no gráfico: foram medidos pela borda.

## 7. Resultados dos testes

Todas as suítes rodaram em sequência, contra o ambiente do **clone limpo**, com `bash docs/homologacao/rodar_suites.sh` ([`33-suites-clone.txt`](homologacao/evidencias/33-suites-clone.txt)).

| Suíte | Finalidade | Quantidade | Aprovados | Reprovados | Ignorados | Duração |
|---|---|---|---|---|---|---|
| `tests/metrics` | unidade da ferramenta de métricas (régua) | 64 | 64 | 0 | 0 | 1,3 s |
| `tests/characterization` | regressão do contrato da v1 (versão da `main`: SSE na F2, `202`/`303` na F3, mesmos goldens) | 32 | 32 | 0 | 0 | 61 s |
| `tests/resilience` | timeout, retry, backoff, tradução de erros | 33 | 33 | 0 | 0 | 157 s |
| `tests/fallback` | fallback técnico, degradado, indisponibilidade completa, orçamento | 42 | 42 | 0 | 0 | 232 s |
| `tests/governance` | autenticação, orçamento, RPM, isolamento, contabilização, governança × resiliência | 33 | 33 | 0 | 0 | 202 s |
| `tests/execution` | F1/F4 síncronas, F2 streaming, F3 assíncrona (unidade, contrato, latência, falhas, governança) | 163 | 162 | 0 | 1 (mês, opt-in) | 690 s |
| **Total** | | **367** | **366** | **0** | **1** | ~23 min |

Além das suítes: 37 critérios do `homologar.py todos` e os critérios do `validar_relatorio.py falha-60s` aprovados no mesmo clone limpo ([`32-homologar-clone.txt`](homologacao/evidencias/32-homologar-clone.txt)); `curl -N` com relógio por linha: 1º trecho em 0,802 s e `event: end` em 16,163 s (5,0 %), 606 trechos, chamada `stream: true` ([`34-f2-curl-N.txt`](homologacao/evidencias/34-f2-curl-N.txt)). O relatório do mês (o `skip`) foi validado à parte pelo `validar_relatorio.py mensal` (`18`).

Organização por finalidade: caracterização (`tests/characterization`, regressão do contrato da v1, pela borda); unidade e contrato (`tests/metrics`, `test_*_units.py`, `test_output_contract.py`, `test_job_lifecycle.py`, `test_report_processing.py`, com o código real em processo); integração e aceitação (resiliência, fallback, governança e execução pela borda, com gateway e provider reais e sem mocks para os requisitos de tempo). Investigado: nenhum teste desabilitado; o único `skip` é o relatório do mês, opt-in (`RUN_MONTHLY_REPORT=1`) e coberto pelo `validar_relatorio.py mensal` (`18`); os testes de governança criam e apagam a própria chave (não dependem do estado das chaves de demonstração); as suítes que mudam o provider resetam antes e depois de cada teste, por isso não rodam em paralelo; as asserções conferem corpo, contagem de chamadas no `/admin/calls` e tempo, não só status.

## 8. Resiliência

| Capacidade | Timeout por tentativa | Tentativas no primário | Backoff | Tentativas alternativas | Limite total |
|---|---|---|---|---|---|
| `ticket-classification` | 3 s (mini 2 s) | 2 em `500`/`503`; 1 em timeout/`429` | 0,5 s × 2ⁿ + jitter 0–0,75 s, só no primário | equivalente 1, mini 1 | 4 chamadas; prazo da app 14 s |
| `order-extraction` | 3 s | idem | idem | equivalente 1 | 3 chamadas; 14 s |
| `reply-suggestion` | silêncio 4 s (mini 2 s) | idem, só antes do 1º trecho | idem | equivalente 1, mini 1 | 4 chamadas; silêncio 15 s, 1º trecho 15 s, total 60 s |
| `topics-report` | 12 s por lote | idem | idem | equivalente 1 | 3 chamadas por lote; 25 s por lote; job: 40 s sem progresso, lotes × 25 s + 30 s |

Amplificação: o SDK da app tem `max_retries=0`, a app não repete, e o LiteLLM zera o retry do SDK do provider nas chamadas do router; logo o número de chamadas físicas é o do gateway. Observado no `/admin/calls`: primário em `500` → 2 + 1 chamadas em todas as capacidades (`13`); primário em `timeout` → 1 + 1 (`11`, `12`); tudo fora → 4 (F1, F2) e 3 (F4) chamadas (`15`); F3 → 3 chamadas e nenhum lote depois (`17`). Na v1, a mesma falha gerava 3 chamadas por requisição e até 15 min de espera (Dor 3).

| Cenário | Status | Tempo total | Tentativas (`/admin/calls`) | Resultado | Aprovado? |
|---|---|---|---|---|---|
| F1 normal | 200 | 1,06–1,16 s | 1 no primário | contrato completo | sim |
| F1 primário em `timeout` | 200 | 4,11 s | `gpt-fake-large` 504 (cortado aos 3 s), `claude-fake-large` 200 | sucesso via fallback | sim |
| F1 fallback técnico (`500`) | 200 | 3,05 s | 2 × `gpt-fake-large` 500, `claude-fake-large` 200 | mesmo corpo do normal | sim |
| F1 sem os dois large | 200 | 2,95 s | 2 + 1 + `gpt-fake-mini` 200 | classificação pelo mini | sim |
| F4 primário em `timeout` | 200 | 4,10 s | 1 + 1 | sucesso via fallback | sim |
| F4 sem os dois large | 503 | 1,89 s | 2 + 1, mini nunca chamado | `model_unavailable` | sim |

## 9. Fallback

| Feature | Primário | Tentativas | Destino equivalente | Resultado final | Aprovado? |
|---|---|---|---|---|---|
| F1 | `openai/gpt-fake-large` | 2 × 500 | `anthropic/claude-fake-large` 200 | `200 {"category":"delivery","priority":"high"}` em 3,05 s | sim |
| F2 | `anthropic/claude-fake-large` | 2 × 500 | `openai/gpt-fake-large` 200 | `200` SSE, 606 trechos, `end`, 1º trecho em 3,02 s | sim |
| F3 | `anthropic/claude-fake-large` | 2 × 500 | `openai/gpt-fake-large` 200 | `202` → `303` em 12,2 s, `total_tickets` 137 (1 dia) | sim |
| F4 | `openai/gpt-fake-large` | 2 × 500 | `anthropic/claude-fake-large` 200 | `200 {"order_number":"#481516","product":"fone de ouvido bluetooth"}` em 2,9 s | sim |

| Feature | Mini autorizado? | Justificativa de produto | Modelo observado | Resultado esperado | Resultado observado |
|---|---|---|---|---|---|
| F1 | sim | cliente na tela; mini idêntico em 1.000/1.000 tickets e 21/21 casos | `gpt-fake-mini` 200 | `200`, mesmo contrato | `200` em 2,95 s |
| F2 | sim | atendente revisa; mini ~44% do texto, sem quebrar o contrato | `claude-fake-mini` 200 | `200` SSE com `end` | 267 trechos, 1º em 2,60 s, fim 4,53 s |
| F3 | não | agregado para decisão; procedência mista não seria visível | nenhuma chamada ao mini | `202` e `failed` com motivo, nada publicado | `failed` `model_unavailable` em 2,03 s; resultado `409` |
| F4 | não | automação sem revisão; mini errou o pedido em 150/1.000 e omitiu o produto em 192/1.000 | nenhuma chamada ao mini | `503` explícito | `503 model_unavailable` em 1,89 s |

O comportamento observado bate com a tabela de fallback do README e com o ADR 0006. As justificativas são de negócio e vêm da comparação large × mini do Passo 03/11 (`docs/fallback/evidencias/comparacao-modelos.json`), não de "o mini é mais barato".

## 10. Governança

Roteiro do README executado **literalmente** no clone limpo, com `python docs/homologacao/executar_roteiro_readme.py "Roteiro de governança" --ate "Outras verificações"` ([`31-roteiro-governanca.txt`](homologacao/evidencias/31-roteiro-governanca.txt)).

| Evidência (Budget) | Resultado observado |
|---|---|
| Chave e orçamento configurado | `governance-budget-demo`, `max_budget` 0.0004, criada pelo bootstrap (sem passo manual) |
| Preço e consumo | `x-litellm-response-cost: 0.0001375` em cada uma das 3 requisições autorizadas; `spend` 0.0004125 |
| Status da requisição recusada | `HTTP 429` |
| Motivo | `"type":"budget_exceeded"`, `Budget has been exceeded! ... Current cost: 0.0004125..., Max budget: 0.0004` (também no log do gateway, na autenticação) |
| Chamadas antes da recusa | 7 |
| Chamadas depois da recusa | 7 |
| Novas chamadas ao provider | **0** |
| Restauração | `docker compose run --rm gateway-bootstrap --reset-spend governance-budget-demo`: gasto zerado e confirmado |

| Requisição (Rate limit, `governance-rate-demo`, 3 req/min, janela fixa de 60 s) | Status | Chegou ao provider? |
|---|---|---|
| 1 | 200, `remaining-requests: 2` | sim |
| 2 | 200, `remaining-requests: 1` | sim |
| 3 | 200, `remaining-requests: 0` | sim |
| 4 | `429 Too Many Requests`, `retry-after: 60`, `"type":"throttling_error"` | **não** (contagem 10 antes e 10 depois) |
| 5 (60 s depois) | 200 | sim (a chave se recupera sozinha) |

Retry e fallback não contornam as recusas (a recusa acontece na autenticação, antes do roteador), o que os testes `test_fallback_budget.py` e `test_governance_resilience.py` verificam com o primário em falha. A credencial do helpdesk não é usada nos roteiros; a chave dela só lista as 4 capacidades (pedir um grupo interno como `ticket-classification-equivalent` com ela dá `403`).

## 11. Modos de execução e requisitos temporais

Medições pela borda (`localhost:8000`), provider em modo normal salvo indicação, um consumidor por vez. Nenhuma média esconde execução fora do limite: são mínimo e máximo.

| Feature | Cenário | Requisito | Resultado observado | Evidência | Situação |
|---|---|---|---|---|---|
| F1 | Normal | resultado completo em até 3 s | 1,06–1,16 s (9 entradas), corpo validado | `10` | aprovado |
| F1 | Primário em `timeout` | resposta em até 15 s | `200` em 4,11 s (fallback) | `11` | aprovado |
| F2 | Normal | 1º trecho em até 1,5 s | 0,812–0,828 s (3 execuções) | `10` | aprovado |
| F2 | Normal | 1º trecho antes de 50% do total | 5,0–5,1 % (total 16,13–16,15 s); 606 trechos espalhados por 15,3 s | `10` | aprovado |
| F2 | `midstream_error` | `event: error` e encerramento | 151 trechos, `event: error` `{"ticket_id","message"}` aos 4,64 s, nada depois, 1 chamada | `16` | aprovado |
| F3 | Normal | aceite em até 1 s | `202` em 2,9 ms (1 dia) e 4,9 ms (mês), com `Location` e `Retry-After: 5` | `10`, `18` | aprovado |
| F3 | Relatório mensal | 5.000 tickets | `done` em 335,6 s; `303` → `200`, `total_tickets` 5000, 15 temas; 34 × `topics` 200; 2ª leitura igual, 0 chamadas | `18` | aprovado |
| F3 | Dois providers em `error_500` | `failed` em até 60 s | `failed` `model_unavailable` com `reason` em 5,21 s (polling no `Retry-After`); 3 chamadas | `17` | aprovado |
| F4 | Provider travado (`timeout`) | resposta em até 15 s | `200` em 4,10 s (fallback) | `12` | aprovado |
| F4 | Normal | contrato e nulos legítimos | pedido + produto, só pedido, só produto e nenhum: os 4 corretos, ~1,1–1,2 s | `10` | aprovado |
| Todas | Cenários exigidos | nenhum `504` da borda | zero em todos os cenários e no clone limpo | `10`–`18`, `32` | aprovado |

Valores nulos da F4 são só os legítimos: com o modelo fora, a F4 responde `503`, nunca `{"order_number": null, "product": null}`; saída do modelo fora do contrato vira `502`. A F3 nunca publica relatório parcial, e consultar status ou resultado não chama o modelo.

## 12. Auditoria dos ADRs

| ADR | Decisão | Nível atual | Nível adequado? | Justificativa |
|---|---|---|---|---|
| 0001 | ferramenta de métrica e exceções | software | sim | como medir a estrutura interna |
| 0002 | contrato `ports` e composição | software | sim | estrutura de módulos e dependências |
| 0003 | AI Gateway LiteLLM | solução | sim | como o sistema resolve acesso a providers |
| 0004 | capacidades lógicas | solução | sim | estratégia de desacoplamento entre app e infraestrutura |
| 0005 | timeout, retry, backoff | solução | sim | política de resiliência do sistema |
| 0006 | fallback técnico e por produto | solução | sim | estratégia de disponibilidade, com decisão de produto por feature |
| 0007 | Postgres do gateway | solução | sim | serviço adicional exigido pelo orçamento por chave |
| 0008 | bootstrap das chaves | solução | sim | provisionamento do sistema; o script é detalhe de software (registrado em "Observação") |
| 0009 | política corporativa de consumo de IA | corporativa | sim | quais providers, identidade e teto por consumidor: decide qual problema a empresa aceita |
| 0010 | governança no gateway | solução | sim | aplicação executável da política 0009 |
| 0011 | modos de execução (ADR único, 4 seções) | solução | sim | como cada fluxo é entregue ao consumidor |
| 0012 | jobs em memória na app | solução | sim | estratégia de execução da F3 sem serviço novo; classes são detalhe de software |

Todos têm contexto, opções consideradas, decisão, consequências e evidência. Cobertura mínima: gateway (0003), capacidades (0004), execução (0011, com as perguntas da árvore em cada seção), fallback (0006, com evidência por feature), governança (0009, 0010, 0007, 0008), métrica com exceções (0001), um ADR por serviço adicional (0007 `gateway-db`, 0008 `gateway-bootstrap`).

**Consistência entre decisões, código e comportamento.**

| Decisão | ADR | Código ou configuração | Evidência | Consistente? |
|---|---|---|---|---|
| mini proibido na F3 e F4 | 0006 | `fallbacks` sem `-degraded` para `order-extraction` e `topics-report` | `14`: nenhuma chamada ao mini | sim |
| no máximo 2 tentativas no primário | 0005, README | `InternalServerErrorRetries: 1` | `13`: 2 chamadas | sim |
| jobs em memória, sem serviço novo | 0012 | `JobStore` com `OrderedDict` + lock; compose sem fila | `docker compose config --services` | sim |
| app só conhece capacidades lógicas | 0004 | `CAPABILITY = "..."` nas features | `07`: grep vazio | sim |
| falha no meio do stream encerra, sem nova geração | 0011, 0006 | `sse.reply_events`; gateway só troca antes do 1º trecho | `16`: 1 chamada, `error`, sem `end` | sim |
| nada longo antes do aceite da F3 | 0011, 0012 | `POST` só valida e admite | `202` em 2,9–4,9 ms | sim |
| recusa de governança sem retry nem fallback | 0010 | recusa na autenticação | `31`: contagem igual | sim |
| app usa chave virtual, nunca a master | 0009, 0010 | `compose.yaml`: `GATEWAY_API_KEY: ${HELPDESK_GATEWAY_KEY}` | `07`, `30` | sim |

Contradições encontradas e corrigidas na documentação (nenhuma no código): ver seção 15.

## 13. Auditoria do README

As dez seções existem, na ordem do enunciado: Visão geral (2 parágrafos), Diagnóstico da v1 (histórico, preservado), Como rodar (comando obrigatório numa linha, pré-requisitos, testes, métricas, restauração), Métrica (três gráficos, leitura, exceções, componente do gateway identificado), Tabela de capacidades (limites por destino separados), Tabela de fallback (medida neste passo), Fluxos (`curl` exato de cada modo), Troca de modelo (roteiro executado neste passo), Roteiro de governança (executado literalmente no clone limpo) e Mapa de decisões (ADR, nível, decisão, resumo, link). Links relativos conferidos: todos os arquivos citados existem.

## 14. Docker Compose, diretórios protegidos e segurança

| Serviço | Responsabilidade | Requisito atendido | ADR |
|---|---|---|---|
| `provider-fake` | providers simulados e `/admin` | base do desafio (não alterado) | — |
| `edge` | borda nginx, 30 s | base do desafio (não alterado) | — |
| `app` | helpdesk FastAPI | requisitos 1–6 | 0002, 0011, 0012 |
| `gateway` | AI Gateway | requisito 5 | 0003, 0004, 0005, 0006, 0010 |
| `gateway-db` | chaves virtuais e gasto | governança mínima (orçamento por chave exige persistência) | 0007 |
| `gateway-bootstrap` | cria as chaves sem passo manual | "as chaves precisam ser criadas sem passo manual" | 0008 |

Imagens públicas com versão fixa; `LITELLM_LOCAL_MODEL_COST_MAP=True` evita buscar dados na internet ao subir; nenhum `env_file`; healthchecks reais (`/health` da app, `/health/readiness` do gateway, que inclui o banco, `pg_isready`); dependências por `service_healthy` e `service_completed_successfully`. Nenhum arquivo local não versionado é necessário além do `.env`, copiado do `.env.example`.

Diretórios protegidos: `git diff a1aedd7 HEAD -- provider-fake/ edge/ data/` vazio; `git status` sem alteração nesses diretórios; `proxy_read_timeout 30s` intacto; `data/tickets.jsonl` com o mesmo blob do repositório base (`2170d25d`) e 5.000 linhas (`02`). A comparação é com o repositório base, não com a v2.

Segurança ([`20-seguranca-publicacao.txt`](homologacao/evidencias/20-seguranca-publicacao.txt)): `.env` nunca foi versionado e está no `.gitignore`; nenhum arquivo gerado, dump, log ou dependência rastreado; nenhum padrão de segredo real (`sk-` longo, AWS, GitHub, chaves privadas) em todo o histórico. Os valores `sk-*-local-0001`, `sk-fake-openai-0001`, `sk-ant-fake-0001` e `litellm-local-0001` são credenciais fictícias do simulador e do ambiente local, necessárias para o clone limpo subir sem passo manual; não dão acesso a nada fora do compose.

## 15. Não conformidades

| ID | Problema | Classificação | Requisito afetado | Correção | Situação |
|---|---|---|---|---|---|
| NC-01 | `metrics/results/main.csv` e `main.png` não existiam | crítica | ME1, ME4 | medição oficial da `main` gerada e versionada | corrigida |
| NC-02 | ADR 0001 sem decisão final sobre as exceções da `main` (`config`, `schemas`, `jobs` pendentes) | crítica | ME4 | revisão do Passo 16 com as três exceções, alternativas e gatilho de revisão | corrigida |
| NC-03 | README mandava medir o código atual com `--name v2-decoupled`, o que sobrescreveria a medição histórica da v2 | relevante | ME1, integridade | comandos passam a usar `--name main` e `--output-dir` temporário para reproduzir | corrigida |
| NC-04 | README sem o comando obrigatório numa linha (`cp ... && docker compose up -d --build --wait`) | relevante | RC2 | seção "Como rodar 1" reescrita | corrigida |
| NC-05 | Troca de modelo no README usava `docker compose restart gateway && docker compose up -d --wait`; o `up` reexecuta o bootstrap e não é "reiniciar só o gateway" | relevante | GW3 | roteiro novo, executado: `restart gateway` + espera pela prontidão; registro de `RestartCount` da app | corrigida |
| NC-06 | README dizia "em construção", contagens antigas (`40`, `57`, `32 passed`), "a F3 assíncrona ainda é hipótese" e link para `docs/streaming/checkpoint-passo-14.md`, que não existe | relevante | RC1 | textos e contagens atualizados; o link foi removido (o checkpoint do Passo 14 nunca foi escrito, e não foi fabricado agora) | corrigida |
| NC-07 | Linha `Nível:` dos ADRs 0008 e 0012 com comentário entre parênteses | melhoria | AD1 | linha exata `- Nível: solução` e a observação numa linha própria | corrigida |
| NC-08 | Tabela de fallback com tempos e caminho de evidência do Passo 11 e colunas diferentes das pedidas | relevante | GW6, RC1 | tabela refeita com as colunas pedidas e a medição deste passo | corrigida |
| NC-09 | Visão geral com tabela de pendências e mais de dois parágrafos; seções fora da ordem do enunciado | melhoria | RC1 | reescrita em dois parágrafos; seções reordenadas | corrigida |
| NC-10 | A versão homologada ainda não é um commit publicado | bloqueante para a entrega | PB1 | commit e push pelo Igor como `6bb1e53`; clone limpo repetido a partir do fork publicado (seção 17) | corrigida |
| L-01 | Tarefas da F3 em memória: perdidas num reinício; um processo só | limitação conhecida | — | fora do escopo do enunciado; ADR 0012 | aceita |
| L-02 | Gateway é dependência única de todas as features | limitação conhecida | — | ADR 0003; HA do gateway é evolução futura | aceita |
| L-03 | Experimentos com simulador determinístico, um host, um consumidor por vez | limitação conhecida | — | seção 16 | aceita |

Nenhuma correção tocou `app/`, `gateway/`, `compose.yaml` ou `tests/`, então não houve regressão de código a revalidar; as suítes inteiras rodaram mesmo assim no clone limpo (seção 7), e a medição da `main` corresponde ao `app/` final.

## 16. Limitações e limites de generalização

1. O provider-fake é determinístico e tem latência fixa: "mini igual ao large na F1" vale para o simulador, não para modelos reais. Em produção, a decisão do ADR 0006 precisaria de avaliação contínua de qualidade.
2. Latências medidas num único host, sem rede real entre os serviços e com um consumidor por vez; acima de ~40 fluxos simultâneos o 1º trecho da F2 passa de 1,5 s (medido no Passo 14).
3. O gasto do LiteLLM é gravado em lote (10–15 s): uma recusa de orçamento pode vir uma requisição depois do teto.
4. Fluxos interrompidos da F2 são subcontados no gateway (entrada + 1 token).
5. Desistir não é cancelar em F1/F4: a chamada em andamento no gateway termina mesmo depois do `503` por prazo.
6. Trocar o modelo no gateway exige um restart de ~9 s do gateway, durante o qual as features respondem `503`.
7. A homologação usou o cache local de imagens e de build do Docker; um avaliador com Docker vazio vai baixar as imagens públicas na primeira subida.

## 17. Resultado final

**Critérios de aceite do enunciado: 33 de 33 aprovados.** Os 32 critérios técnicos (seção 5, grupos DC, ME, PR, GW, FX, AD, RC) foram aprovados sobre a candidata, com evidência reproduzível produzida neste passo, inclusive num clone limpo. O critério de publicação (PB1) foi fechado quando a candidata foi commitada e publicada como `6bb1e53`, que é o `origin/main` do fork.

| Grupo | Critérios obrigatórios | Aprovados | Reprovados | Pendentes |
|---|---|---|---|---|
| Diagnóstico e caracterização | 4 | 4 | 0 | 0 |
| Métricas | 5 | 5 | 0 | 0 |
| Refatoração | 2 | 2 | 0 | 0 |
| Gateway | 3 | 3 | 0 | 0 |
| Resiliência (fallback técnico) | 1 | 1 | 0 | 0 |
| Fallback (dois large fora) | 1 | 1 | 0 | 0 |
| Governança | 1 | 1 | 0 | 0 |
| Fluxos | 7 | 7 | 0 | 0 |
| ADRs | 4 | 4 | 0 | 0 |
| Documentação | 1 | 1 | 0 | 0 |
| Integridade | 3 | 3 | 0 | 0 |
| Publicação | 1 | 1 | 0 | 0 |
| **Total** | **33** | **33 (100 %)** | **0** | **0** |

**Publicação e verificação pós-push (2026-11-28, 19:40–20:40 UTC).** O Passo 16 foi commitado e publicado como `6bb1e53`. `git ls-remote origin` mostra `refs/heads/main` = `6bb1e53` e as tags nos mesmos objetos das locais (`v1-coupled` → `8028305`, `v2-decoupled` → `b637c5a`). O fork responde sem credencial, ou seja, é público. Entre `38c0b1e` e `6bb1e53` nada mudou em `app/`, `gateway/`, `compose.yaml` ou `tests/`. Depois do push, a verificação foi repetida num clone novo do fork, em diretório temporário e com projeto compose próprio:

| Verificação | Resultado |
|---|---|
| `cp .env.example .env && docker compose up -d --build --wait` + `curl localhost:8000/health` | sobe em 28 s, `HTTP/1.1 200 OK`, `gateway-bootstrap` `Exited (0)` |
| `bash docs/homologacao/rodar_suites.sh` | métricas 64, caracterização 32, resiliência 33, fallback 42, governança 33, execução 162 (+1 opt-in); nenhuma falha |
| `homologar.py todos` | todos os critérios `OK`: F1 ≤ 3 s, F2 com 1º trecho em 0,81 s (5 % do total), F3 `202` em 2 ms, timeout da F1/F4 → `200` em 4,1 s, fallback técnico com ≤ 2 tentativas no primário nas 4 capacidades, dois `large` fora conforme a tabela, `midstream_error` → `event: error`, nenhum `504` da borda |
| `validar_relatorio.py mensal` e `falha-60s` | mês `done` em 335,6 s, `total_tickets` 5000, 34 chamadas `topics` 200; com os dois providers fora, `failed` com motivo em 5,2 s; nenhum `504` |
| Roteiro de governança do README | recusa por orçamento (`budget_exceeded`) e por RPM (`429`, `Retry-After: 60`) com a contagem do `/admin/calls` inalterada (3 → 3, 6 → 6) |
| Troca de modelo do README | `ticket-classification` passou de `gpt-fake-large` para `claude-fake-large` com `restart` só do gateway; o container da app manteve o mesmo Id, o mesmo início e `RestartCount=0` |
| Tag `v2-decoupled` num clone do fork | sobe, health 200, caracterização `32 passed`, `app` só com `GATEWAY_URL` e `GATEWAY_API_KEY`, greps vazios, só modelos `large` no `/admin/calls` |

Nenhuma tag nova é necessária; as duas tags existentes não mudam.

## 18. Retrospectiva arquitetural

| Problema inicial | Decisão adotada | Evidência de melhoria | Trade-off | Limitação remanescente |
|---|---|---|---|---|
| Relatório do mês morria no `504` e o trabalho seguia órfão (Dor 1) | F3 em Asynchronous Request-Reply com jobs em memória (0011, 0012) | `202` em 4,9 ms; `done` em 335,6 s; `failed` em 5,2 s com tudo fora | estado no processo, threads próprias, polling | perdido num reinício; um processo só |
| Atendente 16 s diante de tela vazia (Dor 2) | F2 em SSE ponta a ponta (0011) | 1º trecho 0,82 s (era 15,96 s) | conexão aberta 16 s; erro vira evento | sem retomada de texto parcial; ~40 fluxos simultâneos |
| Provider fora derrubava metade do helpdesk (Dor 3) | gateway com timeout, retry único, fallback técnico e mini por produto (0005, 0006) | `500` no primário → 200 pelo equivalente nas 4 capacidades; nenhum `504` | falha persistente mais lenta (~2–4 s em vez de ~1,2 s); gateway como dependência única | sem circuit breaker; sem HA do gateway |
| Trocar modelo exigia deploy (Dor 4) | capacidades lógicas no gateway (0003, 0004) | troca F1 openai → anthropic com restart só do gateway, app intacta | uma peça a mais para operar | restart do gateway causa ~9 s de indisponibilidade |
| Chaves de provider na app; nenhum controle de gasto | chaves virtuais, preço, orçamento e RPM no gateway (0009, 0010), banco e bootstrap (0007, 0008) | recusa antes do provider com contagem igual | dois serviços a mais | gasto gravado em lote |
| Acoplamento estrutural (`llm`, `config`) | DIP com `ports` + adapter único (0002), medido (0001) | `llm` (D 0,80) removido; `ports` sobre a Main Sequence | features com D um pouco pior | a métrica não vê a dependência em execução |

O que mudou de opinião ao longo do caminho: o retry, que nasceu implícito em três camadas, passou a ter um dono só (Passo 08/10); a F2 travada, aceita como limitação no Passo 11, foi resolvida pelo timeout de silêncio do streaming (Passo 14); `config`, recusado como exceção no Passo 05, virou exceção no Passo 16 porque o conteúdo mudou de natureza. O agente de IA produziu código aceito em todos os incrementos, mas só porque cada um foi julgado por testes, métrica e revisão do diff, nunca pela própria explicação do agente. Em produção, mudariam: persistência das tarefas e workers fora da app, gateway em alta disponibilidade com contadores compartilhados, observabilidade com tracing, gestão de segredos, avaliação contínua da qualidade do mini e testes de carga.

### Evoluções futuras (não implementadas)

| Evolução | Problema que resolveria | Pré-requisito | Benefício | Complexidade |
|---|---|---|---|---|
| Persistência durável das tarefas (Postgres/Redis) | jobs perdidos num reinício | porta `JobStore` (gatilho do ADR 0001) | relatórios sobrevivem a deploy | média |
| Workers distribuídos e fila | um processo só; capacidade fixa | persistência acima | escala horizontal da F3 | alta |
| Alta disponibilidade do gateway | ponto único de dependência | contadores de RPM e gasto compartilhados (Redis) | features sobrevivem à queda de um gateway | média |
| Observabilidade (OpenTelemetry, tracing distribuído) | "quem atendeu e quanto demorou" depende do `/admin/calls` do simulador | instrumentar app e gateway | diagnóstico em produção | média |
| Circuit breaker | falha persistente ainda paga tentativas | métricas de erro por destino | menos latência sob falha longa | baixa (o LiteLLM tem cooldown) |
| Gestão de segredos | chaves em `.env` | cofre (Vault, secret manager) | rotação e auditoria | média |
| Avaliação contínua de qualidade dos modelos | decisão do mini baseada no simulador | conjunto de referência e métricas por tarefa | fallback inferior com evidência atual | alta |
| Guardrails e proteção contra prompt injection | texto do cliente vai direto ao prompt | política de conteúdo | segurança | média (fora do escopo deste desafio) |
| Cache e RAG | custo e contexto | casos de uso definidos | custo e qualidade | média (fora do escopo deste desafio) |
| Model routing por custo/latência | um destino fixo por capacidade | métricas de qualidade | custo | média |
| Testes de carga | limites medidos com um consumidor | ambiente dedicado | capacidade conhecida | média |
| CI/CD com as fitness functions | homologação manual | runner com Docker | regressão arquitetural detectada no PR | baixa |

Classificação: requisitos entregues são os da seção 5; limitações aceitas são L-01 a L-03; dívida técnica conhecida é a subcontagem de fluxo interrompido e a margem de 1 s entre o prazo de 14 s e os 15 s exigidos; tudo na tabela acima é evolução futura, e cache, RAG e guardrails são explicitamente fora do escopo do enunciado.
