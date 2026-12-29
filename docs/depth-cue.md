# Distance haze and precipitation

Distance haze is separate from the Kujara weather actor's textured blowing-snow
sheets. The weather menu exposes **Distance haze**, **Blowing snow clouds** and
**Snow** independently. The former “Fog” checkbox controlled only the sheets.

## Verified US retail code

The checked-in Ghidra export `decomp/MAIN.EXE_US_DECOMP.c` contains these drawers:

| Area | Drawers | Colour cue |
| --- | --- | --- |
| Cursed mine, A01 | `f_RenderPipeAreaEnvironment` | Red (80,0,0), camera Z divided by 4 for IR0 |
| Trolley, A03 | `f_DrawVisibleTrolleyMeshCells` | Distant quads fade to black starting at 7500 |
| Harvest, A0K | `80114F1C`, `8011562C`, `801160A4` | Directional darkness around Tomba |
| Kujara Ranch, A04 | `8013F418`, `8013F6E4` | `IR0 = clamp(4*OTZ - 512, 0, 4096)`, far RGB `(128,128,128)` |
| Kujara Summit, A05 | `8013AC90`, `8013AF0C` | Same, with offset 64 |
| Stopped A01 | `801316A8`, IR0 at `80131ACC` and `801320BC` | Black, `IR0 = 2*ApproximateVectorLength3D(vertex - Tomba)` |
| Stopped A05 | `8013544C`, `8013590C` | Same black cue |
| Stopped A06 | `8013C0D8`, `8013C5B4` | Same black cue |
| Stopped A07 | `8012CDF4`, `8012D2B4` | Same black cue |
| Stopped A08 | `80129BAC`, `8012A06C` | Same black cue |

The white drawer's far-colour setup is in A04 `801185F8` / `8013DAFC`
and A05 `8013606C` / `801362CC`. Native face flag 4 bypasses white cueing.
Purified Kujara uses an uncued drawer. Other builds and unverified layouts
are not patched by these controls.

`game/visuals/depth_cue.py` validates the IR0 loads and the following DPCS/DPCT command.
Disabling haze changes those loads to `mtc2 zero,IR0`, retaining the RGB
FIFO and packet construction. Re-enabling restores their original instructions.
The black and white variants have independent sites. Disabling haze does not
remove the precipitation actor or its cloud-sheet drawing calls.

## Kujara texture palettes

The vertex cue alone leaves texture contrast intact. A04 `80117F68` and
A05 `801351DC` also enqueue depth-sorted VRAM copies to two CLUT strips.
The switch disables the corresponding call at `801187FC` or `801362A4`
after checking the call, delay slot and tint table. The original palette
generation stays intact. The shader reproduces the 16 banks from the
original 5-bit colours with weights 0, 2, …, 28, 31 over 32.

* Ranch moves toward RGB5 (18,17,23). STP entries move toward black.
* Summit moves toward RGB5 (25,25,25). STP entries keep their colour.

Zero entries remain transparent. The editor uses fragment depth to select
the bank, while hardware uses the primitive's ordering-table position.
Only exterior faces referencing the destination strips receive this effect.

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
Harvest uses camera heading in place of Tomba's facing. The preview omits
random mine flicker and trolley subdivision effects. Stopped A00, A02 and
A04 have no verified independent black distance drawer in these overlays.
These are editor-camera approximations. The BIN edits affect the original game
drawers and retain their original reference points and zone conditions.

The preview uses a 9× visibility range by default. Level settings → Haze range
in preview controls it for the current editor session. Set it to 1 for the
game's distances. The multiplier also scales CLUT transitions and billboard
darkening. The trolley's separate close-up fade stays within its authored
3500-unit limit so increasing visibility never darkens nearby track.

The US clear colour is read from MAIN.EXE at 0x800A5500, indexed by area and
purification. On cursed Ranch, the main outdoor section clears to (144,136,184).
The gradient belongs to location 44 and above. The free camera approximates
the current section with the nearest outdoor spawn. Stopped time suppresses
the tilemap as in f_DrawCurrentAreaTilemapLayer.

Haze does not affect editor annotations, gizmos or the standalone model viewer.
Interior geometry retains its colours, including when shown together with the
outdoor area. View → Show's weather switch also hides haze in the preview.

Validation: native byte round-trips and guarded rejection tests in
`tests/test_native_weather.py`; real offscreen OpenGL pixel comparisons against
GTE DPCS and tests for black fade, alpha cutouts, toggle, face exemptions and
interiors in `tests/test_depth_cue_gl.py`.
