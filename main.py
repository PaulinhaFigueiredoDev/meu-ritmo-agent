import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agent import ErroAgente, processar_pedido

app = FastAPI(title="Meu Ritmo", description="Agent Lab • Fase 4", version="1.0")
logger = logging.getLogger("uvicorn.error")


class Pedido(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    mensagem: str = Field(min_length=1, max_length=3000)


class Resposta(BaseModel):
    resposta: str
    id_requisicao: str


@app.exception_handler(RequestValidationError)
async def entrada_invalida(_request: Request, _erro: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"detail": "Envie um JSON com o campo mensagem, com texto de 1 a 3.000 caracteres."},
    )


@app.post("/chat", response_model=Resposta)
def chat(pedido: Pedido):
    request_id = uuid4().hex[:12]
    logger.info("id=%s evento=inicio", request_id)
    try:
        resposta = processar_pedido(pedido.mensagem, request_id)
    except ErroAgente as erro:
        logger.warning("id=%s evento=fim http=%s", request_id, erro.status_http)
        return JSONResponse(
            status_code=erro.status_http,
            content={"detail": str(erro), "id_requisicao": request_id},
        )
    logger.info("id=%s evento=fim http=200", request_id)
    return Resposta(resposta=resposta, id_requisicao=request_id)
