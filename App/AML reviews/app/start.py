"""Starts everything with one double-click on "Start AML agent", and opens the Sign in page."""
import os
import threading
import urllib.request
import webbrowser
from pathlib import Path

ADDRESS = "http://127.0.0.1:8001/sign-in"
OLLAMA = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"


def is_open():
    """True when the AML agent answers. Another program on the same port does not count."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ADDRESS, timeout=2) as answer:
            shown = answer.read()
            return b"Fernhaven Wealth" in shown and b"AML agent" in shown
    except OSError:
        return False


def start_ollama():
    if OLLAMA.exists():
        os.startfile(OLLAMA)
    else:
        print("Ollama was not found. Please start it from the Windows Start menu. Reviews need it.")


def start(is_open, ollama_runs, start_ollama, serve, open_page, wait=0.5, say=print):
    if is_open():
        say("The AML agent is already open. Its page opens in your browser.")
        open_page(ADDRESS)
        return
    say("The AML agent is starting. This can take a minute.")
    if not ollama_runs():
        say("Starting Ollama, the program that runs the AI model.")
        start_ollama()
    ended = threading.Event()

    def open_when_ready():
        while not is_open():
            if ended.wait(wait):
                return  # the app could not start
        say("The AML agent is open. Keep this window open. Close it to stop the agent.")
        open_page(ADDRESS)

    opener = threading.Thread(target=open_when_ready, daemon=True)
    opener.start()
    try:
        serve()
    finally:
        ended.set()
        opener.join(10)


if __name__ == "__main__":
    from app import llm, main
    start(is_open, llm.is_running, start_ollama, main.serve, webbrowser.open)
