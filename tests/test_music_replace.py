"""Replacing a BGM track: the coder, the reader, the table and the staging."""

from pathlib import Path
import struct
import tempfile
import unittest
import wave

import numpy as np

from disc import cdsector
from formats.audio import audio_export, audio_import, xa
from formats.audio.music import bgm, music_edit
from formats.audio.voices.voice_edit import VoiceEditStore

RATE = 37800


def music(seconds, rate=RATE, speakers=2):
    """Something with a tune's spread of levels: three partials, a slow swell, a little noise."""
    t = np.arange(int(seconds * rate)) / rate
    swell = 0.4 + 0.6 * np.sin(2 * np.pi * 0.7 * t) ** 2
    left = (
        (
            np.sin(2 * np.pi * 220 * t)
            + 0.5 * np.sin(2 * np.pi * 660 * t)
            + 0.25 * np.sin(2 * np.pi * 2310 * t)
        )
        * swell
        * 9000
    )
    right = (np.sin(2 * np.pi * 330 * t) + 0.4 * np.sin(2 * np.pi * 1320 * t)) * swell * 9000
    noise = np.random.default_rng(1).normal(0, 60, (len(t), 2))
    out = (np.stack([left, right], axis=1) + noise).astype(np.int16)
    return out if speakers == 2 else out[:, :1]


def snr(a, b):
    a, b = a.astype(float), b.astype(float)
    return 10 * np.log10((a**2).sum() / max(1.0, ((a - b) ** 2).sum()))


def decoded(bodies, stereo):
    out, state = [], None
    for body in bodies:
        block, state = xa.decode_sector(body + bytes(20), state, stereo)
        out.extend(block)
    return np.array(out, np.int16).reshape(-1, 2 if stereo else 1)


def disc(folder, sectors=160):
    """A stand-in data track: `sectors` Form 2 audio sectors, eight channels interleaved."""
    path = Path(folder) / "track.bin"
    with path.open("wb") as f:
        for n in range(sectors):
            sector = bytearray(2352)
            sector[:12] = cdsector.SYNC
            sector[12:15] = bytes(cdsector.msf(n))
            sector[15] = 2
            sector[16:20] = sector[20:24] = bytes((1, n % 8, 0x64, 1))
            sector[24 : 24 + 128] = bytes(range(1, 129))  # something to overwrite
            f.write(cdsector.rebuild_form2(sector))
    return path


def table(lists):
    """A stand-in MAIN.EXE: padding, the (start, length) lists, something after."""
    body = b"".join(struct.pack("<HH", start, length) for listed in lists for start, length in listed)
    return bytes(64) + body + struct.pack("<HH", 0x200, 0) + bytes(60)


class CoderTests(unittest.TestCase):
    def test_stereo_comes_back_as_it_went_in(self):
        source = music(1.0)
        bodies = xa.encode_stream(source, 20)
        back = decoded(bodies, True)
        self.assertEqual(len(bodies[0]), 2304)
        self.assertGreater(snr(source[: len(back), 0], back[: len(source), 0]), 25)
        self.assertGreater(snr(source[: len(back), 1], back[: len(source), 1]), 25)
        # short of twenty sectors: the rest is silence
        self.assertEqual(int(np.abs(back[len(source) :]).max()), 0)

    def test_mono_keeps_time_order(self):
        source = music(1.0, speakers=1)
        back = decoded(xa.encode_stream(source[:, 0], 10), False)
        self.assertGreater(snr(source[:, 0], back[: len(source), 0]), 25)

    def test_close_to_the_exhaustive_coder(self):
        source = music(0.4, speakers=1)[: 4032 * 2, 0]
        slow, state = [], None
        for n in range(2):
            body, state = xa.encode_sector(source[n * 4032 : (n + 1) * 4032].tolist(), state)
            slow.append(body)
        best = snr(source, decoded(slow, False)[:, 0])
        mine = snr(source, decoded(xa.encode_stream(source, 2), False)[:, 0])
        self.assertGreater(mine, best - 2.5)

    def test_a_rewritten_sector_says_what_it_carries(self):
        original = bytearray(2352)
        original[16:20] = original[20:24] = bytes((1, 19, 0x64, 1))
        made = xa.with_audio(bytes(original), bytes((7,)) * 2304)
        self.assertEqual(made[16:24], bytes((1, 19, 0x64, 1)) * 2)  # whose it is stays as it was
        self.assertEqual(xa.coding(made[19]), (2, RATE, 4))
        self.assertEqual(made[24 : 24 + 2304], bytes((7,)) * 2304)
        self.assertEqual(
            struct.unpack_from("<I", made, cdsector.FORM2_EDC_AT)[0],
            cdsector.edc(made[16 : cdsector.FORM2_EDC_AT]),
        )


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def test_resample_keeps_pitch_and_drops_what_cannot_be_kept(self):
        t = np.arange(44100) / 44100
        tone = (np.sin(2 * np.pi * 1000 * t) * 20000).astype(np.int16)[:, None]
        down = audio_import.resample(tone, 44100, RATE)
        self.assertEqual(len(down), RATE)
        spectrum = np.abs(np.fft.rfft(down[2000:-2000, 0] * np.hanning(len(down) - 4000)))
        self.assertAlmostEqual(np.fft.rfftfreq(len(down) - 4000, 1 / RATE)[spectrum.argmax()], 1000, delta=2)
        self.assertGreater(int(np.abs(down[2000:-2000]).max()), 19000)
        high = (np.sin(2 * np.pi * 21000 * t) * 20000).astype(np.int16)[:, None]  # above 18900
        self.assertLess(int(np.abs(audio_import.resample(high, 44100, RATE)[2000:-2000]).max()), 200)

    def test_wav_of_any_width(self):
        source = music(0.25, 44100)
        for width in (2, 3):
            path = self.folder / f"w{width}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(width)
                w.setframerate(44100)
                raw = (
                    source.astype("<i2").tobytes()
                    if width == 2
                    else b"".join(
                        b"\0" + int(v).to_bytes(2, "little", signed=True) for v in source.reshape(-1)
                    )
                )
                w.writeframes(raw)
            frames, rate = audio_import.load(str(path))
            self.assertEqual((rate, frames.shape), (44100, source.shape))
            self.assertTrue(np.array_equal(frames, source))

    @unittest.skipUnless(audio_export.have_mp3(), "no MP3 encoder to make one with")
    def test_mp3(self):
        from PyQt6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        source = music(1.5, 44100)
        path = self.folder / "song.mp3"
        audio_export.save(str(path), xa.wav_bytes(source.reshape(-1).tolist(), 44100, 2))
        frames, rate = audio_import.load(str(path))
        self.assertEqual((rate, frames.shape[1]), (44100, 2))
        self.assertAlmostEqual(len(frames) / rate, 1.5, delta=0.15)
        self.assertGreater(int(np.abs(frames).max()), 8000)

    def test_not_audio_says_so(self):
        path = self.folder / "notes.wav"
        path.write_bytes(b"this is not a wave file at all")
        with self.assertRaises(audio_import.AudioImportError):
            audio_import.load(str(path))

    def test_trailing_silence_and_fade(self):
        source = np.concatenate([music(0.5), np.zeros((5000, 2), np.int16)])
        self.assertEqual(len(audio_import.trim_end(source)), len(music(0.5)))
        faded = audio_import.fade_out(music(0.5), 1000)
        self.assertEqual(int(np.abs(faded[-1]).max()), 0)
        self.assertTrue(np.array_equal(faded[:-1000], music(0.5)[:-1000]))


class TableTests(unittest.TestCase):
    LISTS = [[(0, 10), (10, 6), (16, 4)], [(0, 12), (12, 8)], [(0, 20)], [(0, 7), (7, 13)]]
    COUNTS = [20, 20, 20, 20]

    def test_found_exactly_and_after_a_track_was_shortened(self):
        exe = table(self.LISTS)
        offset, tracks = bgm.find_table(exe, self.COUNTS)
        self.assertEqual((offset, tracks), (64, self.LISTS))
        shorter = bgm.set_lengths(exe, {64 + 4: (10, 3), 64 + 12: (0, 5)})
        offset, tracks = bgm.find_table(shorter, self.COUNTS)
        self.assertEqual(offset, 64)
        self.assertEqual(tracks[0], [(0, 10), (10, 3), (16, 4)])
        self.assertEqual(tracks[1], [(0, 5), (12, 8)])
        # the slots are where they were: a shortened track keeps its room
        self.assertEqual(bgm.slots(tracks, self.COUNTS)[0], [(0, 10, 10), (10, 3, 6), (16, 4, 4)])
        self.assertEqual(bgm.slots(tracks, self.COUNTS)[1], [(0, 5, 12), (12, 8, 8)])

    def test_a_table_that_moved_is_refused(self):
        with self.assertRaises(bgm.TableError):
            bgm.set_lengths(table(self.LISTS), {64 + 4: (11, 3)})


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.image = disc(self.temp.name)
        # channel 2 of eight has sectors 2, 10, 18 ... - twenty of them; one track from its fourth
        self.exe = table([[(0, 20)], [(0, 20)], [(0, 4), (4, 16)]] + [[(0, 8), (8, 12)]] * 5)
        with open(self.image, "rb") as f:
            self.piece = [p for p in bgm.pieces(f, 0, 160, self.exe) if p["channel"] == 2][1]
        self.store = VoiceEditStore()

    def test_the_slot_is_what_the_table_says(self):
        self.assertEqual(self.piece["room"], list(range(34, 160, 8)))
        self.assertEqual((self.piece["start"], self.piece["entry"]), (4, 64 + 4 * 3))
        self.assertAlmostEqual(music_edit.seconds(self.piece), 15 * 8 / 150)

    def stage(self, seconds):
        ready, cut = music_edit.fit(music_edit.conform(music(seconds, 44100), 44100), self.piece)
        return ready, cut, music_edit.stage(self.store, str(self.image), 0, self.piece, ready)

    def test_shorter_music_gets_its_own_length(self):
        ready, cut, span = self.stage(0.3)
        self.assertFalse(cut)
        self.assertEqual(span, 6)  # 0.3 s is 5.6 sectors
        self.assertEqual(music_edit.staged_length(self.store, self.piece), 7)
        self.assertEqual(sorted(self.store.sectors), self.piece["room"])  # the whole slot is rewritten
        patched = music_edit.patch_exe(self.exe, self.store)
        self.assertEqual(bgm.find_table(patched, [20] * 8)[1][2], [(0, 4), (4, 7)])
        with open(self.image, "rb") as f:
            samples, rate, speakers = xa.decode_channel(
                f, 0, self.piece["room"][:7], overrides=self.store.sectors
            )
        back = np.array(samples, np.int16).reshape(-1, 2)
        self.assertEqual((rate, speakers), (RATE, 2))
        self.assertGreater(snr(ready[:, 0], back[: len(ready), 0]), 25)

    def test_too_long_is_cut_with_a_fade(self):
        ready, cut, span = self.stage(3.0)
        self.assertTrue(cut)
        self.assertEqual(span, 15)
        self.assertEqual(int(np.abs(ready[-1]).max()), 0)

    def test_written_to_a_disc_it_reopens_as_the_same_slots(self):
        self.stage(0.5)
        with open(self.image, "r+b") as f:
            for lba, sector in self.store.sectors.items():
                f.seek(lba * 2352)
                f.write(sector)
        with open(self.image, "rb") as f:
            again = [
                p
                for p in bgm.pieces(f, 0, 160, music_edit.patch_exe(self.exe, self.store))
                if p["channel"] == 2
            ][1]
        self.assertEqual(again["room"], self.piece["room"])
        self.assertEqual(len(again["indices"]), music_edit.staged_length(self.store, self.piece))

    def test_taken_back_out(self):
        self.stage(0.3)
        music_edit.unstage(self.store, 0, self.piece)
        self.assertEqual((self.store.sectors, music_edit.count(self.store)), ({}, 0))
        self.assertEqual(music_edit.patch_exe(self.exe, self.store), self.exe)

    def test_lengths_travel_with_the_sectors(self):
        self.stage(0.3)
        index, blob = Path(self.temp.name) / "edits.json", Path(self.temp.name) / "edits.bin"
        self.store.to_files(str(index), str(blob))
        fresh = VoiceEditStore()
        self.assertEqual(fresh.from_files(str(index), str(blob), image=str(self.image)), (16, None))
        self.assertEqual(music_edit.staged_length(fresh, self.piece), 7)
        self.assertEqual(music_edit.patch_exe(self.exe, fresh), music_edit.patch_exe(self.exe, self.store))


if __name__ == "__main__":
    unittest.main()
