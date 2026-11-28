"""F2: sugestão de resposta (POST /tickets/reply-suggestion).

O texto completo é comparado com um golden master (expected/*.json) gravado a
partir de respostas reais observadas pela borda. Cada chamada leva ~16 s,
abaixo dos 30 s da borda.

Passo 14 (ADR 0011): a ENTREGA mudou de propósito, de um JSON inteiro para eventos
Server-Sent Events (`data: {"chunk": ...}` em ordem e `event: end` com o ticket_id).
O RESULTADO de negócio caracterizado não mudou: a concatenação dos trechos tem de ser
o mesmo texto do golden master, byte a byte. Os goldens não foram alterados; nas tags
v1-coupled e v2-decoupled este teste continua comparando o JSON inteiro.
"""

import json

import pytest

URL = "/tickets/reply-suggestion"


@pytest.mark.parametrize("golden", [
    "reply_suggestion_TK-00042",   # entrega atrasada
    "reply_suggestion_TK-00100",   # cobrança duplicada
])
def test_sugere_resposta_com_texto_integral(client, load_golden, golden):
    # Arrange
    esperado = load_golden(golden)

    # Act
    resp = client.post(URL, json=esperado["request"])

    # Assert: status, formato de entrega e o resultado lógico reconstruído byte a byte
    assert resp.status_code == esperado["status"], resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert _resultado_logico(resp.text) == esperado["body"]


def _resultado_logico(corpo: str) -> dict:
    """{"ticket_id", "suggestion"} a partir dos eventos SSE: trechos concatenados + end."""
    trechos, terminal = [], None
    for bloco in corpo.split("\n\n"):
        if not bloco:
            continue
        campos = dict(linha.split(": ", 1) for linha in bloco.split("\n"))
        dados = json.loads(campos["data"])
        if campos.get("event") is None:
            assert terminal is None, "conteúdo depois do evento terminal"
            trechos.append(dados["chunk"])
        else:
            assert terminal is None, "dois eventos terminais"
            terminal = (campos["event"], dados)
    assert terminal is not None and terminal[0] == "end", terminal
    return {"ticket_id": terminal[1]["ticket_id"], "suggestion": "".join(trechos)}


@pytest.mark.parametrize("payload, detail", [
    pytest.param({"ticket_id": "TK-1"}, {"detail": [
        {"type": "missing", "loc": ["body", "text"], "msg": "Field required",
         "input": {"ticket_id": "TK-1"}},
    ]}, id="sem-texto"),
    pytest.param({"ticket_id": "", "text": "x"}, {"detail": [
        {"type": "string_too_short", "loc": ["body", "ticket_id"],
         "msg": "String should have at least 1 character", "input": "", "ctx": {"min_length": 1}},
    ]}, id="ticket-id-vazio"),
])
def test_rejeita_entrada_invalida(client, payload, detail):
    resp = client.post(URL, json=payload)

    assert resp.status_code == 422
    assert resp.json() == detail
