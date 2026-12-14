"""Measured loader layouts for temporary level tests. Offsets are file-relative."""
from typing import NamedTuple


class Layout(NamedTuple):
    serial: str
    pointers: int
    current: int
    overlay: int
    title: int
    story: int
    title_hash: str
    game_hash: str


LAYOUTS = {
    'jp-retail': Layout(
        'SLPS-02350', 0x800A6BF4, 0x800C1758, 0x801079F0, 0x1ec, 0x2604,
        'ee4c238a7bbbbebb5985e07adfe4f58040ddc824fd96296b2a3ae9ea205647f3',
        '6c368ee85a5d89cf8b7932f2f7c16f4c224674593ae4854bf7c560d894b86295'),
    'us-demo': Layout(
        'SCUS-94464', 0x800AC654, 0x800C6A40, 0x8010D0C8, 0x1d0, 0xdcc,
        'a5d8d38342c1d80d0e7119711ecc9366a9417129edae8e15f459c21e7bb44bfc',
        '7801442c5bbee9a295ad0ad1b8867458895968a977d2887c879c02944e6afed7'),
    'jp-demo': Layout(
        'PAPX-90096', 0x8009EDA8, 0x800B9938, 0x800FF880, 0x138, 0xdd8,
        '185807e4ec8c27be2e99fa0ec9f3c1a925f4ee5154700b39658b3e50ef02f3e6',
        '4c4939cb7df3a17468a0994c746127431036b26ebbd0f883afea22ee1b14fe47'),
    'it-retail': Layout(
        'SCES-02686', 0x800A62B0, 0x800C0680, 0x80107448, 0x57c, 0x272c,
        'f4b9995b2308495bde6128a3aeaa440c314ccc79170ff0af4a6bbce0adad7096',
        '60aee772928a8f1e016b5f49499d0066ddbe3b325566812cc3a9935100999afc'),
    'es-retail': Layout(
        'SCES-02687', 0x800A5FC0, 0x800C0390, 0x80107158, 0x57c, 0x272c,
        '0658f4f49fedf1c2e5e63c5348c90956b6086883e934986035e4950308c8f566',
        '985f31061b322f09e0071259e58cb2b3ed4191ff3788ea48cc4c7812e4ffeaca'),
    'de-retail': Layout(
        'SCES-02685', 0x800A5D94, 0x800C0160, 0x80106F28, 0x57c, 0x272c,
        'aafc6c69a1bbcd81dae10db62af6d5b9d61de5590573d3d9d93345e3e5cdee6f',
        '2ef74ceccf2792fea0c76423e50a650fb02f1b148c5d39de140fe4c5d2baad3f'),
    'fr-retail': Layout(
        'SCES-02684', 0x800A6084, 0x800C0450, 0x80107218, 0x57c, 0x272c,
        '26058984b95f2ac5e5fb48b6a2dbcfac02b2fb5a9b822c97bd0b923a21238233',
        'df0ea46634bca05e5fa84b0b60f57b2eacc9eec9d936e4767cdc91bc2fb5fa0f'),
}
