"""Executa, sem reescrever, os blocos `bash` de uma seção do README (Passo 16).

Serve para provar que o roteiro publicado funciona exatamente como está escrito: o script
extrai os blocos de código da seção pedida, junta-os num único script bash (as variáveis do
primeiro bloco valem para os seguintes) e roda com `set -x`, imprimindo cada comando antes da
saída dele. Nada é adaptado; se o README estiver errado, a execução mostra.

Uso, na raiz do repositório, com o ambiente no ar:

    python docs/homologacao/executar_roteiro_readme.py "Roteiro de governança"
    python docs/homologacao/executar_roteiro_readme.py "Roteiro de governança" --ate "Outras verificações"

Requer bash e curl (Linux, macOS ou Git Bash no Windows).
"""

import argparse
import pathlib
import re
import subprocess
import sys

README = pathlib.Path(__file__).resolve().parents[2] / "README.md"


def blocks(section: str, stop: str | None) -> list[str]:
    text = README.read_text(encoding="utf-8")
    start = text.index(f"## {section}")
    end = text.index(f"### {stop}", start) if stop else text.find("\n## ", start + 3)
    body = text[start:end if end != -1 else None]
    return re.findall(r"```bash\n(.*?)```", body, flags=re.S)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("secao")
    parser.add_argument("--ate", default=None, help="subseção (###) onde parar")
    args = parser.parse_args()
    code = blocks(args.secao, args.ate)
    if not code:
        print("nenhum bloco bash encontrado", file=sys.stderr)
        return 2
    script = "set -x\n" + "\n".join(code)
    print(f"# {len(code)} blocos bash extraídos de '## {args.secao}' em {README.name}\n", flush=True)
    return subprocess.run(["bash", "-c", script], cwd=README.parent).returncode


if __name__ == "__main__":
    sys.exit(main())
