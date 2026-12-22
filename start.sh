#!/usr/bin/env bash

uvicorn app.main:app --host 0.0.0.0 --port 8000 &

streamlit run ui/Home.py \
  --server.address 0.0.0.0 \
  --server.port "$PORT" \
  --server.headless true
