"""Instrumento de validação do relatório assíncrono da F3 (Passo 15), sempre pela borda.

Executa o ciclo completo como o painel faria e registra cada passo com relógio monotônico:

    POST /reports/topics  ->  202 + Location + Retry-After
    GET  <Location>       ->  200 pending/running (progress) ... até 303 ou 200 failed
    GET  <Location do 303> -> 200 com o relatório

O cliente NÃO segue redirecionamentos (o 303 precisa ser visto). Os limites de espera abaixo
servem só para o instrumento não travar; nunca encerram nem "aprovam" o job no servidor.

Dois roteiros:

    mensal     provider normal; agosto inteiro; exige 202 em <= 1 s, done, 5.000 tickets,
               34 chamadas `topics` 200 em /admin/calls e o mesmo resultado na 2ª leitura
    falha-60s  os dois providers inteiros em error_500 (sem `model`); exige 202 em <= 1 s,
               `failed` com motivo em <= 60 s desde ANTES do POST e nenhum 504 da borda

Uso (Python 3.12 + httpx; sem dependências do helpdesk):

    python docs/assincrono/validar_relatorio.py mensal    [--intervalo-fixo S] [--saida arq.json]
    python docs/assincrono/validar_relatorio.py falha-60s [--intervalo-fixo S] [--saida arq.json]

`--intervalo-fixo` troca o Retry-After por um intervalo menor só para medir com mais
resolução o instante em que o estado muda (o painel real usaria o Retry-After).
Variáveis: HELPDESK_BASE_URL (padrão http://localhost:8000) e PROVIDER_ADMIN_URL
(padrão http://localhost:8090). Saída: 0 todos os critérios ok, 1 algum critério falhou.
"""

import argparse
import json
import os
import pathlib
import sys
import time
from datetime import datetime, timezone

import httpx

EDGE = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090")
MONTH = {"start": "2026-08-01", "end": "2026-08-31"}
ACCEPT_LIMIT = 1.0          # requisito: aceite do mês em até 1 s
FAILURE_LIMIT = 60.0        # requisito: falha visível em até 60 s (dois providers em error_500)
INSTRUMENT_LIMIT = {"mensal": 30 * 60.0, "falha-60s": 120.0}  # só para não travar o instrumento


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def provider_calls(admin: httpx.Client, task: str = "topics", since: str = "") -> list[dict]:
    body = admin.get("/admin/calls", params={"last": 5000}).json()
    rows = [c for c in body if c["task"] == task and c["ts"] >= since]
    return sorted(rows, key=lambda c: c["ts"])


def run(script: str, fixed_interval: float | None) -> dict:
    edge = httpx.Client(base_url=EDGE, timeout=httpx.Timeout(45.0, connect=5.0), follow_redirects=False)
    admin = httpx.Client(base_url=PROVIDER, timeout=30.0)
    admin.post("/admin/reset").raise_for_status()
    if script == "falha-60s":
        for name in ("openai", "anthropic"):  # provider INTEIRO: large e mini
            admin.post("/admin/failures", json={"provider": name, "mode": "error_500"}).raise_for_status()
    modes = admin.get("/admin/failures").json()

    since = utc()
    t0 = time.monotonic()  # instante inicial: ANTES do POST
    accepted = edge.post("/reports/topics", json=MONTH)
    accept_s = time.monotonic() - t0
    out = {"roteiro": script, "inicio_utc": since, "periodo": MONTH, "modos_do_provider": modes,
           "aceite": {"status": accepted.status_code, "segundos": round(accept_s, 4),
                      "location": accepted.headers.get("location"),
                      "retry_after": accepted.headers.get("retry-after"),
                      "corpo": _json(accepted)},
           "consultas": [], "edge_504": 0}
    if accepted.status_code != 202:
        return _finish(out, admin, since, None)

    location = accepted.headers["location"]
    deadline = t0 + INSTRUMENT_LIMIT[script]
    final, redirect = None, None
    while time.monotonic() < deadline:
        wait = fixed_interval or float(accepted.headers.get("retry-after", "5"))
        time.sleep(wait if out["consultas"] else min(wait, 0.2))
        q0 = time.monotonic()
        status = edge.get(location)
        q_s = time.monotonic() - q0
        body = _json(status)
        out["edge_504"] += status.status_code == 504
        out["consultas"].append({"t": round(time.monotonic() - t0, 3), "http": status.status_code,
                                 "estado": (body or {}).get("state", "done" if status.status_code == 303 else None),
                                 "progress": (body or {}).get("progress"),
                                 "retry_after": status.headers.get("retry-after"),
                                 "location": status.headers.get("location"),
                                 "resposta_s": round(q_s, 4)})
        if status.status_code == 303:
            redirect = status.headers["location"]
            final = "done"
            break
        if body and body.get("state") == "failed":
            final = "failed"
            out["falha"] = body
            break
    out["estado_final"] = final
    out["tempo_ate_terminal_s"] = out["consultas"][-1]["t"] if final else None

    if redirect:
        r0 = time.monotonic()
        result = edge.get(redirect)
        out["resultado"] = {"status": result.status_code, "url": redirect,
                            "segundos": round(time.monotonic() - r0, 4), "corpo": _json(result)}
        calls_before = len(provider_calls(admin, since=since))
        again = edge.get(redirect)
        out["segunda_leitura"] = {"status": again.status_code,
                                  "igual": _json(again) == out["resultado"]["corpo"],
                                  "chamadas_novas": len(provider_calls(admin, since=since)) - calls_before}
    if script == "falha-60s":
        time.sleep(5)  # janela para detectar um lote iniciado DEPOIS da falha
    return _finish(out, admin, since, final)


def _finish(out: dict, admin: httpx.Client, since: str, final: str | None) -> dict:
    calls = provider_calls(admin, since=since)
    out["chamadas"] = [{k: c[k] for k in ("ts", "provider", "model", "status", "input_tokens",
                                          "output_tokens", "duration_ms")} for c in calls]
    out["resumo_chamadas"] = {
        "total": len(calls),
        "por_modelo_status": _count((c["model"], c["status"]) for c in calls),
        "tokens_entrada": sum(c["input_tokens"] or 0 for c in calls),
        "tokens_saida": sum(c["output_tokens"] or 0 for c in calls),
    }
    out["criterios"] = _criteria(out, final)
    admin.post("/admin/reset").raise_for_status()  # providers de volta ao normal
    return out


def _criteria(out: dict, final: str | None) -> dict:
    accept = out["aceite"]
    c = {"202": accept["status"] == 202,
         "aceite_ate_1s": accept["segundos"] <= ACCEPT_LIMIT,
         "location": bool(accept["location"]),
         "retry_after": bool(accept["retry_after"]),
         "sem_504_da_borda": out["edge_504"] == 0 and accept["status"] != 504}
    if out["roteiro"] == "mensal":
        body = (out.get("resultado") or {}).get("corpo") or {}
        topics = body.get("topics") or []
        calls = out["chamadas"]
        c.update({
            "done": final == "done",
            "resultado_200": (out.get("resultado") or {}).get("status") == 200,
            "periodo_preservado": body.get("start") == MONTH["start"] and body.get("end") == MONTH["end"],
            "total_5000": body.get("total_tickets") == 5000,
            "temas_contagens_exemplos": bool(topics) and all(
                t["count"] > 0 and 1 <= len(t["examples"]) <= 3 for t in topics),
            "34_chamadas_topics_200": len(calls) == 34 and all(x["status"] == 200 for x in calls),
            "progresso_monotonico": _monotonic(out["consultas"]),
            "segunda_leitura_igual_sem_chamadas": bool(out.get("segunda_leitura", {}).get("igual"))
                                                  and out.get("segunda_leitura", {}).get("chamadas_novas") == 0,
        })
    else:
        c.update({
            "failed": final == "failed",
            "falha_ate_60s": final == "failed" and out["tempo_ate_terminal_s"] <= FAILURE_LIMIT,
            "motivo": bool((out.get("falha") or {}).get("reason")),
            "nenhum_lote_depois_da_falha": len(out["chamadas"]) <= 3,
        })
    return c


def _monotonic(consultas: list[dict]) -> bool:
    done = [int(q["progress"].split("/")[0]) for q in consultas if q.get("progress")]
    return all(a <= b for a, b in zip(done, done[1:]))


def _count(pairs) -> dict:
    out: dict[str, int] = {}
    for model, status in pairs:
        out[f"{model} {status}"] = out.get(f"{model} {status}", 0) + 1
    return out


def _json(response: httpx.Response):
    try:
        return response.json()
    except ValueError:
        return None if not response.text else {"texto": response.text[:300]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("roteiro", choices=["mensal", "falha-60s"])
    parser.add_argument("--intervalo-fixo", type=float, default=None)
    parser.add_argument("--saida", type=pathlib.Path, default=None)
    args = parser.parse_args()
    out = run(args.roteiro, args.intervalo_fixo)
    if args.saida:
        args.saida.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    view = {k: v for k, v in out.items() if k not in ("chamadas", "consultas", "resultado")}
    view["consultas"] = f"{len(out['consultas'])} (primeira e última abaixo)"
    view["primeira_consulta"] = out["consultas"][0] if out["consultas"] else None
    view["ultima_consulta"] = out["consultas"][-1] if out["consultas"] else None
    print(json.dumps(view, ensure_ascii=False, indent=2))
    ok = all(out["criterios"].values())
    print("\nCRITÉRIOS:", "todos ok" if ok else "FALHOU: " + ", ".join(k for k, v in out["criterios"].items() if not v))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
