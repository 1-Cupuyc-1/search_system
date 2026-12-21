"""Интеллектуальный подбор информации по теме из реферативных баз данных."""
from .models import Record, Result
from .pipeline import run


def launch_gui() -> None:
    """Открыть графический интерфейс (нужен tkinter)."""
    from .gui import main
    main()


__all__ = ["run", "launch_gui", "Record", "Result"]
