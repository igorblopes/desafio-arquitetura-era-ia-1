"""Roteiro de homologação do Passo 16: cada critério de aceite medido PELA BORDA.

Cada cenário restaura o provider (POST /admin/reset), liga o modo de falha pedido, exercita a
feature pela borda (localhost:8000), lê o /admin/calls e registra o que foi observado num JSON
em docs/homologacao/evidencias/. Nada aqui chama o gateway direto nem usa mocks.

Uso (Python 3.12 + httpx; nenhuma dependência do helpdesk):

    python docs/homologacao/homologar.py <cenario> [<cenario> ...]
    python docs/homologacao/homologar.py todos

Cenários:
    normal            F1 (9 entradas) <= 3 s; F4 (pedido+produto, só pedido, só produto, nenhum);
                      F2 em SSE (1º trecho <= 1,5 s e < 50% do total, end); F3 de um dia
                      (202 <= 1 s, 303, resultado, 2ª leitura sem chamadas)
    f1-timeout        primário da F1 (gpt-fake-large) em timeout: resposta <= 15 s
    f4-timeout        primário da F4 (gpt-fake-large) em timeout: resposta <= 15 s
    fallback-tecnico  primário de cada capacidade em error_500: tentativas no primário e
                      sucesso no large do outro provider, com o resultado final validado
    larges-500        os dois large em error_500 (mini no ar): F1/F2 no mini, F3/F4 falham
    providers-500     os dois providers inteiros em error_500: F1, F2 e F4 com erro explícito
    f2-midstream      primário da F2 em midstream_error: texto parcial + event: error, sem end

Variáveis: HELPDESK_BASE_URL (padrão http://localhost:8000), PROVIDER_ADMIN_URL (padrão
http://localhost:8090). Saída 0 quando todos os critérios dos cenários pedidos passam.
Rode sozinho: o provider é estado global (não rode junto com as suítes de teste).
"""

import json
import os
import pathlib
import sys
import time
from datetime import datetime, timezone

import httpx

EDGE = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
ADMIN = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090")
OUT = pathlib.Path(__file__).resolve().parent / "evidencias"

TK42 = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
F1_INPUTS = [  # as 9 entradas da caracterização da F1 (categorias e prioridades diferentes)
    TK42,
    {"ticket_id": "TK-00100", "text": "Fui cobrado duas vezes no cartão pela mesma compra"},
    {"ticket_id": "TK-00101", "text": "Quero trocar a camiseta básica por um tamanho maior, sem pressa"},
    {"ticket_id": "TK-00102", "text": "O liquidificador chegou quebrado e não liga"},
    {"ticket_id": "TK-00103", "text": "Como faço para alterar meu e-mail de cadastro?"},
    {"ticket_id": "TK-00104", "text": "Não é urgente, só queria saber se vocês têm loja física"},
    {"ticket_id": "TK-00105", "text": "Quando puder, me informe o prazo de entrega, sem pressa nenhuma"},
    {"ticket_id": "TK-00106", "text": "Dúvida simples: posso pagar com dois cartões?"},
    {"ticket_id": "TK-00107", "text": "Obrigado, o problema já foi resolvido, podem fechar o chamado"},
]
F4_INPUTS = {  # nome -> (entrada, saída esperada do large)
    "pedido-e-produto": ({"ticket_id": "TK-00200", "text": "Pedido #481516, o fone de ouvido bluetooth veio com chiado"},
                         {"order_number": "#481516", "product": "fone de ouvido bluetooth"}),
    "so-pedido": ({"ticket_id": "TK-00201", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"},
                  {"order_number": "#481516", "product": None}),
    "so-produto": ({"ticket_id": "TK-00202", "text": "O teclado mecânico parou de funcionar depois de uma semana"},
                   {"order_number": None, "product": "teclado mecânico"}),
    "nenhum": ({"ticket_id": "TK-00203", "text": "Qual o horário de atendimento da loja?"},
               {"order_number": None, "product": None}),
}
DAY = {"start": "2026-08-01", "end": "2026-08-01"}
CATEGORIES = {"delivery", "payment", "exchange_return", "product_defect", "other"}
PRIORITIES = {"low", "medium", "high"}

edge = httpx.Client(base_url=EDGE, timeout=httpx.Timeout(45.0, connect=5.0), follow_redirects=False)
admin = httpx.Client(base_url=ADMIN, timeout=30.0)


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ------------------------------------------------------------------ provider e /admin/calls

def reset() -> None:
    admin.post("/admin/reset").raise_for_status()


def failure(provider: str, mode: str, model: str | None = None) -> None:
    body = {"provider": provider, "mode": mode} | ({"model": model} if model else {})
    admin.post("/admin/failures", json=body).raise_for_status()


def call_ids() -> set[str]:
    return {c["id"] for c in admin.get("/admin/calls", params={"last": 5000}).json()}


def new_calls(before: set[str]) -> list[dict]:
    rows = [c for c in admin.get("/admin/calls", params={"last": 5000}).json() if c["id"] not in before]
    keep = ("ts", "provider", "model", "task", "stream", "status", "input_tokens", "output_tokens", "duration_ms")
    return [{k: c.get(k) for k in keep} for c in sorted(rows, key=lambda c: c["ts"])]


def path(calls: list[dict]) -> list[str]:
    return [f"{c['provider']}/{c['model']} {c['task']} {c['status']}" for c in calls]


# ------------------------------------------------------------------ features pela borda

def sync(route: str, body: dict) -> dict:
    t0 = time.monotonic()
    r = edge.post(route, json=body)
    elapsed = time.monotonic() - t0
    try:
        payload = r.json()
    except ValueError:
        payload = r.text[:300]
    return {"status": r.status_code, "seconds": round(elapsed, 3), "body": payload}


def sse(body: dict) -> dict:
    """F2: relógio monotônico; 1º trecho = 1º evento `data` com texto (não os cabeçalhos)."""
    t0 = time.monotonic()
    out = {"status": None, "content_type": None, "headers_s": None, "first_chunk_s": None,
           "total_s": None, "chunks": 0, "terminal": None, "terminal_data": None, "text_len": 0,
           "events_after_terminal": 0, "body": None}
    text, event, arrivals = [], None, []
    with edge.stream("POST", "/tickets/reply-suggestion", json=body) as r:
        out["status"], out["content_type"] = r.status_code, r.headers.get("content-type")
        out["headers_s"] = round(time.monotonic() - t0, 3)
        if r.status_code != 200 or not out["content_type"].startswith("text/event-stream"):
            out["body"] = json.loads(r.read() or b"null")
            out["total_s"] = round(time.monotonic() - t0, 3)
            return out
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line.split(":", 1)[1])
                if out["terminal"]:
                    out["events_after_terminal"] += 1
                elif event in ("end", "error"):
                    out["terminal"], out["terminal_data"] = event, data
                elif "chunk" in data and data["chunk"]:
                    now = time.monotonic() - t0
                    arrivals.append(now)
                    out["first_chunk_s"] = out["first_chunk_s"] or round(now, 3)
                    text.append(data["chunk"])
                event = None
    out["total_s"] = round(time.monotonic() - t0, 3)
    out["chunks"], out["text_len"] = len(text), len("".join(text))
    out["ratio_first_total"] = round(out["first_chunk_s"] / out["total_s"], 4) if out["first_chunk_s"] else None
    out["spread_s"] = round(arrivals[-1] - arrivals[0], 3) if len(arrivals) > 1 else 0.0
    out["text_head"] = "".join(text)[:60]
    return out


def report(period: dict, poll: float = 0.25, limit: float = 120.0) -> dict:
    """F3: POST -> 202; status sem seguir o 303; resultado; 2ª leitura conferida."""
    t0 = time.monotonic()
    r = edge.post("/reports/topics", json=period)
    out = {"accept_status": r.status_code, "accept_s": round(time.monotonic() - t0, 4),
           "location": r.headers.get("location"), "retry_after": r.headers.get("retry-after"),
           "accept_body": r.json(), "states": [], "statuses": [r.status_code]}
    if r.status_code != 202:
        return out
    while time.monotonic() - t0 < limit:
        s = edge.get(out["location"])
        out["statuses"].append(s.status_code)
        if s.status_code == 303:
            out["final"] = "done"
            out["final_s"] = round(time.monotonic() - t0, 3)
            out["result_location"] = s.headers.get("location")
            break
        body = s.json()
        if not out["states"] or out["states"][-1]["state"] != body["state"]:
            out["states"].append(body | {"t": round(time.monotonic() - t0, 3)})
        if body["state"] == "failed":
            out["final"], out["final_s"], out["failed"] = "failed", round(time.monotonic() - t0, 3), body
            out["result_attempt"] = edge.get("/reports/topics/" + out["location"].rsplit("/", 1)[1]).status_code
            break
        time.sleep(poll)
    if out.get("final") == "done":
        before = call_ids()
        first = edge.get(out["result_location"])
        second = edge.get(out["result_location"])
        result = first.json()
        out.update(result_status=first.status_code, total_tickets=result["total_tickets"],
                   topics=len(result["topics"]), second_read_equal=second.json() == result,
                   calls_during_reads=len(new_calls(before)), statuses=out["statuses"] + [first.status_code])
    return out


# ------------------------------------------------------------------ critérios

class Check:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def __call__(self, name: str, ok: bool, observed) -> bool:
        self.items.append({"criterio": name, "ok": bool(ok), "observado": observed})
        print(f"  [{'OK' if ok else 'FALHOU'}] {name}: {observed}")
        return ok


def no_504(statuses: list) -> bool:
    return 504 not in statuses


def f1_valid(res: dict, ticket: dict) -> bool:
    b = res["body"]
    return (res["status"] == 200 and isinstance(b, dict) and b.get("ticket_id") == ticket["ticket_id"]
            and b.get("category") in CATEGORIES and b.get("priority") in PRIORITIES)


# ------------------------------------------------------------------ cenários

def normal(check: Check) -> dict:
    reset()
    ev: dict = {"f1": [], "f4": {}, "f2": [], "f3": None}
    for ticket in F1_INPUTS:
        before = call_ids()
        res = sync("/tickets/classification", ticket) | {"ticket": ticket["ticket_id"]}
        res["calls"] = path(new_calls(before))
        ev["f1"].append(res)
    check("F1 normal: 200, contrato válido e <= 3 s nas 9 entradas",
          all(f1_valid(r, t) and r["seconds"] <= 3.0 for r, t in zip(ev["f1"], F1_INPUTS)),
          f"{min(r['seconds'] for r in ev['f1'])}–{max(r['seconds'] for r in ev['f1'])} s")
    check("F1 normal: TK-00042 = delivery/high, 1 chamada no primário",
          ev["f1"][0]["body"] == {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}
          and ev["f1"][0]["calls"] == ["openai/gpt-fake-large classify 200"], ev["f1"][0]["calls"])
    for name, (ticket, expected) in F4_INPUTS.items():
        before = call_ids()
        res = sync("/tickets/extraction", ticket)
        res["calls"] = path(new_calls(before))
        ev["f4"][name] = res
        check(f"F4 {name}: {expected}", res["status"] == 200
              and res["body"] == {"ticket_id": ticket["ticket_id"]} | expected, f"{res['body']} em {res['seconds']} s")
    for _ in range(3):
        before = call_ids()
        res = sse(TK42)
        res["calls"] = new_calls(before)
        ev["f2"].append(res)
    f2 = ev["f2"]
    check("F2: Content-Type text/event-stream", all(r["content_type"].startswith("text/event-stream") for r in f2),
          f2[0]["content_type"])
    check("F2: 1º trecho <= 1,5 s", all(r["first_chunk_s"] <= 1.5 for r in f2), [r["first_chunk_s"] for r in f2])
    check("F2: 1º trecho < 50% do total", all(r["ratio_first_total"] < 0.5 for r in f2),
          [f"{r['ratio_first_total']:.1%} de {r['total_s']} s" for r in f2])
    check("F2: entrega progressiva", all(r["chunks"] > 100 and r["spread_s"] > 10 for r in f2),
          [f"{r['chunks']} trechos em {r['spread_s']} s" for r in f2])
    check("F2: event end com o ticket_id e nada depois", all(
        r["terminal"] == "end" and r["terminal_data"] == {"ticket_id": "TK-00042"} and r["events_after_terminal"] == 0
        for r in f2), [r["terminal"] for r in f2])
    check("F2: provider chamado em streaming (1 chamada stream=true)", all(
        len(r["calls"]) == 1 and r["calls"][0]["stream"] is True and r["calls"][0]["model"] == "claude-fake-large"
        for r in f2), [path(r["calls"]) for r in f2])
    before = call_ids()
    f3 = report(DAY)
    f3["calls"] = path(new_calls(before))
    ev["f3"] = f3
    check("F3: 202 em <= 1 s com Location e Retry-After", f3["accept_status"] == 202 and f3["accept_s"] <= 1.0
          and f3["location"].startswith("/reports/topics/status/") and f3["retry_after"] == "5",
          f"{f3['accept_status']} em {f3['accept_s']} s, Location {f3['location']}, Retry-After {f3['retry_after']}")
    check("F3: estados 200 -> 303 -> resultado 200 com total_tickets 137 (1 dia)",
          f3.get("final") == "done" and f3.get("result_status") == 200 and f3.get("total_tickets") == 137,
          f"{[s['state'] for s in f3['states']]} -> 303 em {f3.get('final_s')} s; total {f3.get('total_tickets')}")
    check("F3: 2ª leitura igual e nenhuma chamada nas leituras",
          f3.get("second_read_equal") and f3.get("calls_during_reads") == 0, f3.get("calls_during_reads"))
    return ev


def timeout_scenario(check: Check, feature: str) -> dict:
    route, task, model = {"F1": ("/tickets/classification", "classify", "gpt-fake-large"),
                          "F4": ("/tickets/extraction", "extract", "gpt-fake-large")}[feature]
    reset()
    failure("openai", "timeout", model)
    before = call_ids()
    res = sync(route, TK42)
    time.sleep(1)
    calls = [c for c in new_calls(before) if c["task"] == task]
    res["calls"] = calls
    check(f"{feature} primário em timeout: resposta <= 15 s, sem 504",
          res["seconds"] <= 15.0 and res["status"] != 504, f"{res['status']} em {res['seconds']} s")
    check(f"{feature} primário em timeout: sucesso válido pelo equivalente",
          res["status"] == 200 and calls[-1]["model"] == "claude-fake-large", path(calls))
    check(f"{feature} primário em timeout: 1 tentativa no primário (timeout não repete)",
          sum(c["model"] == model for c in calls) == 1, sum(c["model"] == model for c in calls))
    reset()
    return res


def technical_fallback(check: Check) -> dict:
    ev = {}
    plan = {"F1": ("openai", "gpt-fake-large", "claude-fake-large", "classify"),
            "F4": ("openai", "gpt-fake-large", "claude-fake-large", "extract"),
            "F2": ("anthropic", "claude-fake-large", "gpt-fake-large", "suggest"),
            "F3": ("anthropic", "claude-fake-large", "gpt-fake-large", "topics")}
    for feature, (provider, primary, equivalent, task) in plan.items():
        reset()
        failure(provider, "error_500", primary)
        before = call_ids()
        if feature == "F1":
            res = sync("/tickets/classification", TK42)
            ok = res["body"] == {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}
            final = f"{res['status']} {res['body']}"
        elif feature == "F4":
            res = sync("/tickets/extraction", F4_INPUTS["pedido-e-produto"][0])
            ok = res["body"] == {"ticket_id": "TK-00200", "order_number": "#481516", "product": "fone de ouvido bluetooth"}
            final = f"{res['status']} {res['body']}"
        elif feature == "F2":
            res = sse(TK42)
            ok = res["status"] == 200 and res["terminal"] == "end" and res["chunks"] > 100
            final = f"200 SSE, {res['chunks']} trechos, end, 1º trecho {res['first_chunk_s']} s"
        else:
            res = report(DAY)
            ok = res.get("final") == "done" and res.get("total_tickets") == 137
            final = f"202 -> 303 em {res.get('final_s')} s, total_tickets {res.get('total_tickets')}"
        calls = [c for c in new_calls(before) if c["task"] == task]
        res["calls"] = calls
        attempts = sum(c["model"] == primary for c in calls)
        check(f"{feature} primário {provider}/{primary} 500: tentativas no primário <= 2 e sucesso em {equivalent}",
              ok and attempts <= 2 and calls[-1]["model"] == equivalent and calls[-1]["status"] == 200
              and calls[-1]["provider"] != provider, f"{path(calls)} -> {final}")
        ev[feature] = res
    reset()
    return ev


def larges_500(check: Check) -> dict:
    reset()
    failure("openai", "error_500", "gpt-fake-large")
    failure("anthropic", "error_500", "claude-fake-large")
    ev = {}
    before = call_ids()
    ev["F1"] = sync("/tickets/classification", TK42)
    ev["F1"]["calls"] = path(new_calls(before))
    check("F1 sem large: 200 pelo gpt-fake-mini, mesmo contrato", f1_valid(ev["F1"], TK42)
          and ev["F1"]["calls"][-1] == "openai/gpt-fake-mini classify 200", f"{ev['F1']['calls']} em {ev['F1']['seconds']} s")
    before = call_ids()
    ev["F2"] = sse(TK42)
    ev["F2"]["calls"] = path(new_calls(before))
    check("F2 sem large: 200 SSE pelo claude-fake-mini, com end", ev["F2"]["status"] == 200
          and ev["F2"]["terminal"] == "end" and ev["F2"]["calls"][-1] == "anthropic/claude-fake-mini suggest 200",
          f"{ev['F2']['calls']}; {ev['F2']['chunks']} trechos, 1º em {ev['F2']['first_chunk_s']} s, fim {ev['F2']['total_s']} s")
    before = call_ids()
    ev["F3"] = report(DAY)
    time.sleep(0.5)
    ev["F3"]["calls"] = path(new_calls(before))
    check("F3 sem large: 202, depois failed model_unavailable com motivo, sem mini, resultado 409",
          ev["F3"]["accept_status"] == 202 and ev["F3"].get("final") == "failed"
          and ev["F3"]["failed"]["code"] == "model_unavailable" and ev["F3"]["failed"]["reason"]
          and not any("mini" in c for c in ev["F3"]["calls"]) and ev["F3"]["result_attempt"] == 409,
          f"failed em {ev['F3'].get('final_s')} s, {ev['F3']['calls']}")
    before = call_ids()
    ev["F4"] = sync("/tickets/extraction", F4_INPUTS["pedido-e-produto"][0])
    ev["F4"]["calls"] = path(new_calls(before))
    check("F4 sem large: 503 model_unavailable, sem mini e sem campos nulos fictícios",
          ev["F4"]["status"] == 503 and ev["F4"]["body"].get("code") == "model_unavailable"
          and not any("mini" in c for c in ev["F4"]["calls"]), f"{ev['F4']['status']} {ev['F4']['body']} {ev['F4']['calls']}")
    statuses = [ev["F1"]["status"], ev["F2"]["status"], ev["F4"]["status"]] + ev["F3"]["statuses"]
    check("sem large: nenhum 504 da borda", no_504(statuses), statuses)
    reset()
    return ev


def providers_500(check: Check) -> dict:
    reset()
    failure("openai", "error_500")
    failure("anthropic", "error_500")
    ev = {}
    for feature, call in (("F1", lambda: sync("/tickets/classification", TK42)), ("F2", lambda: sse(TK42)),
                          ("F4", lambda: sync("/tickets/extraction", TK42))):
        before = call_ids()
        ev[feature] = call()
        ev[feature]["calls"] = path(new_calls(before))
        body = ev[feature]["body"]
        check(f"{feature} com os dois providers fora: erro explícito 503, sem 504",
              ev[feature]["status"] == 503 and body.get("code") == "model_unavailable",
              f"{ev[feature]['status']} {body} em {ev[feature].get('seconds', ev[feature].get('total_s'))} s, "
              f"{len(ev[feature]['calls'])} chamadas")
    reset()
    return ev


def f2_midstream(check: Check) -> dict:
    reset()
    failure("anthropic", "midstream_error", "claude-fake-large")
    before = call_ids()
    res = sse(TK42)
    res["calls"] = new_calls(before)
    check("F2 midstream: 200 + texto parcial antes do erro", res["status"] == 200 and res["chunks"] > 0,
          f"{res['chunks']} trechos ({res['text_len']} caracteres), 1º em {res['first_chunk_s']} s")
    check("F2 midstream: event error com ticket_id e message", res["terminal"] == "error"
          and res["terminal_data"] == {"ticket_id": "TK-00042", "message": "A geração foi interrompida"},
          res["terminal_data"])
    check("F2 midstream: nada depois do error (sem end) e fluxo encerrado",
          res["events_after_terminal"] == 0, f"encerrou em {res['total_s']} s")
    check("F2 midstream: 1 chamada, sem nova geração misturada (nem retry nem fallback)",
          len(res["calls"]) == 1 and res["calls"][0]["model"] == "claude-fake-large", path(res["calls"]))
    reset()
    return res


SCENARIOS = {
    "normal": ("10-normal", normal),
    "f1-timeout": ("11-f1-timeout", lambda c: timeout_scenario(c, "F1")),
    "f4-timeout": ("12-f4-timeout", lambda c: timeout_scenario(c, "F4")),
    "fallback-tecnico": ("13-fallback-tecnico", technical_fallback),
    "larges-500": ("14-larges-500", larges_500),
    "providers-500": ("15-providers-500", providers_500),
    "f2-midstream": ("16-f2-midstream", f2_midstream),
}


def main(names: list[str]) -> int:
    if names == ["todos"]:
        names = list(SCENARIOS)
    if not names or any(n not in SCENARIOS for n in names):
        print(__doc__)
        return 2
    OUT.mkdir(exist_ok=True)
    failed = 0
    for name in names:
        file, run = SCENARIOS[name]
        print(f"== {name}")
        check = Check()
        started = utc()
        try:
            evidence = run(check)
        finally:
            reset()
        record = {"cenario": name, "inicio": started, "fim": utc(), "borda": EDGE,
                  "criterios": check.items, "aprovado": all(i["ok"] for i in check.items), "evidencia": evidence}
        (OUT / f"{file}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        failed += not record["aprovado"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
