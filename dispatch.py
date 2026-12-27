"""Compatibility facade. Tk is loaded only when a window is requested."""
from dispatch_core import ACTION, DEFAULT, FIELDS, LABEL, STATE, Plan, calculate, inputs, model, pct


def __getattr__(name):
    if name == "DispatchDesk":
        from dispatch_ui import DispatchDesk
        return DispatchDesk
    raise AttributeError(name)


def main():
    from dispatch_ui import main as launch
    launch()


if __name__ == "__main__":
    main()
