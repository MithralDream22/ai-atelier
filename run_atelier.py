"""Entry script used by the AppImage (also handy for IDEs):  python run_atelier.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    from atelier.__main__ import main
    main()
