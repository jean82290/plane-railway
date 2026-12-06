# Legacy: S3-compatible storage used by deployments made before the template
# switched to a Railway bucket. Silo is the maintained MinIO fork that Plane's
# own Docker Compose setup uses. Kept so those deployments keep building; new
# deployments don't have this service.
ARG SILO_VERSION=RELEASE.2026-09-16T00-00-00Z
FROM pgsty/silo:${SILO_VERSION}

ENV MINIO_BROWSER=off

CMD ["server", "/data", "--address", ":9000"]
