import logging
import sys
import os
from logging.handlers import RotatingFileHandler

# Create the log directory inside Backend if it does not exist
LOGS_DIR = "logs"
if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR)

# Configure the logger
logger = logging.getLogger("prometheya")
logger.setLevel(logging.INFO)

# Format: [2026-05-04 14:30:00] [INFO] - Message
formatter = logging.Formatter('%(asctime)s [%(levelname)s] - %(message)s', datefmt='%Y-%m-%d %H:%M:%S')

# 1. File handler (at most 5 files of 5 MB each)
file_handler = RotatingFileHandler(
    os.path.join(LOGS_DIR, "app.log"),
    maxBytes=5*1024*1024,
    backupCount=5,
    encoding="utf-8"
)
file_handler.setFormatter(formatter)

# 2. Console handler (so docker logs works too)
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(formatter)

# Attach the handlers to the logger
logger.addHandler(file_handler)
logger.addHandler(console_handler)