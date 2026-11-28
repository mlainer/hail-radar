FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    g++ nlohmann-json3-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY main.cpp .
RUN g++ -std=c++11 -O2 -Wall -Wextra main.cpp -o hail-radar

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-matplotlib python3-numpy python3-pandas python3-scipy \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /build/hail-radar /usr/local/bin/hail-radar
COPY python/plot_hail_speed.py /app/plot_hail_speed.py
COPY web/server.py /app/server.py
ENV MPLBACKEND=Agg PYTHONUNBUFFERED=1
CMD ["hail-radar"]
