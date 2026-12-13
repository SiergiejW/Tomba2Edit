"""Guarded native weather controls, US retail A04 and A0B."""
import struct
from game import area_settings

BASE=0x80108F9C
SNOW_CALL=0x8013B3D4
FOG_CALLS={**dict.fromkeys((0x8013B580,0x8013B67C,0x8013B740,0x8013B770),0x80027768),
           0x8013B2C4:0x800328EC,0x8013B378:0x800328EC}


def _call(data,address,target,enabled=None):
    offset=address-BASE
    expected=0x0C000000|((target>>2)&0x3FFFFFF)
    if offset<0 or offset+4>len(data):raise ValueError('Missing native weather code.')
    word=struct.unpack_from('<I',data,offset)[0]
    if word not in (0,expected):raise ValueError('Unrecognized native weather call.')
    if enabled is None:return bool(word)
    struct.pack_into('<I',data,offset,expected if enabled else 0)


def settings(data,area):
    if area==4:
        active=area_settings.weather_enabled(data,8)
        if active is None:raise ValueError('Unrecognized Kujara weather controller.')
        snow=_call(data,SNOW_CALL,0x8013AD90)
        fog=any([_call(data,at,target) for at,target in FOG_CALLS.items()])
        return dict(snow=active and snow,fog=active and fog)
    if area==11:
        active=area_settings.weather_enabled(data,15)
        if active is None:raise ValueError('Unrecognized Ice Pig weather controller.')
        count_word,speed_word=struct.unpack_from('<I',data,0x80111210-BASE)[0],struct.unpack_from('<I',data,0x801128F4-BASE)[0]
        if count_word>>16!=0x2406 or speed_word>>16!=0x2442:
            raise ValueError('Unrecognized Ice Pig snow controls.')
        return dict(snow=active,fog=False,count=(count_word&0xffff)+1,speed=speed_word&0xffff)
    return dict(snow=False,fog=False)


def edit(data,area,*,snow,fog=False,count=None,speed=None):
    settings(data,area)
    result=bytearray(data)
    if area==4:
        result=bytearray(area_settings.set_weather(result,8,bool(snow or fog)))
        _call(result,SNOW_CALL,0x8013AD90,snow)
        for at,target in FOG_CALLS.items():_call(result,at,target,fog)
    elif area==11:
        result=bytearray(area_settings.set_weather(result,15,snow))
        for address,value,maximum in ((0x80111210,None if count is None else count-1,1023),
                                      (0x801128F4,speed,127)):
            if value is not None:
                if not 0<=value<=maximum:raise ValueError('Native snow value outside supported range.')
                struct.pack_into('<H',result,address-BASE,value)
    return bytes(result)
