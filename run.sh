#!/bin/bash
# Start Reel Studio: API on 127.0.0.1:8765, UI on 127.0.0.1:8501. Ctrl+C stops both.
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
PY=app-env/bin/python
if [ ! -x "$PY" ]; then echo "app-env is missing. Run: bash setup.sh"; exit 1; fi
API_PORT=8765; UI_PORT=8501
for port in $API_PORT $UI_PORT; do
  if lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use. Is Reel Studio already running? (open http://127.0.0.1:$UI_PORT)"; exit 1
  fi
done
mkdir -p jobs
# take turns on the GPU with other model jobs on this machine (lab/tools/gpu_lock.py, when it exists)
if [ -z "${REEL_GPU_LOCK_CMD+x}" ] && [ -f lab/tools/gpu_lock.py ]; then
  export REEL_GPU_LOCK_CMD="python3 lab/tools/gpu_lock.py"
fi
API_PID=""; UI_PID=""
cleanup() {
  trap - INT TERM EXIT
  echo; echo "Stopping Reel Studio..."
  [ -n "$UI_PID" ] && kill "$UI_PID" 2>/dev/null
  [ -n "$API_PID" ] && kill "$API_PID" 2>/dev/null
  wait 2>/dev/null
  echo "Stopped."
  exit 0
}
trap cleanup INT TERM EXIT

"$PY" -m uvicorn app.api.main:app --host 127.0.0.1 --port $API_PORT --log-level warning >jobs/api.log 2>&1 &
API_PID=$!
"$PY" -m streamlit run app/ui/Home.py --server.address 127.0.0.1 --server.port $UI_PORT \
  --server.headless true --browser.gatherUsageStats false --server.maxUploadSize 500 >jobs/ui.log 2>&1 &
UI_PID=$!

echo -n "Starting"
for _ in $(seq 1 60); do
  if curl -fs "http://127.0.0.1:$API_PORT/api/health" >/dev/null && curl -fs "http://127.0.0.1:$UI_PORT/_stcore/health" >/dev/null; then
    echo; echo "Reel Studio is running: http://127.0.0.1:$UI_PORT   (Ctrl+C to stop)"
    [ -z "$REEL_NO_BROWSER" ] && open "http://127.0.0.1:$UI_PORT" 2>/dev/null
    while kill -0 "$API_PID" 2>/dev/null && kill -0 "$UI_PID" 2>/dev/null; do sleep 1; done
    echo "A server stopped. See jobs/api.log and jobs/ui.log"
    exit 1
  fi
  if ! kill -0 "$API_PID" 2>/dev/null || ! kill -0 "$UI_PID" 2>/dev/null; then
    echo; echo "Failed to start. Last lines of the logs:"; tail -n 20 jobs/api.log jobs/ui.log; exit 1
  fi
  echo -n "."; sleep 1
done
echo; echo "Timed out waiting for the servers. See jobs/api.log and jobs/ui.log"; exit 1
