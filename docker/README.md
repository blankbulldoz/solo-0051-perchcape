# Perchcape — loopback-only, ephemeral container.
#
# Build:
#   docker build -f docker/Dockerfile -t perchcape:local .
#
# Run:
#   docker run --rm -d --name perchcape \
#     -p 127.0.0.1:8768:8768 \
#     -v "$PWD/state:/state" \
#     perchcape:local
#
# The state directory must exist on the host before the container starts.
# The entrypoint never creates a fallback path; it exits with repair steps
# if the directory is not usable by the container UID.
#
# Note: this variant has no compose-managed init profile. If the host
# directory was written by another UID, hand it over explicitly:
#   docker run --rm -v "$PWD/state:/state" --user 0:0 perchcape:local \
#     chown -R 1000:1000 /state
#
# For restart / replacement / restore verification see docs/handover.md.
#
# No Kubernetes manifests are provided on purpose: this deployment is a
# single loopback instance, and the evidence is a local file store, not a
# replicated resource. Put it behind a Service only after deciding how the
# volume is backed up.
