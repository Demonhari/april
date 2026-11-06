"""Offline regression tests for exact CoreAudio default-route mapping."""

from __future__ import annotations

import ctypes
from unittest.mock import patch

from apps.desktop.airpods_auto_voice import CoreAudioReader, _fourcc


class FakeAudio:
    def AudioObjectGetPropertyDataSize(
        self, _object: int, address: object, _qualifier_size: int,
        _qualifier: object, size: ctypes.POINTER(ctypes.c_uint32),
    ) -> int:
        selector = ctypes.cast(address, ctypes.POINTER(ctypes.c_uint32))[0]
        assert selector == _fourcc("dev#")
        size._obj.value = 8
        return 0

    def AudioObjectGetPropertyData(
        self, _object: int, address: object, _qualifier_size: int,
        _qualifier: object, size: ctypes.POINTER(ctypes.c_uint32), data: object,
    ) -> int:
        selector = ctypes.cast(address, ctypes.POINTER(ctypes.c_uint32))[0]
        assert selector == _fourcc("dev#")
        values = ctypes.cast(data, ctypes.POINTER(ctypes.c_uint32))
        values[0], values[1] = 10, 11
        size._obj.value = 8  # type: ignore[attr-defined]
        return 0


def make_reader(
    supported: set[str], values: dict[tuple[int, str], int],
) -> CoreAudioReader:
    reader = CoreAudioReader.__new__(CoreAudioReader)
    reader._audio = FakeAudio()
    reader._has_property = lambda _obj, selector: selector in supported  # type: ignore[method-assign]
    reader._string = lambda obj, selector: {  # type: ignore[method-assign]
        "uid ": f"coreaudio-{obj}", "lnam": "device",
    }[selector]
    reader._uint = lambda obj, selector: values[(obj, selector)]  # type: ignore[method-assign]
    return reader


def test_snapshot_maps_only_supported_defaults_and_keeps_alive_unknown_explicit() -> None:
    supported = {"uid ", "lnam", "tran", "dOut"}
    reader = make_reader(
        supported,
        {
            (10, "tran"): _fourcc("bltn"),
            (11, "tran"): _fourcc("bltn"),
            (1, "dOut"): 10,
        },
    )

    snapshot = reader.snapshot()

    assert snapshot.output_uid == "coreaudio-10"
    assert snapshot.input_uid is None
    assert snapshot.default_output_supported is True
    assert snapshot.default_input_supported is False
    assert snapshot.alive_unknown_count == 2
    assert all(device.alive is None for device in snapshot.devices)
    assert all(device.transport == "bltn" for device in snapshot.devices)


def test_dead_devices_are_excluded_and_unknown_alive_is_not_guessed() -> None:
    reader = make_reader(
        {"uid ", "lnam", "tran", "livn", "dOut", "dIn "},
        {
            (10, "tran"): _fourcc("bltn"),
            (11, "tran"): _fourcc("bltn"),
            (10, "livn"): 0,
            (11, "livn"): 1,
            (1, "dOut"): 10,
            (1, "dIn "): 11,
        },
    )
    with patch.object(reader, "_uint", side_effect=lambda obj, selector: {
        (10, "tran"): _fourcc("bltn"),
        (11, "tran"): _fourcc("bltn"),
        (10, "livn"): 0,
        (11, "livn"): 1,
        (1, "dOut"): 10,
        (1, "dIn "): 11,
    }[(obj, selector)]):
        snapshot = reader.snapshot()

    assert [device.uid for device in snapshot.devices] == ["coreaudio-11"]
    assert snapshot.output_uid is None  # Never retain a dead default route.
    assert snapshot.input_uid == "coreaudio-11"
    assert snapshot.alive_unknown_count == 0
