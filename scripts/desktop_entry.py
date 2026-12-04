"""PyInstaller entry; multiprocessing must not relaunch the UI in frozen children."""
from multiprocessing import freeze_support
from internship_agent.desktop import main

if __name__ == '__main__':
    freeze_support()
    raise SystemExit(main())
