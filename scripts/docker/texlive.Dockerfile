# TeX Live + pandoc for latex-jats drawings and preview article.pdf.
# Built as latex-jats-tex:1 by src/tex_docker.ensure_image.
FROM texlive/texlive:latest@sha256:eab4fd9417b9cbbdf2bc4e74cba339b8430c74efe35232ec95eb648119ca5064
ARG TARGETARCH=arm64
ARG PANDOC_VERSION=3.12.1
ADD https://github.com/jgm/pandoc/releases/download/${PANDOC_VERSION}/pandoc-${PANDOC_VERSION}-linux-${TARGETARCH}.tar.gz /tmp/pandoc.tgz
RUN tar -xzf /tmp/pandoc.tgz -C /usr/local --strip-components=1 \
    && rm /tmp/pandoc.tgz \
    && pandoc --version \
    && command -v pdflatex \
    && command -v lualatex \
    && command -v xelatex
