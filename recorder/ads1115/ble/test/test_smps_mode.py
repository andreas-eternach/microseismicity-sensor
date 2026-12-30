import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock, call, patch


spec = importlib.util.spec_from_file_location(
    "ble_recorder_copy", Path(__file__).resolve().parents[1] / "main copy.py"
)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


class SmpsModeTest(unittest.TestCase):
    def test_pwm_is_enabled_after_ble_activation_before_advertising(self):
        events = MagicMock()
        bluetooth = MagicMock()
        bluetooth.BLE.return_value = events.ble
        machine = MagicMock()
        machine.Pin = events.pin
        machine.Pin.OUT = 1
        aioble = MagicMock()
        stream = recorder.BleChunkedStream()
        stream.advertise = events.advertise

        with patch.object(recorder, "bluetooth", bluetooth), \
             patch.object(recorder, "machine", machine), \
             patch.object(recorder, "aioble", aioble):
            stream.start()

        calls = events.mock_calls
        self.assertLess(calls.index(call.ble.active(True)),
                        calls.index(call.pin("WL_GPIO1", 1, value=1)))
        self.assertLess(calls.index(call.pin("WL_GPIO1", 1, value=1)),
                        calls.index(call.advertise()))

    def test_pin_configuration_failure_is_not_silenced(self):
        machine = MagicMock()
        machine.Pin.side_effect = ValueError("unknown named pin")
        stream = recorder.BleChunkedStream()

        with patch.object(recorder, "bluetooth", MagicMock()), \
             patch.object(recorder, "machine", machine), \
             patch.object(recorder, "aioble", MagicMock()):
            with self.assertRaisesRegex(ValueError, "unknown named pin"):
                stream.start()


if __name__ == "__main__":
    unittest.main()
