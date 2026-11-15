"""Direct executable module entry point for python -m shamu.desktop."""

import sys
from shamu.desktop.main import main

if __name__ == "__main__":
    sys.exit(main())
