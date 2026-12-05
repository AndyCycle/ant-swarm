FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libffi-dev && rm -rf /var/lib/apt/lists/*
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1 alfworld==0.4.2 'textworld[pddl]==1.6.1' tqdm==4.67.1 termcolor==3.2.0 pandas==2.2.3 scikit-learn==1.7.2
# TextWorld 1.6.1 imports ParserConfig from the older TatSu API.
RUN pip install --no-cache-dir TatSu==5.8.3
COPY alfworld_service.py /opt/alfworld_service.py
WORKDIR /app
