"""Guarded native weather controls. Addresses are US retail's."""

import struct
from game.builds import game_build
from game.levels import area_settings
from game.visuals import depth_cue

BASE = 0x80108F9C
SNOW_CALL, SNOW_DRAW = 0x8013B3D4, 0x8013AD90
SHEET_CALLS, DRAW_SHEET = (0x8013B580, 0x8013B67C, 0x8013B740, 0x8013B770), 0x80027768
CLOUD_SETUPS, SET_UP_CLOUD = (0x8013B2C4, 0x8013B378), 0x800328EC
ICE_COUNT, ICE_SPEED = 0x80111210, 0x801128F4
_BUILD = game_build.Addresses(
    globals(),
    main=('BASE', 'DRAW_SHEET', 'SET_UP_CLOUD'),
    overlay={
        **dict.fromkeys(('SNOW_CALL', 'SNOW_DRAW', 'SHEET_CALLS', 'CLOUD_SETUPS'), 'A04'),
        'ICE_COUNT': 'A0B',
        'ICE_SPEED': 'A0B',
    },
)


def _cloud_calls():
    return [(at, DRAW_SHEET) for at in SHEET_CALLS] + [(at, SET_UP_CLOUD) for at in CLOUD_SETUPS]


def _call(data, address, target, enabled=None):
    offset = address - BASE
    expected = 0x0C000000 | ((target >> 2) & 0x3FFFFFF)
    if offset < 0 or offset + 4 > len(data):
        raise ValueError('Missing native weather code.')
    word = struct.unpack_from('<I', data, offset)[0]
    if word not in (0, expected):
        raise ValueError('Unrecognized native weather call.')
    if enabled is None:
        return bool(word)
    struct.pack_into('<I', data, offset, expected if enabled else 0)


def settings(data, area, stopped=False):
    if stopped and area in depth_cue.BLACK:
        return dict(snow=False, fog=depth_cue.enabled(data, area, True), clouds=False)
    if area == 4:
        active = area_settings.weather_enabled(data, 8)
        if active is None:
            raise ValueError('Unrecognized Kujara weather controller.')
        snow = _call(data, SNOW_CALL, SNOW_DRAW)
        clouds = any([_call(data, at, target) for at, target in _cloud_calls()])
        return dict(snow=active and snow, fog=depth_cue.enabled(data, area), clouds=active and clouds)
    if depth_cue.sites(area):
        return dict(snow=False, fog=depth_cue.enabled(data, area), clouds=False)
    if area == 11:
        active = area_settings.weather_enabled(data, 15)
        if active is None:
            raise ValueError('Unrecognized Ice Pig weather controller.')
        if not ICE_COUNT or not ICE_SPEED:
            raise ValueError('Missing native weather code.')
        count_word, speed_word = (
            struct.unpack_from('<I', data, ICE_COUNT - BASE)[0],
            struct.unpack_from('<I', data, ICE_SPEED - BASE)[0],
        )
        if count_word >> 16 != 0x2406 or speed_word >> 16 != 0x2442:
            raise ValueError('Unrecognized Ice Pig snow controls.')
        return dict(snow=active, fog=False, count=(count_word & 0xFFFF) + 1, speed=speed_word & 0xFFFF)
    return dict(snow=False, fog=False)


def edit(data, area, *, snow, fog=False, clouds=None, count=None, speed=None, stopped=False):
    current = settings(data, area, stopped)
    if stopped and area in depth_cue.BLACK:
        return depth_cue.edit(data, area, fog, True)
    result = bytearray(data)
    if area == 4:
        if clouds is None:
            clouds = current['clouds']
        result = bytearray(area_settings.set_weather(result, 8, bool(snow or clouds)))
        _call(result, SNOW_CALL, SNOW_DRAW, snow)
        for at, target in _cloud_calls():
            _call(result, at, target, clouds)
        result = depth_cue.edit(result, area, fog)
    elif depth_cue.sites(area):
        result = depth_cue.edit(result, area, fog)
    elif area == 11:
        result = bytearray(area_settings.set_weather(result, 15, snow))
        for address, value, maximum in (
            (ICE_COUNT, None if count is None else count - 1, 1023),
            (ICE_SPEED, speed, 127),
        ):
            if value is not None:
                if not 0 <= value <= maximum:
                    raise ValueError('Native snow value outside supported range.')
                struct.pack_into('<H', result, address - BASE, value)
    return bytes(result)
