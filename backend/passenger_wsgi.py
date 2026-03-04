import sys
import os

# Add the backend directory to the path so main.py can be found
sys.path.insert(0, os.path.dirname(__file__))

from main import app as fastapi_app
from a2wsgi import ASGIMiddleware

# Phusion Passenger expects a WSGI application named 'application'
application = ASGIMiddleware(fastapi_app)
