FROM antswarm-appworld-research:20261202
COPY backend.py /opt/further_backend.py
COPY appworld_grade.py /opt/appworld_grade.py
WORKDIR /app
ENTRYPOINT []
