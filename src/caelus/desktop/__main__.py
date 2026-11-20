"""Direct executable module entry point for python -m caelus.desktop."""

import sys
from caelus.desktop.main import main

if __name__ == "__main__":
    sys.exit(main())
