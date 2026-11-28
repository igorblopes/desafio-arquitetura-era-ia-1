"""Sondas do Passo 14: streaming (SSE) da F2 medido em cada fronteira e pela borda.

Cada subcomando roda um experimento contra o ambiente real do docker compose, grava a
evidência em JSON em docs/streaming/evidencias/ e imprime um resumo. Nada de mock: os
tempos são os que o cliente vê e as chamadas físicas são as de /admin/calls.

Roda num container de ferramentas ligado à rede do compose (para enxergar provider-fake,
gateway e app por dentro) e à borda pelo host:

    docker run --rm --network desafio-arquitetura-era-ia-1_default --env-file .env \
      -v "${PWD}:/w" -w /w passo13-tools python docs/streaming/sondas_streaming.py <exp>

Experimentos: baseline, provider, gateway, normal, fronteiras, integridade, fallback-500,
timeout, midstream, larges-500, tudo-500, tudo-timeout, custo, desconexao, concorrencia,
consumidor-lento, governanca <rotulo> (com a app recriada com outra chave).

O provider é estado global: rode um experimento por vez e nunca junto com as suítes.
A chave de provider e a master key só são lidas aqui (ferramenta de laboratório), nunca
pela app: a sonda precisa delas para falar com o provider direto e consultar o gasto.
"""

import json
import os
import pathlib
import statistics
import sys
import threading
import time
from datetime import datetime, timezone

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from medir_sse import T42, measure, sse_events  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = pathlib.Path(__file__).resolve().parent / "evidencias"
EDGE = os.environ.get("HELPDESK_BASE_URL", "http://host.docker.internal:8000")
APP = os.environ.get("APP_INTERNAL_URL", "http://app:8080")
GATEWAY = os.environ.get("GATEWAY_INTERNAL_URL", "http://gateway:4000")
PROVIDER = os.environ.get("PROVIDER_ADMIN_URL", "http://provider-fake:8090")

GPT_L, CLA_L, GPT_M, CLA_M = "gpt-fake-large", "claude-fake-large", "gpt-fake-mini", "claude-fake-mini"
PROVIDER_OF = {GPT_L: "openai", GPT_M: "openai", CLA_L: "anthropic", CLA_M: "anthropic"}
# US$ por token (provider-fake/README.md), para o custo ESPERADO a partir dos tokens.
PRICE = {GPT_L: (2.5e-6, 10e-6), CLA_L: (3e-6, 15e-6), GPT_M: (0.15e-6, 0.6e-6),
         CLA_M: (0.8e-6, 4e-6)}

T100 = "Fui cobrado duas vezes no cartão pela mesma compra"
GOLDEN = ROOT / "tests" / "characterization" / "expected"
TASK = "suggest"
PROMPT = f"TASK: {TASK}\n{T42}"

provider = httpx.Client(base_url=PROVIDER, timeout=10.0)


# ------------------------------------------------------------------ utilidades

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def reset() -> None:
    provider.post("/admin/reset").raise_for_status()


def fail(model: str | None, mode: str, prov: str | None = None) -> None:
    body = {"provider": prov or PROVIDER_OF[model], "mode": mode}
    if model is not None:
        body["model"] = model
    provider.post("/admin/failures", json=body).raise_for_status()


def calls(task: str | None = TASK) -> list[dict]:
    body = provider.get("/admin/calls", params={"last": 500}).json()
    if task is not None:
        body = [c for c in body if c["task"] == task]
    return sorted(body, key=lambda c: c["ts"])


def slim(call: dict) -> dict:
    return {k: call[k] for k in ("ts", "provider", "model", "task", "stream", "status",
                                 "input_tokens", "output_tokens", "duration_ms")}


def settled(limit: float = 30.0) -> list[dict]:
    """Espera as chamadas pararem de mudar (cadeia do gateway e gerações terminadas)."""
    deadline = time.monotonic() + limit
    last = None
    while time.monotonic() < deadline:
        current = [(c["model"], c["status"], c["duration_ms"]) for c in calls()]
        if current == last and all(c[2] is not None for c in current):
            break
        last = current
        time.sleep(1.0)
    return [slim(c) for c in calls()]


def expected_cost(call: dict) -> float | None:
    """Custo pelo consumo que o PROVIDER registrou. Tentativa que falhou sem gerar (status
    de erro e duração 0) não é cobrada; geração interrompida não tem output_tokens."""
    if call["input_tokens"] is None or (call["status"] != 200 and not call["duration_ms"]):
        return 0.0
    price_in, price_out = PRICE[call["model"]]
    return round(call["input_tokens"] * price_in + (call["output_tokens"] or 0) * price_out, 8)


def spend_logs(since: str) -> list[dict]:
    """Registros por requisição do gateway (LiteLLM_SpendLogs) da chave helpdesk-app."""
    r = httpx.get(f"{GATEWAY}/spend/logs", params={"start_date": since[:10], "end_date": "2099-01-01",
                                                   "summarize": "false"},
                  headers={"Authorization": f"Bearer {os.environ['GATEWAY_MASTER_KEY']}"},
                  timeout=30.0)
    r.raise_for_status()
    rows = [x for x in r.json() if x["startTime"] >= since.replace("+00:00", "")
            and (x.get("metadata") or {}).get("user_api_key_alias") == "helpdesk-app"]
    return [{"inicio": x["startTime"], "modelo": x["model"], "grupo": x["model_group"],
             "status": x["status"], "prompt_tokens": x["prompt_tokens"],
             "completion_tokens": x["completion_tokens"], "custo": x["spend"]}
            for x in sorted(rows, key=lambda x: x["startTime"])]


def stats(values: list[float]) -> dict:
    ordered = sorted(values)
    result = {"n": len(ordered), "min": round(ordered[0], 4), "max": round(ordered[-1], 4),
              "media": round(statistics.mean(ordered), 4),
              "mediana": round(statistics.median(ordered), 4)}
    if len(ordered) >= 20:
        result["p95"] = round(statistics.quantiles(ordered, n=20, method="inclusive")[-1], 4)
    return result


def save(name: str, data: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"gerado_em": now(), "borda": EDGE, **data}
    path = OUT / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"evidência: {path.relative_to(ROOT)}")


def golden(name: str) -> dict:
    return json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))


def compact(tl: dict, keep_chunks: int = 3) -> dict:
    """Linha do tempo sem a lista inteira de chunks (que pode ter centenas)."""
    out = {k: v for k, v in tl.items() if k not in ("chunks", "eventos", "texto")}
    out["primeiros_chunks"] = tl["chunks"][:keep_chunks]
    out["ultimos_chunks"] = tl["chunks"][-keep_chunks:]
    out["eventos_por_tipo"] = {}
    for e in tl["eventos"]:
        out["eventos_por_tipo"][e["evento"]] = out["eventos_por_tipo"].get(e["evento"], 0) + 1
    out["caracteres"] = len(tl["texto"])
    return out


def run_edge(label: str, ticket_id: str = "TK-00042", text: str = T42, **kw) -> dict:
    before = len(calls())
    tl = measure(ticket_id, text, base_url=EDGE, **kw)
    new = settled()[before:]
    tl["chamadas"] = new
    print(f"{label}: status={tl['status']} headers={tl['headers_s']} "
          f"1º trecho={tl['primeiro_trecho_s']} terminal={tl['terminal']}@{tl['terminal_s']} "
          f"total={tl['total_s']} chunks={tl['n_chunks']} chars={len(tl['texto'])} "
          f"corpo_erro={tl['corpo_erro']}")
    for c in new:
        print("   ", c["model"], "stream" if c["stream"] else "sem-stream", c["status"],
              c["input_tokens"], c["output_tokens"], c["duration_ms"])
    return tl


# ------------------------------------------------------------------ antes da mudança

def baseline() -> None:
    """F2 síncrona (antes do streaming): resposta JSON inteira pela borda."""
    reset()
    client = httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0))
    runs = []
    for name, rounds in (("reply_suggestion_TK-00042", 3), ("reply_suggestion_TK-00100", 3)):
        ref = golden(name)
        for i in range(rounds):
            before = len(calls())
            start = time.perf_counter()
            with client.stream("POST", EDGE + "/tickets/reply-suggestion",
                               json=ref["request"]) as response:
                headers = time.perf_counter() - start
                body = response.read()
                total = time.perf_counter() - start
            data = json.loads(body)
            new = settled()[before:]
            run = {"entrada": name, "execucao": i + 1, "status": response.status_code,
                   "content_type": response.headers.get("content-type"),
                   "ttfb_s": round(headers, 4), "total_s": round(total, 4),
                   # Sem streaming, o primeiro conteúdo utilizável É a resposta inteira.
                   "primeiro_conteudo_s": round(total, 4),
                   "caracteres": len(data.get("suggestion", "")),
                   "igual_ao_golden": data == ref["body"], "chamadas": new,
                   "custo_esperado": [expected_cost(c) for c in new]}
            runs.append(run)
            print(name, i + 1, run["status"], run["ttfb_s"], run["total_s"], run["caracteres"],
                  run["igual_ao_golden"], [(c["model"], c["stream"], c["input_tokens"],
                                            c["output_tokens"]) for c in new])
    save("01-baseline-sincrona", {
        "descricao": "F2 síncrona (commit a7650bc), resposta JSON inteira; 2 entradas da "
                     "caracterização x 3",
        "resumo": {"ttfb": stats([r["ttfb_s"] for r in runs]),
                   "total": stats([r["total_s"] for r in runs])},
        "corpo_exemplo": golden("reply_suggestion_TK-00042")["body"],
        "execucoes": runs})
    reset()


# ------------------------------------------------------------------ provider e gateway

def _raw_stream(url: str, headers: dict, body: dict) -> dict:
    """Lê um stream SSE nativo registrando quando cada evento chega."""
    start = time.perf_counter()
    events, first_text, status, ctype, head = [], None, None, None, None
    with httpx.stream("POST", url, json=body, headers=headers, timeout=60.0) as r:
        head, status, ctype = round(time.perf_counter() - start, 4), r.status_code, \
            r.headers.get("content-type")
        litellm = {k: v for k, v in r.headers.items() if k.startswith("x-litellm-")
                   and k in ("x-litellm-model-group", "x-litellm-attempted-fallbacks",
                             "x-litellm-attempted-retries", "x-litellm-model-name")}
        for name, data in sse_events(r.iter_lines()):
            t = round(time.perf_counter() - start, 4)
            events.append((t, name, data))
            if first_text is None and _has_text(data):
                first_text = t
    total = round(time.perf_counter() - start, 4)
    text_events = [e for e in events if _has_text(e[2])]
    return {"status": status, "content_type": ctype, "headers_s": head,
            "primeiro_texto_s": first_text, "total_s": total, "eventos": len(events),
            "eventos_com_texto": len(text_events),
            "espalhamento_s": round(text_events[-1][0] - text_events[0][0], 4) if text_events else None,
            "headers_litellm": litellm,
            "primeiros_eventos": [{"t": t, "event": n, "data": d[:300]} for t, n, d in events[:4]],
            "ultimos_eventos": [{"t": t, "event": n, "data": d[:400]} for t, n, d in events[-4:]]}


def _has_text(data: str) -> bool:
    try:
        d = json.loads(data)
    except ValueError:
        return False
    if not isinstance(d, dict):
        return False
    if d.get("type") == "content_block_delta":
        return bool(d["delta"].get("text"))
    return any((c.get("delta") or {}).get("content") for c in d.get("choices", []) or [])


def _anthropic(model: str = CLA_L) -> tuple[str, dict, dict]:
    return (f"{PROVIDER}/anthropic/v1/messages",
            {"x-api-key": os.environ["FAKE_ANTHROPIC_KEY"], "anthropic-version": "2023-06-01"},
            {"model": model, "max_tokens": 2000, "stream": True,
             "messages": [{"role": "user", "content": PROMPT}]})


def _openai(model: str = GPT_L) -> tuple[str, dict, dict]:
    return (f"{PROVIDER}/openai/v1/chat/completions",
            {"Authorization": f"Bearer {os.environ['FAKE_OPENAI_KEY']}"},
            {"model": model, "stream": True, "stream_options": {"include_usage": True},
             "messages": [{"role": "user", "content": PROMPT}]})


def _gateway(key: str | None = None) -> tuple[str, dict, dict]:
    return (f"{GATEWAY}/v1/chat/completions",
            {"Authorization": f"Bearer {key or os.environ['HELPDESK_GATEWAY_KEY']}"},
            {"model": "reply-suggestion", "stream": True,
             "stream_options": {"include_usage": True},
             "messages": [{"role": "user", "content": PROMPT}]})


def _probe(label: str, target, setup=()) -> dict:
    reset()
    for model, mode in setup:
        fail(model, mode)
    url, headers, body = target
    result = _raw_stream(url, headers, body)
    result["chamadas"] = settled()
    print(f"{label}: status={result['status']} headers={result['headers_s']} "
          f"1º texto={result['primeiro_texto_s']} total={result['total_s']} "
          f"eventos={result['eventos']} com_texto={result['eventos_com_texto']}")
    for c in result["chamadas"]:
        print("   ", c["model"], c["stream"], c["status"], c["input_tokens"], c["output_tokens"],
              c["duration_ms"])
    reset()
    return {"rotulo": label, "falhas": setup, **result}


def provider_native() -> None:
    """Contratos nativos de streaming dos dois providers (só para entender o formato)."""
    runs = [_probe("anthropic normal", _anthropic()),
            _probe("openai normal", _openai()),
            _probe("anthropic midstream_error", _anthropic(), [(CLA_L, "midstream_error")]),
            _probe("openai midstream_error", _openai(), [(GPT_L, "midstream_error")]),
            _probe("anthropic error_500", _anthropic(), [(CLA_L, "error_500")]),
            _probe("anthropic mini normal", _anthropic(CLA_M))]
    save("02-provider-nativo", {"descricao": "streaming direto no provider-fake, TASK: suggest",
                                "execucoes": runs})


def gateway_stream() -> None:
    """O mesmo pedido pelo gateway: formato normalizado, erros, fallback antes do conteúdo."""
    runs = [_probe("gateway normal", _gateway()),
            _probe("gateway primário midstream_error", _gateway(), [(CLA_L, "midstream_error")]),
            _probe("gateway primário error_500", _gateway(), [(CLA_L, "error_500")]),
            _probe("gateway primário timeout", _gateway(), [(CLA_L, "timeout")])]
    save("03-gateway-stream", {"descricao": "streaming pelo LiteLLM, capacidade "
                                            "reply-suggestion, chave helpdesk-app",
                               "execucoes": runs})


# ------------------------------------------------------------------ depois da mudança

def normal() -> None:
    """Critérios da F2 pela borda: 1º trecho <= 1,5 s e < metade do total."""
    reset()
    runs = []
    for i in range(10):
        runs.append(run_edge(f"TK-00042 #{i + 1}"))
    for i in range(3):
        runs.append(run_edge(f"TK-00100 #{i + 1}", "TK-00100", T100))
    firsts = [r["primeiro_trecho_s"] for r in runs]
    ratios = [r["proporcao"] for r in runs]
    save("10-normal", {
        "descricao": "F2 em modo normal pela borda; 10 x TK-00042 + 3 x TK-00100",
        "resumo": {"headers": stats([r["headers_s"] for r in runs]),
                   "primeiro_trecho": stats(firsts), "total": stats([r["total_s"] for r in runs]),
                   "proporcao": stats(ratios),
                   "aprovado_1_5s": all(f is not None and f <= 1.5 for f in firsts),
                   "aprovado_metade": all(p is not None and p < 0.5 for p in ratios),
                   "terminais": sorted({r["terminal"] for r in runs})},
        "execucao_detalhada": runs[0],
        "execucoes": [compact(r) for r in runs]})
    reset()


def fronteiras() -> None:
    """Primeiro conteúdo em cada fronteira, com o mesmo pedido e o provider em normal."""
    rows = []
    prov = _probe("1. provider (claude-fake-large, nativo)", _anthropic())
    rows.append({"fronteira": "Provider", "primeiro_conteudo_s": prov["primeiro_texto_s"],
                 "total_s": prov["total_s"], "eventos_com_texto": prov["eventos_com_texto"],
                 "espalhamento_s": prov["espalhamento_s"]})
    gw = _probe("2. gateway (LiteLLM)", _gateway())
    rows.append({"fronteira": "AI Gateway", "primeiro_conteudo_s": gw["primeiro_texto_s"],
                 "total_s": gw["total_s"], "eventos_com_texto": gw["eventos_com_texto"],
                 "espalhamento_s": gw["espalhamento_s"]})
    rows.append(_adapter_boundary())
    for label, base in (("Aplicação (app:8080, sem a borda)", APP), ("Borda (localhost:8000)", EDGE)):
        reset()
        tl = measure(base_url=base)
        print(f"{label}: 1º trecho={tl['primeiro_trecho_s']} total={tl['total_s']} "
              f"chunks={tl['n_chunks']}")
        rows.append({"fronteira": label, "headers_s": tl["headers_s"],
                     "primeiro_conteudo_s": tl["primeiro_trecho_s"], "total_s": tl["total_s"],
                     "eventos_com_texto": tl["n_chunks"], "espalhamento_s": tl["espalhamento_s"],
                     "chamadas": settled()})
    save("12-fronteiras", {"descricao": "1º conteúdo e espalhamento em cada fronteira",
                           "fronteiras": rows})
    reset()


def _adapter_boundary() -> dict:
    """O adapter REAL da app (app/helpdesk/adapters/gateway.py) consumido em processo."""
    reset()
    os.environ.setdefault("GATEWAY_URL", GATEWAY)
    os.environ.setdefault("GATEWAY_API_KEY", os.environ["HELPDESK_GATEWAY_KEY"])
    sys.path.insert(0, str(ROOT / "app"))
    from helpdesk.adapters.gateway import GatewayLanguageModel  # noqa: PLC0415

    model = GatewayLanguageModel()
    start = time.perf_counter()
    times, text = [], ""
    for piece in model.stream("reply-suggestion", PROMPT):
        times.append(round(time.perf_counter() - start, 4))
        text += piece
    total = round(time.perf_counter() - start, 4)
    print(f"3. adapter: 1º trecho={times[0]} total={total} trechos={len(times)}")
    return {"fronteira": "Gateway Adapter (em processo)", "primeiro_conteudo_s": times[0],
            "total_s": total, "eventos_com_texto": len(times),
            "espalhamento_s": round(times[-1] - times[0], 4), "caracteres": len(text),
            "chamadas": settled()}


def integridade() -> None:
    """Concatenação dos chunks = golden master da caracterização (resultado de negócio)."""
    reset()
    results = []
    for name in ("reply_suggestion_TK-00042", "reply_suggestion_TK-00100"):
        ref = golden(name)
        tl = run_edge(name, ref["request"]["ticket_id"], ref["request"]["text"])
        expected = ref["body"]["suggestion"]
        results.append({
            "entrada": name, "igual": tl["texto"] == expected,
            "caracteres": [len(tl["texto"]), len(expected)], "chunks": tl["n_chunks"],
            "terminal": tl["terminal"], "terminal_data": tl["terminal_data"],
            "ticket_id_ok": tl["terminal_data"] == {"ticket_id": ref["request"]["ticket_id"]},
            "quebras_de_linha": tl["texto"].count("\n"),
            "chunks_com_quebra": sum("\n" in c["texto"] for c in tl["chunks"]),
            "chunks_com_espaco_nas_pontas": sum(c["texto"][:1] == " " or c["texto"][-1:] == " "
                                                for c in tl["chunks"]),
            "acentos": sorted({ch for ch in tl["texto"] if ord(ch) > 127}),
            "primeiros_chunks": tl["chunks"][:6], "chamadas": tl["chamadas"]})
        print(name, "igual ao golden:", results[-1]["igual"])
    save("13-integridade", {"descricao": "texto reconstruído (''.join(chunks)) x golden",
                            "resultados": results})
    reset()


def _scenario(name: str, desc: str, setup, runs: int = 1, **kw) -> None:
    out = []
    for i in range(runs):
        reset()
        for model, mode in setup:
            fail(model, mode)
        tl = run_edge(f"{name} #{i + 1}", **kw)
        out.append(compact(tl, keep_chunks=4) | {"chamadas": tl["chamadas"],
                                                 "chunks_total": tl["n_chunks"],
                                                 "texto_final": tl["texto"][-160:]})
    save(name, {"descricao": desc, "falhas": setup, "execucoes": out})
    reset()


def scenario(exp: str) -> None:
    table = {
        "fallback-500": ("14-fallback-500", "primário claude-fake-large em error_500",
                         [(CLA_L, "error_500")], 3),
        "timeout": ("15-timeout", "primário claude-fake-large em timeout",
                    [(CLA_L, "timeout")], 2),
        "slow": ("15b-slow", "primário claude-fake-large em slow (10x mais lento)",
                 [(CLA_L, "slow")], 1),
        "midstream": ("16-midstream", "primário claude-fake-large em midstream_error",
                      [(CLA_L, "midstream_error")], 3),
        "larges-500": ("17-larges-500", "os dois large em error_500, minis no ar",
                       [(CLA_L, "error_500"), (GPT_L, "error_500")], 2),
        "tudo-500": ("18-tudo-500", "os quatro modelos em error_500",
                     [(m, "error_500") for m in (CLA_L, GPT_L, CLA_M, GPT_M)], 2),
        "tudo-timeout": ("19-tudo-timeout", "os quatro modelos em timeout",
                         [(m, "timeout") for m in (CLA_L, GPT_L, CLA_M, GPT_M)], 1),
        "equivalente-midstream": ("20-primario-500-equivalente-midstream",
                                  "primário error_500 e equivalente midstream_error",
                                  [(CLA_L, "error_500"), (GPT_L, "midstream_error")], 1),
    }
    name, desc, setup, runs = table[exp]
    _scenario(name, desc, setup, runs)


# ------------------------------------------------------------------ governança e custo

def _key_spend(key: str) -> float:
    r = httpx.get(f"{GATEWAY}/key/info", params={"key": key},
                  headers={"Authorization": f"Bearer {os.environ['GATEWAY_MASTER_KEY']}"})
    r.raise_for_status()
    return float(r.json()["info"]["spend"] or 0.0)


def _wait_spend(key: str, before: float, limit: float = 40.0) -> float:
    """O LiteLLM grava o gasto em lote (~10 a 15 s): espera mudar ou o limite passar."""
    deadline = time.monotonic() + limit
    value = _key_spend(key)
    while time.monotonic() < deadline and value == before:
        time.sleep(2.0)
        value = _key_spend(key)
    time.sleep(3.0)
    return _key_spend(key)


def custo() -> None:
    """Custo esperado (tokens do provider x preço) x custo registrado na chave helpdesk-app."""
    key = os.environ["HELPDESK_GATEWAY_KEY"]
    cases = [("normal (claude-fake-large)", []),
             ("fallback técnico (gpt-fake-large)", [(CLA_L, "error_500")]),
             ("modelo inferior (claude-fake-mini)", [(CLA_L, "error_500"), (GPT_L, "error_500")]),
             ("falha intermediária (midstream_error)", [(CLA_L, "midstream_error")])]
    rows = []
    for label, setup in cases:
        reset()
        for model, mode in setup:
            fail(model, mode)
        time.sleep(16.0)  # deixa o lote de gasto anterior assentar
        before = _key_spend(key)
        started = datetime.now(timezone.utc).isoformat()
        tl = run_edge(label)
        after = _wait_spend(key, before)
        expected = sum(expected_cost(c) or 0 for c in tl["chamadas"])
        logs = spend_logs(started)
        rows.append({"cenario": label, "terminal": tl["terminal"], "eventos_conteudo": tl["n_chunks"],
                     "caracteres": len(tl["texto"]), "chamadas": tl["chamadas"],
                     "tokens_provider": [(c["model"], c["input_tokens"], c["output_tokens"])
                                         for c in tl["chamadas"]],
                     "custo_esperado_usd": round(expected, 8),
                     "custo_registrado_usd": round(after - before, 8),
                     "registros_do_gateway": logs,
                     "gasto_antes": before, "gasto_depois": after})
        print(f"   esperado={expected:.6f} registrado={after - before:.6f} logs={logs}")
    save("22-custo", {"descricao": "gasto da chave helpdesk-app por cenário (key/info)",
                      "cenarios": rows})
    reset()


def governanca(label: str) -> None:
    """Uma recusa de governança pela borda; a app foi recriada com a chave de teste."""
    reset()
    before = len(calls(None))
    tl = measure(base_url=EDGE)
    time.sleep(2.0)
    after = calls(None)
    result = {"rotulo": label, "status": tl["status"], "content_type": tl["content_type"],
              "corpo": tl["corpo_erro"], "headers_s": tl["headers_s"], "total_s": tl["total_s"],
              "eventos": tl["eventos"], "chamadas_antes": before, "chamadas_depois": len(after),
              "chamadas_novas": [slim(c) for c in after[before:]]}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    save(f"21-governanca-{label}", result)


# ------------------------------------------------------------------ conexões

def desconexao() -> None:
    """O atendente fecha a conexão depois de 20 trechos: o que acontece atrás da borda?"""
    reset()
    tl = measure(base_url=EDGE, stop_after_chunks=20)
    closed_at = time.perf_counter()
    snapshots = []
    for wait in (1, 3, 6, 15):
        time.sleep(wait - (time.perf_counter() - closed_at) if wait > (time.perf_counter() - closed_at) else 0)
        snapshots.append({"s_apos_fechar": wait, "chamadas": [slim(c) for c in calls()]})
    result = {"interrompido_apos_s": tl.get("interrompido_pelo_cliente_s"),
              "chunks_lidos": tl["n_chunks"], "terminal": tl["terminal"], "snapshots": snapshots}
    for s in snapshots:
        print(s["s_apos_fechar"], [(c["model"], c["status"], c["output_tokens"], c["duration_ms"])
                                   for c in s["chamadas"]])
    save("23-desconexao", result)
    reset()


def concorrencia() -> None:
    """N atendentes ao mesmo tempo: o 1º trecho de cada um continua perto de 0,85 s?"""
    rows = []
    for n in (1, 5, 20, 45):
        reset()
        results = [None] * n
        barrier = threading.Barrier(n)

        def worker(i):
            barrier.wait()
            results[i] = measure(f"TK-C{i:03d}", T42, base_url=EDGE)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        firsts = [r["primeiro_trecho_s"] for r in results if r["primeiro_trecho_s"]]
        totals = [r["total_s"] for r in results]
        row = {"simultaneos": n, "primeiro_trecho": stats(firsts) if firsts else None,
               "total": stats(totals),
               "terminais": {t: sum(r["terminal"] == t for r in results) for t in ("end", "error", None)},
               "status": sorted({r["status"] for r in results}),
               "chamadas_provider": len(settled(60))}
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False))
    save("24-concorrencia", {"descricao": "streams simultâneos pela borda, modo normal",
                             "linhas": rows})
    reset()


def consumidor_lento() -> None:
    """Consumidor que dorme 100 ms a cada evento (4x mais lento que a geração)."""
    reset()
    tl = run_edge("consumidor lento", read_delay=0.1)
    save("25-consumidor-lento", compact(tl) | {"chamadas": tl["chamadas"]})
    reset()


EXPERIMENTS = {
    "baseline": baseline, "provider": provider_native, "gateway": gateway_stream,
    "normal": normal, "fronteiras": fronteiras, "integridade": integridade, "custo": custo,
    "desconexao": desconexao, "concorrencia": concorrencia, "consumidor-lento": consumidor_lento,
}

if __name__ == "__main__":
    exp = sys.argv[1]
    if exp == "governanca":
        governanca(sys.argv[2])
    elif exp in EXPERIMENTS:
        EXPERIMENTS[exp]()
    else:
        scenario(exp)
