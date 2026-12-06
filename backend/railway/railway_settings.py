"""Plane's production settings, plus what the Railway template adds.

The backend Dockerfile copies this file to /code/plane/settings/railway.py and
points DJANGO_SETTINGS_MODULE at plane.settings.railway. It has to live inside
the plane package: importing plane starts Celery, which reads the settings, so
a settings module outside the package would be read before it has finished
loading. Without MAIL_API_KEY this is exactly plane.settings.production.
"""

import os

from plane.settings.production import *  # noqa: F401,F403

if os.environ.get("MAIL_API_KEY", "").strip():
    # Send email over an HTTPS API: Railway blocks outbound SMTP below Pro.
    EMAIL_BACKEND = "railway_mail.EmailBackend"
