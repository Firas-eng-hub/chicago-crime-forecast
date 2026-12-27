"""Entry point on Vercel: the same FastAPI app as on the local machine."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "backend"))
from main import app  # noqa: E402,F401
