"""PythonAnywhere WSGI entry point for an HTTPS web app."""
from app import create_app

application = create_app({"SESSION_COOKIE_SECURE": True})
