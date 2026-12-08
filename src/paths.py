from os import getenv
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")
DEBUG: bool = int(getenv("DEBUG_MODE", "0")) == 1

DATA = Path("/data") if not DEBUG else Path(__file__).parent.parent / "data"

GUILDS = DATA / "guilds"
LOGS = DATA / "logs"
