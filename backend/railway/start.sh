#!/bin/bash
# Starts one Plane backend process on Railway. PLANE_ROLE picks which one:
#   api     Django API (runs migrations and first-boot setup before starting)
#   worker  Celery worker
#   beat    Celery beat scheduler
set -euo pipefail
cd /code

role="${PLANE_ROLE:-api}"
echo "plane-railway: starting '${role}' (Plane ${PLANE_VERSION:-unknown})"

# Railway buckets expect virtual-hosted URLs (https://<bucket>.<endpoint>/key),
# but boto3 uses path-style URLs with a custom endpoint, and Plane builds its
# own S3 clients. boto3 reads the addressing style from its config file, so
# write one. Older deployments with the Storage (Silo) service (USE_MINIO=1)
# keep path-style URLs.
if [ "${USE_MINIO:-0}" != "1" ] && [ -z "${AWS_CONFIG_FILE:-}" ]; then
  style="${S3_ADDRESSING_STYLE:-virtual}"
  printf '[default]\ns3 =\n    addressing_style = %s\n' "$style" > /tmp/aws-config
  export AWS_CONFIG_FILE=/tmp/aws-config
fi

case "$role" in
  api)
    python manage.py wait_for_db
    # Migrations run here, under a database lock, instead of in a separate
    # migrator container that would sit stopped in the Railway canvas.
    python /railway/bootstrap.py migrate
    python manage.py register_instance railway
    python manage.py configure_instance
    # Creates the instance administrator from ADMIN_EMAIL / ADMIN_PASSWORD so
    # the first visitor of /god-mode/ cannot claim the instance.
    python /railway/bootstrap.py admin
    # Turns email on when MAIL_API_KEY is set (HTTPS API instead of SMTP).
    python /railway/bootstrap.py email
    # Sets CORS on the Railway bucket (or creates the bucket on an older
    # Storage service) in the background, without holding up the API.
    python /railway/bootstrap.py storage &
    exec ./bin/docker-entrypoint-api.sh
    ;;
  worker)
    python manage.py wait_for_db
    python manage.py wait_for_migrations
    # Celery would otherwise start one process per CPU of the Railway host.
    exec celery -A plane worker -l info --concurrency "${CELERY_WORKER_CONCURRENCY:-2}"
    ;;
  beat)
    exec ./bin/docker-entrypoint-beat.sh
    ;;
  *)
    echo "plane-railway: unknown PLANE_ROLE '${role}', expected api, worker or beat" >&2
    exit 1
    ;;
esac
