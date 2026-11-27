import os

# app.worker reads settings at import time (arq needs class attributes); give it
# placeholders so the tests never depend on a real .env.
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("TAVILY_API_KEY", "test")
