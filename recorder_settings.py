"""Manage recorder settings through the web API."""

import re
from copy import deepcopy
from datetime import datetime
from translations import tr

SECTIONS = {
    "general": "SystemConfig/General",
    "datetime": "SystemConfig/DateTime",
    "ntp": "SystemConfig/NTP",
    "dst": "SystemConfig/DST",
    "osd": "ChannelConfig/OSD",
    "motion": "AlarmConfig/Motion",
}
GENERAL_FIELDS = (
    "device_name",
    "menu_timeouts",
    "session_timeout",
    "preview_session_timeout",
)
CHANNEL_SECTIONS = ("osd", "motion")
DATE_FORMATS = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "DD/MM/YYYY": "%d/%m/%Y",
    "MM/DD/YYYY": "%m/%d/%Y",
}
EDITABLE_FIELDS = {
    "datetime": {
        "date": "Date (YYYY-MM-DD)", "time": "Time (HH:MM:SS)",
        "date_format": "Date format", "time_format": "Time format", "time_zone": "Time zone",
    },
    "ntp": {
        "ntp_enable": "Automatic synchronization", "server": "NTP server",
        "custom_server": "Custom server address",
    },
    "dst": {
        "dst_enable": "Enable daylight saving time", "time_offset": "Offset (h)", "dst_mode": "Schedule rule",
        "start_month": "Start · month", "start_week": "Start · week",
        "start_weekday": "Start · day of the week", "start_date": "Start · date (YYYY-MM-DD)",
        "start_hour": "Start · time (HH:MM:SS)",
        "end_month": "End · month", "end_week": "End · week",
        "end_weekday": "End · day of the week", "end_date": "End · date (YYYY-MM-DD)",
        "end_hour": "End · time (HH:MM:SS)",
    },
    "osd": {
        "name.show": "Show name", "name.text": "Channel name",
        "name.pos.x": "Name · X position", "name.pos.y": "Name · Y position",
        "datetime.show": "Show date and time",
        "datetime.pos.x": "Date and time · X position", "datetime.pos.y": "Date and time · Y position",
        "covert": "Hide channel in live view", "camera_type": "Analog signal type",
    },
    "motion": {
        "switch": "Motion detection", "sensitivity": "Sensitivity",
        "light_linkage": "Switch on light when motion is detected", "region_setting": "Detection area",
    },
}


class SettingsError(ValueError):
    """A setting or recorder response failed validation."""


def setting_value(values, path):
    for key in path.split("."):
        if not isinstance(values, dict) or key not in values:
            return None
        values = values[key]
    return values


def setting_spec(limits, path):
    keys = path.split(".")
    spec = limits.get(keys[0])
    for key in keys[1:]:
        if not isinstance(spec, dict) or not isinstance(spec.get("items"), dict):
            return None
        spec = spec["items"].get(key)
    if isinstance(spec, dict) and spec.get("mode") != "r":
        return spec
    return None


def channel_settings(values, limits, channel):
    data = values.get("channel_info", {}).get(channel)
    specs = limits.get("channel_info", {}).get("items", {}).get(channel, {}).get("items")
    if not isinstance(data, dict) or not isinstance(specs, dict):
        raise SettingsError(tr("The recorder did not provide settings for this channel."))
    if data.get("status") == "Offline":
        raise SettingsError(tr("The selected channel is offline."))
    return data, specs


def display_value(path, value, values):
    if path == "date" or path in ("start_date", "end_date"):
        date_format = values.get("date_format") if path == "date" else "MM/DD/YYYY"
        try:
            return datetime.strptime(value, DATE_FORMATS[date_format]).date().isoformat()
        except (KeyError, TypeError, ValueError):
            pass
    return value


async def read_settings(client, section, *, limits=False, channel=None):
    operation = "Range" if limits else "Get"
    payload = {"page_type": "ChannelConfig"} if section == "motion" else None
    data, _ = await client._post(f"/API/{SECTIONS[section]}/{operation}", data=payload)
    if channel is None:
        return data
    key = f"CH{channel}"
    channels = data.get("channel_info", {})
    if key not in channels:
        raise SettingsError(tr("The recorder did not return settings for channel {channel}.", channel=channel))
    return {key: channels[key]}


def validate_edit(path, value, spec, current):
    items = spec.get("items")
    kind = spec.get("type")
    if isinstance(items, list) and kind != "array":
        valid = value in items
    elif kind == "bool":
        valid = type(value) is bool
    elif kind == "int32":
        valid = type(value) is int and spec.get("min", value) <= value <= spec.get("max", value)
    elif kind == "string":
        size = spec.get("len")
        valid = (
            isinstance(value, str)
            and spec.get("min_len", size or 0) <= len(value) <= spec.get("max_len", size or 1024)
            and (value == "" or (value.isprintable() and bool(value.strip())))
        )
    elif path == "region_setting" and kind == "array":
        rows, columns = current.get("mbrow"), current.get("mbcol")
        previous = current.get("region_setting", [])
        valid = (
            isinstance(value, list) and type(rows) is int and type(columns) is int
            and isinstance(previous, list) and 1 <= rows * columns <= len(value) == len(previous)
            and spec.get("min_size", 0) <= len(value) <= spec.get("max_size", len(value))
            and all(type(cell) is int and cell in (0, 1) for cell in value[:rows * columns])
            and value[rows * columns:] == previous[rows * columns:]
        )
    else:
        valid = False
    if not valid:
        raise SettingsError(tr("The value for {path} is outside the allowed range.", path=path))
    if path in ("date", "start_date", "end_date", "time", "start_hour", "end_hour"):
        pattern = "%Y-%m-%d" if path.endswith("date") else "%H:%M:%S"
        try:
            datetime.strptime(value, pattern)
        except ValueError as error:
            raise SettingsError(tr("Check the date (YYYY-MM-DD) and time (HH:MM:SS).")) from error


async def update_settings(client, section, changes, *, channel=None):
    if section == "general":
        return await update_general(client, changes)
    current = await read_settings(client, section)
    limits = await read_settings(client, section, limits=True)
    values, specs = channel_settings(current, limits, channel) if section in CHANNEL_SECTIONS else (current, limits)
    updated = deepcopy(values)
    changed = {}
    for path, value in changes.items():
        spec = setting_spec(specs, path)
        previous = setting_value(values, path)
        if path not in EDITABLE_FIELDS[section] or spec is None or previous is None:
            raise SettingsError(tr("The recorder did not provide this setting for editing ({path}).", path=path))
        if display_value(path, previous, values) == value:
            continue
        validate_edit(path, value, spec, values)
        changed[path] = value
        if path in ("date", "start_date", "end_date"):
            date_format = changes.get("date_format", values.get("date_format")) if path == "date" else "MM/DD/YYYY"
            if date_format not in DATE_FORMATS:
                raise SettingsError(tr("The recorder did not provide a supported date format."))
            value = datetime.strptime(value, "%Y-%m-%d").strftime(DATE_FORMATS[date_format])
        parent, _, key = path.rpartition(".")
        (setting_value(updated, parent) if parent else updated)[key] = value
    if not changed:
        return {"changed": False, "values": current}
    if section == "ntp" and updated.get("ntp_enable") and updated.get("server") == "UserDefined":
        server = updated.get("custom_server", "")
        if not isinstance(server, str) or not re.fullmatch(r"[a-zA-Z0-9._:%-]+", server):
            raise SettingsError(tr("Enter a custom NTP server address without a protocol or spaces."))
    if section == "datetime":
        # Like the web client, send the date and time only when they were edited.
        for field in ("date", "time"):
            if field not in changed:
                updated.pop(field, None)
    payload = {"channel_info": {channel: updated}} if section in CHANNEL_SECTIONS else updated
    if section == "motion":
        payload["page_type"] = "ChannelConfig"
    await client._post(f"/API/{SECTIONS[section]}/Set", data=payload, require_data=False)
    saved = await read_settings(client, section)
    selected = channel_settings(saved, limits, channel)[0] if section in CHANNEL_SECTIONS else saved
    for path, value in changed.items():
        observed = display_value(path, setting_value(selected, path), selected)
        if path == "time" and isinstance(observed, str):
            try:
                drift = (
                    datetime.strptime(observed, "%H:%M:%S") - datetime.strptime(value, "%H:%M:%S")
                ).total_seconds() % 86400
            except ValueError:
                pass
            else:
                if 0 <= drift <= 15:
                    continue
        if observed != value:
            raise SettingsError(tr("The recorder accepted the update, but the new value could not be verified ({path}).", path=path))
    return {"changed": True, "values": saved}


def validate_general(changes, limits):
    for field, value in changes.items():
        spec = limits.get(field)
        if field not in GENERAL_FIELDS or not isinstance(spec, dict):
            raise SettingsError(tr("The recorder does not support this setting ({field}).", field=field))
        if field == "device_name":
            minimum, maximum = spec.get("min_len"), spec.get("max_len")
            if (
                type(minimum) is not int
                or type(maximum) is not int
                or not minimum <= len(value) <= maximum
                or not value.strip()
                or not value.isprintable()
            ):
                raise SettingsError(tr("The name must contain {minimum} to {maximum} printable characters.", minimum=minimum, maximum=maximum))
        elif field == "menu_timeouts":
            allowed = spec.get("items")
            if not isinstance(allowed, list) or value not in allowed:
                raise SettingsError(tr("The menu timeout must be one of {allowed}.", allowed=allowed))
        elif field == "session_timeout":
            minimum, maximum = spec.get("min"), spec.get("max")
            if type(minimum) is not int or type(maximum) is not int or not minimum <= value <= maximum:
                raise SettingsError(tr("The session timeout must be between {minimum} and {maximum}.", minimum=minimum, maximum=maximum))
        elif spec.get("type") != "bool" or type(value) is not bool:
            raise SettingsError(tr("The live view timeout must be enabled or disabled."))


async def update_general(client, changes):
    limits = await read_settings(client, "general", limits=True)
    validate_general(changes, limits)
    current = await read_settings(client, "general")
    if not changes.keys() <= current.keys():
        raise SettingsError(tr("The recorder response is missing a setting to update."))
    updated = current | changes
    if current == updated:
        return {"changed": False, "values": current}
    await client._post(
        f"/API/{SECTIONS['general']}/Set", data=updated, require_data=False
    )
    saved = await read_settings(client, "general")
    if any(field not in saved or saved[field] != value for field, value in changes.items()):
        raise SettingsError(tr("The recorder accepted the update, but the settings it returned differ from the requested values."))
    return {"changed": True, "values": saved}
