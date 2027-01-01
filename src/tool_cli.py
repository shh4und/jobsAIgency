"""CLI determinístico ``job-agent-tool`` para Coding Agents via shell.

Cada chamada usa um cliente MCP in-memory conectado ao mesmo servidor de
``job-agent-mcp`` (``src.mcp_server.build_server()``), garantindo 100% de
paridade na validação de argumentos, schemas ``--help`` e formato JSON de saída.

Uso:
    uv run main.py tool --help
    uv run main.py tool <ferramenta> --help
    uv run main.py tool <ferramenta> [argumentos]
    ./scripts/job-agent-tool <ferramenta> [argumentos]

Códigos de saída:
    0 -> sucesso (JSON no stdout)
    1 -> erro da ferramenta (mensagem no stderr)
    2 -> erro de linha de comando / argumentos inválidos (mensagem no stderr)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, TextIO

from mcp import Client

from src.mcp_server import build_server

USAGE = """\
Uso: job-agent-tool <ferramenta> [argumentos]
     job-agent-tool <ferramenta> --help   exibe descrição e JSON Schema da ferramenta

Argumentos podem ser um único objeto JSON:
  '{"job_id": "abc..."}'   inline
  @args.json               lido de um arquivo
  -                        lido do stdin

ou campos nomeados:
  chave=valor              string literal
  chave=@arquivo.md        string lida de um arquivo
  chave:=json              qualquer valor JSON (número, booleano, lista, objeto)
  chave:=@dados.json       valor JSON lido de um arquivo

A saída é JSON puro no stdout. Exit 1 = erro da ferramenta (stderr); exit 2 = uso inválido.
"""

_FIELD_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(:?)=(.*)", re.DOTALL)


class UsageError(Exception):
    """Indica linha de comando malformada ou impossível de converter em argumentos."""


def _read_file(path: str) -> str:
    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"Não foi possível ler {path}: {exc.strerror or exc}") from exc


def _load_json(text: str, source: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise UsageError(f"{source} não é JSON válido: {exc}") from exc


def parse_arguments(tokens: list[str], stdin: TextIO) -> dict[str, Any]:
    """Converte os tokens após o nome da ferramenta em dicionário de argumentos."""
    if not tokens:
        return {}
    if len(tokens) == 1 and tokens[0].lstrip()[:1] in ("{", "@", "-", "["):
        token = tokens[0]
        if token == "-":
            value = _load_json(stdin.read(), "stdin")
        elif token.startswith("@"):
            value = _load_json(_read_file(token[1:]), token[1:])
        else:
            value = _load_json(token, "O argumento")
        if not isinstance(value, dict):
            raise UsageError("Os argumentos devem formar um objeto JSON.")
        return value

    arguments: dict[str, Any] = {}
    for token in tokens:
        match = _FIELD_RE.fullmatch(token)
        if not match:
            raise UsageError(
                f"Esperado chave=valor, chave=@arquivo, chave:=json ou chave:=@arquivo; "
                f"recebido {token!r}."
            )
        key, as_json, raw = match.groups()
        if key in arguments:
            raise UsageError(f"Argumento {key!r} informado mais de uma vez.")
        text = _read_file(raw[1:]) if raw.startswith("@") else raw
        arguments[key] = _load_json(text, key) if as_json else text
    return arguments


def _extract_result_payload(result: Any) -> Any:
    if result.structured_content is not None:
        return result.structured_content
    texts = [
        getattr(block, "text", "")
        for block in (result.content or [])
        if getattr(block, "text", "")
    ]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return {"result": texts[0]}
    return {"result": "\n".join(texts)}


async def run(
    args: list[str],
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """Executa uma invocação do CLI e retorna o código de saída."""
    if not args or args[0] in ("-h", "--help", "help"):
        async with Client(build_server()) as client:
            listed = (await client.list_tools()).tools
        stdout.write(USAGE + "\nFerramentas disponíveis:\n")
        width = max((len(tool.name) for tool in listed), default=20)
        for tool in sorted(listed, key=lambda t: t.name):
            summary = (tool.description or "").strip().splitlines()[0] if tool.description else ""
            stdout.write(f"  {tool.name.ljust(width)}  {summary}\n")
        return 0

    raw_name = args[0]
    name = raw_name.replace("-", "_")
    show_help = args[1:] in (["-h"], ["--help"])
    try:
        arguments = {} if show_help else parse_arguments(args[1:], stdin)
    except UsageError as exc:
        stderr.write(f"job-agent-tool: {exc}\n")
        return 2

    async with Client(build_server()) as client:
        tool = next(
            (t for t in (await client.list_tools()).tools if t.name == name),
            None,
        )
        if tool is None:
            stderr.write(
                f"job-agent-tool: ferramenta desconhecida {raw_name!r}. "
                "Execute job-agent-tool --help para ver a lista.\n"
            )
            return 2
        if show_help:
            stdout.write(f"{tool.description}\n\nArgumentos (JSON Schema):\n")
            stdout.write(json.dumps(tool.input_schema, indent=2, ensure_ascii=False) + "\n")
            return 0
        result = await client.call_tool(name, arguments)

    if result.is_error:
        message = " ".join(
            getattr(block, "text", "") for block in (result.content or [])
        ).strip()
        stderr.write(f"{message or 'Erro ao executar ferramenta.'}\n")
        return 1

    payload = _extract_result_payload(result)
    stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada CLI (stdout exclusivo para JSON; logs em stderr)."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
    effective_args = sys.argv[1:] if argv is None else argv
    return asyncio.run(run(effective_args, sys.stdin, sys.stdout, sys.stderr))


if __name__ == "__main__":
    sys.exit(main())
