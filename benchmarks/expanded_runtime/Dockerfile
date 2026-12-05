FROM antswarm-cross-domain:20261202
RUN pip install --no-cache-dir matplotlib==3.10.7 seaborn==0.13.2 requests==2.32.5 statsmodels==0.14.5 beautifulsoup4==4.14.2 func-timeout==4.3.5 psycopg2-binary==2.9.10 PyMySQL==1.1.1
COPY cross_domain_runtime/alfworld_service.py /opt/alfworld_service.py
WORKDIR /app
