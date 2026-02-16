from __future__ import annotations

import tkinter as tk

from activator.ui import ActivationProgramApp


def main() -> None:
    root = tk.Tk()
    ActivationProgramApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
