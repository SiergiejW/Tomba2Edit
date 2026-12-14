# Distance haze and precipitation

Distance haze is separate from the Kujara weather actor's textured blowing-snow
sheets. The weather menu exposes **Distance haze**, **Blowing snow clouds** and
**Snow** independently. The former “Fog” checkbox controlled only the sheets.

## Verified US retail code

The checked-in Ghidra export `decomp/MAIN.EXE_US_DECOMP.c` contains these drawers:

| Area | Drawers | Colour cue |
| --- | --- | --- |
| Kujara Ranch, A04 | `8013F418`, `8013F6E4` | `IR0 = clamp(4*OTZ - 512, 0, 4096)`, far RGB `(128,128,128)` |
| Kujara Summit, A05 | `8013AC90`, `8013AF0C` | Same, with offset 64 |
| Stopped A05 | `8013544C`, `8013590C` | Black; `IR0 = 2*ApproximateVectorLength3D(vertex - Tomba)` |
| Stopped A06 | `8013C0D8`, `8013C5B4` | Same black cue |
| Stopped A07 | `8012CDF4`, `8012D2B4` | Same black cue |
| Stopped A08 | `80129BAC`, `8012A06C` | Same black cue |

The white drawer's far-colour setup is in A04 `801185F8` / `8013DAFC`
and A05 `8013606C` / `801362CC`. Native face flag 4 bypasses white cueing.
Purified Kujara uses an uncued drawer. Other builds and unverified layouts
are not patched by these controls.

`game/depth_cue.py` validates the IR0 loads and the following DPCS/DPCT command.
Disabling haze changes only those loads to `mtc2 zero,IR0`, retaining the RGB
FIFO and packet construction. Re-enabling restores their original instructions.
The black and white variants have independent sites. Disabling haze does not
remove the precipitation actor or its cloud-sheet drawing calls.

## Editor preview

Mesh and billboard shaders apply colour cueing before sampling textures, keeping
cutout alpha and the PSX semi-transparency classes. This changes lighting/colour
with distance, rather than drawing a translucent grey rectangle over the view.
The existing MDAT/SMST colour scale is preserved (packed nibble divided by 9);
far RGB 128 therefore maps to `8/9` for meshes and neutral `1` for billboards.

The free camera uses per-vertex camera depth for white haze, whereas the native
drawer uses one average depth for each triangle or quad. For stopped-time black
haze it substitutes the camera eye for Tomba as the proximity reference. Native
zone-dependent actor switches are not simulated for the freely viewed whole map.
These are editor-camera approximations; the BIN edits affect the original game
drawers and retain their original reference points and zone conditions.

Haze does not affect editor annotations, gizmos or the standalone model viewer.
Interior geometry retains its colours, including when shown together with the
outdoor area. View → Show's weather switch also hides haze in the preview.

Validation: native byte round-trips and guarded rejection tests in
`tests/test_native_weather.py`; real offscreen OpenGL pixel comparisons against
GTE DPCS and tests for black fade, alpha cutouts, toggle, face exemptions and
interiors in `tests/test_depth_cue_gl.py`.
