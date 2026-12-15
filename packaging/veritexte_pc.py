"""Point d'entrée de l'exécutable VériTexte (PyInstaller)."""

import sys

from veritexte.desktop import main

if __name__ == "__main__":
    sys.exit(main())
