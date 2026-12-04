# Jenkins avec tout l'outillage du pipeline : Python (tests), Docker CLI (build/push), kubectl (déploiement),
# sonar-scanner (analyse). Le démon Docker est celui de l'hôte (socket monté) : on ne lance pas de Docker dans Docker.
FROM jenkins/jenkins:lts-jdk17

USER root

ARG DOCKER_VERSION=27.3.1
ARG KUBECTL_VERSION=v1.34.1
ARG SONAR_SCANNER_VERSION=7.0.2.4839

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl unzip gettext-base \
 && rm -rf /var/lib/apt/lists/*

# Docker CLI seule (binaire statique, ~20 Mo) : pas le démon.
RUN curl -fsSL "https://download.docker.com/linux/static/stable/x86_64/docker-${DOCKER_VERSION}.tgz" \
  | tar -xz -C /usr/local/bin --strip-components=1 docker/docker

RUN mkdir -p /usr/local/lib/docker/cli-plugins \
 && curl -fsSL "https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-x86_64" \
      -o /usr/local/lib/docker/cli-plugins/docker-compose \
 && chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

RUN curl -fsSL -o /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
 && chmod +x /usr/local/bin/kubectl

RUN curl -fsSL -o /tmp/scanner.zip \
      "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/sonar-scanner-cli-${SONAR_SCANNER_VERSION}-linux-x64.zip" \
 && unzip -q /tmp/scanner.zip -d /opt \
 && ln -s /opt/sonar-scanner-*/bin/sonar-scanner /usr/local/bin/sonar-scanner \
 && rm /tmp/scanner.zip

# Python 3.11 : même version que les images applicatives (python:3.11-slim). La Debian de l'image Jenkins
# fournit une autre version (3.13), d'où l'installation d'un interpréteur 3.11 isolé avec uv.
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python
RUN uv python install 3.11

# Dépôts montés ou clonés avec un autre propriétaire : sans cela, git refuse de travailler.
RUN git config --system --add safe.directory '*'

ENV CI_NATIVE=1 \
    JAVA_OPTS="-Djenkins.install.runSetupWizard=false" \
    CASC_JENKINS_CONFIG=/usr/share/jenkins/ref/casc.yaml

COPY plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt
COPY casc.yaml /usr/share/jenkins/ref/casc.yaml
