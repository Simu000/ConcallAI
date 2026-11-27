import subprocess
import sys
import threading
import time


def run_fastapi():
    subprocess.run(
        [
            sys.executable, "-m", "uvicorn",
            "app.main:app",
            "--host", "0.0.0.0",
            "--port", "8000",
        ],
        check=False,
    )


def run_streamlit():
    time.sleep(2)
    subprocess.run(
        [
            sys.executable, "-m", "streamlit", "run",
            "app/ui.py",
            "--server.port", "8501",
            "--server.headless", "true",
        ],
        check=False,
    )


if __name__ == "__main__":
    t_api = threading.Thread(target=run_fastapi, daemon=True)
    t_ui = threading.Thread(target=run_streamlit, daemon=True)

    t_api.start()
    t_ui.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
