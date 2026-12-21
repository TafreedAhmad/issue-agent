import sys
import types


def _make_stand_in() -> types.ModuleType:
    stand_in = types.ModuleType("ormsgpack")

    def not_available(*args, **kwargs):
        raise RuntimeError("Checkpointing needs the real ormsgpack, which this system blocked.")

    class Ext:
        def __init__(self, tag, data):
            self.tag, self.data = tag, data

    stand_in.packb = stand_in.unpackb = not_available
    stand_in.Ext = Ext
    stand_in.MsgpackEncodeError = type("MsgpackEncodeError", (TypeError,), {})
    stand_in.MsgpackDecodeError = type("MsgpackDecodeError", (ValueError,), {})
    stand_in.__getattr__ = lambda name: 0 if name.startswith("OPT_") else not_available
    return stand_in


def ensure_langgraph_importable() -> None:
    try:
        import ormsgpack  # noqa: F401
    except ImportError:
        for name in [m for m in sys.modules if m.split(".")[0] in ("ormsgpack", "langgraph")]:
            del sys.modules[name]
        sys.modules["ormsgpack"] = _make_stand_in()
