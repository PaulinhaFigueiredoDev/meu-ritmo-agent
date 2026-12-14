import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

FUSO = ZoneInfo("America/Sao_Paulo")
MODELO = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
ENDPOINT_CLIMA = "https://api.open-meteo.com/v1/forecast"
