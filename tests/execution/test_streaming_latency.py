"""Requisitos de latência da F2 pela borda (enunciado; Passo 14, ADR 0011).

1º trecho ÚTIL em até 1,5 s com o provider normal e antes da metade do tempo total, com o
texto chegando aos poucos até completar. O relógio é monotônico (perf_counter) e o marco é
o primeiro evento `data` completo com texto: cabeçalhos não contam.
"""

import pytest

from conftest import F2_FIRST_CONTENT_LIMIT, T42

TICKETS = [("TK-00042", T42), ("TK-00100", "Fui cobrado duas vezes no cartão pela mesma compra")]


@pytest.mark.parametrize("ticket_id, text", TICKETS)
def test_primeiro_trecho_em_ate_1_5s_e_antes_da_metade_do_total(edge, ticket_id, text):
    stream = edge.stream({"ticket_id": ticket_id, "text": text})

    assert stream.status == 200 and stream.terminal == "end"
    first = stream.first_content_s
    assert first is not None
    assert first <= F2_FIRST_CONTENT_LIMIT, first
    assert first < stream.total_s / 2, (first, stream.total_s)


def test_texto_chega_aos_poucos_ate_completar(edge):
    stream = edge.stream({"ticket_id": "TK-00042", "text": T42})

    times = [t for t, _ in stream.chunks]
    # ~606 trechos espalhados por ~15 s: o conteúdo NÃO chega todo de uma vez no fim.
    assert len(times) > 100
    assert times[-1] - times[0] > 10.0
    # em cada segundo da geração chega texto novo (nenhum buraco que indique acúmulo)
    seconds_with_content = {int(t) for t in times}
    assert set(range(int(times[0]) + 1, int(times[-1]))) <= seconds_with_content
    # a metade do texto já estava na tela muito antes do fim
    half = len(stream.text) // 2
    received, at_half = 0, None
    for t, chunk in stream.chunks:
        received += len(chunk)
        if received >= half:
            at_half = t
            break
    assert at_half < stream.total_s - 5.0


def test_cabecalhos_nao_sao_conteudo(edge):
    """O marco do requisito é o 1º texto, nunca os cabeçalhos (que podem vir antes)."""
    stream = edge.stream({"ticket_id": "TK-00042", "text": T42})

    assert stream.headers_s <= stream.first_content_s
    assert stream.chunks[0][1] != ""
