# Dossiê de aprendizado: da integração frágil à arquitetura resiliente

Registro permanente do projeto, escrito no Passo 16 para ser relido depois. Ele não repete as evidências (que estão nos relatórios de cada passo e em [final-validation.md](final-validation.md)); ele organiza o que foi aprendido, onde foi usado e como reaproveitar em outros sistemas.

## 1. Linha do tempo

```mermaid
timeline
    title Evolução do helpdesk (commits na main)
    section Fase 1 · Investigação
      Passo 01-02 : ab53bae diagnóstico das 4 dores pela borda
      Passo 03 : bf5df3b large x mini nas 4 tarefas
      Passo 04 : 8028305 caracterização (32 testes) e tag v1-coupled
    section Fase 2 · Métricas e refatoração
      Passo 05 : 13fc247 ferramenta Ca Ce I A D (AST)
      Passo 06 : b3fdeb2 plano de refatoração
      Passo 07 : 6efadeb AI Gateway (LiteLLM)
      Passo 08 : 4a3447a piloto da F1 com agente
      Passo 09 : b637c5a refatoração completa e tag v2-decoupled
    section Fase 3 · Resiliência e governança
      Passo 10 : 062b25f timeout, retry e backoff
      Passo 11 : ce6c041 fallback técnico e por produto
      Passo 12 : 8227f5a chaves virtuais, budget e RPM
    section Fase 4 · Modos de execução
      Passo 13 : a7650bc F1 e F4 síncronas com prazo
      Passo 14 : 2ca9462 F2 em streaming SSE
      Passo 15 : 38c0b1e F3 Asynchronous Request-Reply
    section Fase 5 · Homologação
      Passo 16 : medição final, ADRs, README e homologação
```

| Passo | Pergunta que respondeu | Resposta curta |
|---|---|---|
| 01–02 | Onde a dor mora? | Em quatro lugares de `app/`: lotes síncronos (F3), resposta não incremental (F2), SDK sem timeout e provider fixo (F1–F4), modelo literal no código |
| 03 | O modelo barato serve? | Depende da tarefa: idêntico na classificação, mais curto na sugestão, errado na extração (150/1.000 pedidos) |
| 04 | Como mudar sem quebrar? | Testes de caracterização pela API, com golden masters dos corpos |
| 05 | Como medir acoplamento sem opinião? | Ca, Ce, I, A, D por análise estática, régua fixa |
| 06 | O que mudar e em que ordem? | Plano com componentes-alvo, critério de pronto e piloto |
| 07 | Quem fala com o provider? | Um gateway self-hosted com capacidades lógicas |
| 08 | O plano sobrevive ao código? | Piloto na F1; o plano foi revisado (1.1) com o que o piloto mostrou |
| 09 | Escala? | As outras três features com a mesma mudança, aceita por testes e métrica |
| 10–11 | E quando o provider falha? | Timeout por tentativa, retry só no transitório, fallback para o large equivalente, mini só onde o produto aceita |
| 12 | Quem pode gastar quanto? | Chave virtual por consumidor, preço por modelo, orçamento e RPM antes do provider |
| 13–15 | Como cada feature deve ser entregue? | Pelo consumidor: síncrono (F1, F4), streaming (F2), assíncrono (F3) |
| 16 | Dá para provar tudo isso a um estranho? | Matriz de rastreabilidade, roteiros executáveis e clone limpo |

## 2. Conceitos centrais por área

Cada linha: o conceito, onde ele apareceu no projeto, a decisão que ele sustentou, uma evidência e como levar para outro sistema.

### 2.1 Arquitetura de software

| Conceito | No projeto | Decisão | Evidência | Em outro sistema |
|---|---|---|---|---|
| Acoplamento aferente/eferente (Ca/Ce) | `llm` tinha Ca 4: as 4 features dependiam dos SDKs | remover `llm` e introduzir `ports` | `v1-coupled.csv` × `v2-decoupled.csv` | procure o componente concreto com Ca alto que carrega tecnologia volátil |
| Instabilidade e abstração (I, A) | `ports` ficou com I 0 e A 1: estável e abstrato | features dependem do contrato | `v2-decoupled.png` | dependa na direção da estabilidade, e torne abstrato o que é estável |
| Main Sequence, Zona de Dor, Zona de Inutilidade | `config`, `schemas`, `jobs` na zona sem rigidez real | exceções justificadas, sem import artificial | ADR 0001, revisão do Passo 16 | D alto pede investigação, não conserto automático |
| DIP / Portas e Adaptadores | `ports.LanguageModel` + `adapters.gateway` | só `main` conhece o concreto | aresta única `main → adapters.gateway` | o detalhe (SDK, banco, fila) fica atrás de uma porta escrita na linguagem do domínio |
| Composition Root | `main.py` monta adapter, jobs e rotas | ponto único de dependência concreta | `main` com Ca 0 e I 1 | instabilidade máxima é saudável no ponto de composição |
| SDP / SAP | 24 arestas da `main`, todas na direção do mais estável | aceitar D pior nas features (0,25 → 0,33) | ADR 0001, Passo 09 | a métrica pode piorar por um bom motivo; explique pelo código |

### 2.2 Engenharia de software

| Conceito | No projeto | Decisão | Evidência | Em outro sistema |
|---|---|---|---|---|
| Testes de caracterização (Feathers) | 32 testes pela borda, corpos fixados | a mesma suíte nas duas tags | `git diff v1-coupled v2-decoupled -- tests/characterization/` vazio; 32/32 nas duas | antes de refatorar legado, fixe o que ele faz, não o que deveria fazer |
| Refatoração × reescrita | `app/` evoluiu, não foi refeito | mudança de contrato só depois da v2 | OpenAPI idêntico na v2 | separe "mudar estrutura" de "mudar comportamento" em marcos distintos |
| Desenvolvimento incremental com piloto | F1 primeiro, depois F4, F2, F3 | revisão 1.1 do plano | `docs/piloto/` | um piloto barato mostra o que o plano errou antes de escalar |
| Agente de IA avaliado deterministicamente | 5 handoffs; aceitar só com testes verdes e métrica explicável | proposta antes da implementação | `docs/v2/handoffs/` | não peça ao agente para julgar o próprio trabalho |
| Fitness functions | FF1–FF12 do plano, greps e contagens | verificar o que a métrica não vê | `docs/refactoring-plan.md` §16 | transforme uma regra de arquitetura em comando que falha |

### 2.3 Inteligência Artificial

| Conceito | No projeto | Decisão | Evidência | Em outro sistema |
|---|---|---|---|---|
| Tokens, preço e janela de contexto | lote de 150 tickets (6.711 tokens) cabe em 8.000 | 34 lotes no mês; custo US$ 0,85 | `docs/assincrono/evidencias/04-mensal.json` | a janela define a forma da carga; o preço define o orçamento |
| Geração progressiva (TTFT × total) | TTFT 0,8 s, geração 16 s | F2 em streaming | 1º trecho 0,82 s | a latência percebida é a do primeiro token, se você entregar |
| Capacidade lógica | `ticket-classification` em vez de `gpt-fake-large` | troca de modelo só no gateway | `08-troca-de-modelo.txt` | nomeie o que a aplicação precisa, não quem entrega |
| Degradação de qualidade | mini: igual na F1, curto na F2, errado na F4 | mini por feature (ADR 0006) | `docs/fallback/evidencias/comparacao-modelos.json` | "uma resposta pior é melhor que nenhuma?" é pergunta de produto |
| AI Gateway | LiteLLM Proxy com chaves, preço, retry e fallback | ponto único de política | ADR 0003 | centralize credencial, custo e resiliência, e aceite a nova dependência |

### 2.4 Sistemas distribuídos

| Conceito | No projeto | Decisão | Evidência | Em outro sistema |
|---|---|---|---|---|
| Timeout por tentativa e deadline | 3 s por tentativa, 14 s na app, 30 s na borda | o timeout mais curto da cadeia manda | F1 com primário travado: 4,1 s | escreva a cadeia de timeouts de fora para dentro |
| Retry limitado e amplificação | SDK 3 × 3 tentativas na v1; `max_retries=0` na app e 1 retry no gateway | um único dono do retry | `/admin/calls`: 2 + 1 chamadas | retries em camadas se multiplicam |
| Backoff com jitter | 0,5 s × 2ⁿ + jitter no gateway | só no primário | ADR 0005 | espalhe as tentativas para não sincronizar clientes |
| Fallback | large do outro provider | técnico em todas as capacidades | `13-fallback-tecnico.json` | fallback para um equivalente é infraestrutura; para um inferior, é produto |
| Falha parcial | erro no meio do stream | `event: error`, sem nova geração | `16-f2-midstream.json` | depois que o status saiu, o erro vai dentro do corpo |
| Acoplamento temporal | relatório de 5,6 min contra borda de 30 s | Asynchronous Request-Reply | `202` em ms | se ninguém espera, não prenda a conexão |
| Concorrência e backpressure | 2 workers + 4 na fila; 7º recebe `503` | recusar em vez de enfileirar sem fim | `docs/assincrono/evidencias/12b-capacidade.json` | capacidade explícita é uma resposta, fila infinita é um incidente adiado |

### 2.5 Governança

| Conceito | No projeto | Decisão | Evidência | Em outro sistema |
|---|---|---|---|---|
| Virtual keys por consumidor | `helpdesk-app`, `governance-budget-demo`, `governance-rate-demo` | a app nunca vê chave de provider nem master key | `docker compose exec app env` | uma identidade por aplicação e finalidade |
| FinOps: preço e contabilização | preço por token no destino de cada modelo | custo = modelo que de fato respondeu | `x-litellm-response-cost` | sem preço configurado o orçamento nunca estoura |
| Budget e rate limiting | recusa antes do provider, sem retry nem fallback | `/admin/calls` não aumenta | roteiro de governança | uma recusa de política não é falha transitória |
| Provisionamento automatizado | `gateway-bootstrap` idempotente | nenhum passo manual | clone limpo | o que precisa de clique não é reproduzível |

### 2.6 Padrões de execução

| Padrão | Feature | Pergunta da árvore | Custo aceito |
|---|---|---|---|
| Request-Response síncrono | F1, F4 | alguém espera agora e cabe no orçamento | thread presa até 14 s no pior caso |
| Streaming (SSE) | F2 | alguém espera, não cabe inteiro, mas é consumível aos poucos | status `200` já enviado: erro vira evento; conexão aberta 16 s |
| Asynchronous Request-Reply (jobs, workers, máquina de estados, polling) | F3 | ninguém espera e não cabe na borda | estado em memória, perdido no reinício; capacidade fixa |

### 2.7 Avaliação arquitetural

| Conceito | No projeto |
|---|---|
| ADR e níveis (corporativa, solução, software) | 12 ADRs; 0009 corporativo, 0001/0002 software, o resto solução |
| Trade-offs e quality attributes | latência percebida × conexão aberta (F2); capacidade × estado (F3); disponibilidade × correção (F4) |
| Fitness functions | `homologar.py`, `validar_relatorio.py`, greps de isolamento |
| Verificação × validação × homologação | ver [final-validation.md](final-validation.md), seção 2 |
| Rastreabilidade | matriz requisito → ADR → código → teste → evidência |
| Reprodutibilidade | clone limpo, um comando, nenhum passo manual |

## 3. Revisões, erros encontrados e soluções

| Quando | O que deu errado ou mudou | Como foi descoberto | Solução |
|---|---|---|---|
| Passo 05 | regex não serve para imports | casos de teste com aliases e imports multilinha | AST, com 64 testes da ferramenta |
| Passo 08 | a FF6 não via imports relativos | o adapter não aparecia na busca | buscar a linha de import (plano 1.1) |
| Passo 08 | o retry mudou de dono sem ninguém decidir | `/admin/calls` com chamadas extras | `max_retries=0` no SDK; retry só no gateway (ADR 0005) |
| Passo 10 | falha persistente passou de 1,2 s para 4 s | sondas de latência | aceito como custo do backoff; prazo global de 14 s |
| Passo 11 | F2 travada estourava 25 s com cadeia órfã | experimento com `timeout` | resolvido no Passo 14 com timeout de silêncio no fluxo |
| Passo 12 | gateway calcula custo zero sem preço | orçamento que nunca estourava | preço por destino em `gateway/config.yaml` |
| Passo 13 | saída do modelo fora do contrato virava `200` com lixo | 25 casos de contrato | `502` explícito; nunca `null` fictício na F4 |
| Passo 14 | custo do fallback em fluxo não era contado | comparação com `/admin/calls` | `include_usage` no adapter |
| Passo 14 | desconexão do atendente não fechava o fluxo | experimento de desconexão | `BackgroundTask(events.close)` |
| Passo 16 | README com comandos e contagens desatualizados, link quebrado, linha `Nível:` com comentário | auditoria do avaliador independente | README reescrito nas 10 seções; ADRs com a linha exata |

## 4. Trade-offs aceitos

1. O gateway desacopla a app dos providers e vira a dependência operacional de todas as features (ADR 0003).
2. Retry e fallback deixam a falha persistente mais lenta (4 s em vez de 1,2 s), em troca de recuperar a transitória (ADR 0005).
3. O mini atende F1 e F2 sem os large; F3 e F4 preferem falhar a errar em silêncio (ADR 0006).
4. Streaming muda a espera percebida, não o tempo total, e transforma erro em evento (ADR 0011).
5. Jobs em memória: simples e sem serviço novo, mas perdidos num reinício e limitados a um processo (ADR 0012).
6. Exceções na métrica (`config`, `jobs`, `schemas`) em vez de abstrações sem uso (ADR 0001).

## 5. Aplicações em outros sistemas

- **Qualquer integração com terceiros voláteis** (pagamento, frete, mensageria): porta no domínio, adapter único, credencial fora da aplicação, timeout e retry com um único dono.
- **Qualquer operação longa disparada por HTTP**: pergunte quem espera. Se ninguém, `202` + status + resultado; se alguém e o resultado é incremental, stream.
- **Qualquer refatoração de legado**: caracterização antes, métrica como juiz junto com testes, piloto antes de escalar, plano que aceita ser revisado.
- **Qualquer plataforma compartilhada**: identidade por consumidor, limite e orçamento com recusa antes do recurso caro, provisionamento como código.

## 6. Questões para revisão

1. Por que `I = 0` em `jobs` não significa que ele seja difícil de mudar?
2. Que evidência mostra que o retry não se multiplica entre app, SDK e gateway?
3. Qual pergunta da árvore de decisão separa a F2 da F3?
4. Por que o fallback para o mini é decisão de produto e não de infraestrutura?
5. O que o `/admin/calls` prova numa recusa por orçamento que o `429` sozinho não prova?
6. Por que um clone limpo é diferente de `docker compose down && up`?
7. Que dependência nova o gateway criou, e como ela aparece (ou não) na métrica?
8. Em que condição `jobs` deixaria de ser exceção e precisaria de uma porta?
9. Por que a F4 não pode devolver `{"order_number": null, "product": null}` quando o modelo está fora?
10. O que mudaria para rodar duas réplicas da app?

## 7. Referências de estudo

- Robert C. Martin, *Clean Architecture* (cap. 13–14: princípios de componentes, Main Sequence).
- Mark Richards e Neal Ford, *Fundamentals of Software Architecture* (características, trade-offs, ADRs).
- Neal Ford et al., *Building Evolutionary Architectures* (fitness functions) e *Software Architecture: The Hard Parts*.
- Michael Feathers, *Working Effectively with Legacy Code* (testes de caracterização).
- Michael Nygard, *Release It!* (timeouts, retries, bulkheads) e "Documenting Architecture Decisions" (ADRs).
- Martin Kleppmann, *Designing Data-Intensive Applications* (falhas parciais, filas, idempotência).
- Gregor Hohpe e Bobby Woolf, *Enterprise Integration Patterns*; Microsoft, padrão *Asynchronous Request-Reply*.
- Google, *Site Reliability Engineering* (retries, deadlines, overload).
- Simon Brown, C4 Model.
- Documentação do LiteLLM Proxy (virtual keys, budgets, router, fallbacks) e do FastAPI (`StreamingResponse`, `lifespan`).
