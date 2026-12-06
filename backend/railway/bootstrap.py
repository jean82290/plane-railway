"""Railway start-up tasks for the Plane API, run by start.sh before the
official API entrypoint.

    python /railway/bootstrap.py migrate   apply migrations, one process at a time
    python /railway/bootstrap.py admin     create the instance administrator once
    python /railway/bootstrap.py email     point Plane's email settings at MAIL_API_KEY
    python /railway/bootstrap.py storage   prepare object storage: CORS on the Railway
                                           bucket, or the uploads bucket on a Storage
                                           (Silo) service for older deployments
"""

import os
import socket
import sys
import time
import uuid
from urllib.parse import urlparse

sys.path.insert(0, "/code")
sys.path.insert(0, "/railway")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "plane.settings.railway")

# Any constant works; it only has to be the same in every API replica.
MIGRATION_LOCK_ID = 7_261_611_002


def log(message):
    print(f"plane-railway: {message}", flush=True)


def setup_django():
    import django

    django.setup()


def migrate():
    setup_django()
    from django.core.management import call_command
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [MIGRATION_LOCK_ID])
    try:
        call_command("migrate", interactive=False)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [MIGRATION_LOCK_ID])


def create_admin():
    """Does what the /god-mode/ setup form does, from the template variables."""
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not email or not password:
        log("ADMIN_EMAIL or ADMIN_PASSWORD is empty, no administrator created; set it up at /god-mode/")
        return

    setup_django()
    from django.contrib.auth.hashers import make_password
    from django.core.validators import validate_email
    from django.db import transaction
    from django.utils import timezone
    from plane.db.models import Profile, User
    from plane.license.models import Instance, InstanceAdmin

    if InstanceAdmin.objects.exists():
        log("instance administrator already set up")
        return

    validate_email(email)
    first_name = os.environ.get("ADMIN_NAME", "").strip() or "Admin"

    with transaction.atomic():
        instance = Instance.objects.select_for_update().first()
        if instance is None:
            raise SystemExit("plane-railway: the instance is not registered yet")
        if instance.is_setup_done or InstanceAdmin.objects.exists():
            log("instance administrator already set up")
            return

        user = User.objects.filter(email=email).first()
        if user is None:
            user = User.objects.create(
                first_name=first_name,
                last_name="",
                email=email,
                username=uuid.uuid4().hex,
                password=make_password(password),
                is_password_autoset=False,
            )
            Profile.objects.create(user=user, company_name="")
            now = timezone.now()
            user.is_active = True
            user.last_active = now
            user.token_updated_at = now
            user.save()
            created = True
        else:
            created = False

        InstanceAdmin.objects.create(user=user, instance=instance)
        instance.is_setup_done = True
        instance.instance_name = os.environ.get("INSTANCE_NAME", "").strip() or "Plane"
        instance.is_telemetry_enabled = False
        instance.save()

    if created:
        log(f"instance administrator {email} created")
    else:
        log(f"existing user {email} made instance administrator, password unchanged")


def s3_client():
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("AWS_S3_ENDPOINT_URL") or None,
        aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
        region_name=os.environ.get("AWS_REGION") or "us-east-1",
        config=boto3.session.Config(signature_version="s3v4"),
    )


def retry(action, what, timeout=3600):
    """Retries action() with backoff, for storage that may still be starting."""
    from botocore.exceptions import BotoCoreError, ClientError

    deadline = time.monotonic() + timeout
    delay = 5
    while True:
        try:
            return action()
        except (OSError, BotoCoreError, ClientError) as error:
            if time.monotonic() > deadline:
                log(f"gave up {what}: {error}")
                return None
            log(f"{what} failed, retrying in {delay}s ({error})")
            time.sleep(delay)
            delay = min(delay * 2, 60)


def ensure_minio_bucket():
    """Older deployments with a Storage (Silo) service: create the uploads
    bucket as soon as the service answers."""
    from botocore.exceptions import ClientError

    endpoint = os.environ.get("AWS_S3_ENDPOINT_URL", "")
    bucket = os.environ.get("AWS_S3_BUCKET_NAME", "uploads")
    parsed = urlparse(endpoint)
    if not parsed.hostname:
        log("AWS_S3_ENDPOINT_URL is not set, not creating the uploads bucket")
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    client = s3_client()

    def attempt():
        socket.create_connection((parsed.hostname, port), timeout=5).close()
        try:
            client.head_bucket(Bucket=bucket)
            log(f"bucket '{bucket}' ready")
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
                raise
            client.create_bucket(Bucket=bucket)
            log(f"bucket '{bucket}' created")
        return True

    retry(attempt, f"creating bucket '{bucket}'")


def allowed_origins():
    origins = []
    candidates = [os.environ.get("WEB_URL", "")] + os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
    for value in candidates:
        parsed = urlparse(value.strip())
        if parsed.scheme in ("http", "https") and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}".lower()
            if origin not in origins:
                origins.append(origin)
    return origins


def ensure_bucket_cors():
    """Railway bucket: browsers upload straight to it with presigned POSTs,
    so it must accept cross-origin requests from Plane's domain."""
    from botocore.exceptions import ClientError

    bucket = os.environ.get("AWS_S3_BUCKET_NAME", "")
    origins = allowed_origins()
    if not bucket or not os.environ.get("AWS_S3_ENDPOINT_URL"):
        log("no bucket configured (AWS_S3_BUCKET_NAME / AWS_S3_ENDPOINT_URL), skipping CORS")
        return
    if not origins:
        log("WEB_URL is not set, skipping bucket CORS")
        return

    rules = [
        {
            "AllowedOrigins": origins,
            "AllowedMethods": ["GET", "HEAD", "PUT", "POST"],
            "AllowedHeaders": ["*"],
            "ExposeHeaders": ["ETag"],
            "MaxAgeSeconds": 3600,
        }
    ]
    client = s3_client()

    def attempt():
        try:
            current = client.get_bucket_cors(Bucket=bucket).get("CORSRules", [])
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in ("NoSuchCORSConfiguration", "404"):
                raise
            current = []
        wanted_origins = set(origins)
        for rule in current:
            if wanted_origins <= set(rule.get("AllowedOrigins", [])) and {"GET", "POST"} <= set(
                rule.get("AllowedMethods", [])
            ):
                log(f"bucket CORS already allows {', '.join(origins)}")
                return True
        client.put_bucket_cors(Bucket=bucket, CORSConfiguration={"CORSRules": rules})
        log(f"bucket CORS set for {', '.join(origins)}")
        return True

    retry(attempt, "setting bucket CORS", timeout=900)


def prepare_storage():
    if os.environ.get("USE_MINIO") == "1":
        ensure_minio_bucket()
    else:
        ensure_bucket_cors()


EMAIL_API_MARKER = "(MAIL_API_KEY)"


def configure_email():
    """Makes Plane treat email as configured when MAIL_API_KEY is set, and
    undoes that when the key is removed. SMTP settings an administrator
    entered in God mode are left alone."""
    from railway_mail import EmailApiError, detect_provider

    setup_django()
    from plane.license.models import InstanceConfiguration

    def get(key):
        item = InstanceConfiguration.objects.filter(key=key).first()
        return (item.value or "") if item else ""

    def set_value(key, value):
        updated = InstanceConfiguration.objects.filter(key=key).update(value=value)
        if not updated:
            InstanceConfiguration.objects.create(key=key, value=value, category="SMTP", is_encrypted=False)

    host = get("EMAIL_HOST")
    ours = host.endswith(EMAIL_API_MARKER)
    api_key = os.environ.get("MAIL_API_KEY", "").strip()

    if not api_key:
        if ours:
            set_value("EMAIL_HOST", "")
            log("MAIL_API_KEY removed, email turned off (configure SMTP in God mode on the Pro plan)")
        return

    try:
        provider = detect_provider(api_key, os.environ.get("MAIL_PROVIDER", ""))
    except EmailApiError as error:
        log(f"email not configured: {error}")
        return

    if host and not ours:
        log(f"God mode has SMTP host '{host}'; emails still go out through {provider} because MAIL_API_KEY is set")
        return

    set_value("EMAIL_HOST", f"{provider} API {EMAIL_API_MARKER}")
    set_value("EMAIL_PORT", "443")
    set_value("EMAIL_USE_TLS", "1")
    set_value("EMAIL_USE_SSL", "0")
    sender = os.environ.get("MAIL_FROM", "").strip()
    if sender:
        set_value("EMAIL_FROM", sender)
        log(f"email goes out through the {provider} API from {sender}")
    else:
        log(f"email goes out through the {provider} API; set MAIL_FROM to a sender on a domain verified with {provider}")


COMMANDS = {
    "migrate": migrate,
    "admin": create_admin,
    "email": configure_email,
    "storage": prepare_storage,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        raise SystemExit(f"usage: bootstrap.py {{{'|'.join(COMMANDS)}}}")
    COMMANDS[sys.argv[1]]()
