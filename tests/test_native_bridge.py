import inspect
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

from app import Bridge
from native_bridge import NativeAPI, UI_METHODS
from ui_bundle import load_ui


class NativeBridgeTests(unittest.TestCase):
    def test_every_ui_call_is_explicit_and_internal_objects_are_hidden(self):
        root = Path(__file__).resolve().parents[1]
        calls = set(re.findall(r"api\(\)\.([A-Za-z_]\w*)", load_ui(root)))
        # A few owner-facing listing APIs support native integrations as well
        # as the polling state, but every actual UI call must be allowlisted.
        self.assertFalse(calls - UI_METHODS, calls - UI_METHODS)
        self.assertTrue(all(callable(getattr(Bridge, name)) for name in UI_METHODS))
        controller = SimpleNamespace(**{name: lambda: None for name in UI_METHODS})
        controller.account = SimpleNamespace(access_token=lambda: "private-token")
        controller.keys = SimpleNamespace(get=lambda: "private-key")
        controller.store = SimpleNamespace(db=object())
        controller.execution = SimpleNamespace(run=lambda: "bypass")
        controller.close_capabilities = lambda: "not a UI action"
        api = NativeAPI(controller)
        public = {name: value for name, value in inspect.getmembers(api) if not name.startswith("_")}
        self.assertEqual(set(public), UI_METHODS)
        self.assertTrue(all(callable(value) for value in public.values()))
        for name in ("account", "keys", "store", "execution", "close_capabilities"):
            self.assertFalse(hasattr(api, name))

    def test_wrapper_preserves_bound_method_arguments(self):
        class Controller:
            def calculate(self, expression):
                return {"value": expression}
        controller = Controller()
        for name in UI_METHODS-{"calculate"}:
            setattr(controller, name, lambda: None)
        api = NativeAPI(controller)
        self.assertEqual(api.calculate("1+2"), {"value": "1+2"})
        self.assertEqual(list(inspect.signature(api.calculate).parameters), ["expression"])


if __name__ == "__main__":
    unittest.main()
