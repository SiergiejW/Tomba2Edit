"""Which event commands belong to which tab and preview."""

PATH_TAB_OPS = frozenset((5, 17, 21, 22, 23, 24, 31, 35, 36, 37, 49))
ANIMATION_OPS = frozenset((1, 30, 57, 58))  # an animation on the entity
TOMBA_OPS = frozenset((55, 57, 58))  # an animation on Tomba
CAMERA_OPS = frozenset((21, 22, 23, 24, 25))
TOMBA_PLACE_OPS = frozenset((49, 54, 56))  # where Tomba stands / faces
MODEL_TAB_OPS = frozenset((28, 29, 30, 55, 57, 58))
TEXT_TAB_OPS = frozenset((0, 1, 11, 40, 46, 47))
