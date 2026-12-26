"""Entry point for the Cut & Merge MP3 application."""

from app import CutMergeApp


def main() -> None:
    app = CutMergeApp()
    app.mainloop()


if __name__ == "__main__":
    main()
