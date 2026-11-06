"""Packaging entry point. app/main.py uses relative imports, so freezers
(PyInstaller) need a top-level script that imports it as a package."""
from app.main import main

if __name__ == "__main__":
    main()
