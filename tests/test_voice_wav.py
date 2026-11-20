"""Tests of gazewake/voice_wav.py: the reader for plain WAV files of the optional sound-estimate add-on.
Run:  python -I -B -X utf8 tests/test_voice_wav.py          (and the same with `py -3.11` and `py -3.14`: the reader must give the same answers on both)

Everything is made up: no recording, no sound that ever existed, no person. Files are built byte by byte in tests/wav_builder.py (which imports nothing from gazewake) and every
expected value is worked out from what the builder wrote, never from the reader. The numbers of the limits are written here as literals (7999, 8000, 192000, 8, 9, 19800 s, 64 chunks):
if the module's constants change, these tests fail on purpose. Hours-long files are never built: a VirtualHandle makes up zeros on demand and the reader only needs its header.
The central checks also run against scratch copies of the module with one deliberate fault each (the real file is never changed) and every copy must be caught.
"""
import ast
import importlib.util
import io
import os
import re
import sys
import tempfile
import traceback
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402
import wav_builder as wb  # noqa: E402
from gazewake import voice_wav as vw  # noqa: E402

SOURCE = ROOT / "gazewake" / "voice_wav.py"
OWN_FILES = ("gazewake/voice_wav.py", "gazewake/voice_engine.py", "tests/wav_builder.py", "tests/test_voice_wav.py", "tests/test_voice_engine.py")
LIMIT_FRAMES_8K = 19800 * 8000                         # 5.5 hours at 8000 Hz, as a literal number of frames

# words that must not appear in any text of the add-on (whole words, any letter case); known-good neighbours such as "client" and "loudspeaker" must not trip it
from voice_oracle import BANNED  # noqa: E402  (the ONE denylist of the add-on: tests/voice_oracle.py, which tests/test_voice.py proves word by word)


def read_all(handle, info=None, block_frames=None):
    """(info, the decoded samples as one list) of a file, through the public functions."""
    info = info or vw.read_header(handle)
    out = []
    for block in vw.iter_blocks(handle, info, block_frames):
        out.extend(block)
    return info, out


def refusal(test, source, **kw):
    """The WavError raised when `source` (bytes or a handle) is read: header and, if the header passes, all the sound."""
    handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    with test.assertRaises(vw.WavError) as cm:
        read_all(handle)
    return cm.exception


def is_plain(text: str) -> bool:
    return not any(bad in text for bad in ("\\", "/", ".wav", "Traceback", "Error", "Exception", "canary", "0x", "None"))


def expected_mix(channel_lists, kind, bits):
    """The exact mixed samples: the quantised values of every channel added up with whole-number arithmetic and divided once (a correctly rounded float, like the reader's)."""
    cols = [wb.quantize(ch, kind, bits) for ch in channel_lists]
    return [float(sum((Fraction(v) for v in frame), Fraction(0)) / len(cols)) for frame in zip(*cols)]


# ---------------------------------------------------------------------------------------------- central checks (also run against faulty copies)
def core_checks(m) -> set:
    """The names of the central checks that FAIL for the module `m` (an empty set for a correct reader). Each check is small and tests one rule."""
    failed = set()

    def run(name, fn):
        try:
            if fn() is False:
                failed.add(name)
        except AssertionError:
            failed.add(name)
        except Exception:                                  # noqa: BLE001 - a faulty copy may break in any way
            failed.add(name)

    def decode(blob):
        h = io.BytesIO(blob)
        info = m.read_header(h)
        return info, [v for b in m.iter_blocks(h, info) for v in b]

    def code_of(blob_or_handle):
        h = io.BytesIO(blob_or_handle) if isinstance(blob_or_handle, bytes) else blob_or_handle
        try:
            m.read_header(h)
        except m.WavError as e:
            return e.code
        return None

    ramp = wb.ramp()

    def odd_padding():
        blob = wb.build_wav(ramp, bits=16, before_fmt=[(b"JUNK", b"abc")], between=[(b"LIST", b"INFOx")], after_data=[(b"LIST", b"zz")])
        assert decode(blob)[1] == ramp

    def eight_bit():
        assert decode(wb.build_wav(ramp, bits=8))[1] == ramp

    def twenty_four_bit():
        assert decode(wb.build_wav(ramp, bits=24))[1] == ramp

    def extensible_pcm_and_float():
        assert decode(wb.build_wav(ramp, bits=16, extensible=True))[1] == ramp
        assert decode(wb.build_wav(ramp, kind="float", bits=32, extensible=True))[1] == ramp
        assert decode(wb.build_wav(ramp, kind="float", bits=64))[1] == ramp

    def rate_limits():
        assert code_of(wb.build_wav([0.0] * 4, rate=7999)) == "rate"
        assert code_of(wb.build_wav([0.0] * 4, rate=3)) == "rate"
        assert code_of(wb.build_wav([0.0] * 4, rate=8000)) is None
        assert code_of(wb.build_wav([0.0] * 4, rate=192001)) == "rate"
        assert code_of(wb.build_wav([0.0] * 4, rate=192000)) is None

    def channel_limits():
        assert code_of(wb.build_wav([0.0] * 9 * 4, channels=9)) == "channels"
        assert code_of(wb.build_wav([0.0] * 8 * 4, channels=8)) is None

    def duration_limit():
        assert code_of(wb.virtual_wav(LIMIT_FRAMES_8K, rate=8000)) is None
        assert code_of(wb.virtual_wav(LIMIT_FRAMES_8K + 1, rate=8000)) == "too_long"

    def streamed_size():
        blob = wb.build_wav(ramp, bits=16, data_size=0, riff_size=36)
        info, vals = decode(blob)
        assert vals == ramp and info.notes

    def rf64():
        assert code_of(wb.rf64_bytes()) == "rf64"

    def averaging():
        blob = wb.build_wav(wb.interleave(ramp, [0.0] * 256), bits=16, channels=2)
        assert decode(blob)[1] == [v / 2 for v in ramp]
        assert decode(wb.build_wav([0.5, 0.0, -1.0, 0.0], kind="float", bits=32, channels=2))[1] == [0.25, -0.5]
        assert decode(wb.build_wav([0.5, -0.5, 0.75, 0.25], bits=8, channels=2))[1] == [0.0, 0.5]

    def raw_depths():
        for bits, raw, want in ((16, b"\xfe\xff\x01\x00\xff\x7f", [-2 / 32768, 1 / 32768, 32767 / 32768]),
                                (24, b"\xfe\xff\xff\x01\x00\x00\xff\xff\x7f", [-2 / 2 ** 23, 1 / 2 ** 23, (2 ** 23 - 1) / 2 ** 23]),
                                (32, b"\xfe\xff\xff\xff\x01\x00\x00\x00\xff\xff\xff\x7f", [-2 / 2 ** 31, 1 / 2 ** 31, (2 ** 31 - 1) / 2 ** 31])):
            blob = wb.build_wav([], bits=bits)[:-8] + b"data" + len(raw).to_bytes(4, "little") + raw
            assert decode(blob)[1] == want, bits

    def claims():
        assert code_of(wb.virtual_wav(100, rate=8000, claim_frames=LIMIT_FRAMES_8K + 1)) == "too_long"
        assert code_of(wb.virtual_wav(100, rate=8000, claim_frames=LIMIT_FRAMES_8K)) is None
        assert code_of(wb.virtual_wav(LIMIT_FRAMES_8K + 1, rate=8000, data_size=0xFFFFFFFF)) == "too_long"
        assert code_of(wb.virtual_wav(LIMIT_FRAMES_8K, rate=8000, data_size=0xFFFFFFFF)) is None

    def cut_off_file():
        blob = wb.build_wav(ramp, bits=16, drop_bytes=41)
        info, vals = decode(blob)
        assert info.frames == 235 and vals == ramp[:235]

    def floats_cleaned():
        nan = float("nan")
        assert decode(wb.build_wav([nan, 0.5, float("inf")], kind="float", bits=32))[1] == [0.0, 0.5, 0.0]

    for name, fn in (("odd_padding", odd_padding), ("eight_bit", eight_bit), ("twenty_four_bit", twenty_four_bit), ("extensible", extensible_pcm_and_float),
                     ("rate_limits", rate_limits), ("channel_limits", channel_limits), ("duration_limit", duration_limit), ("streamed_size", streamed_size),
                     ("rf64", rf64), ("averaging", averaging), ("cut_off_file", cut_off_file), ("raw_depths", raw_depths), ("claims", claims), ("floats_cleaned", floats_cleaned)):
        run(name, fn)
    return failed


# one deliberate fault per scratch copy: (text that occurs exactly once in the module, its faulty replacement, the check that must notice)
MUTANTS = (
    ("pos = body + csize + (csize & 1)", "pos = body + csize", "odd_padding"),
    ("offset, denom = 128 * c, 128.0 * c", "offset, denom = 0, 128.0 * c", "eight_bit"),
    ("padded[1::4] = raw[0::3]", "padded[0::4] = raw[0::3]", "raw_depths"),
    ("padded[3::4] = raw[2::3]", "padded[3::4] = raw[1::3]", "raw_depths"),
    ("if guid == SUBFORMAT_PCM:", "if guid == SUBFORMAT_FLOAT:", "extensible"),
    ("\nMIN_RATE_HZ = 8000\n", "\nMIN_RATE_HZ = 3\n", "rate_limits"),
    ("\nMAX_RATE_HZ = 192000\n", "\nMAX_RATE_HZ = 192001\n", "rate_limits"),
    ("MAX_CHANNELS = 8", "MAX_CHANNELS = 9", "channel_limits"),
    ("    if frames > limit_frames:", "    if frames >= limit_frames:", "duration_limit"),
    ("        if claimed // block_align > limit_frames:", "        if claimed // block_align > limit_frames + 1:", "claims"),
    ("    streamed = claimed == 0xFFFFFFFF or (claimed == 0 and riff_size <= data_offset - 8)", "    streamed = False", "streamed_size"),
    ("if magic in (b\"RF64\", b\"BW64\"):", "if magic in (b\"BW64\",):", "rf64"),
    ("return array(\"d\", [v / c for v in _sum_channels(a, c)])", "return array(\"d\", [v for v in _sum_channels(a, c)])", "averaging"),
    ("    if math.isfinite(sum(a)) and max(a) <= FLOAT_LIMIT and min(a) >= -FLOAT_LIMIT:", "    if True:", "floats_cleaned"),
    ("denom = float(1 << (bits - 1)) * c", "denom = float(1 << (bits - 1))", "averaging"),
    ("        used = min(claimed, available)", "        used = claimed", "cut_off_file"),
)


def load_copy(source_text: str, name: str):
    """Import a scratch copy of the module from a temporary folder (registered under `name` while it is used)."""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / f"{name}.py"
        path.write_text(source_text, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return module


class TestFormats(unittest.TestCase):
    def test_every_format_decodes_the_ramp_back_exactly_mono_and_stereo_plain_and_extensible(self):
        ramp = wb.ramp()
        for kind, bits in wb.FORMATS:
            for extensible in (False, True):
                for channels in (1, 2):
                    with self.subTest(kind=kind, bits=bits, extensible=extensible, channels=channels):
                        blob = wb.build_wav(wb.interleave(*([ramp] * channels)), kind=kind, bits=bits, rate=16000, channels=channels, extensible=extensible)
                        info, values = read_all(io.BytesIO(blob))
                        self.assertEqual((info.kind, info.bits, info.channels, info.rate_hz, info.extensible, info.frames), (kind, bits, channels, 16000, extensible, 256))
                        self.assertEqual(info.block_align, channels * bits // 8)
                        self.assertEqual(info.data_offset, len(blob) - 256 * channels * bits // 8)
                        self.assertEqual(info.data_bytes, 256 * channels * bits // 8)
                        self.assertEqual(info.duration_s, 256 / 16000)
                        self.assertEqual(info.file_size, len(blob))
                        self.assertEqual(info.notes, ())
                        self.assertEqual(values, ramp)

    def test_the_ends_of_the_scale(self):
        cases = {("pcm", 8): ([-1.0, 127 / 128], [-1.0, 127 / 128]), ("pcm", 16): ([-1.0, 32767 / 32768], [-1.0, 32767 / 32768]),
                 ("pcm", 24): ([-1.0, (2 ** 23 - 1) / 2 ** 23], [-1.0, (2 ** 23 - 1) / 2 ** 23]), ("pcm", 32): ([-1.0, (2 ** 31 - 1) / 2 ** 31], [-1.0, (2 ** 31 - 1) / 2 ** 31]),
                 ("float", 32): ([-1.0, 1.0], [-1.0, 1.0]), ("float", 64): ([-1.0, 1.0], [-1.0, 1.0])}
        for (kind, bits), (given, want) in cases.items():
            with self.subTest(kind=kind, bits=bits):
                self.assertEqual(read_all(io.BytesIO(wb.build_wav(given, kind=kind, bits=bits)))[1], want)

    def test_raw_bytes_of_every_pcm_depth_are_read_as_signed_little_endian_numbers(self):
        # hand-written bytes, not made by the builder: one frame of value -2, then 1, then 0x7F..FF
        cases = {16: (b"\xfe\xff\x01\x00\xff\x7f", [-2 / 32768, 1 / 32768, 32767 / 32768]), 24: (b"\xfe\xff\xff\x01\x00\x00\xff\xff\x7f", [-2 / 2 ** 23, 1 / 2 ** 23, (2 ** 23 - 1) / 2 ** 23]),
                 32: (b"\xfe\xff\xff\xff\x01\x00\x00\x00\xff\xff\xff\x7f", [-2 / 2 ** 31, 1 / 2 ** 31, (2 ** 31 - 1) / 2 ** 31])}
        for bits, (raw, want) in cases.items():
            with self.subTest(bits=bits):
                head = wb.build_wav([], bits=bits)[:-8]                         # the file without its (empty) data chunk header
                blob = head + b"data" + (len(raw)).to_bytes(4, "little") + raw
                self.assertEqual(read_all(io.BytesIO(blob))[1], want)
        blob = wb.build_wav([], bits=8)[:-8] + b"data" + (3).to_bytes(4, "little") + bytes([0, 128, 255])
        self.assertEqual(read_all(io.BytesIO(blob))[1], [-1.0, 0.0, 127 / 128])

    def test_several_channels_are_averaged_exactly_for_one_to_eight_channels(self):
        for kind, bits in wb.FORMATS:
            for channels in range(1, 9):
                with self.subTest(kind=kind, bits=bits, channels=channels):
                    base = wb.ramp()
                    per = [base[(17 * k) % 256:] + base[:(17 * k) % 256] for k in range(channels)]        # a different rotation of the ramp in every channel
                    blob = wb.build_wav(wb.interleave(*per), kind=kind, bits=bits, rate=8000, channels=channels)
                    info, values = read_all(io.BytesIO(blob))
                    self.assertEqual(info.channels, channels)
                    self.assertEqual(values, expected_mix(per, kind, bits))

    def test_a_silent_second_channel_halves_the_level_of_the_first(self):
        blob = wb.build_wav(wb.interleave([0.5, -0.25, 1.0], [0.0, 0.0, 0.0]), kind="float", bits=32, channels=2)
        self.assertEqual(read_all(io.BytesIO(blob))[1], [0.25, -0.125, 0.5])

    def test_a_valid_bits_value_below_the_container_is_read_by_the_container(self):
        blob = wb.build_wav(wb.ramp(), bits=32, extensible=True, valid_bits=24)
        self.assertEqual(read_all(io.BytesIO(blob))[1], wb.ramp())

    def test_the_block_size_changes_nothing_but_the_number_of_blocks(self):
        ramp = wb.ramp()
        blob = wb.build_wav(ramp, bits=24)
        for bf, count in ((1, 256), (7, 37), (100, 3), (255, 2), (256, 1), (1000, 1)):
            with self.subTest(block_frames=bf):
                h = io.BytesIO(blob)
                info = vw.read_header(h)
                blocks = list(vw.iter_blocks(h, info, bf))
                self.assertEqual(len(blocks), count)
                self.assertTrue(all(len(b) <= bf for b in blocks))
                self.assertEqual([v for b in blocks for v in b], ramp)

    def test_the_default_block_is_five_seconds_but_never_more_than_four_mebibytes(self):
        cases = [dict(rate=16000, channels=1, bits=16, frames=200000, blocks=[80000, 80000, 40000]),                       # 5 s = 80000 frames
                 dict(rate=24000, channels=8, bits=24, frames=250000, blocks=[120000, 120000, 10000]),                      # 5 s = 120000 frames; 4 MiB / 24 bytes = 174762, so 5 s is the smaller
                 dict(rate=192000, channels=8, bits=64, kind="float", frames=140000, blocks=[65536, 65536, 8928])]          # 64 bytes a frame: 4 MiB / 64 = 65536 frames, smaller than 5 s
        for c in cases:
            with self.subTest(rate=c["rate"], channels=c["channels"], bits=c["bits"]):
                h = wb.virtual_wav(c["frames"], rate=c["rate"], channels=c["channels"], bits=c["bits"], kind=c.get("kind", "pcm"))
                info = vw.read_header(h)
                self.assertEqual([len(b) for b in vw.iter_blocks(h, info)], c["blocks"])

    def test_a_handle_that_gives_back_a_few_bytes_per_read_and_files_on_disk_give_the_same_answer(self):
        ramp = wb.ramp()
        for kind, bits in (("pcm", 24), ("float", 32)):
            blob = wb.build_wav(wb.interleave(ramp, ramp[::-1]), kind=kind, bits=bits, channels=2, before_fmt=[(b"JUNK", b"abc")])
            want = read_all(io.BytesIO(blob))[1]
            for k in (1, 3, 1000):
                with self.subTest(kind=kind, trickle=k):
                    self.assertEqual(read_all(wb.TrickleHandle(blob, k))[1], want)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "canary_secret_name.wav"
                path.write_bytes(blob)
                for buffering in (-1, 0):
                    with self.subTest(kind=kind, buffering=buffering), open(path, "rb", buffering=buffering) as f:
                        self.assertEqual(read_all(f)[1], want)
                        self.assertFalse(f.closed, "the reader closed the handle")


class TestChunks(unittest.TestCase):
    def test_odd_sized_chunks_are_followed_by_one_padding_byte(self):
        ramp = wb.ramp()
        blob = wb.build_wav(ramp, bits=16, before_fmt=[(b"JUNK", b"abc")], between=[(b"LIST", b"INFOx"), (b"bext", b"1234567")], after_data=[(b"LIST", b"zz")])
        self.assertEqual(blob.count(b"abc\x00fmt "), 1)                              # the builder wrote the padding byte (an independent look at the bytes)
        info, values = read_all(io.BytesIO(blob))
        self.assertEqual(values, ramp)
        self.assertEqual(info.frames, 256)

    def test_a_data_chunk_of_odd_size_and_a_chunk_after_the_sound(self):
        samples = [k / 128 for k in range(-3, 4)]                                      # 7 samples of 8 bit = 7 bytes
        blob = wb.build_wav(samples, bits=8, pad_data=True, after_data=[(b"LIST", b"INFO")])
        info, values = read_all(io.BytesIO(blob))
        self.assertEqual((info.frames, values), (7, samples))

    def test_sixty_four_chunks_in_front_of_the_sound_are_read_and_sixty_five_are_refused(self):
        junk = lambda n: [(b"JUNK", b"x" * 4)] * n                               # noqa: E731
        ok = wb.build_wav(wb.ramp(), before_fmt=junk(62))                          # 62 + fmt + data = 64 chunks
        self.assertEqual(read_all(io.BytesIO(ok))[1], wb.ramp())
        e = refusal(self, wb.build_wav(wb.ramp(), before_fmt=junk(63)))            # 65
        self.assertEqual(e.code, "too_many_parts")
        self.assertIn("too many parts", str(e))

    def test_a_huge_chunk_in_front_of_the_sound_is_skipped_not_read(self):
        big = (b"LIST", b"x" * 1_000_001)
        h = wb.RecordingHandle(wb.build_wav(wb.ramp(), between=[big]))
        info = vw.read_header(h)
        self.assertEqual(info.frames, 256)
        self.assertLessEqual(sum(max(0, n) for _, n in h.reads), 64)                 # the header reads a few dozen bytes in all, not a megabyte

    def test_the_first_fmt_chunk_wins(self):
        other = wb.fmt_payload("pcm", 16, 44100, 2)
        info = vw.read_header(io.BytesIO(wb.build_wav(wb.ramp(), rate=16000, between=[(b"fmt ", other)])))
        self.assertEqual((info.rate_hz, info.channels), (16000, 1))

    def test_a_damaged_header_is_a_plain_refusal(self):
        good = wb.build_wav(wb.ramp(), bits=16)
        cases = {
            "data before fmt": b"RIFF" + (4 + 8 + 4 + 8 + 16).to_bytes(4, "little") + b"WAVE" + b"data" + (4).to_bytes(4, "little") + bytes(4) + wb.chunk(b"fmt ", wb.fmt_payload("pcm", 16, 16000, 1)),
            "nothing after WAVE": good[:12],
            "fmt shorter than 16 bytes": b"RIFF" + (4 + 8 + 12).to_bytes(4, "little") + b"WAVE" + b"fmt " + (12).to_bytes(4, "little") + bytes(12),
            "fmt claims more than the file holds": good[:12] + b"fmt " + (4000).to_bytes(4, "little") + good[20:40],
            "block align does not fit": wb.build_wav(wb.ramp(), bits=16, block_align=3),
            "extensible with a short fmt": wb.build_wav(wb.ramp(), bits=16, tag=0xFFFE),
            "extensible without its extra size": wb.build_wav(wb.ramp(), bits=16, extensible=True, cb_size=0),
            "extensible valid bits 0": wb.build_wav(wb.ramp(), bits=16, extensible=True, valid_bits=0),
            "extensible valid bits above the container": wb.build_wav(wb.ramp(), bits=16, extensible=True, valid_bits=17),
        }
        for name, blob in cases.items():
            with self.subTest(name):
                e = refusal(self, blob)
                self.assertEqual(e.code, "bad_header")
                self.assertIn("damaged or incomplete", str(e))
                self.assertTrue(is_plain(str(e)), str(e))

    def test_a_file_without_data_chunk_has_no_sound(self):
        blob = b"RIFF" + (4 + 8 + 16).to_bytes(4, "little") + b"WAVE" + wb.chunk(b"fmt ", wb.fmt_payload("pcm", 16, 16000, 1))
        e = refusal(self, blob)
        self.assertEqual(e.code, "empty")
        self.assertEqual(str(e), "This WAV file contains no sound.")

    def test_a_data_chunk_of_no_bytes_is_no_sound(self):
        e = refusal(self, wb.build_wav([], bits=16))
        self.assertEqual((e.code, str(e)), ("empty", "This WAV file contains no sound."))
        e = refusal(self, wb.build_wav([], bits=16, after_data=[(b"LIST", b"INFO")]))        # an empty data chunk with a chunk after it is empty, not streamed
        self.assertEqual(e.code, "empty")


class TestSizes(unittest.TestCase):
    def test_a_streaming_writers_size_of_zero_or_all_ones_means_the_rest_of_the_file(self):
        ramp = wb.ramp()
        for stated, riff in ((0, 36), (0, 0), (0xFFFFFFFF, 0xFFFFFFFF), (0xFFFFFFFF, 36)):
            with self.subTest(data_size=stated, riff_size=riff):
                info, values = read_all(io.BytesIO(wb.build_wav(ramp, bits=16, data_size=stated, riff_size=riff)))
                self.assertEqual(values, ramp)
                self.assertEqual(info.notes, ("The file does not state how long the sound is, so the whole rest of the file is used.",))

    def test_a_file_that_is_cut_off_uses_what_exists_and_says_so(self):
        ramp = wb.ramp()
        for drop, frames in ((40, 236), (41, 235), (1, 255), (511, 0)):
            with self.subTest(dropped=drop):
                blob = wb.build_wav(ramp, bits=16, drop_bytes=drop)
                if frames == 0:
                    # 511 of the 512 sound bytes are gone: one byte is left, which is not a whole frame
                    self.assertEqual(refusal(self, blob).code, "empty")
                    continue
                info, values = read_all(io.BytesIO(blob))
                self.assertEqual((info.frames, values), (frames, ramp[:frames]))
                self.assertEqual(info.notes, ("The file is shorter than its header says (it may have been cut off). Only the part that exists is used.",))

    def test_a_claim_that_is_longer_than_the_file_is_cut_to_the_file(self):
        blob = wb.build_wav(wb.ramp(), bits=16, data_size=4000)
        info, values = read_all(io.BytesIO(blob))
        self.assertEqual((info.frames, values, len(info.notes)), (256, wb.ramp(), 1))

    def test_the_end_of_the_file_arriving_early_while_decoding_is_a_plain_refusal(self):
        blob = wb.build_wav(wb.ramp(), bits=16)
        info = vw.read_header(io.BytesIO(blob))
        with self.assertRaises(vw.WavError) as cm:
            list(vw.iter_blocks(io.BytesIO(blob[:-100]), info, 100))
        self.assertEqual(cm.exception.code, "short_read")
        self.assertIn("ended earlier than its header said", str(cm.exception))

    def test_five_and_a_half_hours_are_the_limit_both_when_the_header_claims_them_and_when_the_file_holds_them(self):
        for rate, bits, frames in ((8000, 16, 19800 * 8000), (192000, 8, 19800 * 192000)):
            for one_more, ok in ((0, True), (1, False)):
                n = frames + one_more
                with self.subTest(rate=rate, frames=n, how="claimed and held"):
                    h = wb.virtual_wav(n, rate=rate, bits=bits)
                    self._check(h, ok, n, rate)
                with self.subTest(rate=rate, frames=n, how="claim only"):
                    self._check(wb.virtual_wav(100, rate=rate, bits=bits, claim_frames=n), ok, 100 if ok else None, rate, claim_only=ok)
        # a streaming writer states nothing: only what the file holds counts (4 GB is not reachable by a size field, 0xFFFFFFFF stands for "unknown")
        for one_more, ok in ((0, True), (1, False)):
            n = 19800 * 8000 + one_more
            with self.subTest(how="held only", frames=n):
                self._check(wb.virtual_wav(n, rate=8000, data_size=0xFFFFFFFF), ok, n, 8000)

    def _check(self, handle, ok, frames, rate, claim_only=False):
        if ok:
            info = vw.read_header(handle)
            if claim_only:
                self.assertEqual(info.frames, frames)                      # a claim of exactly 5.5 hours over a short file is cut to the file
            else:
                self.assertEqual((info.frames, info.duration_s), (frames, frames / rate))
        else:
            with self.assertRaises(vw.WavError) as cm:
                vw.read_header(handle)
            self.assertEqual(cm.exception.code, "too_long")
            self.assertEqual(str(cm.exception), "This recording is longer than 5.5 hours. GazeWake analyses up to 5.5 hours at a time: please cut the file into shorter parts.")

    def test_the_limit_is_decided_before_any_sound_is_read(self):
        h = wb.RecordingHandle(wb.build_wav([0.0] * 100, rate=8000, data_size=2 * (19800 * 8000 + 1)))
        with self.assertRaises(vw.WavError):
            vw.read_header(h)
        self.assertEqual(h.bytes_read_in(44, 10 ** 9), 0)
        self.assertEqual(vw.MAX_AUDIO_S, 19800.0)


class TestLimits(unittest.TestCase):
    def test_rates(self):
        for rate, ok in ((0, False), (3, False), (7999, False), (8000, True), (11025, True), (48000, True), (192000, True), (192001, False), (0xFFFFFFFF, False)):
            with self.subTest(rate=rate):
                blob = wb.build_wav([0.0] * 8, rate=rate)
                if ok:
                    self.assertEqual(vw.read_header(io.BytesIO(blob)).rate_hz, rate)
                else:
                    e = refusal(self, blob)
                    self.assertEqual(e.code, "rate")
                    self.assertIn(f"({rate} Hz)", str(e))
                    self.assertIn("8000 to 192000 Hz", str(e))

    def test_channels(self):
        for channels, ok in ((0, False), (1, True), (2, True), (7, True), (8, True), (9, False), (65535, False)):
            with self.subTest(channels=channels):
                blob = wb.build_wav([0.0] * (channels * 4 if channels < 100 else 0), channels=channels, block_align=(channels * 2) & 0xFFFF)
                if ok:
                    self.assertEqual(vw.read_header(io.BytesIO(blob)).channels, channels)
                else:
                    e = refusal(self, blob)
                    self.assertEqual(e.code, "channels")
                    self.assertIn(f"{channels} channels", str(e))
                    self.assertIn("1 to 8 channels", str(e))

    def test_bit_depths(self):
        refused = [("pcm", 12), ("pcm", 20), ("pcm", 48), ("pcm", 64), ("float", 16), ("float", 24), ("float", 8)]
        for kind, bits in refused:
            with self.subTest(kind=kind, bits=bits):
                e = refusal(self, wb.build_wav([], kind=kind, bits=bits))
                self.assertEqual(e.code, "bits")
                self.assertIn(f"{bits} bits per sample", str(e))
                self.assertIn("cannot read", str(e))
        e = refusal(self, wb.build_wav([], kind="pcm", bits=12))
        self.assertIn("8, 16, 24 and 32 bit PCM", str(e))
        e = refusal(self, wb.build_wav([], kind="float", bits=16))
        self.assertIn("32 and 64 bit floating-point", str(e))

    def test_coded_formats_and_other_sub_formats_are_refused_by_name(self):
        cases = [("A-law", wb.alaw_wav(), "alaw" if False else "unsupported_format", "A-law coding"), ("mu-law", wb.mulaw_wav(), "unsupported_format", "mu-law coding"),
                 ("ADPCM", wb.adpcm_wav(), "unsupported_format", "(format code 2)"), ("MP3 in a WAV", wb.mp3_in_wav(), "unsupported_format", "(format code 85)")]
        for name, blob, code, phrase in cases:
            with self.subTest(name):
                e = refusal(self, blob)
                self.assertIn(phrase, str(e))
                self.assertIn("cannot read", str(e))
                self.assertTrue(is_plain(str(e)))
        self.assertEqual(refusal(self, wb.alaw_wav()).code, "alaw")
        self.assertEqual(refusal(self, wb.mulaw_wav()).code, "mulaw")
        self.assertEqual(refusal(self, wb.adpcm_wav()).code, "unsupported_format")
        # inside WAVE_FORMAT_EXTENSIBLE: the sub-format decides
        a_law = (6).to_bytes(2, "little") + wb.KS_TAIL
        self.assertEqual(refusal(self, wb.build_wav([], extensible=True, guid=a_law)).code, "alaw")
        self.assertEqual(refusal(self, wb.build_wav([], extensible=True, guid=(7).to_bytes(2, "little") + wb.KS_TAIL)).code, "mulaw")
        e = refusal(self, wb.build_wav([], extensible=True, guid=(0x55).to_bytes(2, "little") + wb.KS_TAIL))
        self.assertEqual((e.code, "(format code 85)" in str(e)), ("unsupported_format", True))
        e = refusal(self, wb.build_wav([], extensible=True, guid=bytes(range(16))))                  # a sub-format of another family: no code is quoted
        self.assertEqual(e.code, "unsupported_format")
        self.assertNotIn("format code", str(e))

    def test_the_reader_has_its_own_copies_of_the_two_sub_format_codes_as_bytes(self):
        self.assertEqual(vw.SUBFORMAT_PCM, bytes.fromhex("01000000" "00001000" "800000aa00389b71"))
        self.assertEqual(vw.SUBFORMAT_FLOAT, bytes.fromhex("03000000" "00001000" "800000aa00389b71"))
        self.assertEqual((vw.SUBFORMAT_PCM, vw.SUBFORMAT_FLOAT), (wb.GUID_PCM, wb.GUID_FLOAT))


class TestRefusals(unittest.TestCase):
    CASES = [("RF64", wb.rf64_bytes(), "rf64", "RF64 file (a WAV file larger than 4 GB)"), ("BW64", wb.bw64_bytes(), "rf64", "RF64 file"),
             ("RIFX", wb.rifx_bytes(), "big_endian", "big-endian"),
             ("audio container renamed to .wav", wb.container_bytes(b"M4A "), "compressed_container", "compressed audio (or a video)"),
             ("video container renamed to .wav", wb.container_bytes(b"isom"), "compressed_container", "compressed audio (or a video)"),
             ("MP3 with an ID3 tag", wb.id3_bytes(), "compressed_container", "compressed audio"), ("MP3 frames without tag", b"\xff\xfb\x90\x00" + bytes(100), "compressed_container", "compressed audio"),
             ("Ogg", wb.ogg_bytes(), "compressed_container", "compressed audio"), ("FLAC", wb.flac_bytes(), "compressed_container", "compressed audio"),
             ("random bytes", wb.random_bytes(7), "not_wav", "not a WAV sound file"), ("no bytes", b"", "not_wav", "not a WAV sound file"), ("five bytes", b"RIFF\x00", "not_wav", "not a WAV sound file"),
             ("a RIFF file that is not a WAV file", b"RIFF" + bytes(4) + b"AVI " + bytes(64), "not_wav", "not a WAV sound file"),
             ("text", b"This is a text file, not a sound file." * 3, "not_wav", "not a WAV sound file")]

    def test_every_look_alike_is_refused_with_its_own_plain_sentence_before_any_sound_is_read(self):
        seen = []
        vw.decode_hook = seen.append
        try:
            for name, blob, code, phrase in self.CASES:
                with self.subTest(name):
                    h = wb.RecordingHandle(blob)
                    with self.assertRaises(vw.WavError) as cm:
                        read_all(h)
                    e = cm.exception
                    self.assertEqual(e.code, code)
                    self.assertIn(phrase, str(e))
                    self.assertEqual(str(e), e.message)
                    self.assertTrue(is_plain(str(e)), str(e))
                    self.assertTrue(str(e).endswith("."))
                    self.assertLessEqual(max(off for off, _ in h.reads), 12, "the refusal needed more than the first twelve bytes")
        finally:
            vw.decode_hook = None
        self.assertEqual(seen, [], "something was decoded for a file that is refused")

    def test_the_three_that_matter_most_say_what_to_do(self):
        self.assertIn("convert it to a WAV file", str(refusal(self, wb.container_bytes())))
        self.assertIn("save the recording as an ordinary WAV file", str(refusal(self, wb.rf64_bytes())))
        self.assertIn("Please save the recording as a plain WAV file", str(refusal(self, wb.random_bytes(1))))

    def test_a_handle_that_fails_gives_a_plain_sentence_with_none_of_its_error_text_anywhere(self):
        canary = "D:\\canary_folder\\canary_secret_name.wav"
        e = None
        for name, handle in (("fails at once", wb.FailingHandle(canary)), ("cannot seek", wb.UnseekableHandle(wb.build_wav(wb.ramp()))), ("closed", None)):
            with self.subTest(name):
                if handle is None:
                    handle = io.BytesIO(wb.build_wav(wb.ramp()))
                    handle.close()
                with self.assertRaises(vw.WavError) as cm:
                    vw.read_header(handle)
                e = cm.exception
                self.assertEqual((e.code, str(e)), ("unreadable", "The sound file could not be read."))
                self.assertIsNone(e.__cause__)
                self.assertIsNone(e.__context__)
                shown = "".join(traceback.format_exception(e))
                self.assertNotIn("canary", shown)
                self.assertNotIn("Access is denied", shown)
        # a handle that fails after the header was read: the sound is refused in the same way
        h = wb.build_wav(wb.ramp())

        class Dies(io.BytesIO):
            def read(self, n=-1):
                if self.tell() >= 44:
                    raise OSError(13, "denied", canary)
                return super().read(n)

        handle = Dies(h)
        info = vw.read_header(handle)
        with self.assertRaises(vw.WavError) as cm:
            list(vw.iter_blocks(handle, info))
        self.assertEqual(str(cm.exception), "The sound file could not be read.")
        self.assertNotIn("canary", "".join(traceback.format_exception(cm.exception)))

    def test_files_on_disk_never_put_their_name_or_folder_into_a_sentence(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, blob in (("canary_a.wav", wb.rf64_bytes()), ("canary_b.wav", wb.container_bytes()), ("canary_c.wav", wb.alaw_wav()), ("canary_d.wav", b"")):
                path = Path(folder) / name
                path.write_bytes(blob)
                with open(path, "rb") as f, self.assertRaises(vw.WavError) as cm:
                    vw.open_audio(f)
                shown = "".join(traceback.format_exception(cm.exception))
                self.assertNotIn("canary", shown)
                self.assertNotIn(folder, shown)
                self.assertNotIn(Path(folder).name, shown)


class TestSentencesWordForWord(unittest.TestCase):
    """What the refusals SAY, pinned as literal text: a sentence turned round ('is outside the range' -> 'is inside', 'cannot read' -> 'can read') is a failure of this class."""
    LITERAL_SENTENCES = {
        'unreadable': 'The sound file could not be read.',
        'not_wav': 'This is not a WAV sound file. Please save the recording as a plain WAV file and try again.',
        'compressed_container': 'This file holds compressed audio (or a video) and only has the name of a WAV file. GazeWake reads plain WAV files only: please convert it to a WAV file first.',
        'rf64': 'This is an RF64 file (a WAV file larger than 4 GB). GazeWake cannot read that format: please save the recording as an ordinary WAV file.',
        'big_endian': 'This WAV file is of the rare big-endian kind (RIFX), which GazeWake cannot read. Please save the recording as an ordinary WAV file.',
        'bad_header': 'The header of this WAV file is damaged or incomplete, so it cannot be read.',
        'too_many_parts': 'The header of this WAV file has too many parts in front of the sound, so it is not read.',
        'alaw': 'This WAV file uses A-law coding, which GazeWake cannot read. Please save the recording as an ordinary PCM WAV file.',
        'mulaw': 'This WAV file uses mu-law coding, which GazeWake cannot read. Please save the recording as an ordinary PCM WAV file.',
        'empty': 'This WAV file contains no sound.',
        'short_read': 'The sound file ended earlier than its header said (it may have been changed while it was being read).',
    }

    def test_the_fixed_sentences_are_these_ones(self):
        self.assertEqual(vw.SENTENCES, self.LITERAL_SENTENCES)

    def test_the_sentences_that_hold_a_number_are_these_ones(self):
        cases = [(wb.build_wav([0.0] * 8, rate=3), "The sampling rate of this file (3 Hz) is outside the range GazeWake reads (8000 to 192000 Hz)."),
                 (wb.build_wav([0.0] * 8, rate=192001), "The sampling rate of this file (192001 Hz) is outside the range GazeWake reads (8000 to 192000 Hz)."),
                 (wb.build_wav([0.0] * 36, channels=9, block_align=18), "This file has 9 channels. GazeWake reads files with 1 to 8 channels."),
                 (wb.build_wav([], kind="pcm", bits=12), "This file stores 12 bits per sample, which GazeWake cannot read. It reads 8, 16, 24 and 32 bit PCM files."),
                 (wb.build_wav([], kind="float", bits=16), "This file stores 16 bits per sample, which GazeWake cannot read. It reads 32 and 64 bit floating-point files."),
                 (wb.adpcm_wav(), "This WAV file uses a sound format that GazeWake cannot read (format code 2). It reads PCM files (8, 16, 24 and 32 bit) and floating-point files (32 and 64 bit)."),
                 (wb.build_wav([], extensible=True, guid=bytes(range(16))), "This WAV file uses a sound format that GazeWake cannot read. It reads PCM files (8, 16, 24 and 32 bit) and floating-point files (32 and 64 bit).")]
        for blob, want in cases:
            with self.subTest(want[:50]):
                self.assertEqual(str(refusal(self, blob)), want)
        self.assertEqual(vw.too_long_sentence(), "This recording is longer than 5.5 hours. GazeWake analyses up to 5.5 hours at a time: please cut the file into shorter parts.")
        self.assertEqual(vw.NOTE_STREAMED, "The file does not state how long the sound is, so the whole rest of the file is used.")
        self.assertEqual(vw.NOTE_CUT_OFF, "The file is shorter than its header says (it may have been cut off). Only the part that exists is used.")


class TestHandleUse(unittest.TestCase):
    def test_reading_the_header_asks_for_no_byte_of_the_sound(self):
        ramp = wb.ramp()
        blob = wb.build_wav(ramp, bits=24, before_fmt=[(b"bext", bytes(602))], between=[(b"LIST", b"INFO" * 10)], after_data=[(b"LIST", b"tail" * 10)])
        h = wb.RecordingHandle(blob)
        info = vw.read_header(h)
        self.assertEqual(info.frames, 256)
        self.assertEqual(h.bytes_read_in(info.data_offset, info.data_offset + info.data_bytes), 0)
        self.assertEqual(h.bytes_read_in(info.data_offset + info.data_bytes, len(blob)), 0)

    def test_nothing_is_decoded_until_blocks_are_asked_for_and_then_every_frame_is_counted_once(self):
        blob = wb.build_wav(wb.ramp(), bits=16)
        seen = []
        vw.decode_hook = seen.append
        try:
            h = io.BytesIO(blob)
            audio = vw.open_audio(h)
            self.assertEqual((audio.rate_hz, audio.channels, audio.frames, audio.duration_s), (16000, 1, 256, 256 / 16000))
            self.assertEqual(seen, [])
            blocks = audio.blocks(100)
            self.assertEqual(seen, [])                                       # a generator: still nothing
            self.assertEqual(len(next(blocks)), 100)
            self.assertEqual(seen, [100])
            list(blocks)
            self.assertEqual(seen, [100, 100, 56])
        finally:
            vw.decode_hook = None

    def test_the_reader_does_not_depend_on_where_the_handle_points_and_never_closes_it(self):
        blob = wb.build_wav(wb.ramp(), bits=16, before_fmt=[(b"JUNK", b"abc")])
        h = io.BytesIO(blob)
        h.seek(77)
        info = vw.read_header(h)
        self.assertEqual(info.frames, 256)
        out = []
        for i, block in enumerate(vw.iter_blocks(h, info, 100)):
            out.extend(block)
            h.seek((i * 31) % len(blob))                                     # somebody else uses the handle between two blocks (the fingerprint of the add-on does)
        self.assertEqual(out, wb.ramp())
        self.assertFalse(h.closed)
        vw.open_audio(h)
        self.assertFalse(h.closed)

    def test_the_guard_is_called_before_every_block_and_what_it_raises_stops_the_reading_unchanged(self):
        blob = wb.build_wav(wb.ramp(), bits=16)
        calls = []
        h = io.BytesIO(blob)
        info = vw.read_header(h)
        self.assertEqual(len(list(vw.iter_blocks(h, info, 100, guard=lambda: calls.append(1)))), 3)
        self.assertEqual(len(calls), 3)

        class Stop(Exception):
            pass

        def guard():
            calls.append(1)
            if len(calls) > 4:                                              # two blocks were allowed after the three above
                raise Stop()

        rec = wb.RecordingHandle(blob)
        info = vw.read_header(rec)
        before = len(rec.reads)
        out = []
        with self.assertRaises(Stop):
            for block in vw.iter_blocks(rec, info, 100, guard=guard):
                out.append(len(block))
        self.assertEqual(out, [100])                                         # the second block was refused before it was read
        self.assertEqual(len(rec.reads) - before, 1, "a block was read after the guard refused it")
        seen = []
        vw.decode_hook = seen.append
        try:
            with self.assertRaises(Stop):
                list(vw.iter_blocks(io.BytesIO(blob), info, 100, guard=lambda: (_ for _ in ()).throw(Stop())))
        finally:
            vw.decode_hook = None
        self.assertEqual(seen, [], "something was decoded although the guard refused")
        audio = vw.open_audio(io.BytesIO(blob), guard=lambda: calls.append("audio"))
        list(audio.blocks(128))
        self.assertEqual(calls[-2:], ["audio", "audio"])

    def test_every_refusal_carries_the_status_a_route_answers_with(self):
        self.assertEqual(refusal(self, wb.rf64_bytes()).status, 400)
        self.assertEqual(refusal(self, wb.virtual_wav(100, rate=8000, claim_frames=19800 * 8000 + 1)).status, 413)
        self.assertEqual(refusal(self, wb.FailingHandle("canary_name.wav")).status, 400)

    def test_blocks_can_be_asked_for_twice(self):
        audio = vw.open_audio(io.BytesIO(wb.build_wav(wb.ramp(), bits=16)))
        self.assertEqual([v for b in audio.blocks() for v in b], [v for b in audio.blocks() for v in b])


class TestOddSamples(unittest.TestCase):
    def test_a_float_that_is_not_a_number_or_is_infinite_becomes_zero_and_a_huge_one_is_cut(self):
        nan, inf = float("nan"), float("inf")
        blob = wb.build_wav([0.5, nan, inf, -inf, 1e30, -1e30, 0.25, 1.5, -2.0], kind="float", bits=32)
        self.assertEqual(read_all(io.BytesIO(blob))[1], [0.5, 0.0, 0.0, 0.0, 1e6, -1e6, 0.25, 1.5, -2.0])
        blob = wb.build_wav([1e300, nan, 0.125], kind="float", bits=64)
        self.assertEqual(read_all(io.BytesIO(blob))[1], [1e6, 0.0, 0.125])
        # cleaned before the channels are averaged: the NaN of one channel does not poison the frame
        blob = wb.build_wav([0.5, nan, 0.25, 0.75], kind="float", bits=32, channels=2)
        self.assertEqual(read_all(io.BytesIO(blob))[1], [0.25, 0.5])

    def test_a_float_file_within_range_is_not_touched(self):
        values = [0.1, -0.7, 0.999, 1.0, -1.0]
        got = read_all(io.BytesIO(wb.build_wav(values, kind="float", bits=64)))[1]
        self.assertEqual(got, values)

    def test_a_half_frame_at_the_end_of_a_block_is_dropped(self):
        info = vw.read_header(io.BytesIO(wb.build_wav(wb.ramp(), bits=16)))
        self.assertEqual(len(vw.decode_block(b"\x01\x00\x02\x00\x03", info)), 2)
        self.assertEqual(len(vw.decode_block(b"\x01", info)), 0)
        self.assertEqual(len(vw.decode_block(b"", info)), 0)


class TestTheSourceItself(unittest.TestCase):
    SRC = SOURCE.read_text(encoding="utf-8")

    def test_only_these_standard_modules_are_imported(self):
        imported = set()
        for node in ast.walk(ast.parse(self.SRC)):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        self.assertEqual(imported, {"__future__", "math", "struct", "sys", "array", "dataclasses", "operator"})

    def test_it_has_no_way_to_open_a_file_and_no_word_of_the_forbidden_list(self):
        names = {n.id for n in ast.walk(ast.parse(self.SRC)) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(ast.parse(self.SRC)) if isinstance(n, ast.Attribute)}
        for forbidden in ("open", "os", "pathlib", "Path", "io", "exec", "eval", "__import__", "importlib", "socket", "subprocess", "urllib", "tempfile", "shutil"):
            self.assertNotIn(forbidden, names)
        for word in ("session.video", ".mp4", "mp4", "zipmember", "socket", "http.client", "urllib", "subprocess", "open("):
            self.assertFalse(word in self.SRC, word)

    def test_no_text_form_of_a_format_guid_anywhere_and_the_staged_file_check_passes_all_five_files(self):
        self.assertIsNone(re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", self.SRC))
        for rel in OWN_FILES:
            path = ROOT / rel
            if not path.is_file():
                continue                                                    # the engine files may not be there yet while the reader is built
            self.assertEqual(check_staged.check_file(rel, path.read_bytes, path.stat().st_size), [], rel)

    def test_the_wording_lint_passes_every_text_of_the_module_and_does_catch_what_it_is_for(self):
        texts = [n.value for n in ast.walk(ast.parse(self.SRC)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        texts += list(vw.SENTENCES.values()) + [vw.NOTE_CUT_OFF, vw.NOTE_STREAMED, vw.too_long_sentence()]
        for t in texts:
            self.assertIsNone(BANNED.search(t), t)
        self.assertIsNone(BANNED.search(self.SRC), BANNED.search(self.SRC))
        for good in ("client", "loudspeaker", "reliable", "families", "confidential", "the loudspeaker is a client"):
            self.assertIsNone(BANNED.search(good), good)
        for bad in ("a transcript", "Speaker", "who is speaking? the speaker", "identity", "emotions", "stressed", "mood", "a lie", "truthful", "consent"):
            self.assertIsNotNone(BANNED.search(bad), bad)


class TestCentralChecksCanFail(unittest.TestCase):
    def test_the_real_module_passes_every_central_check(self):
        self.assertEqual(core_checks(vw), set())

    def test_every_faulty_copy_is_caught_by_the_check_meant_for_it(self):
        src = SOURCE.read_text(encoding="utf-8")
        for number, (target, faulty, expected) in enumerate(MUTANTS):
            with self.subTest(fault=target):
                self.assertEqual(src.count(target), 1, f"the text to break is not in the module exactly once: {target!r}")
                module = load_copy(src.replace(target, faulty), f"voice_wav_fault_{number}")
                try:
                    caught = core_checks(module)
                finally:
                    sys.modules.pop(f"voice_wav_fault_{number}", None)
                self.assertTrue(caught, f"a reader with this fault passed every central check: {faulty!r}")
                if expected:
                    self.assertIn(expected, caught)

    def test_a_copy_without_a_fault_passes_so_that_the_harness_itself_is_not_the_cause(self):
        module = load_copy(SOURCE.read_text(encoding="utf-8"), "voice_wav_copy")
        try:
            self.assertEqual(core_checks(module), set())
        finally:
            sys.modules.pop("voice_wav_copy", None)


class TestSharedNumbers(unittest.TestCase):
    def test_the_limits_agree_with_the_interface_module_when_it_is_there(self):
        from gazewake import voice                                     # a missing interface module must fail this test, not skip it: this is the check that the authors agree
        self.assertEqual(vw.MAX_AUDIO_S, 19800.0)
        self.assertEqual(voice.MAX_AUDIO_S, vw.MAX_AUDIO_S)
        for name, literal in (("MIN_RATE_HZ", 8000), ("MAX_RATE_HZ", 192000), ("MAX_CHANNELS", 8)):
            self.assertEqual(getattr(voice, name), literal, name)
            self.assertEqual(getattr(vw, name), literal, name)
        self.assertEqual(voice.MAX_RATE_CHANNELS, 192000)


if __name__ == "__main__":
    unittest.main()
