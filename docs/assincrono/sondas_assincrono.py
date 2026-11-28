"""Sondas do Passo 15: a F3 assíncrona (Asynchronous Request-Reply) medida pela borda.

Cada subcomando roda um experimento contra o ambiente real do docker compose, grava a
evidência em JSON em docs/assincrono/evidencias/ e imprime um resumo. Sem mocks: os tempos
são os que o cliente vê na borda e as chamadas físicas são as de /admin/calls.

    docker run --rm -v "${PWD}:/w" -w /w -e PYTHONDONTWRITEBYTECODE=1 \
      -e HELPDESK_BASE_URL=http://host.docker.internal:8000 \
      -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 \
      passo13-tools python docs/assincrono/sondas_assincrono.py <experimento>

(qualquer imagem python:3.12 com `pip install httpx` serve.)

Experimentos:
  baseline              F3 ANTES do Passo 15 (rota síncrona): 1, 2 e 3 dias
  aceite                E01: 202, Location, Retry-After, identificador e tempo de aceite (1 dia)
  status                E02: linha do tempo do status de 2 dias, respeitando o Retry-After
  resultado             E03: 303 sem seguir, resultado = golden master, 2ª leitura sem chamadas
  fallback-500          E05: primário em error_500; 2 dias; done pelo equivalente
  timeout-primario      E07a: primário travado; 1 dia
  slow-primario         E07b: primário lento (x10); 1 dia
  tudo-timeout          E07c: os dois providers travados; 1 dia
  larges-500            E08: os dois large em error_500, mini no ar; 1 dia
  falha-intermediaria   E09: 3 dias; os providers caem depois que o 1º lote chega ao provider
  invalidas             E11: entradas e identificadores inválidos (matriz)
  concorrencia          E12: 2 relatórios + F1, F2, F4, health e status durante o processamento
  capacidade            E12b: 7 pedidos de uma vez com os providers em error_500 (6 admitidos)

O mensal (E04) e a falha em 60 s (E06) são os roteiros de validar_relatorio.py. O provider é
estado global: rode um experimento por vez e nunca junto com as suítes de teste.
"""

import json
import os
import pathlib
import statistics
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = pathlib.Path(__file__).resolve().parent / "evidencias"
EDGE = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090")
GOLDEN = ROOT / "tests" / "characterization" / "expected" / "topics_2026-08-01.json"

GPT_L, CLA_L, GPT_M, CLA_M = "gpt-fake-large", "claude-fake-large", "gpt-fake-mini", "claude-fake-mini"
PROVIDER_OF = {GPT_L: "openai", GPT_M: "openai", CLA_L: "anthropic", CLA_M: "anthropic"}
DAY1 = {"start": "2026-08-01", "end": "2026-08-01"}       # 137 tickets, 1 lote
DAYS2 = {"start": "2026-08-01", "end": "2026-08-02"}      # 274 tickets, 2 lotes
DAYS3 = {"start": "2026-08-01", "end": "2026-08-03"}      # 3 lotes
T42 = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
T200 = "Pedido #481516, o fone de ouvido bluetooth veio com chiado"

edge = httpx.Client(base_url=EDGE, timeout=httpx.Timeout(45.0, connect=5.0), follow_redirects=False)
provider = httpx.Client(base_url=PROVIDER, timeout=10.0)


# ------------------------------------------------------------------ utilidades

def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def reset() -> None:
    provider.post("/admin/reset").raise_for_status()


def fail(model: str | None, mode: str, prov: str | None = None) -> None:
    body = {"provider": prov or PROVIDER_OF[model], "mode": mode}
    if model is not None:
        body["model"] = model
    provider.post("/admin/failures", json=body).raise_for_status()


def calls(since: str = "", task: str | None = "topics") -> list[dict]:
    body = provider.get("/admin/calls", params={"last": 5000}).json()
    rows = [c for c in body if c["ts"] >= since and (task is None or c["task"] == task)]
    return sorted(rows, key=lambda c: c["ts"])


def slim(call: dict) -> dict:
    return {k: call[k] for k in ("ts", "provider", "model", "task", "status", "input_tokens",
                                 "output_tokens", "duration_ms")}


def settled(since: str, limit: float = 40.0, task: str | None = "topics") -> list[dict]:
    """Espera as chamadas pararem de mudar (cadeias do gateway e gerações terminadas)."""
    deadline, last = time.monotonic() + limit, None
    while time.monotonic() < deadline:
        current = [(c["model"], c["status"], c["duration_ms"]) for c in calls(since, task)]
        if current == last and all(c[2] is not None for c in current):
            break
        last = current
        time.sleep(1.5)
    return [slim(c) for c in calls(since, task)]


def save(name: str, data: dict) -> None:
    OUT.mkdir(exist_ok=True)
    data = {"experimento": name, "gerado_em": utc(), **data}
    (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"evidência: docs/assincrono/evidencias/{name}.json")


def body_of(response: httpx.Response):
    try:
        return response.json()
    except ValueError:
        return {"texto": response.text[:200]} if response.text else None


def follow(period: dict, interval: float | None = 0.25, limit: float = 120.0) -> dict:
    """Ciclo completo pela borda. `interval=None` respeita o Retry-After (como o painel)."""
    t0 = time.monotonic()
    accepted = edge.post("/reports/topics", json=period)
    out = {"periodo": period, "aceite": {
        "status": accepted.status_code, "segundos": round(time.monotonic() - t0, 4),
        "location": accepted.headers.get("location"), "retry_after": accepted.headers.get("retry-after"),
        "corpo": body_of(accepted)}, "consultas": []}
    if accepted.status_code != 202:
        return out
    location = accepted.headers["location"]
    while time.monotonic() - t0 < limit:
        time.sleep(interval if interval is not None else float(accepted.headers["retry-after"]))
        q0 = time.monotonic()
        status = edge.get(location)
        body = body_of(status) or {}
        out["consultas"].append({"t": round(time.monotonic() - t0, 3), "http": status.status_code,
                                 "estado": body.get("state", "done" if status.status_code == 303 else None),
                                 "progress": body.get("progress"), "retry_after": status.headers.get("retry-after"),
                                 "location": status.headers.get("location"),
                                 "resposta_ms": round((time.monotonic() - q0) * 1000, 1)})
        if status.status_code == 303:
            result = edge.get(status.headers["location"])
            out["resultado"] = {"status": result.status_code, "corpo": body_of(result)}
            break
        if body.get("state") == "failed":
            out["falha"] = body
            break
    out["terminal_s"] = out["consultas"][-1]["t"] if out["consultas"] else None
    out["estados_vistos"] = _states(out["consultas"])
    return out


def _states(consultas: list[dict]) -> list[str]:
    seen: list[str] = []
    for q in consultas:
        label = q["estado"] if not q["progress"] else f"{q['estado']} {q['progress']}"
        if not seen or seen[-1] != label:
            seen.append(label)
    return seen


def compact(run: dict) -> dict:
    """Sem a lista inteira de consultas: primeira, transições e última."""
    out = {k: v for k, v in run.items() if k != "consultas"}
    out["consultas_total"] = len(run["consultas"])
    out["consultas_amostra"] = run["consultas"][:2] + run["consultas"][-2:]
    if "resultado" in out and out["resultado"]["corpo"]:
        corpo = out["resultado"]["corpo"]
        out["resultado"] = {"status": out["resultado"]["status"], "total_tickets": corpo.get("total_tickets"),
                            "temas": len(corpo.get("topics", [])), "primeiros": corpo.get("topics", [])[:3]}
    return out


def summary(run: dict, sequence: list[dict]) -> str:
    seq = ", ".join(f"{c['model']} {c['status']}" for c in sequence)
    return (f"aceite {run['aceite']['status']} em {run['aceite']['segundos']} s; estados {run['estados_vistos']}; "
            f"terminal em {run['terminal_s']} s; chamadas: {seq}")


# ------------------------------------------------------------------ baseline (antes)

def baseline() -> None:
    """A F3 síncrona (ANTES deste passo): o relatório inteiro na resposta do POST."""
    reset()
    rows = []
    for period, label in ((DAY1, "1 dia"), (DAYS2, "2 dias"), (DAYS3, "3 dias")):
        since = utc()
        t0 = time.monotonic()
        response = edge.post("/reports/topics", json=period)
        seconds = round(time.monotonic() - t0, 3)
        body = body_of(response) or {}
        at_response = len(calls(since))
        sequence = settled(since, limit=60.0)
        rows.append({"periodo": label, **period, "status": response.status_code, "segundos": seconds,
                     "total_tickets": body.get("total_tickets"), "temas": len(body.get("topics", []) or []),
                     "chamadas_ate_a_resposta": at_response, "chamadas_no_total": len(sequence),
                     "chamadas": sequence})
        print(f"{label}: {response.status_code} em {seconds} s; {len(sequence)} chamadas "
              f"({at_response} até a resposta)")
    save("00-baseline-sincrona", {"descricao": "F3 síncrona antes do Passo 15, pela borda",
                                  "mes_referencia": "README, Dor 1: 504 aos 30,03 s; 34 chamadas, 30 iniciadas "
                                                    "depois do 504, ~5,4 min, US$ 0,85 (não repetido)",
                                  "execucoes": rows})


# ------------------------------------------------------------------ experimentos

def aceite() -> None:
    """E01: aceite rápido de um período pequeno e o processamento seguindo em background."""
    reset()
    since = utc()
    run = follow(DAY1)
    accepted = run["aceite"]
    sequence = settled(since)
    job_id = (accepted["corpo"] or {}).get("job_id", "")
    checks = {"202": accepted["status"] == 202,
              "location_aponta_o_status": accepted["location"] == f"/reports/topics/status/{job_id}",
              "retry_after": accepted["retry_after"] == "5",
              "uuid_valido": _is_uuid(job_id),
              "aceite_ate_1s": accepted["segundos"] <= 1.0,
              "nenhuma_chamada_antes_do_aceite": all(c["ts"] >= since for c in sequence),
              "done": run["estados_vistos"][-1] == "done"}
    save("01-aceite", {"execucao": compact(run), "chamadas": sequence, "verificacoes": checks})
    print(summary(run, sequence), checks)


def status() -> None:
    """E02: o painel consultando o status no intervalo do Retry-After."""
    reset()
    since = utc()
    run = follow(DAYS2, interval=None)
    sequence = settled(since)
    times = [q["resposta_ms"] for q in run["consultas"]]
    save("02-status", {"execucao": run, "chamadas": sequence,
                       "resposta_status_ms": {"min": min(times), "mediana": statistics.median(times),
                                              "max": max(times)}})
    print(summary(run, sequence), "status ms:", min(times), statistics.median(times), max(times))


def resultado() -> None:
    """E03: 303 + Location; resultado igual ao golden master; nova leitura não chama o modelo."""
    reset()
    since = utc()
    run = follow(DAY1)
    done = run["consultas"][-1]
    result_url = done["location"]
    first = run["resultado"]["corpo"]
    before = len(calls(since))
    reads = []
    for _ in range(3):
        r0 = time.monotonic()
        again = edge.get(result_url)
        reads.append({"status": again.status_code, "ms": round((time.monotonic() - r0) * 1000, 1),
                      "igual": body_of(again) == first})
    status_again = edge.get(run["aceite"]["location"])
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["body"]
    checks = {"303": done["http"] == 303, "location_do_resultado": result_url.startswith("/reports/topics/"),
              "resultado_200": run["resultado"]["status"] == 200, "igual_ao_golden": first == golden,
              "leituras_repetidas_iguais": all(r["igual"] for r in reads),
              "nenhuma_chamada_nova": len(calls(since)) == before,
              "status_continua_303": status_again.status_code == 303}
    save("03-resultado", {"execucao": compact(run), "url_resultado": result_url, "leituras_repetidas": reads,
                          "resultado": first, "chamadas": settled(since), "verificacoes": checks})
    print(summary(run, calls(since)), checks)


def _scenario(name: str, desc: str, setup, period: dict) -> None:
    reset()
    setup()
    since = utc()
    run = follow(period, limit=180.0)
    sequence = settled(since, limit=60.0)
    reset()
    save(name, {"descricao": desc, "execucao": compact(run), "chamadas": sequence,
                "modelos_mini_chamados": sorted({c["model"] for c in sequence} & {GPT_M, CLA_M})})
    print(summary(run, sequence))


SCENARIOS = {
    "fallback-500": ("05-fallback-500", "E05: claude-fake-large em error_500; 2 dias (2 lotes)",
                     lambda: fail(CLA_L, "error_500"), DAYS2),
    "timeout-primario": ("07a-timeout-primario", "E07a: claude-fake-large travado (timeout); 1 dia",
                         lambda: fail(CLA_L, "timeout"), DAY1),
    "slow-primario": ("07b-slow-primario", "E07b: claude-fake-large lento (slow, x10); 1 dia",
                      lambda: fail(CLA_L, "slow"), DAY1),
    "tudo-timeout": ("07c-tudo-timeout", "E07c: os dois providers inteiros travados; 1 dia",
                     lambda: (fail(None, "timeout", "openai"), fail(None, "timeout", "anthropic")), DAY1),
    "larges-500": ("08-larges-500", "E08: os dois large em error_500, os mini no ar; 1 dia",
                   lambda: (fail(GPT_L, "error_500"), fail(CLA_L, "error_500")), DAY1),
}


def falha_intermediaria() -> None:
    """E09: o 1º lote chega ao provider em modo normal; depois os dois providers caem.

    O provider decide o modo no RECEBIMENTO: a chamada já recebida segue normal e todas as
    seguintes falham. É uma falha intermediária real, provocada pelo admin do simulador.
    """
    reset()
    since = utc()
    result: list = []
    worker = threading.Thread(target=lambda: result.append(follow(DAYS3, limit=180.0)))
    worker.start()
    limit = time.monotonic() + 15
    while not calls(since) and time.monotonic() < limit:
        time.sleep(0.05)
    switched_at = utc()
    fail(None, "error_500", "openai")
    fail(None, "error_500", "anthropic")
    worker.join()
    sequence = settled(since, limit=60.0)
    reset()
    run = result[0]
    save("09-falha-intermediaria", {"descricao": "E09: 3 dias; falha de todos os destinos a partir do 2º lote",
                                    "falha_ligada_em": switched_at, "execucao": run, "chamadas": sequence})
    print(summary(run, sequence), run.get("falha"))


def invalidas() -> None:
    """E11: entradas e identificadores inválidos. Nenhuma tarefa nem chamada para entrada recusada."""
    reset()
    since = utc()
    rows = []

    def row(cenario: str, expected: int, response: httpx.Response) -> None:
        rows.append({"cenario": cenario, "esperado": expected, "observado": response.status_code,
                     "location": response.headers.get("location"), "corpo": body_of(response)})

    for cenario, body in (("data inicial inválida", {"start": "2026-13-01", "end": "2026-08-01"}),
                          ("data final inválida", {"start": "2026-08-01", "end": "2026-08-32"}),
                          ("campo obrigatório ausente", {"start": "2026-08-01"}),
                          ("formato brasileiro", {"start": "01/08/2026", "end": "2026-08-01"}),
                          ("início depois do fim", {"start": "2026-08-10", "end": "2026-08-01"})):
        row(cenario, 422, edge.post("/reports/topics", json=body))
    unknown = str(uuid.uuid4())
    row("status de id inexistente (UUID válido)", 404, edge.get(f"/reports/topics/status/{unknown}"))
    row("status de id malformado", 404, edge.get("/reports/topics/status/7f3a"))
    row("resultado de id inexistente", 404, edge.get(f"/reports/topics/{unknown}"))

    running = edge.post("/reports/topics", json=DAY1)
    job = running.json()["job_id"]
    time.sleep(1.0)
    row("resultado antes da conclusão", 409, edge.get(f"/reports/topics/{job}"))
    _wait_terminal(running.headers["location"])

    fail(None, "error_500", "openai")
    fail(None, "error_500", "anthropic")
    failed = edge.post("/reports/topics", json=DAY1)
    _wait_terminal(failed.headers["location"])
    row("resultado de tarefa com falha", 409, edge.get(f"/reports/topics/{failed.json()['job_id']}"))
    reset()
    sequence = settled(since)
    for r in rows:
        r["ok"] = r["esperado"] == r["observado"]
    save("11-invalidas", {"matriz": rows, "chamadas_topics": sequence,
                          "nota": "as únicas chamadas são do relatório de 1 dia válido (1 lote) e do relatório "
                                  "com os providers em falha (3 tentativas); as entradas recusadas não geram nenhuma"})
    for r in rows:
        print(f"{r['cenario']}: esperado {r['esperado']}, observado {r['observado']}")


def _wait_terminal(location: str, limit: float = 60.0) -> dict:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        response = edge.get(location)
        if response.status_code == 303 or (body_of(response) or {}).get("state") == "failed":
            return {"http": response.status_code, "corpo": body_of(response)}
        time.sleep(0.25)
    raise AssertionError("tarefa não chegou a um estado terminal no limite do instrumento")


def concorrencia() -> None:
    """E12: dois relatórios simultâneos e as demais features respondendo durante eles."""
    reset()
    since = utc()
    a = edge.post("/reports/topics", json=DAYS2)
    b = edge.post("/reports/topics", json=DAY1)
    probes: dict[str, list] = {"health": [], "status": [], "F1": [], "F4": [], "F2": []}

    def timed(name: str, request) -> None:
        t0 = time.monotonic()
        response = request()
        probes[name].append({"t_ms": round((time.monotonic() - t0) * 1000, 1), "http": response.status_code})

    with httpx.Client(base_url=EDGE, timeout=45.0) as other:
        for _ in range(4):
            timed("health", lambda: other.get("/health"))
            timed("status", lambda: other.get(a.headers["location"]))
            timed("F1", lambda: other.post("/tickets/classification", json={"ticket_id": "TK-00042", "text": T42}))
            timed("F4", lambda: other.post("/tickets/extraction", json={"ticket_id": "TK-00200", "text": T200}))
            time.sleep(1.0)
        t0 = time.monotonic()
        first, ended = None, False
        with other.stream("POST", "/tickets/reply-suggestion", json={"ticket_id": "TK-00042", "text": T42}) as r:
            for line in r.iter_lines():
                if first is None and line.startswith("data: {\"chunk\""):
                    first = time.monotonic() - t0
                ended = ended or line == "event: end"
            probes["F2"].append({"http": r.status_code, "primeiro_trecho_s": round(first, 3),
                                 "total_s": round(time.monotonic() - t0, 3), "terminou_com_end": ended})
    end_a = _wait_terminal(a.headers["location"])
    end_b = _wait_terminal(b.headers["location"])
    res_a = edge.get(f"/reports/topics/{a.json()['job_id']}").json()
    res_b = edge.get(f"/reports/topics/{b.json()['job_id']}").json()
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["body"]
    sequence = settled(since, task=None)
    checks = {"ids_distintos": a.json()["job_id"] != b.json()["job_id"],
              "ambos_done": end_a["http"] == 303 and end_b["http"] == 303,
              "resultados_isolados": res_a["total_tickets"] == 274 and res_b == golden,
              "chamadas_topics": sum(c["task"] == "topics" for c in sequence) == 3}
    save("12-concorrencia", {"jobs": [a.json(), b.json()], "medicoes_durante": probes,
                             "chamadas": sequence, "verificacoes": checks})
    print(json.dumps(probes, ensure_ascii=False), checks)


def capacidade() -> None:
    """E12b: 7 pedidos de uma vez; a capacidade é 6 tarefas não terminais (2 executando + 4 na espera).

    Os providers ficam em error_500 para cada tarefa falhar em ~3 s (barato, sem relatório
    pela metade); o que importa é a admissão no instante dos pedidos.
    """
    reset()
    fail(None, "error_500", "openai")
    fail(None, "error_500", "anthropic")
    since = utc()
    answers = []
    for _ in range(7):
        t0 = time.monotonic()
        r = edge.post("/reports/topics", json=DAY1)
        answers.append({"http": r.status_code, "ms": round((time.monotonic() - t0) * 1000, 1),
                        "retry_after": r.headers.get("retry-after"), "location": r.headers.get("location"),
                        "corpo": body_of(r)})
    finals = [_wait_terminal(a["location"]) for a in answers if a["http"] == 202]
    sequence = settled(since)
    reset()
    after = edge.post("/reports/topics", json={"start": "2026-09-01", "end": "2026-09-01"})
    save("12b-capacidade", {"respostas": answers, "finais": finals, "chamadas": len(sequence),
                            "depois_de_esvaziar": {"http": after.status_code, "corpo": body_of(after)}})
    print([a["http"] for a in answers], "finais:", [f["corpo"]["state"] for f in finals],
          "depois:", after.status_code)


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


EXPERIMENTS = {"baseline": baseline, "aceite": aceite, "status": status, "resultado": resultado,
               "falha-intermediaria": falha_intermediaria, "invalidas": invalidas,
               "concorrencia": concorrencia, "capacidade": capacidade}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name in SCENARIOS:
        _scenario(*SCENARIOS[name])
    elif name in EXPERIMENTS:
        EXPERIMENTS[name]()
    else:
        sys.exit(f"uso: sondas_assincrono.py <{'|'.join([*EXPERIMENTS, *SCENARIOS])}>")
