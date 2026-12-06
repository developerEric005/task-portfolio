FROM python:3.11-slim
RUN useradd -m agent
WORKDIR /workspace

RUN mkdir -p /root/tests
COPY tests/verify.py /root/tests/verify.py

RUN chown -R agent:agent /workspace
