# Live Reload

Live Reload puts your changes into a game that is already running in DuckStation. Tomba stays where he is.

1. Start a test with **Test run** and leave *Quick start* on.
2. Change something in the project.
3. Press **Live Reload**.

| Change | When you see it |
| --- | --- |
| Geometry and collision in the current room | On the next frame |
| Dialogue and event scripts | The next time the game reads the line or runs the command |
| Enemy behaviour | The next time the enemy uses the changed setting |
| Position of an object that has not moved since the level was loaded | At once |
| Added and removed objects, textures, music | After you enter the level again |
| Another level | When you go there |

If the editor asks you to finish a conversation or wait for the level to load, press **Live Reload** again
when the game is ready. If a change does not fit, the editor leaves the running game alone. Only use
`F5` when you want to start a fresh test. A test launched without **Quick start** cannot be linked mid-game.

The editor checks Tomba's exact position and the game's progress data before it resumes play.
Normal physics still apply when play resumes. If you remove the floor under Tomba, he can fall.

## Systems

- **Windows**: works.
- **Linux**: needs the DuckStation AppImage, not in portable mode. The part that changes the memory of another
  program is tested on Linux, but the whole feature has not been tried there with DuckStation yet.
- **macOS**: not available. macOS does not let a program change the memory of another one without a permission
  that only signed programs can get. *Test run* and `F5` work.

## How it works

DuckStation loads a copy of the test disc into memory. The editor pauses the game between frames, checks
the loaded resources and updates both the active level and that copy of the disc. It reads back the changes
and checks that Tomba's coordinates and progress still match the values from the start of the frame.
Your original disc image and regular DuckStation settings stay unchanged.
