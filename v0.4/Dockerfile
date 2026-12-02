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
COPY python/radar_filters.py /app/radar_filters.py
COPY python/plot_paths.py /app/plot_paths.py
COPY python/import_history.py /app/import_history.py
COPY python/organize_plots.py /app/organize_plots.py
COPY web/server.py /app/server.py
COPY web/live_data.py /app/live_data.py
COPY web/live.js /app/live.js
ENV MPLBACKEND=Agg PYTHONUNBUFFERED=1
CMD ["hail-radar"]
