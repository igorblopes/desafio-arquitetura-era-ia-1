"""Exercícios didáticos do Passo 14 (4.13 a 4.15): lista x generator x async generator.

Sem o helpdesk e sem rede: um "modelo" falso gera 5 trechos, um a cada 0,2 s. O que muda
entre os exemplos é QUANDO o consumidor recebe o 1º trecho.

    python docs/streaming/exemplo_generators.py
"""

import asyncio
import time

PIECES = ["Olá", "!", " Sinto", " muito", " pelo atraso."]
DELAY = 0.2


def model_tokens():
    """O produtor: cada trecho só existe depois de DELAY (como um token do decode)."""
    for piece in PIECES:
        time.sleep(DELAY)
        yield piece


def as_list():
    return list(model_tokens())                 # acumula TUDO antes de devolver


def fake_stream():
    text = "".join(model_tokens())              # acumula tudo...
    for piece in [text[i:i + 4] for i in range(0, len(text), 4)]:
        yield piece                             # ...e depois "fatia": parece streaming, não é


def real_stream():
    for piece in model_tokens():                # repassa cada trecho assim que ele existe
        yield piece


def consume(label, iterable_factory):
    start = time.perf_counter()
    first = None
    count = 0
    for _ in iterable_factory():
        count += 1
        first = first or time.perf_counter() - start
    total = time.perf_counter() - start
    print(f"{label:<34} 1º trecho {first:5.2f} s | total {total:5.2f} s | {count} trechos")


def iterator_protocol():
    gen = real_stream()
    print("type:", type(gen).__name__, "| iter(gen) is gen:", iter(gen) is gen)
    print("next ->", repr(next(gen)), "| next ->", repr(next(gen)))
    gen.close()                                 # GeneratorExit dentro do generator; libera recursos
    try:
        next(gen)
    except StopIteration:
        print("depois de close(): StopIteration (o generator acabou)")


async def async_model_tokens():
    for piece in PIECES:
        await asyncio.sleep(DELAY)              # suspende a coroutine; o loop segue livre
        yield piece


async def async_consume():
    start = time.perf_counter()
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    beat = asyncio.create_task(heartbeat())
    first = None
    async for _ in async_model_tokens():
        first = first or time.perf_counter() - start
    beat.cancel()
    print(f"{'async generator + async for':<34} 1º trecho {first:5.2f} s | total "
          f"{time.perf_counter() - start:5.2f} s | outra task rodou {ticks} vezes no meio")

    agen = async_model_tokens()
    print("async next ->", repr(await anext(agen)))
    await agen.aclose()                         # o equivalente assíncrono de close()
    print("depois de aclose(): o async generator foi encerrado")


if __name__ == "__main__":
    consume("lista (return)", as_list)
    consume("falso streaming (acumula e fatia)", fake_stream)
    consume("streaming real (yield ao receber)", real_stream)
    iterator_protocol()
    asyncio.run(async_consume())
