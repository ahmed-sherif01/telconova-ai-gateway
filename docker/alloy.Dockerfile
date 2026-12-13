# Grafana Alloy plus the few shell tools its entrypoint and healthcheck need.
#
# The Alloy image has no shell, wget, base64 or tr. The entrypoint builds the Langfuse auth header
# with sh, base64 and tr, and the healthcheck uses wget. These used to be borrowed by mounting the
# busybox image at /hc (a Compose `type: image` volume), but after a Docker daemon restart or a
# reboot that mount came back empty and Alloy could not start, silently stopping all logs and
# traces. Baking the tools into the image removes the dependency on the mount.
#
# The musl build of busybox is statically linked, so it does not rely on the Alloy image's libc.

FROM busybox:1.37-musl AS tools
RUN mkdir -p /hc/bin \
    && cp /bin/busybox /hc/bin/busybox \
    && for tool in sh wget base64 tr; do ln -s busybox "/hc/bin/$tool"; done

FROM grafana/alloy:v1.21.3
COPY --from=tools /hc /hc
