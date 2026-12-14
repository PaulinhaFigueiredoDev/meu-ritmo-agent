# Agente Meu Ritmo

Agente de IA em Python para apoiar a organização da rotina de pessoas autistas adultas. Usa FastAPI, Groq e Open-Meteo para consultar a previsão do tempo quando ela é necessária para planejar uma atividade fora de casa.

O agente ajuda a organizar tarefas com linguagem direta, respeita as escolhas da pessoa e pede esclarecimentos quando faltam dados para consultar a previsão. A consulta cobre a cidade de São Paulo/SP, de hoje até seis dias à frente, e informa a probabilidade máxima diária de precipitação.

## Como funciona

A API recebe uma mensagem em `POST /chat`. Por meio de *tool calling*, o modelo hospedado na Groq decide se responde diretamente, se pede uma informação ou se solicita a ferramenta `consultar_previsao`.

Quando o modelo solicita a ferramenta, o Python confirma que a atividade aparece no pedido, que a cidade está ligada a ela e que a data é válida. Escreva a atividade e seu local na mesma frase, como “Quero caminhar na cidade de São Paulo/SP em DD/MM/AAAA”. Se faltar uma informação ou a relação com a cidade estiver ambígua, reenvie o pedido completo com atividade, cidade e data. Cada requisição é independente.

Se encontrar a previsão, o agente devolve o resultado ao modelo para que ele selecione opções de preparação. O código apresenta o percentual e explica que a previsão diária não indica horário, pico ou duração da chuva. Se a fonte estiver indisponível ou não tiver dados para a data, o agente explica a situação. O identificador da requisição permite localizar a execução no terminal.

## Executar localmente

Você precisa de **Python 3.10 ou posterior**, acesso à internet e uma chave da Groq. Execute os comandos na raiz do projeto, onde fica o arquivo `requirements.txt`.

**macOS ou Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Preencha `GROQ_API_KEY` no `.env`. O modelo padrão é `openai/gpt-oss-20b` e pode ser configurado em `GROQ_MODEL`. Mantenha a chave no arquivo local, que já está no `.gitignore`. [Gerenciar chaves no Groq Console](https://console.groq.com/keys)

```bash
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

## Usar a API

Envie um JSON com o campo `mensagem` para `POST /chat`. Este exemplo pode ser executado no macOS ou Linux, em outro terminal:

```bash
curl --silent --show-error http://127.0.0.1:8000/chat \
  --header 'Content-Type: application/json' \
  --data '{"mensagem":"Me ajude a organizar minha rotina de estudos."}'
```

A API retorna `resposta` e `id_requisicao`. Use o identificador para localizar no terminal a decisão do agente e, quando houver consulta, os parâmetros e o resultado da ferramenta. Para testar pelo navegador, expanda `POST /chat` e selecione **Try it out**. [Abrir o Swagger local](http://127.0.0.1:8000/docs)

| HTTP | Significado |
| --- | --- |
| `200` | O agente respondeu. A resposta também pode pedir esclarecimentos ou informar que a previsão está indisponível. |
| `422` | O corpo do pedido é inválido. A mensagem deve conter de 1 a 3.000 caracteres. |
| `502` | A comunicação com a Groq falhou ou o modelo devolveu uma resposta incompatível com o fluxo. |
| `503` | A chave da Groq precisa ser configurada no servidor. |

## Testes e validação

Para rodar a suíte local com respostas controladas dos serviços externos, execute:

```bash
python -m unittest discover -s testes -v
```

Para validar a integração com a **Groq e a Open-Meteo**, configure a chave no `.env` e execute:

```bash
python validar_integracao.py
```

O roteiro inicia outro servidor na porta `8014`, testa a ferramenta diretamente com uma data válida e uma inválida e envia quatro pedidos à API:

| Cenário | Comportamento esperado |
| --- | --- |
| Pedido que depende da previsão | Consulta a Open-Meteo e usa o percentual retornado na resposta. |
| Organização de tarefas | Responde diretamente, com `ferramenta=nenhuma` no log. |
| Data ausente | Pede a data e o reenvio do pedido com atividade, cidade e data. O log registra `ferramenta=nenhuma`. |
| Falha da fonte | Informa que a previsão está indisponível e registra a falha. O roteiro altera a URL da Open-Meteo apenas no processo de teste. |

A execução salva as requisições, respostas e registros do terminal em `evidencias/execucao-*.json`. Para registrar os cenários pelo Swagger, use mensagens fictícias, informe atividade, cidade e uma data válida no pedido de previsão e associe cada captura ao mesmo `id_requisicao`. Para reproduzir a falha manualmente, inicie o servidor com `OPEN_METEO_URL=http://127.0.0.1:1/v1/forecast` e remova essa configuração após o teste.

## Estrutura do projeto

| Arquivo | Responsabilidade |
| --- | --- |
| [main.py](main.py) | Expõe a API FastAPI e valida o corpo da requisição. |
| [agent.py](agent.py) | Define o comportamento do agente e coordena o *tool calling* com a Groq. |
| [tools.py](tools.py) | Valida os parâmetros e consulta a previsão na Open-Meteo. |
| [config.py](config.py) | Carrega as configurações locais e define o fuso de São Paulo. |
| [validar_integracao.py](validar_integracao.py) | Executa os cenários por HTTP e registra as evidências. |
| [testes/](testes/) | Verifica as validações da ferramenta e o fluxo da API. |

## Contexto acadêmico

Desenvolvido por Paula Figueiredo e Afonso Pacifer da Silva Junior para a Fase 4 do Agent Lab da FIAP, na trilha de Produtividade e Organização.

[Groq · Tool calling local](https://console.groq.com/docs/tool-use/local-tool-calling) · [Open-Meteo · API de previsão](https://open-meteo.com/en/docs)
