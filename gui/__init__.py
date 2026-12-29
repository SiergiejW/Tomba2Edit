"""The application: its window, the level editor, its shared widgets and its theme.

The viewers of single file types are not here; each one is with its parser under formats/.

    main_window/   the window: menus, file tree, opening and saving projects
    level/         the Level Editor tab
    dialogs/       larger dialogs, such as importing a model or swapping a character
    widgets/       parts several views share: camera, collision lines, waveform, texture panel
    i18n/          translations of the interface
    theme.py       colours and styles
    gl_profile.py  the OpenGL version the 3D views ask for
    updater.py     checking for a new release
"""
