FROM antswarm-science-research:20261202
COPY scienceworld /opt/scienceworld-source
RUN python -m pip install --no-deps /opt/scienceworld-source
COPY backend.py /opt/further_backend.py
WORKDIR /app
ENTRYPOINT []
