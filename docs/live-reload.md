# Live Reload

Live Reload puts your changes into a game that is already running in DuckStation. Tomba stays where he is.

1. Start a test with **Test run** and leave *Quick start* on.
2. Change something in the project.
3. Press **Live Reload**.

| Change | When you see it |
| --- | --- |
| Level geometry, collision, dialogue, event scripts, object settings | At once |
| Position of an object that has not moved since the level was loaded | At once |
| Added and removed objects, textures, music | After you enter the level again |
| Another level | When you go there |

The editor waits for a safe moment. If Tomba is talking to someone or the level is loading, it asks you to try
again later. If a change does not fit in the running game, it says so and leaves the game as it was. `F5`
starts a new test with everything in it.

## Systems

- **Windows**: works.
- **Linux**: needs the DuckStation AppImage, not in portable mode. The part that changes the memory of another
  program is tested on Linux, but the whole feature has not been tried there with DuckStation yet.
- **macOS**: not available. macOS does not let a program change the memory of another one without a permission
  that only signed programs can get. *Test run* and `F5` work.

## How it works

The test runs with the whole disc image loaded into DuckStation's memory. The editor writes the changed sectors
into that copy, so that the game reads them the next time it loads the level. It then pauses the game through
DuckStation's debugger, compares the memory with the version it knows, writes the differences and lets the game
go on. Your disc image and your DuckStation settings are not changed.
