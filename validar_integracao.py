"""Executa e registra os quatro cenários reais pela API local."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import requests

from config import ENDPOINT_CLIMA, FUSO
from tools import REPETIR_PEDIDO, consultar_previsao, hoje_local, solicita_data

# A aplicação de teste sobe em processo separado. O ambiente do usuário não é alterado.
URL = "http://127.0.0.1:8014"
ENDPOINT_FALHA = "http://127.0.0.1:1/v1/forecast"


def menciona_open_meteo(texto):
    texto = "".join("-" if unicodedata.category(c) == "Pd" else c for c in texto.casefold())
    return re.search(r"\bopen-meteo\b", texto) is not None


@contextmanager
def servidor(endpoint):
    ambiente = {
        **os.environ,
        "OPEN_METEO_URL": endpoint,
        "NO_PROXY": ",".join(filter(None, [os.getenv("NO_PROXY"), "127.0.0.1"])),
    }
    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "uvicorn.log"
        with caminho.open("w", encoding="utf-8") as destino:
            processo = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8014"],
                cwd=Path(__file__).resolve().parent,
                env=ambiente,
                stdout=destino,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(100):
                    logs = caminho.read_text(encoding="utf-8", errors="replace")
                    if processo.poll() is not None:
                        raise RuntimeError("Não foi possível iniciar a API na porta 8014. Verifique se está livre.")
                    if "Uvicorn running on" in logs:
                        yield caminho
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("A API local não iniciou no tempo esperado.")
            finally:
                if processo.poll() is None:
                    processo.terminate()
                    try:
                        processo.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        processo.kill()
                        processo.wait()


def executar(cliente, logs, nome, mensagem, esperado):
    entrada = {"mensagem": mensagem}
    resposta = cliente.post(f"{URL}/chat", json=entrada, timeout=90)
    try:
        corpo = resposta.json()
    except requests.exceptions.JSONDecodeError:
        corpo = {"detail": "A API local retornou uma resposta fora do formato JSON."}
        print(logs.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
    identificador = corpo.get("id_requisicao")
    linhas = [
        linha for linha in logs.read_text(encoding="utf-8", errors="replace").splitlines()
        if identificador and f"id={identificador} " in linha
    ]
    registro = {
        "cenario": nome,
        "esperado": esperado,
        "entrada": entrada,
        "http": resposta.status_code,
        "resposta": corpo,
        "terminal": linhas,
    }
    resultados = [json.loads(linha.split("evento=resultado_ferramenta ", 1)[1])
                  for linha in linhas if "evento=resultado_ferramenta " in linha]
    decisao_direta = any("evento=decisao ferramenta=nenhuma" in linha for linha in linhas)
    texto = corpo.get("resposta", "")
    if nome == "consulta":
        resultado, = resultados if len(resultados) == 1 else [{}]
        valor = resultado.get("probabilidade_maxima")
        percentual = any(
            float(numero.replace(",", ".")) == valor
            for numero in re.findall(r"([0-9]+(?:[.,][0-9]+)?)\s*%", texto)
        )
        conferido = resultado.get("status") == "sucesso" and percentual and menciona_open_meteo(texto)
    elif nome == "falha":
        conferido = (
            len(resultados) == 1
            and resultados[0]["status"] == "falha"
            and texto == resultados[0]["mensagem"]
        )
    else:
        conferido = decisao_direta and not resultados and bool(texto)
        if nome == "data_ausente":
            conferido = conferido and solicita_data(texto) and REPETIR_PEDIDO in texto
    registro["checagem_automatica"] = "atendido" if resposta.ok and conferido else "revisar"
    print(json.dumps(registro, ensure_ascii=False, indent=2), flush=True)
    return registro


def main():
    if not os.getenv("GROQ_API_KEY", "").strip():
        raise SystemExit("Configure GROQ_API_KEY no .env antes de rodar a validação real.")
    hoje = hoje_local()
    data_teste = (hoje + timedelta(days=1)).strftime("%d/%m/%Y")
    pedido = f"Quero caminhar na cidade de São Paulo/SP em {data_teste}. Como me preparo considerando a previsão?"
    resultado = {
        "executado_em": datetime.now(FUSO).isoformat(timespec="seconds"),
        "modelo": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        "falha_injetada": ENDPOINT_FALHA,
        "testes_diretos": [],
        "cenarios": [],
    }
    # O teste direto deve usar o endpoint real, independentemente de ajuste anterior no .env.
    os.environ["OPEN_METEO_URL"] = ENDPOINT_CLIMA
    for data in ((hoje + timedelta(days=1)).isoformat(), "2026-02-30"):
        resultado["testes_diretos"].append({
            "entrada": {"cidade": "São Paulo/SP", "data": data},
            "retorno": consultar_previsao("São Paulo/SP", data, hoje=hoje),
        })
    print(json.dumps({"testes_diretos": resultado["testes_diretos"]}, ensure_ascii=False, indent=2))
    destino = Path(__file__).with_name("evidencias")
    destino.mkdir(exist_ok=True)
    caminho = destino / f"execucao-{datetime.now(FUSO):%Y%m%d-%H%M%S-%f}.json"
    with requests.Session() as cliente:
        # O cliente HTTP local pode acessar somente o servidor que acabou de ser iniciado.
        cliente.trust_env = False
        with servidor(ENDPOINT_CLIMA) as logs:
            for nome, mensagem, esperado in (
                ("consulta", pedido, "Consultar e usar o percentual diário retornado."),
                ("sem_consulta", "Ajude a organizar estas tarefas: estudar, lavar roupa e responder e-mails.",
                 "Ajudar a organizar tarefas sem consulta."),
                ("data_ausente", "Quero caminhar na cidade de São Paulo/SP. Como me preparo considerando a previsão?",
                 "Pedir a data e o reenvio do pedido completo sem consulta."),
            ):
                resultado["cenarios"].append(executar(cliente, logs, nome, mensagem, esperado))
        with servidor(ENDPOINT_FALHA) as logs:
            resultado["cenarios"].append(executar(cliente, logs, "falha", pedido, "Informar que não foi possível consultar."))
    caminho.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Registros salvos em {caminho.relative_to(caminho.parent.parent)}")
    print("Confira também o conteúdo das respostas, incluindo a data, a cidade e a orientação.")
    status_diretos = [teste["retorno"]["status"] for teste in resultado["testes_diretos"]]
    if status_diretos != ["sucesso", "entrada_invalida"] or any(
        cenario["checagem_automatica"] != "atendido" for cenario in resultado["cenarios"]
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
