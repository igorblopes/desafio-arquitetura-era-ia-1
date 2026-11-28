# 0001. Medir o acoplamento com uma ferramenta estática própria, aplicada a cada checkout

- Status: aceita
- Data: 2026-11-25
- Nível: software

## Contexto

O desafio exige medir Ca, Ce, I, A e D dos componentes de `app/helpdesk/` em três estados (`v1-coupled`, `v2-decoupled` e `main`), com CSV `component,ca,ce,i,a,d` e o gráfico da Main Sequence. A **régua é dada pelo enunciado** e não é decisão deste ADR:

| Item | Regra |
|---|---|
| Componente | cada `.py` sob `app/helpdesk/`, recursivo, exceto `__init__.py`; nome com pontos |
| Dependência | import absoluto ou relativo que resolve para outro componente; só internas, sem duplicatas, sem transitivas |
| Ca / Ce | componentes distintos que importam / são importados |
| I | Ce / (Ca + Ce), ou 0 se ambos forem 0 |
| A | abstratas / total de classes, ou 0 sem classes; abstrata = herda de `typing.Protocol` ou `abc.ABC` |
| D | \|A + I − 1\| |
| Zona de dor | A < 0,5 e I < 0,5 e D ≥ 0,5 |
| Saída | 2 casas decimais; `metrics/results/<nome>.csv` e `.png` |

**Problema:** precisamos de um instrumento confiável, reproduzível e igual para as três versões, capaz de demonstrar o acoplamento da v1 e servir de critério objetivo (não único) para aceitar ou recusar as refatorações feitas por agentes.

Baseline medida (v1, commit `8028305`): `config` (Ca=6, D=1,00), `llm` (Ca=4, I=0,20, D=0,80) e `schemas` (Ca=5, D=1,00) na zona de dor; A = 0 em todos os 9 componentes.

## Opções consideradas

1. **Ferramenta própria com `ast` da biblioteca padrão**, executada da `main` sobre qualquer checkout (`--source`).
2. Ferramenta pronta (por exemplo, `pydeps`, `import-linter`, plugins de IDE).
3. Análise dinâmica: importar os módulos e inspecionar `sys.modules`/`inspect`.
4. Expressões regulares sobre o texto dos arquivos.

## Decisão

Opção 1.

- **Estática (AST):** não executa o código analisado. Importar a v1 executaria `config.py` (que exige `FAKE_OPENAI_KEY`) e `llm.py` (que instancia clientes de SDK); a análise dinâmica (3) depende de ambiente e ainda mede o que foi importado em runtime, não o que está declarado.
- **Própria:** as ferramentas prontas (2) usam outras definições de componente, contam externos ou pacotes, e não calculam A pela régua (`Protocol`/`ABC` por origem). Adaptá-las custaria mais que ~400 linhas legíveis e testadas.
- **Regex (4)** erra com imports em várias linhas, aliases, `import a, b` e texto em strings.
- **Implementação:** módulos separados (descoberta, parsing, resolução, abstração, cálculo, relatório), só biblioteca padrão na análise; `matplotlib==3.11.2` fixado apenas para o PNG. Cálculo com `Fraction` e arredondamento final `ROUND_HALF_UP`, sem arredondamento intermediário.
- **Fora da tag:** a ferramenta vive na `main` e mede a tag por `git worktree`. A `v1-coupled` permanece o código original.

Interpretações onde o enunciado é omisso (detalhes em `docs/metricas/fundamentacao.md` §6), nenhuma das quais altera a medição da v1:

- import absoluto é interno quando começa pelo pacote raiz (nome do diretório analisado);
- símbolo reexportado por `__init__.py` gera aresta para o módulo de origem;
- imports dentro de funções, `if TYPE_CHECKING` e `try` contam;
- abstração só por herança **direta**, com a origem do nome verificada (aliases, `typing.Protocol`, `Protocol[T]`); herança indireta, `ABCMeta`, `typing_extensions` não contam;
- todas as classes (inclusive aninhadas) entram no total;
- a zona de dor é avaliada sobre os valores publicados (2 casas), e a ferramenta avisa quando o valor exato classificaria diferente.

### Interpretação da Main Sequence

D próximo de 0 indica equilíbrio entre estabilidade e abstração. D alto exige **investigação**, não conclusão: DTOs, constantes e módulos isolados podem ficar na zona de dor sem rigidez real. Nenhuma mudança será feita só para reduzir D.

### Exceções

| Componente | Situação | Justificativa |
|---|---|---|
| `schemas` | **candidata** | DTOs Pydantic do contrato HTTP, sem lógica nem dependência interna; mudam só quando o contrato muda, e a caracterização trava o contrato |
| `config` | não é candidata | guarda modelo físico e URL de provider, que são voláteis (Dor 4) |
| `llm`, futuro componente de comunicação com o gateway e as features | **proibidos** como exceção | regra do desafio |

As exceções definitivas serão revisadas sobre a arquitetura final (Passo 16).

## Consequências

- (+) Mesma ferramenta e mesma régua para as três medições; o CSV da v1 é reproduzível byte a byte.
- (+) Cada responsabilidade tem teste próprio (`tests/metrics/`, 64 testes), com módulos artificiais.
- (+) A baseline expõe o problema central: as features dependem de um detalhe tecnológico concreto (`llm`, `config`).
- (−) Mantemos código de ferramenta próprio; qualquer correção precisa preservar a régua e reproduzir o `v1-coupled.csv` versionado.
- (−) A régua não vê SDKs, acoplamento semântico, runtime, HTTP, coesão nem frequência de mudança (ver relatório, §6). Isso exige leitura crítica a cada medição.
- Vigiar: Goodhart. Protocols sem uso, imports artificiais, fragmentação de módulos e responsabilidades movidas sem ganho real são motivos de recusa de uma refatoração.

### Critérios de uso durante a refatoração

1. Medir antes e depois de cada tarefa do agente, com o mesmo comando e `--name` diferente.
2. Aceitar só com a caracterização verde **e** com uma melhora explicável pelo código (por exemplo, features passando a depender de um contrato com A = 1).
3. Comparar componente a componente; examinar qualquer componente novo na zona de dor e qualquer abstração nova com Ca = 0.
4. Não alterar a régua para acomodar um resultado.

## Evidência

```bash
git worktree add --detach ../helpdesk-v1 v1-coupled
python metrics/measure.py --source ../helpdesk-v1/app/helpdesk --name v1-coupled
python -m pytest tests/metrics -q
```

`metrics/results/v1-coupled.csv` versionado; uma segunda execução produz bytes idênticos.

## Revisão no Passo 06 (planejamento da refatoração)

A régua não muda. Esta revisão confere se os critérios do `docs/refactoring-plan.md` são compatíveis com a interpretação deste ADR e registra o que a simulação de métricas antecipou. Os valores são **projetados**: foram calculados com esta ferramenta sobre um esqueleto de imports. Não são medições da v2.

- **Compatibilidade.** Os critérios do plano usam a métrica sempre junto com os testes de caracterização e a revisão do diff, como manda a seção "Critérios de uso durante a refatoração".
  - Nenhuma meta é percentual ou uniforme.
  - Cada meta deriva do problema medido no componente.
- **`config`.** Na v2 ele perde os modelos físicos, as URLs e as chaves de provider. Mesmo assim, a projeção indica Ca=3 e D=1,00, ou seja, continua na zona de dor.
  - A razão pela qual ele foi recusado como exceção (conteúdo volátil) deixa de existir.
  - A decisão fica para a `main` final (Passo 16), com a medição real: declará-lo naturalmente estável por revisão deste ADR, ou dissolvê-lo se isso aumentar a coesão.
  - Nada muda na v2.
- **Componentes novos.**
  - `ports` (o `Protocol` de IA) é projetado com A=1, I=0, D=0.
  - `adapters.gateway` é o componente de comunicação com o gateway, que **não pode** ser exceção. Ele é projetado com Ca=1, Ce=2 e D=0,33.
  - A simulação mostrou que um adapter sem nenhum import interno teria D=1,00, ou seja, estaria na zona de dor. Por isso, o desenho do adapter será revisado no piloto, e qualquer import acrescentado só para escapar da zona de dor é motivo de recusa.
- **Features.** O D projetado sobe de 0,25 para 0,33, porque elas passam a ter menos dependências. É uma piora esperada e aceita, não um defeito.
- **Status:** a decisão deste ADR continua aceita. As exceções seguem como na tabela acima.

## Revisão no Passo 08 (piloto da F1)

A régua não mudou: `git diff 13fc247 -- metrics/*.py tests/metrics/` está vazio, e `tests/metrics` passa com `64 passed`. Ela foi usada como este ADR manda: mesmo comando antes e depois, nomes diferentes (`pilot-before`, `pilot-after`), sempre junto com a caracterização e a revisão do diff.

- **Reprodutibilidade.**
  - `pilot-before.csv` é idêntico a `v1-coupled.csv`.
  - `pilot-after.csv` deu o mesmo resultado em três execuções independentes: a do agente, a da verificação e a do arquiteto.
  - Ele coincide componente a componente com a projeção do Passo 06: 22 arestas; `ports` 2/0/0/1/0; `adapters.gateway` 1/2/0,67/0/0,33.
- **O adapter fora da zona de dor sem import artificial.** A preocupação do Passo 06 era que um adapter sem import interno teria D=1,00. O adapter aprovado tem dois imports internos, ambos com função:
  - `config`, de onde lê endereço e chave;
  - `ports`, de quem herda para que o `mypy` recuse uma assinatura incompatível, como demonstrado no piloto.
- **Goodhart, medido.** Duas variações hipotéticas, não aplicadas, mostram que a régua mede dependências **declaradas**:
  - sem a anotação do contrato na F1, ou sem a herança no adapter, o comportamento é idêntico;
  - nos dois casos, Ce cai para 1 e D sobe para 0,50.
  - O critério 2 deste ADR (melhora explicável pelo código) foi o que permitiu aceitar as duas setas: elas têm razão de existir sem a métrica.
- **Limites confirmados.** A régua não viu nenhum dos problemas reais do piloto:
  - o gateway como dependência em execução;
  - o retry que mudou de dono;
  - a FF6 cega aos imports relativos.
  - Por isso o plano 1.1 acrescentou verificações fora da régua, sem mexer nela.
- **Status:** continua aceita, sem mudança na decisão.

## Revisão no Passo 09 (medição oficial da `v2-decoupled`)

A régua continua sem mudança (`git diff 13fc247 -- metrics/*.py tests/metrics/` vazio; `tests/metrics` com `64 passed`). A medição oficial foi feita com o mesmo comando do Passo 05 e repetida com CSV idêntico (`docs/v2/evidencias/23-metricas-v2.txt`): `metrics/results/v2-decoupled.csv` e `.png`.

**Resultados da V1 e da V2.**

| Componente | V1 Ca/Ce/I/A/D | V2 Ca/Ce/I/A/D | Zona de dor V1 → V2 |
|---|---|---|---|
| adapters.gateway | — | 1/2/0,67/0/0,33 | — → não |
| classification, extraction, suggestion | 1/3/0,75/0/0,25 | 1/2/0,67/0/0,33 | não → não |
| config | 6/0/0/0/1,00 | 3/0/0/0/1,00 | sim → sim |
| llm | 4/1/0,20/0/0,80 | removido | sim → — |
| main | 0/5/1/0/0 | 0/6/1/0/0 | não → não |
| ports | — | 5/0/0/1/0 | — → não |
| report | 1/4/0,80/0/0,20 | igual | não → não |
| schemas | 5/0/0/0/1,00 | igual | sim → sim |
| tickets | 1/1/0,50/0/0,50 | igual | no limite |

20 → 19 arestas. O resultado é idêntico à projeção do Passo 06.

**Interpretação.**
- O componente estável e concreto que carregava a tecnologia (`llm`) saiu do grafo. O mais usado agora é uma abstração (`ports`, sobre a Main Sequence). É a expressão métrica da inversão de dependência.
- As features pioraram em D (0,25 → 0,33) porque têm menos dependências. O critério 2 deste ADR (melhora explicável pelo código) se aplicou ao contrário: a piora é explicável e foi aceita, sem nenhuma dependência acrescentada para corrigi-la.
- O componente que fala com o gateway (`adapters.gateway`) ficou fora da zona de dor sem import artificial: os dois imports (`config` e `ports`) têm função.

**Componentes naturalmente estáveis.**
- `schemas`: DTOs do contrato HTTP; continua exceção candidata.
- `config`: perdeu tudo o que era volátil (chaves, URLs, modelos físicos). Sobrou o endereço e a chave do gateway e dois parâmetros do relatório. O motivo pelo qual este ADR o recusou como exceção (conteúdo volátil) deixou de existir. A decisão entre declará-lo naturalmente estável ou dissolvê-lo fica para o Passo 16, com a medição da arquitetura final.

**Limitações confirmadas.** A régua não viu: o gateway como dependência em execução de todas as features; a latência sob falha que mudou de 1,2 s para 4 s; a configuração do compose (credenciais); a capacidade repetida na feature e no gateway. Tudo isso foi verificado fora dela (FF9, FF10, sondas).

**Questões pendentes para a arquitetura final.** Exceção ou dissolução de `config`; se `schemas` vira exceção formal; a terceira medição, na `main` final.

**Status:** continua aceita, sem mudança na decisão.

## Revisão no Passo 16 (medição oficial da `main` e exceções definitivas, 2026-11-28)

A régua continua sem mudança: `git diff 13fc247 HEAD -- metrics/*.py tests/metrics/` vazio e `tests/metrics` com `64 passed`. As três medições foram feitas com o mesmo script da `main` (`docs/homologacao/evidencias/06-metricas-reproducao.txt`):

- `v1-coupled` e `v2-decoupled` foram medidas de novo, num diretório temporário, sobre worktrees das tags: os dois CSVs saíram **idênticos byte a byte** aos versionados (mesmo SHA-256).
- `main` foi medida duas vezes com resultado idêntico e versionada em `metrics/results/main.csv` e `main.png`. Nenhum arquivo de `app/` mudou depois dessa medição.
- Validação manual na v1 (`llm`, `classification`, `config`, `schemas`, `tickets`): os imports, os dependentes e as classes contados à mão dão os mesmos Ca, Ce, I, A e D do CSV ([relatório final](../final-validation.md), seção 6.2).

**Resultado da `main` (12 componentes, 24 arestas, sem ciclos).**

| Componente | Ca | Ce | I | A | D | Zona de dor (A < 0,5, I < 0,5, D ≥ 0,5) |
|---|---|---|---|---|---|---|
| adapters.gateway | 1 | 2 | 0.67 | 0.00 | 0.33 | não |
| classification | 1 | 2 | 0.67 | 0.00 | 0.33 | não |
| config | 4 | 0 | 0.00 | 0.00 | 1.00 | **sim: exceção declarada** |
| extraction | 1 | 2 | 0.67 | 0.00 | 0.33 | não |
| jobs | 1 | 0 | 0.00 | 0.00 | 1.00 | **sim: exceção declarada** |
| main | 0 | 10 | 1.00 | 0.00 | 0.00 | não |
| ports | 7 | 0 | 0.00 | 0.67 | 0.33 | não |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 | não |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 | **sim: exceção declarada** |
| sse | 1 | 1 | 0.50 | 0.00 | 0.50 | não (I = 0,50 não é < 0,5) |
| suggestion | 1 | 2 | 0.67 | 0.00 | 0.33 | não |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 | não (idem) |

O componente que chama o gateway, `adapters.gateway`, e os componentes das features (`classification`, `suggestion`, `extraction`, `report`) estão **fora** da zona de dor, sem import acrescentado para isso. `ports` caiu de A = 1,00 para 0,67 porque passou a ter três classes: os dois `Protocol` (`LanguageModel`, `StreamingLanguageModel`) e a exceção concreta `LanguageModelError`, que faz parte do contrato.

### Exceções definitivas: componentes estáveis por natureza

Para cada candidato, a pergunta foi a do Passo 05: o D alto aponta rigidez real (dependentes que teriam de mudar junto com um detalhe volátil) ou é artefato da fórmula? A régua não é alterada para nenhum deles.

| Componente | Métricas | Responsabilidade | Razão da estabilidade | Justificativa e alternativa recusada |
|---|---|---|---|---|
| `schemas` | Ca 5, Ce 0, A 0 (0/8), D 1,00 | DTOs Pydantic da entrada e da saída HTTP (`TicketInput`, `Classification`, `OrderData`, `PeriodInput`, `Topic`, `TopicsReport`, mais `ReportAccepted` e `ReportStatus` só para o OpenAPI) | o contrato das quatro features é fixado pelo enunciado ("fixas no que recebem e no resultado que produzem") e travado pela caracterização; não depende de nenhum detalhe tecnológico volátil (nem provider, nem modelo, nem gateway) | um `Protocol` por DTO seria abstração sem segunda implementação; ser muito usado é o objetivo de um contrato público. Os dependentes mudariam junto de qualquer forma, porque mudar o contrato é mudar o produto |
| `config` | Ca 4, Ce 0, A 0 (sem classes), D 1,00 | valores nomeados: endereço e chave virtual do gateway (lidos do ambiente), prazos da app por capacidade, arquivo e tamanho do lote da F3, limites dos jobs | perdeu tudo o que era volátil na v1 (modelos físicos, URLs e chaves de provider, motivo da recusa no Passo 05); o que restou muda por **valor**, e mudar um valor não obriga nenhum dependente a mudar código. As mudanças dos Passos 13 a 15 foram só acréscimos de constantes | **dissolvê-lo foi avaliado e recusado**: levar `TICKETS_FILE` para `tickets` zera o Ce dele (Ca 1, Ce 0, D 1,00), ou seja, o problema mudaria de endereço e não de natureza; espalhar a leitura de `os.environ` pelos módulos tiraria do ponto de composição o controle do ambiente. Um `Protocol` de configuração seria cerimônia |
| `jobs` | Ca 1, Ce 0, A 0 (0/7), D 1,00 | máquina de estados do Asynchronous Request-Reply (`pending → running → done \| failed`), armazenamento em memória com transições atômicas e o executor limitado (ADR 0012) | não importa nenhum componente interno por desenho (não conhece relatório, modelo nem gateway: recebe uma função `work`); só o ponto de composição (`main`) o usa. Os estados e o protocolo `202`/`303` são os do enunciado. I = 0 aqui é o artefato de uma folha com um único dependente: mudar `jobs` só afeta `main`, que é justamente o lugar feito para absorver mudança | **é a exceção mais discutível**, por isso o gatilho de revisão é explícito: o armazenamento é o ponto volátil (memória → banco/fila) e está fora do escopo do desafio ("sobreviver a um reinício... não é cobrado"). Um `Protocol JobStore` com uma única implementação seria abstração especulativa, proibida por este ADR; ele passa a ser exigido no dia em que existir a segunda implementação (persistência durável) ou um segundo consumidor |

Não são exceções, e não podem ser: `adapters.gateway` (componente que chama o gateway) e as features. Nenhum dos dois precisou.

### Evolução nas três versões

| Dimensão | v1-coupled | v2-decoupled | main |
|---|---|---|---|
| Componentes | 9 | 10 | 12 |
| Arestas internas | 20 | 19 | 24 |
| Na zona de dor | 3 (`config`, `llm`, `schemas`) | 2 (`config`, `schemas`) | 3 (`config`, `jobs`, `schemas`), todos exceções declaradas |
| Classes abstratas | 0 | 1 (`LanguageModel`) | 2 (`LanguageModel`, `StreamingLanguageModel`) |
| Componentes que importam SDK de provider | 1 (`llm`, usado pelas 4 features) | 0 | 0 |
| Componente concreto que fala com o gateway | — | `adapters.gateway` (D 0,33), importado só por `main` | igual |
| Features dependem de | `llm` + `config` + `schemas` | `ports` + `schemas` | `ports` + `schemas` (F3: + `config`, `tickets`) |

O que saiu de cada região: `llm` (zona de dor, D 0,80) deixou de existir na v2; o componente mais usado passou a ser uma abstração (`ports`). Da v2 para a `main` entraram dois componentes pequenos, cada um por uma decisão do ADR 0011: `sse` (formato dos eventos da F2, I 0,50) e `jobs` (ciclo de vida da F3, exceção acima). `main` ganhou 4 arestas (`config`, `jobs`, `ports`, `sse`) porque compõe mais coisa; com Ca = 0 e I = 1, isso é esperado no ponto de composição.

**Limites desta leitura.** A métrica não mediu nenhum dos atributos que mais mudaram da v2 para a `main`: latência percebida (F2), acoplamento temporal (F3), resiliência e custo. Eles foram homologados pela borda e pelo `/admin/calls` (`docs/final-validation.md`).

**Status:** aceita. Exceções declaradas: `schemas`, `config` e `jobs`.
