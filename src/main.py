#General imports
import asyncio
import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from os import getenv, path

import bot.client as Client
import paths
from bot.cogs import EXTENSIONS
from utils import network


def log_namer(default_name:str):
	dirname = path.dirname(default_name)
	filename = path.basename(default_name)
	_, _, date = filename.rpartition(".")
	return path.join(dirname, f"{date}.log")
logger = logging.getLogger()
handler = TimedRotatingFileHandler(paths.LOGS / "latest.log", when = "midnight", interval = 1, utc = True, backupCount = 5)
handler.suffix = "%Y-%m-%d"
formatter = logging.Formatter(f"%(asctime)s:%(name)-{min(max(len(ext) for ext in EXTENSIONS), 30)}s:%(funcName)-15s:%(lineno)-3d:%(levelname)-7s:%(message)s", datefmt = "%Y-%m-%d %H:%M:%S")
handler.setFormatter(formatter)
handler.namer = log_namer
logger.addHandler(handler)

console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(formatter)
logger.addHandler(console_handler)

logger.setLevel(logging.DEBUG if paths.DEBUG else logging.INFO)
logging.getLogger("discord").setLevel(logging.WARNING)

__TOKEN = getenv("bot_token")
if __TOKEN is None:
	raise OSError("Bot Token could not be retrieved. Exiting...")

async def run_bot():
	await network.start()
	try:
		await Client.setup(__TOKEN)
	finally:
		await network.close()

def main():
	try:
		asyncio.run(run_bot())
	except KeyboardInterrupt:
		logger.info("The bot stopped after a keyboard interrupt.")
	except Exception:
		logger.exception("The bot stopped after an error.")
		sys.exit(1)

if __name__ == "__main__":
	main()
