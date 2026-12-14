import json
import os
import unittest
from datetime import timedelta
from unittest.mock import Mock, patch

import httpx
import requests
from fastapi.testclient import TestClient
from groq import Groq

from agent import resposta_com_previsao
from main import app
from tools import REPETIR_PEDIDO, VARIAVEL, consultar_previsao, hoje_local, solicita_data
from validar_integracao import menciona_open_meteo


class TestMeuRitmo(unittest.TestCase):
    def setUp(self):
        self.hoje = hoje_local()
        self.dia = (self.hoje + timedelta(days=1)).isoformat()
        self.pedido = f"Quero caminhar na cidade de São Paulo/SP em {self.dia}. Como me preparo segundo a previsão?"
        self.parametros = {"atividade": "caminhar", "cidade": "São Paulo/SP", "data": self.dia}
        self.client = TestClient(app)

    def chamada_groq(self, argumentos=None):
        return {
            "id": "call_clima",
            "type": "function",
            "function": {
                "name": "consultar_previsao",
                "arguments": json.dumps(self.parametros if argumentos is None else argumentos),
            },
        }

    def substituir_groq(self, *escolhas):
        fila = iter(escolhas)

        def responder(request):
            payload = json.loads(request.content)
            self.requisicoes_groq.append(payload)
            mensagem = next(fila)
            escolha = {
                "index": 0,
                "message": {"role": "assistant", **mensagem},
                "finish_reason": "tool_calls" if mensagem.get("tool_calls") else "stop",
            }
            return httpx.Response(200, json={
                "id": "chatcmpl-teste", "object": "chat.completion", "created": 0,
                "model": payload["model"], "choices": [escolha],
            })

        self.requisicoes_groq = []
        cliente = Groq(
            api_key="teste-local", max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(responder)),
        )
        ambiente = patch.dict(os.environ, {"GROQ_API_KEY": "teste-local"})
        fabricante = patch("agent.Groq", return_value=cliente)
        self.addCleanup(ambiente.stop)
        self.addCleanup(fabricante.stop)
        ambiente.start()
        fabricante.start()

    def previsao_http(self, valor, *, data=None):
        return Mock(status_code=200, **{"json.return_value": {
            "daily": {"time": [data or self.dia], VARIAVEL: [valor]},
            "daily_units": {VARIAVEL: "%"},
        }})

    @patch("tools.requests.get")
    def test_consulta_e_retorno_ao_modelo(self, get):
        self.substituir_groq(
            {"tool_calls": [self.chamada_groq()]},
            {"content": '["protecao", "local_coberto"]'},
        )
        get.return_value = self.previsao_http(40)
        with self.assertLogs("uvicorn.error", "INFO") as registros:
            resposta = self.client.post("/chat", json={"mensagem": self.pedido})
        self.assertEqual(resposta.status_code, 200)
        texto = resposta.json()["resposta"]
        self.assertIn("40% de probabilidade máxima diária", texto)
        self.assertIn("São Paulo/SP", texto)
        self.assertIn("Open-Meteo", texto)
        self.assertIn("levar uma proteção para chuva ou preparar uma alternativa em local coberto", texto)
        self.assertEqual(len(self.requisicoes_groq), 2)
        self.assertEqual(self.requisicoes_groq[0]["tool_choice"], "auto")
        self.assertEqual(self.requisicoes_groq[1]["tool_choice"], "none")
        retorno = self.requisicoes_groq[1]["messages"][-1]
        self.assertEqual(retorno["tool_call_id"], "call_clima")
        self.assertEqual(json.loads(retorno["content"])["probabilidade_maxima"], 40)
        self.assertTrue(any("resultado_ferramenta" in linha for linha in registros.output))
        get.assert_called_once()

    def test_previsao_descarta_texto_do_modelo_sobre_horario_e_duracao(self):
        dados = {"data": self.dia, "local": "São Paulo/SP", "fonte": "Open-Meteo", "probabilidade_maxima": 100}
        erros = [
            "Caminhe cedo, antes do pico de chuvas.",
            "Há alta probabilidade de chuva durante todo o dia.",
            '["protecao", "Chuva o dia inteiro"]',
        ]
        for erro in erros:
            with self.subTest(erro=erro), self.assertLogs("uvicorn.error", "WARNING"):
                texto = resposta_com_previsao(dados, erro, "teste")
                self.assertIn("100% de probabilidade máxima diária", texto)
                self.assertIn("não informa em que horário pode chover", texto)
                self.assertIn("manter a atividade como opção", texto)
                self.assertNotIn(erro, texto)

    def test_validacao_aceita_hifen_tipografico_na_fonte(self):
        self.assertTrue(menciona_open_meteo("A Open‑Meteo informa 100%."))
        self.assertTrue(menciona_open_meteo("Fonte: Open-Meteo."))
        self.assertFalse(menciona_open_meteo("A fonte é indefinida."))

    def test_validacao_aceita_pedido_de_data_sem_interrogacao(self):
        self.assertTrue(solicita_data("Por favor, informe a data completa."))
        self.assertTrue(solicita_data("Qual é a data da caminhada?"))
        self.assertFalse(solicita_data("A data está ausente. Posso ajudar?"))

    @patch("tools.requests.get")
    def test_sem_consulta(self, get):
        self.substituir_groq({"content": "Qual tarefa tem o prazo mais próximo?"})
        with self.assertLogs("uvicorn.error", "INFO") as registros:
            resposta = self.client.post("/chat", json={"mensagem": "Ajude a organizar meu estudo e e-mails."})
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("prazo", resposta.json()["resposta"])
        self.assertTrue(any("ferramenta=nenhuma" in linha for linha in registros.output))
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_data_ausente(self, get):
        self.substituir_groq({"content": "Em qual data completa você vai caminhar? Reenvie o pedido com a data."})
        resposta = self.client.post("/chat", json={"mensagem": "Quero caminhar em São Paulo/SP. Como estará o tempo?"})
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("data completa", resposta.json()["resposta"])
        self.assertIn(REPETIR_PEDIDO, resposta.json()["resposta"])
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_origem_sao_paulo_e_destino_campinas_bloqueiam_http(self, get):
        self.substituir_groq({"tool_calls": [self.chamada_groq()]})
        pedido = f"Saio de São Paulo/SP para caminhar em Campinas no dia {self.dia}. Preciso da previsão."

        resposta = self.client.post("/chat", json={"mensagem": pedido})

        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Em qual cidade a atividade será realizada?", resposta.json()["resposta"])
        self.assertIn(REPETIR_PEDIDO, resposta.json()["resposta"])
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_ferramenta_bloqueia_atividade_ausente_ou_cidade_indeterminada(self, get):
        casos = (
            (f"Qual a previsão em São Paulo/SP em {self.dia}?", "previsão", "Qual atividade"),
            (f"Quero saber a previsão em São Paulo/SP em {self.dia}.", "quero saber a previsão", "Qual atividade"),
            (f"Qual a previsão em São Paulo/SP em {self.dia}?", "caminhar", "Qual atividade"),
            (f"Saio de São Paulo/SP e vou caminhar em {self.dia}.", "caminhar", "Em qual cidade"),
            (f"Quero caminhar em São Paulo/SP ou Campinas em {self.dia}.", "caminhar", "Em qual cidade"),
        )
        for pedido, atividade, esperado in casos:
            with self.subTest(pedido=pedido, atividade=atividade):
                resultado = consultar_previsao(
                    "São Paulo/SP", self.dia, atividade=atividade, pedido=pedido, hoje=self.hoje,
                )
                self.assertEqual(resultado["status"], "entrada_invalida")
                self.assertIn(esperado, resultado["mensagem"])
                self.assertIn(REPETIR_PEDIDO, resultado["mensagem"])
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_ferramenta_aceita_sao_paulo_como_cidade_da_atividade(self, get):
        get.return_value = self.previsao_http(40)
        casos = (
            f"Saio de Campinas para caminhar em São Paulo/SP em {self.dia}.",
            f"Em São Paulo/SP, quero caminhar no dia {self.dia}.",
            f"Quero caminhar no dia {self.dia} na cidade de São Paulo/SP.",
            f"Quero caminhar em São Paulo/SP em {(self.hoje + timedelta(days=1)):%d/%m/%Y}.",
        )
        for pedido in casos:
            with self.subTest(pedido=pedido):
                resultado = consultar_previsao(**self.parametros, pedido=pedido, hoje=self.hoje)
                self.assertEqual(resultado["status"], "sucesso")
        self.assertEqual(get.call_count, len(casos))

    @patch("tools.requests.get", side_effect=requests.Timeout)
    def test_falha_externa(self, get):
        self.substituir_groq({"tool_calls": [self.chamada_groq()]})
        with self.assertLogs("uvicorn.error", "INFO") as registros:
            resposta = self.client.post("/chat", json={"mensagem": self.pedido})
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Não consegui consultar", resposta.json()["resposta"])
        self.assertTrue(any('"motivo": "timeout"' in linha for linha in registros.output))
        self.assertEqual(len(self.requisicoes_groq), 1)
        get.assert_called_once()

    @patch("tools.requests.get")
    def test_data_inventada_bloqueada(self, get):
        self.substituir_groq({"tool_calls": [self.chamada_groq()]})
        resposta = self.client.post("/chat", json={"mensagem": "Quero caminhar em São Paulo/SP amanhã."})
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("data completa", resposta.json()["resposta"])
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_chamada_duplicada_bloqueada(self, get):
        chamada = self.chamada_groq()
        self.substituir_groq({"tool_calls": [chamada, {**chamada, "id": "call_duplicada"}]})
        resposta = self.client.post("/chat", json={"mensagem": self.pedido})
        self.assertEqual(resposta.status_code, 502)
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_ferramenta_direta_data_invalida(self, get):
        self.assertEqual(consultar_previsao("São Paulo/SP", "2026-02-30")["status"], "entrada_invalida")
        get.assert_not_called()

    @patch("tools.requests.get")
    def test_ferramenta_direta_zero_e_limite_de_sete_dias(self, get):
        limite = (self.hoje + timedelta(days=6)).isoformat()
        get.return_value = self.previsao_http(0, data=limite)
        resultado = consultar_previsao("São Paulo/SP", limite, hoje=self.hoje)
        self.assertEqual(resultado["status"], "sucesso")
        self.assertEqual(resultado["probabilidade_maxima"], 0)
        get.assert_called_once()

    @patch("tools.requests.get")
    def test_ferramenta_direta_sem_dado_e_resposta_invalida(self, get):
        get.return_value = self.previsao_http(None)
        self.assertEqual(consultar_previsao(**self.parametros)["status"], "sem_previsao")
        get.return_value = self.previsao_http(True)
        self.assertEqual(consultar_previsao(**self.parametros)["status"], "falha")

    def test_entrada_http_invalida(self):
        for entrada in ({}, {"mensagem": "   "}, {"mensagem": 123}, {"mensagem": "x" * 3001}):
            with self.subTest(entrada=entrada):
                self.assertEqual(self.client.post("/chat", json=entrada).status_code, 422)

    @patch.dict(os.environ, {"GROQ_API_KEY": ""})
    def test_credencial_ausente(self):
        resposta = self.client.post("/chat", json={"mensagem": self.pedido})
        self.assertEqual(resposta.status_code, 503)


if __name__ == "__main__":
    unittest.main()
