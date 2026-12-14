# TeX Live + pandoc for latex-jats drawings and preview article.pdf.
# Built as latex-jats-tex:<Dockerfile sha256, 12 hex> by src/tex_docker.ensure_image (BuildKit).
# The pandoc tarball is picked by the platform BuildKit builds for (TARGETARCH, no default):
# an architecture without a stage below fails the build instead of fetching the wrong binary.
# Bumping pandoc: change the version in both URLs and the sha256 (sha256sum of the tarball).
ARG TARGETARCH
FROM texlive/texlive:latest@sha256:eab4fd9417b9cbbdf2bc4e74cba339b8430c74efe35232ec95eb648119ca5064 AS base

FROM base AS pandoc-arm64
ADD --checksum=sha256:445d96fd08801fe636cab1158b4f017ee320ac3b7446328b4fe2f902117b19b9 \
    https://github.com/jgm/pandoc/releases/download/3.12.1/pandoc-3.12.1-linux-arm64.tar.gz /tmp/pandoc.tgz

FROM base AS pandoc-amd64
# No --checksum yet: the amd64 tarball's sha256 has not been recorded. Add it before relying on amd64.
ADD https://github.com/jgm/pandoc/releases/download/3.12.1/pandoc-3.12.1-linux-amd64.tar.gz /tmp/pandoc.tgz

FROM pandoc-${TARGETARCH}
RUN tar -xzf /tmp/pandoc.tgz -C /usr/local --strip-components=1 \
    && rm /tmp/pandoc.tgz \
    && pandoc --version \
    && command -v pdflatex \
    && command -v lualatex \
    && command -v xelatex
