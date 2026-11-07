"""Packaging entry point. app/main.py uses relative imports, so freezers
(PyInstaller) need a top-level script that imports it as a package."""
import sys

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--screenshot-self-test":
        from app.capture_self_test import main
        raise SystemExit(main(sys.argv[2]))
    else:
        from app.main import main
        main()
