# Glossário do Passo 15: processamento assíncrono

Cada termo com a definição curta e onde ele aparece de verdade no helpdesk. Complementa os glossários de [execução](../execucao/glossario.md) e [streaming](../streaming/glossario.md).

| Conceito | Definição | No projeto |
|---|---|---|
| Asynchronous Request-Reply | o servidor aceita o pedido, processa depois e oferece onde consultar o estado e buscar o resultado | F3: `POST` → `202` + `Location`; status `200`/`303`; resultado em `/reports/topics/{id}` |
| Background Processing | trabalho executado fora do ciclo da requisição que o pediu | as threads `report-job_N` geram o relatório depois que o `202` saiu |
| Temporal Decoupling | quem pede e quem processa não precisam estar vivos ao mesmo tempo | o painel fecha a conexão em ~5 ms; o relatório termina 335,6 s depois |
| Job | unidade de trabalho de negócio com identidade e ciclo de vida | um relatório pedido (`jobs.Job`) |
| Task | a execução concreta do job (em `asyncio`, uma corrotina agendada) | a chamada `JobRunner._run` submetida ao pool |
| Worker | quem executa jobs | 2 threads do `ThreadPoolExecutor` |
| Producer | quem cria o trabalho | a rota `POST /reports/topics` |
| Consumer | quem consome e executa o trabalho | o worker |
| Dispatcher | quem entrega o trabalho ao executor | `JobRunner.submit` |
| Scheduler | quem decide quando algo roda (horário, atraso, prioridade) | não existe na F3: ordem de chegada, execução imediata |
| Message Queue | estrutura que guarda mensagens entre producer e consumer | só a fila interna do executor (memória); nenhum broker |
| FIFO | primeiro a entrar, primeiro a sair | a fila interna do `ThreadPoolExecutor` atende os pedidos na ordem |
| Acknowledgment | confirmação de que a mensagem foi processada, para não ser reentregue | não existe (sem broker); por isso não há reentrega após uma queda |
| Dead Letter Queue | destino das mensagens que falham repetidamente | não existe; um job que falha vira `failed` com motivo e fica consultável |
| Backpressure | sinal para o produtor desacelerar quando o consumidor não acompanha | `503 report_capacity_exceeded` + `Retry-After: 30` |
| Admission Control | recusar na entrada o que não há capacidade de processar | `JobStore.admit`: no máximo 6 não terminais, verificado e inserido sob o mesmo lock |
| Job Lifecycle | a sequência de estados do início ao fim | `pending` → `running` → `done` \| `failed` |
| State Machine | estados + transições permitidas + eventos que as disparam | `jobs.TRANSITIONS`; diagrama no ADR 0011 |
| Pending | registrado, aguardando executor | `{"state": "pending"}`; visto no E12b, raro com vaga livre |
| Running | em processamento | `{"state": "running", "progress": "150/274"}` |
| Done | concluído com resultado completo | status `303` → resultado `200` |
| Failed | encerrado sem sucesso, com motivo | `{"state": "failed", "reason": "...", "code": "model_unavailable"}` |
| Terminal State | estado do qual não se sai | `done` e `failed`: `start`, `finish` e `fail` devolvem `False` |
| Invariant | condição sempre verdadeira | "`done` tem resultado", "`failed` tem motivo", "progresso só cresce e ≤ total" |
| Correlation ID | identificador que liga eventos de uma mesma operação | o `job_id` nas URLs e nos logs (`relatório falhou: job=...`) |
| UUID | identificador único de 128 bits; v4 é aleatório | `uuid.uuid4()` na admissão; não deriva do período, não é adivinhável |
| Shared State | dado acessado por várias threads | o dicionário de jobs: lido pelas requisições, escrito pelos workers |
| Race Condition | resultado depende da intercalação das threads | dois executores assumindo o mesmo job; `done` visível antes do resultado |
| Atomic Operation | acontece inteira ou não acontece, vista de fora | `finish`: estado e resultado na mesma seção crítica |
| Thread Safety | correção sob acesso concorrente | `JobStore`: todo acesso sob um `threading.Lock`; leituras devolvem cópias |
| Polling | o cliente consulta periodicamente | o painel consulta o status a cada `Retry-After` (5 s) |
| Long Polling | o servidor segura a consulta até haver novidade | rejeitado: conexões abertas e a borda corta aos 30 s |
| Webhook | o servidor chama uma URL do cliente quando termina | rejeitado: o painel não expõe endpoint |
| HTTP 202 Accepted | aceito para processamento, sem afirmar conclusão | resposta do `POST` da F3 |
| HTTP 303 See Other | o resultado está em outra URL; buscar com `GET` | status de um job `done` |
| Location | onde acompanhar ou para onde ir | `/reports/topics/status/{id}` no `202`; `/reports/topics/{id}` no `303` |
| Retry-After | quando consultar ou tentar de novo | `5` no `202` e nos estados não terminais; `30` na recusa por capacidade |
| Batch Processing | processar muitos itens em grupos | lotes de 150 tickets por chamada (34 no mês) |
| Aggregation | combinar resultados parciais | soma das contagens por tema, 3 exemplos, ordenação |
| MapReduce | *map* em partes independentes, *reduce* combinando | cada lote é um *map* no modelo; a soma em `report.topics` é o *reduce* |
| Partial Failure | parte do trabalho deu certo e parte não | E09: lote 1 ok, lote 2 falhou; `failed` com `progress 150/443`, nada publicado |
| Job Deadline | teto de tempo do job inteiro | lotes × 25 s + 30 s (mês: 880 s); além dele, `job_deadline_exceeded` |
| Worker Pool | conjunto fixo de executores | `ThreadPoolExecutor(max_workers=2)` |
| Event Loop | laço que executa corrotinas numa thread | o do uvicorn; nenhuma chamada bloqueante da F3 roda nele |
| Thread Pool | conjunto de threads reaproveitadas | o de 40 do AnyIO (rotas `def`) e o próprio da F3 (2) |
| Asyncio Task | corrotina agendada no event loop | alternativa rejeitada: exigiria cliente assíncrono ou `to_thread` |
| Persistence | guardar o estado num meio que não é a memória do processo | não há: decisão consciente (ADR 0012) |
| Durability | sobreviver a falhas e reinícios | não há: reiniciar a app perde jobs (`404` depois) |
| FinOps | gestão de custo de nuvem/IA com dados | US$ 0,848772 por mês medido; ≤ 2 jobs em voo; recusa de orçamento encerra o job |
