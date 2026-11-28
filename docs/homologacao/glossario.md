# Glossário consolidado (Passos 01 a 16)

Os glossários de cada passo continuam nas pastas deles (`docs/*/glossario.md`). Este reúne os termos que atravessam o projeto, com a definição, onde o termo aparece no helpdesk, um exemplo concreto e a decisão relacionada.

| Termo | Definição | Aplicação no projeto | Exemplo | Decisão |
|---|---|---|---|---|
| Acoplamento | grau em que mudar um componente obriga outro a mudar | as 4 features dependiam de `llm` e dos SDKs | trocar o provider da F1 exigia editar `classification.py` | ADR 0002 |
| Coesão | grau em que as responsabilidades de um componente pertencem juntas | `jobs` junta estado, armazenamento e executor do mesmo padrão | `report` não sabe que roda em background | ADR 0012 |
| Ca (acoplamento aferente) | quantos componentes internos importam este | `ports` tem Ca 7 | `config` tinha Ca 6 na v1 | ADR 0001 |
| Ce (acoplamento eferente) | quantos componentes internos este importa | `main` tem Ce 10 | `adapters.gateway` tem Ce 2 (`config`, `ports`) | ADR 0001 |
| Instabilidade (I) | Ce / (Ca + Ce): 0 = difícil de mudar, 1 = fácil | `adapters.gateway` I 0,67 | `schemas` I 0 | ADR 0001 |
| Abstração (A) | classes `Protocol`/`ABC` ÷ total de classes | `ports` A 0,67 | a v1 tinha A 0 em tudo | ADR 0001 |
| Distância da Main Sequence (D) | \|A + I − 1\|: afastamento do equilíbrio | features D 0,33 | `llm` D 0,80 | ADR 0001 |
| Main Sequence | reta A + I = 1, onde estabilidade e abstração se equilibram | `ports` (v2) e `main` sobre ela | gráficos em `metrics/results/` | ADR 0001 |
| Zona de Dor | concreto e estável (A < 0,5, I < 0,5, D ≥ 0,5): difícil de mudar e muito usado | `llm` na v1; `config`, `jobs`, `schemas` na `main` | `llm` saiu na v2 | ADR 0001 |
| Zona de Inutilidade | abstrato e instável: abstração que ninguém usa | nenhum componente; vigiada ao aceitar `Protocol` novo | um `Protocol JobStore` sem segunda implementação cairia perto dela | ADR 0001 |
| Exceção estável por natureza | componente na zona de dor sem rigidez real, declarado com justificativa | `schemas`, `config`, `jobs` | `jobs` só é usado pela composição | ADR 0001 |
| SDP (Stable Dependencies Principle) | dependa na direção da estabilidade | 24 arestas da `main` apontam para o mais estável | features → `ports` | ADR 0002 |
| SAP (Stable Abstractions Principle) | o que é estável deve ser abstrato | `ports` estável e abstrato | `llm` estável e concreto violava | ADR 0002 |
| DIP (inversão de dependência) | módulos de política dependem de abstrações, não de detalhes | features dependem de `LanguageModel` | o SDK fica só no adapter | ADR 0002 |
| Portas e adaptadores | a porta é escrita na linguagem do domínio; o adapter traduz para a tecnologia | `ports` + `adapters.gateway` | `complete(capability, prompt)` | ADR 0002 |
| Composition Root | o único lugar que conhece as implementações concretas e as monta | `main.py` | `GatewayLanguageModel()` criado e injetado | ADR 0002 |
| Teste de caracterização | fixa o comportamento atual, certo ou errado, antes de mudar a estrutura | 32 testes pela borda | goldens em `tests/characterization/expected/` | Passo 04 |
| Golden master | saída real gravada usada como valor esperado | sugestão de 2.606 bytes da F2 | `reply_suggestion_TK-00042.json` | Passo 04 |
| Refatoração | mudar estrutura sem mudar comportamento externo | v1 → v2 com a mesma suíte | OpenAPI idêntico na v2 | ADR 0002 |
| Piloto | aplicar a estratégia num componente antes de escalar | F1 no Passo 08 | plano revisado para 1.1 | plano §23 |
| Handoff para agente | entrega ao agente de contexto, escopo, restrições e critérios verificáveis | 5 handoffs no Passo 09 | `docs/v2/handoffs/handoff-1-f4.md` | plano §19 |
| Fitness function | verificação automatizável de uma característica arquitetural | greps de isolamento, `homologar.py` | `grep -rE "gpt-fake\|claude-fake" app/` | plano §16 |
| AI Gateway | proxy que centraliza acesso, credenciais, custo e resiliência de modelos | LiteLLM Proxy `v1.102.1` | serviço `gateway` | ADR 0003 |
| Capacidade lógica | nome do que a aplicação precisa, independente de quem entrega | `ticket-classification` | o gateway mapeia para `gpt-fake-large` | ADR 0004 |
| Modelo físico | modelo concreto de um provider | `claude-fake-large` | só em `gateway/config.yaml` | ADR 0004 |
| Token | unidade de texto cobrada e limitada pelo modelo | lote de 6.711 tokens de entrada | 606 tokens de saída na F2 | Passo 03 |
| Janela de contexto | máximo de tokens de entrada + saída por chamada | 8.000 no simulador | lotes de 150 tickets na F3 | ADR 0011 |
| TTFT | tempo até o primeiro token | 0,8 s no `claude-fake-large` | o atendente via o texto só aos 16 s na v1 | ADR 0011 |
| Timeout por tentativa | tempo máximo de uma chamada a um destino | 3 s na F1 | primário travado cortado aos 3 s | ADR 0005 |
| Deadline | prazo da operação inteira, que trocar de destino não reinicia | 14 s na F1/F4 | `503 model_timeout` com o gateway congelado | ADR 0005 |
| Retry limitado | repetir só falhas transitórias, poucas vezes, num único dono | 1 retry em `500`/`503` no primário | 2 chamadas no `/admin/calls` | ADR 0005 |
| Backoff com jitter | espera crescente e aleatória entre tentativas | 0,5 s × 2ⁿ + 0–0,75 s | intervalo entre as 2 tentativas | ADR 0005 |
| Amplificação de retries | retries em várias camadas se multiplicam | v1: 3 × padrão do SDK | `max_retries=0` na app | ADR 0005 |
| Fallback técnico | trocar para um destino equivalente quando o primário falha | large do outro provider | F1 respondida pelo `claude-fake-large` | ADR 0006 |
| Fallback inferior (degradação) | aceitar um modelo pior quando não há equivalente | mini só na F1 e F2 | F4 responde `503` em vez do mini | ADR 0006 |
| Falha parcial | parte da resposta foi entregue antes do erro | `midstream_error` na F2 | `event: error` depois de 151 trechos | ADR 0011 |
| Acoplamento temporal | o consumidor precisa estar conectado enquanto o trabalho acontece | relatório de 5,6 min contra borda de 30 s | `504` na v1 | ADR 0011 |
| Backpressure | recusar ou desacelerar quando a capacidade acaba | 7º relatório simultâneo recebe `503` | `report_capacity_exceeded` | ADR 0012 |
| Request-Response síncrono | o consumidor espera o resultado inteiro na mesma conexão | F1, F4 | `200 {"category", "priority"}` | ADR 0011 |
| Streaming / SSE | resposta HTTP que envia eventos enquanto são gerados | F2 | `data: {"chunk": "..."}` ... `event: end` | ADR 0011 |
| Asynchronous Request-Reply | aceitar (`202`), expor o estado e entregar o resultado depois (`303`) | F3 | `Location: /reports/topics/status/{id}` | ADR 0011 |
| Máquina de estados | estados e transições permitidas de uma entidade | `pending → running → done \| failed` | terminais imutáveis | ADR 0012 |
| Polling | o cliente consulta o estado a intervalos | `Retry-After: 5` | 68 consultas no mês | ADR 0011 |
| Virtual key | credencial do gateway por consumidor, com políticas próprias | `helpdesk-app` | a app nunca vê chave de provider | ADR 0010 |
| Budget | teto de gasto por chave, com recusa | US$ 0,0004 na chave de demonstração | `429 budget_exceeded` | ADR 0010 |
| Rate limiting | teto de requisições por janela | 3 req/min | `429 throttling_error` + `Retry-After` | ADR 0010 |
| FinOps | gestão do custo como atributo de arquitetura | preço por token em cada destino | custo do fallback é o do modelo que respondeu | ADR 0010 |
| Provisionamento automatizado | infraestrutura e credenciais criadas por código, sem clique | `gateway-bootstrap` | chaves criadas a cada `up` | ADR 0008 |
| ADR | registro de uma decisão: contexto, opções, decisão, consequências | 12 ADRs | ADR 0006 com evidência por feature | — |
| Níveis de arquitetura | corporativa (qual problema), solução (como resolver), software (como construir) | 0009, 0003–0012, 0001–0002 | teto de gasto por consumidor é corporativo | ADR 0009 |
| Verificação × validação | construir certo × construir a coisa certa | `/admin/calls` × "o atendente vê o texto" | v2 verificada, mas a F3 ainda inválida para o painel | final-validation §2 |
| Homologação | conferir a entrega contra os critérios de aceite, com evidência | Passo 16 | matriz de rastreabilidade | final-validation §5 |
| Rastreabilidade | ligar requisito, decisão, código, teste e evidência | matriz de 33 critérios | FX3 → ADR 0011 → `jobs.py` → `18-f3-mensal.json` | final-validation §5 |
| Reprodutibilidade / clone limpo | outra pessoa obtém o mesmo resultado só com o repositório | clone novo + um comando | 28 s até tudo saudável | final-validation §17 |
| Architecture drift / erosion | o código se afasta das decisões (drift) até violá-las (erosion) | um import de `adapters.gateway` numa feature seria erosão | a lista de arestas detecta | ADR 0002 |
| Dívida técnica | atalho consciente com custo futuro | subcontagem de fluxo interrompido | margem de 1 s no prazo de 14 s | final-validation §18 |
