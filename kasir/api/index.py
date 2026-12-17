"""Vercel entry point (serverless). Set SERVERLESS=1 so the database uses NullPool."""
from app.main import app  # noqa: F401
