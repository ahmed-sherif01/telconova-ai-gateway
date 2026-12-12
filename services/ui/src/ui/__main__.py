"""`python -m ui`: run the Streamlit app from the installed package."""

import sys
from pathlib import Path

from streamlit.web import cli

from ui.theme import THEME_ARGS


def main() -> None:
    app = str(Path(__file__).with_name("app.py"))
    sys.argv = ["streamlit", "run", app, *THEME_ARGS, *sys.argv[1:]]
    sys.exit(cli.main())


if __name__ == "__main__":
    main()
