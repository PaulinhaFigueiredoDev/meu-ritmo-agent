import math
import os
import re
import unicodedata
from datetime import date, datetime, timedelta

import requests

from config import ENDPOINT_CLIMA, FUSO

LOCAL = "São Paulo/SP"
VARIAVEL = "precipitation_probability_max"
LOCAIS_VALIDOS = {"sao paulo", "sao paulo/sp", "sao paulo, sp", "sao paulo - sp"}
DATA_ISO = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
DATA_BR = r"[0-9]{2}/[0-9]{2}/[0-9]{4}"
DATA_NO_PEDIDO = rf"(?:{DATA_ISO}|{DATA_BR})"
REPETIR_PEDIDO = "Reenvie o pedido completo com atividade, cidade e data."
PEDIR_DATA = f"Informe uma data completa no formato AAAA-MM-DD ou DD/MM/AAAA. {REPETIR_PEDIDO}"
PEDIDO_DE_DATA = re.compile(
    r"\b(?:qual|informe|indique|diga|envie|reenvie|forneca|confirme|inclua|preciso saber)"
    r"\b[^.!?\n]*\b(?:data|dia)\b|\bem que (?:dia|data)\b"
)
SAO_PAULO = r"sao paulo(?:\s*[/,-]\s*sp)?"
DATA_ADJUNTA = rf"(?:[, ]+\s*(?:(?:em|dia|no dia)\s+)?{DATA_NO_PEDIDO})?"
FIM_DA_ATIVIDADE = rf"{DATA_ADJUNTA}\s*(?=$|[.!?;\n])"
LOCAL_APOS_ATIVIDADE = re.compile(
    rf"{DATA_ADJUNTA}\s+(?:em (?:cidade de )?|na cidade de ){SAO_PAULO}{FIM_DA_ATIVIDADE}"
)
LOCAL_ANTES_ATIVIDADE = re.compile(
    rf"(?:em|na cidade de)\s+{SAO_PAULO},\s+(?:(?:quero|vou|pretendo|planejo)\s+)?$"
)
ATIVIDADE_GENERICA = re.compile(
    r"^(?:(?:a|o|um|uma|minha|meu)\s+)?"
    r"(?:tempo|data|cidade|atividade|"
    r"consultar|verificar|saber|preparar|preparo|me preparar|sair|partir)\b"
)
INFORMACAO_METEOROLOGICA = re.compile(r"\b(?:previsao|clima|chuva|temperatura|probabilidade)\b")
LOCAL_INDEFINIDO = re.compile(r"\b(?:talvez|em vez de|na verdade|ou entao)\b")


def hoje_local():
    return datetime.now(FUSO).date()


def normalizar(texto):
    return "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto.casefold())
        if not unicodedata.combining(caractere)
    )


def datas_explicitas(texto):
    datas = set()
    for valor in re.findall(rf"(?<!\w){DATA_NO_PEDIDO}(?!\w)", texto):
        try:
            dia = date.fromisoformat(valor) if "-" in valor else datetime.strptime(valor, "%d/%m/%Y").date()
        except ValueError:
            datas.add(valor)
        else:
            datas.add(dia.isoformat())
    return datas


def solicita_data(texto):
    return PEDIDO_DE_DATA.search(normalizar(texto)) is not None


def validar_atividade_no_pedido(pedido, atividade):
    # A atividade vem como trecho literal. A cidade precisa estar ligada a ela na mesma frase.
    texto = normalizar(pedido)
    trecho = normalizar(atividade.strip()) if isinstance(atividade, str) else ""
    if (
        not re.fullmatch(r"[a-z][a-z0-9 -]*", trecho)
        or ATIVIDADE_GENERICA.match(trecho)
        or INFORMACAO_METEOROLOGICA.search(trecho)
        or re.search(rf"\b{SAO_PAULO}\b", trecho)
    ):
        return f"Qual atividade ao ar livre você quer planejar? {REPETIR_PEDIDO}"
    correspondencias = list(re.finditer(rf"(?<!\w){re.escape(trecho)}(?!\w)", texto))
    if not correspondencias:
        return f"Qual atividade ao ar livre você quer planejar? {REPETIR_PEDIDO}"
    if len(correspondencias) == 1 and not LOCAL_INDEFINIDO.search(texto):
        inicio, fim = correspondencias[0].span()
        antes, depois = texto[:inicio], texto[fim:]
        if LOCAL_APOS_ATIVIDADE.match(depois) or (
            LOCAL_ANTES_ATIVIDADE.search(antes)
            and re.match(FIM_DA_ATIVIDADE, depois)
        ):
            return None
    return (
        "Em qual cidade a atividade será realizada? A consulta atende somente à cidade de São Paulo/SP. "
        f"{REPETIR_PEDIDO}"
    )


def falha(motivo, **detalhes):
    return {
        "status": "falha",
        "motivo": motivo,
        "mensagem": "Não consegui consultar a previsão na Open-Meteo. Tente novamente mais tarde.",
        **detalhes,
    }


def consultar_previsao(cidade, data, *, atividade=None, pedido=None, hoje=None):
    """Consulta a probabilidade máxima diária de precipitação para São Paulo/SP."""
    if not isinstance(cidade, str) or normalizar(cidade.strip()) not in LOCAIS_VALIDOS:
        return {
            "status": "entrada_invalida",
            "mensagem": f"A consulta atende somente à cidade de São Paulo/SP. {REPETIR_PEDIDO}",
        }
    if not isinstance(data, str) or not re.fullmatch(DATA_ISO, data):
        return {"status": "entrada_invalida", "mensagem": PEDIR_DATA}
    try:
        dia = date.fromisoformat(data)
    except ValueError:
        return {"status": "entrada_invalida", "mensagem": f"Essa data não existe. {PEDIR_DATA}"}

    if pedido is not None:
        if datas_explicitas(pedido) != {data}:
            return {"status": "entrada_invalida", "mensagem": PEDIR_DATA}
        esclarecimento = validar_atividade_no_pedido(pedido, atividade)
        if esclarecimento:
            return {"status": "entrada_invalida", "mensagem": esclarecimento}

    inicio = hoje if hoje is not None else hoje_local()
    fim = inicio + timedelta(days=6)
    if not inicio <= dia <= fim:
        return {
            "status": "entrada_invalida",
            "mensagem": f"Informe uma data entre {inicio:%d/%m/%Y} e {fim:%d/%m/%Y}.",
        }

    # O endereço externo vem exclusivamente da configuração da aplicação.
    endpoint = os.getenv("OPEN_METEO_URL", ENDPOINT_CLIMA)
    try:
        resposta = requests.get(
            endpoint,
            params={
                "latitude": -23.5505,
                "longitude": -46.6333,
                "daily": VARIAVEL,
                "timezone": FUSO.key,
                "forecast_days": 7,
            },
            timeout=(5, 15),
            allow_redirects=False,
        )
    except requests.Timeout:
        return falha("timeout")
    except requests.RequestException:
        return falha("conexao")
    if resposta.status_code != 200:
        return falha("http", http_status=resposta.status_code)

    try:
        dados = resposta.json()
        dias = dados["daily"]["time"]
        probabilidades = dados["daily"][VARIAVEL]
        unidade = dados["daily_units"][VARIAVEL]
    except (KeyError, TypeError, ValueError):
        return falha("resposta_invalida", http_status=200)
    if (
        not isinstance(dias, list)
        or not isinstance(probabilidades, list)
        or len(dias) != len(probabilidades)
        or unidade != "%"
        or dias.count(data) > 1
    ):
        return falha("resposta_invalida", http_status=200)
    valor = probabilidades[dias.index(data)] if data in dias else None
    if valor is None:
        return {
            "status": "sem_previsao",
            "data": data,
            "http_status": 200,
            "mensagem": "A Open-Meteo não retornou uma previsão para essa data.",
        }
    if type(valor) not in (int, float) or not 0 <= valor <= 100 or not math.isfinite(valor):
        return falha("resposta_invalida", http_status=200)
    return {
        "status": "sucesso",
        "data": data,
        "local": LOCAL,
        "probabilidade_maxima": valor,
        "unidade": "%",
        "fonte": "Open-Meteo",
        "http_status": 200,
    }
