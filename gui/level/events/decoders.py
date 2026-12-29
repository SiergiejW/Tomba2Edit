"""Threads that prepare animations, voices, music and lists for the event editor."""

from copy import deepcopy
from threading import Thread

from PyQt6.QtCore import QObject, pyqtSignal

from game.events import event_script as script
from gui.i18n import tr as _tr


class VoiceDecode(QObject):
    decoded = pyqtSignal(object)

    def __init__(self, image, overlay, masters, master, entry, parent):
        super().__init__(parent)
        self.args = (image, overlay, masters, master, entry)
        self.worker = None

    def start(self):
        self.worker = Thread(target=self.run, daemon=True)
        self.worker.start()

    def isRunning(self):
        return bool(self.worker and self.worker.is_alive())

    def emit_result(self, result):
        try:
            self.decoded.emit(result)
        except RuntimeError:
            pass  # The editor may have closed while decoding.

    def run(self):
        try:
            from formats.audio.voices.voice_link import VoiceLink

            link = VoiceLink()
            image, overlay, masters, master, entry = self.args
            error = link.set_image(image)
            if error:
                raise ValueError(error)
            link.set_overlay(overlay)
            link.set_masters(masters)
            self.emit_result(link.clip_for(entry, master))
        except Exception as exc:
            self.emit_result((None, 0, str(exc)))


class AnimationDecode(VoiceDecode):
    def __init__(self, scene, instance, command, parent, animations=None):
        QObject.__init__(self, parent)
        self.args = (scene, instance, deepcopy(command), 120, animations)
        self.worker = None

    def run(self):
        try:
            from game.events.event_preview import animation_frames

            self.emit_result(animation_frames(*self.args))
        except Exception as exc:
            self.emit_result(([], str(exc), None))


class MusicDecode(VoiceDecode):
    def __init__(self, snd, overlay_name, overlay, cue, parent):
        QObject.__init__(self, parent)
        self.args = (snd, overlay_name, overlay, cue)
        self.worker = None

    def run(self):
        try:
            from game.events.event_preview import music_cue

            self.emit_result(music_cue(*self.args))
        except Exception as exc:
            self.emit_result((None, str(exc)))


class ResidentVoiceDecode(VoiceDecode):
    def __init__(self, exe, image, voice_id, parent):
        QObject.__init__(self, parent)
        self.args = (exe, image, voice_id)
        self.worker = None

    def run(self):
        try:
            from game.events.event_preview import resident_voice_samples

            self.emit_result(resident_voice_samples(*self.args))
        except Exception as exc:
            self.emit_result((None, 0, str(exc)))


class BlockDecode(VoiceDecode):
    def __init__(self, scene, instance, command, animations, conversation, parent):
        QObject.__init__(self, parent)
        self.args = (scene, instance, deepcopy(command), animations, conversation)
        self.worker = None

    def run(self):
        try:
            from game.native_code.block_preview import simulate

            self.emit_result((simulate(*self.args), None))
        except Exception as exc:
            self.emit_result((None, str(exc)))


class TombaDecode(VoiceDecode):
    def __init__(self, scene, animation, parent):
        QObject.__init__(self, parent)
        self.args = (scene, animation)
        self.worker = None

    def run(self):
        try:
            from game.events.event_preview import tomba_frames

            self.emit_result(tomba_frames(*self.args))
        except Exception as exc:
            self.emit_result(str(exc))


class FramesDecode(VoiceDecode):
    """Frames for the viewport: the entity's animation N or Zippo's."""

    def __init__(self, scene, instance, animation, who, animations, parent, previous=None, blend=0):
        QObject.__init__(self, parent)
        self.args = (scene, instance, animation, who, animations, previous, blend)
        self.worker = None

    def run(self):
        scene, instance, animation, who, animations, previous, blend = self.args
        try:
            from game.events import event_preview

            if who == 'zippo':
                frames, loop, origin, yaw = event_preview.zippo_frames(
                    scene, animation, previous=previous, blend=blend
                )
            else:
                command = script.Command(0, __import__('struct').pack('<Hhhh', 30, 0, animation, 0))
                frames, _note, loop = event_preview.animation_frames(
                    scene, instance, command, animations=animations, previous=previous, blend=blend
                )
                origin = yaw = None
            self.emit_result((frames, loop, '', origin, yaw))
        except Exception as exc:
            self.emit_result(([], None, str(exc), None, None))


class CatalogueDecode(VoiceDecode):
    """The animations an actor's table holds: [(id, ticks, loops)]."""

    def __init__(self, scene, instance, animations, who, parent):
        QObject.__init__(self, parent)
        self.args = (scene, instance, animations, who)
        self.worker = None

    def run(self):
        scene, instance, animations, who = self.args
        try:
            from game.events.event_preview import animation_catalogue

            self.emit_result((who, animation_catalogue(scene, instance, animations, who), ''))
        except Exception as exc:
            self.emit_result((who, [], str(exc)))


class ProgressDecode(VoiceDecode):
    """Which rows of the area set which area-progress byte."""

    def __init__(self, scene, exe, overlay, parent):
        QObject.__init__(self, parent)
        self.args = (scene, exe, overlay)
        self.worker = None

    def run(self):
        try:
            self.emit_result((script.progress_writers(*self.args), ''))
        except Exception as exc:
            self.emit_result(({}, str(exc)))


class ConditionsDecode(VoiceDecode):
    """The tests on the way to every page of a handler, worked out together."""

    def __init__(self, exe, overlay, handler, callers, parent):
        QObject.__init__(self, parent)
        self.args = (exe, overlay, handler, callers)
        self.worker = None

    def run(self):
        exe, overlay, handler, callers = self.args
        out = {}
        try:
            flow = script.Flow(exe, overlay, handler)
            memo = {}
            for caller in callers:
                try:
                    out[caller] = script.page_conditions(exe, overlay, handler, caller, flow=flow, memo=memo)
                except (ValueError, IndexError, KeyError) as exc:
                    out[caller] = [_tr('Not read: {0}').format(exc)]
        except Exception:
            pass
        self.emit_result(out)


class CameraDecode(VoiceDecode):
    def __init__(self, scene, nodes, row, tomba, parent):
        QObject.__init__(self, parent)
        self.args = (scene, deepcopy(nodes), row, tomba)
        self.worker = None

    def run(self):
        try:
            from game.events.event_preview import camera_path

            self.emit_result(camera_path(*self.args))
        except Exception as exc:
            self.emit_result(([], str(exc)))
