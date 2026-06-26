FROM python:3.11-slim

WORKDIR /app

# Instalar utilidades de red básicas por si necesitas hacer pruebas desde el contenedor
RUN apt-get update && apt-get install -y --no-install-recommends \
    iputils-ping \
    && rm -rf /var/lib/apt/lists/*

# Copiar e instalar dependencias
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Exponer el puerto para la UI
EXPOSE 8501

# Comando para iniciar la interfaz web
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
