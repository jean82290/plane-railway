# Plane backend for Railway: the API, the Celery worker and the Celery beat
# scheduler all run from this image, chosen by the PLANE_ROLE variable.
#
# The official image is used unmodified; this only adds the Railway start-up
# scripts, and a settings module that sends email over an HTTPS API when
# MAIL_API_KEY is set. PLANE_VERSION is passed by Railway as a build argument.
ARG PLANE_VERSION=v1.5.1
FROM makeplane/plane-backend:${PLANE_VERSION}

COPY backend/railway/ /railway/
RUN chmod +x /railway/start.sh

# plane.settings.railway is plane.settings.production plus the email backend
# switch; railway_mail (the backend itself) is imported from /railway.
COPY backend/railway/railway_settings.py /code/plane/settings/railway.py
ENV PYTHONPATH=/railway \
    DJANGO_SETTINGS_MODULE=plane.settings.railway

CMD ["/railway/start.sh"]
