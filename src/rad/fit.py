from __future__ import annotations

import math
import struct
from datetime import datetime, timezone
from pathlib import Path

FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)

# base type identifier -> (struct code, invalid sentinel or None)
_BASE_TYPES = {
    0x00: ("B", 0xFF),       # enum
    0x01: ("b", 0x7F),       # sint8
    0x02: ("B", 0xFF),       # uint8
    0x83: ("h", 0x7FFF),     # sint16
    0x84: ("H", 0xFFFF),     # uint16
    0x85: ("i", 0x7FFFFFFF), # sint32
    0x86: ("I", 0xFFFFFFFF), # uint32
    0x07: ("s", None),       # string
    0x88: ("f", None),       # float32
    0x89: ("d", None),       # float64
    0x0A: ("B", 0),          # uint8z
    0x8B: ("H", 0),          # uint16z
    0x8C: ("I", 0),          # uint32z
    0x0D: ("B", None),       # byte
    0x8E: ("q", 0x7FFFFFFFFFFFFFFF), # sint64
    0x8F: ("Q", 0xFFFFFFFFFFFFFFFF), # uint64
    0x90: ("Q", 0),          # uint64z
}

_RECORD_FIELDS = {
    253: "timestamp", 0: "position_lat", 1: "position_long", 2: "altitude",
    3: "heart_rate", 4: "cadence", 5: "distance", 6: "speed", 7: "power",
    13: "temperature", 73: "enhanced_speed", 78: "enhanced_altitude",
}
_SESSION_FIELDS = {
    253: "timestamp", 2: "start_time", 5: "sport", 6: "sub_sport",
    7: "total_elapsed_time", 8: "total_timer_time", 9: "total_distance",
    11: "total_calories", 14: "avg_speed", 15: "max_speed",
    16: "avg_heart_rate", 17: "max_heart_rate", 18: "avg_cadence",
    22: "total_ascent", 23: "total_descent",
}
_FILE_ID_FIELDS = {
    0: "type", 1: "manufacturer", 2: "product", 3: "serial", 4: "time_created",
}
_DEVICE_FIELDS = {
    253: "timestamp", 0: "device_index", 1: "device_type", 2: "manufacturer",
    3: "serial_number", 4: "product", 5: "software_version",
}
_MESSAGE_FIELDS = {
    0: _FILE_ID_FIELDS,
    18: _SESSION_FIELDS,
    20: _RECORD_FIELDS,
    23: _DEVICE_FIELDS,
}


def _fit_timestamp(value: int | None) -> datetime | None:
    if value is None:
        return None
    from datetime import timedelta

    return FIT_EPOCH + timedelta(seconds=int(value))


def _parse_value(raw: bytes, base_type: int, endian: str):
    code, invalid = _BASE_TYPES.get(base_type, ("B", None))
    size = struct.calcsize(endian + code)
    if code == "s":
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
    count = len(raw) // size
    if count < 1:
        return None
    values = struct.unpack(endian + str(count) + code, raw[: count * size])
    value = values[0] if count == 1 else values
    if count == 1 and invalid is not None and value == invalid:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _scaled(value, scale=1.0, offset=0.0):
    if value is None or isinstance(value, tuple):
        return None
    return float(value) / scale - offset if offset else float(value) / scale


def read_fit(path: str | Path) -> dict:
    """Parse standard FIT record/session messages with no external dependencies."""
    data = Path(path).read_bytes()
    if len(data) < 14:
        raise ValueError(f"{path}: FIT file too short")
    header_size = data[0]
    if data[8:12] != b".FIT":
        raise ValueError(f"{path}: not a FIT file")
    data_size = struct.unpack_from("<I", data, 4)[0]
    end = min(len(data), header_size + data_size)

    definitions: dict[int, dict] = {}
    records: list[dict] = []
    session: dict = {}
    file_id: dict = {}
    device_info: dict = {}
    compressed_timestamp = 0
    offset = header_size

    while offset < end:
        header = data[offset]
        offset += 1
        if header & 0x80:
            local_type = (header >> 5) & 0x03
            time_offset = header & 0x1F
            is_definition = False
            has_dev = False
            compressed = True
        else:
            local_type = header & 0x0F
            is_definition = bool(header & 0x40)
            has_dev = bool(header & 0x20)
            compressed = False
        if is_definition:
            if offset + 5 > end:
                break
            _reserved = data[offset]
            architecture = data[offset + 1]
            endian = ">" if architecture else "<"
            global_num, num_fields = struct.unpack_from(endian + "HB", data, offset + 2)
            offset += 5
            fields = []
            for _ in range(num_fields):
                field_num, field_size, base_type = data[offset : offset + 3]
                offset += 3
                fields.append((field_num, field_size, base_type))
            dev_fields = []
            if has_dev:
                num_dev = data[offset] if offset < end else 0
                offset += 1
                for _ in range(num_dev):
                    dev_fields.append((data[offset], data[offset + 1], data[offset + 2]))
                    offset += 3
            definitions[local_type] = {
                "endian": endian, "global_num": global_num, "fields": fields,
                "dev_fields": dev_fields,
            }
            continue

        definition = definitions.get(local_type)
        if definition is None:
            raise ValueError(f"{path}: data message before definition (local {local_type})")
        endian = definition["endian"]
        raw_values: dict[int, object] = {}
        for field_num, field_size, base_type in definition["fields"]:
            raw = data[offset : offset + field_size]
            offset += field_size
            raw_values[field_num] = _parse_value(raw, base_type, endian)
        for _dev_num, dev_size, _dev_index in definition["dev_fields"]:
            offset += dev_size

        if compressed:
            compressed_timestamp = (
                (compressed_timestamp & ~0x1F)
                + time_offset
                + (0x20 if time_offset < (compressed_timestamp & 0x1F) else 0)
            )
            raw_values[253] = compressed_timestamp
        elif raw_values.get(253) is not None:
            compressed_timestamp = int(raw_values[253])

        global_num = definition["global_num"]
        if global_num == 20:
            point = {
                "timestamp": _fit_timestamp(raw_values.get(253)),
                "lat": None,
                "lon": None,
                "ele": None,
                "distance_m": _scaled(raw_values.get(5), 100.0) if raw_values.get(5) is not None else None,
                "speed_mps": None,
                "heart_rate": raw_values.get(3),
                "cadence": raw_values.get(4),
            }
            lat = raw_values.get(0)
            lon = raw_values.get(1)
            if lat is not None and lon is not None:
                point["lat"] = float(lat) * 180.0 / 2**31
                point["lon"] = float(lon) * 180.0 / 2**31
            altitude = raw_values.get(78)
            if altitude is None:
                altitude = raw_values.get(2)
            if altitude is not None:
                point["ele"] = _scaled(altitude, 5.0, 500.0)
            speed = raw_values.get(73)
            if speed is None:
                speed = raw_values.get(6)
            if speed is not None:
                point["speed_mps"] = _scaled(speed, 1000.0)
            records.append(point)
        elif global_num == 18:
            session = {
                "timestamp": _fit_timestamp(raw_values.get(253)),
                "start_time": _fit_timestamp(raw_values.get(2)),
                "sport": raw_values.get(5),
                "sub_sport": raw_values.get(6),
                "elapsed_time_s": _scaled(raw_values.get(7), 1000.0) if raw_values.get(7) is not None else None,
                "timer_time_s": _scaled(raw_values.get(8), 1000.0) if raw_values.get(8) is not None else None,
                "distance_m": _scaled(raw_values.get(9), 100.0) if raw_values.get(9) is not None else None,
                "calories": raw_values.get(11),
                "avg_speed_mps": _scaled(raw_values.get(14), 1000.0) if raw_values.get(14) is not None else None,
                "max_speed_mps": _scaled(raw_values.get(15), 1000.0) if raw_values.get(15) is not None else None,
                "avg_heart_rate": raw_values.get(16),
                "max_heart_rate": raw_values.get(17),
                "total_ascent_m": raw_values.get(22),
                "total_descent_m": raw_values.get(23),
            }
        elif global_num == 0:
            file_id = {
                "type": raw_values.get(0), "manufacturer": raw_values.get(1),
                "product": raw_values.get(2), "serial": raw_values.get(3),
                "time_created": _fit_timestamp(raw_values.get(4)),
            }
        elif global_num == 23:
            device_info = {
                "timestamp": _fit_timestamp(raw_values.get(253)),
                "manufacturer": raw_values.get(2), "product": raw_values.get(4),
            }
    return {"records": records, "session": session, "file_id": file_id, "device_info": device_info}
