"""Instrumento de medição do streaming da F2 (Passo 14), pela borda.

Mede, com relógio monotônico (time.perf_counter), a linha do tempo de UMA chamada a
POST /tickets/reply-suggestion e devolve os marcos que importam para o requisito:

    headers          a resposta HTTP começou (status e cabeçalhos chegaram ao cliente)
    primeiro_trecho  chegou o primeiro evento SSE COMPLETO com texto não vazio
    chunks           instante de cada evento de conteúdo (e o tamanho do texto)
    terminal         chegou o evento `end` ou `error`
    fechamento       o servidor encerrou o corpo da resposta

Só conta como "primeiro trecho" um evento inteiro (terminado pela linha vazia) cujo campo
`chunk` tem texto. Cabeçalhos, comentários (`: ...`, heartbeat) e eventos sem texto não
contam. "Tempo até os headers" é o que o httpx expõe quando devolve a resposta; não é o
TTFB de baixo nível (primeiro byte no socket), mas a diferença é de microssegundos aqui.

Uso (sem Python no host, mesma imagem de ferramentas dos passos anteriores):

    docker run --rm -v "${PWD}:/w" -w /w -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
      passo13-tools python docs/streaming/medir_sse.py [ticket_id] [texto]

ou, com Python e httpx no host: python docs/streaming/medir_sse.py
"""

import json
import os
import sys
import time

import httpx

BASE_URL = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
PATH = "/tickets/reply-suggestion"
T42 = "Meu pedido #481516 não chegou e já passou do prazo, urgente"


def sse_events(lines):
    """Agrupa linhas em eventos SSE (WHATWG): campos até a linha vazia; ':' é comentário.

    O httpx já entrega linhas inteiras e texto UTF-8 decodificado de forma incremental,
    então um evento partido entre duas leituras de rede, ou um caractere de vários bytes
    partido ao meio, nunca chega aqui pela metade.
    """
    name, data = "message", []
    for line in lines:
        if line == "":
            if data:
                yield name, "\n".join(data)
            name, data = "message", []
        elif line.startswith(":"):
            yield "comment", line[1:].strip()
        else:
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
    if data:  # evento sem a linha vazia final: o servidor fechou no meio dele
        yield "incompleto", "\n".join(data)


def measure(ticket_id: str = "TK-00042", text: str = T42, base_url: str = BASE_URL,
            stop_after_chunks: int | None = None, read_delay: float = 0.0,
            client: httpx.Client | None = None) -> dict:
    """Executa uma chamada e devolve a linha do tempo (segundos desde o envio).

    stop_after_chunks: fecha a conexão depois de N trechos (simula o atendente que desiste).
    read_delay: pausa depois de cada evento (simula um consumidor lento).
    """
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0))
    timeline = {"status": None, "content_type": None, "headers_s": None,
                "primeiro_trecho_s": None, "terminal": None, "terminal_s": None,
                "terminal_data": None, "fechamento_s": None, "eventos": [],
                "comentarios": 0, "chunks": [], "corpo_erro": None, "eventos_apos_terminal": 0}
    start = time.perf_counter()
    try:
        with client.stream("POST", base_url + PATH,
                           json={"ticket_id": ticket_id, "text": text}) as response:
            timeline["headers_s"] = round(time.perf_counter() - start, 4)
            timeline["status"] = response.status_code
            timeline["content_type"] = response.headers.get("content-type")
            timeline["x_accel_buffering"] = response.headers.get("x-accel-buffering")
            if not (timeline["content_type"] or "").startswith("text/event-stream"):
                timeline["corpo_erro"] = response.read().decode("utf-8", "replace")
            else:
                for name, data in sse_events(response.iter_lines()):
                    t = round(time.perf_counter() - start, 4)
                    if name == "comment":
                        timeline["comentarios"] += 1
                        continue
                    if timeline["terminal"] is not None:
                        timeline["eventos_apos_terminal"] += 1
                    payload = json.loads(data) if name != "incompleto" else data
                    timeline["eventos"].append({"t": t, "evento": name})
                    if name == "message":
                        chunk = payload["chunk"]
                        timeline["chunks"].append({"t": t, "texto": chunk})
                        if chunk and timeline["primeiro_trecho_s"] is None:
                            timeline["primeiro_trecho_s"] = t
                        if stop_after_chunks and len(timeline["chunks"]) >= stop_after_chunks:
                            timeline["interrompido_pelo_cliente_s"] = t
                            break
                    elif name in ("end", "error"):
                        timeline["terminal"], timeline["terminal_s"] = name, t
                        timeline["terminal_data"] = payload
                    if read_delay:
                        time.sleep(read_delay)
            timeline["fechamento_s"] = round(time.perf_counter() - start, 4)
    finally:
        if own:
            client.close()
    return summarize(timeline)


def summarize(tl: dict) -> dict:
    chunks = tl["chunks"]
    times = [c["t"] for c in chunks]
    gaps = [round(b - a, 4) for a, b in zip(times, times[1:])]
    tl["n_chunks"] = len(chunks)
    tl["texto"] = "".join(c["texto"] for c in chunks)
    tl["total_s"] = tl["fechamento_s"]
    first, total = tl["primeiro_trecho_s"], tl["total_s"]
    tl["proporcao"] = round(first / total, 4) if first and total else None
    tl["intervalo_entre_chunks_s"] = ({"min": min(gaps), "max": max(gaps),
                                       "media": round(sum(gaps) / len(gaps), 4)} if gaps else None)
    # Progressivo = o conteúdo se espalha no tempo, não chega todo num instante só.
    tl["espalhamento_s"] = round(times[-1] - times[0], 4) if times else None
    return tl


def print_table(tl: dict) -> None:
    print(f"status={tl['status']} content-type={tl['content_type']}")
    if tl["corpo_erro"] is not None:
        print("corpo:", tl["corpo_erro"])
        return
    rows = [("Headers", tl["headers_s"], "")]
    for i, c in enumerate(tl["chunks"][:3]):
        rows.append((f"Chunk {i + 1}", c["t"], repr(c["texto"])))
    if len(tl["chunks"]) > 3:
        rows.append((f"Chunks 4..{len(tl['chunks'])}", tl["chunks"][-1]["t"], "(último)"))
    rows.append((f"Evento {tl['terminal']}", tl["terminal_s"], json.dumps(tl["terminal_data"],
                                                                          ensure_ascii=False)))
    rows.append(("Encerramento", tl["fechamento_s"], ""))
    print(f"{'Evento':<16} {'t (s)':>8}  Conteúdo")
    for name, t, content in rows:
        print(f"{name:<16} {t if t is not None else '-':>8}  {content}")
    print(f"primeiro trecho = {tl['primeiro_trecho_s']} s | total = {tl['total_s']} s | "
          f"proporção = {tl['proporcao']} | chunks = {tl['n_chunks']} | "
          f"entre chunks = {tl['intervalo_entre_chunks_s']} | caracteres = {len(tl['texto'])}")


if __name__ == "__main__":
    args = sys.argv[1:]
    result = measure(args[0] if args else "TK-00042", args[1] if len(args) > 1 else T42)
    print_table(result)
