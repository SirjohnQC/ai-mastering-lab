import numpy as np
import pyloudnorm as pyln
import soundfile as sf

from mastering_lab.learning_player import MAX_MATCH_ATTENUATION_DB, SILENCE_FLOOR, CarPlayer, loudest_start, prepare_car_pair
from mastering_lab.learning_simulate import DEFAULT_SETTINGS


def tone(seconds, rate, amp, freq=220.0, stereo=True):
    t = np.arange(int(seconds * rate)) / rate
    x = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.stack([x, x * 0.9], axis=1) if stereo else x[:, None]


def lufs(audio, rate):
    return pyln.Meter(rate).integrated_loudness(audio.astype(np.float64))


def test_reference_resampled_and_matched(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(120, 48000, 0.3), 48000)
    sf.write(str(ref), tone(200, 44100, 0.12, 330.0), 44100)
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path / 'cache')
    a, ra = sf.read(str(pair['song']))
    b, rb = sf.read(str(pair['reference']))
    assert ra == rb == 48000 and len(a) == len(b) == 60 * 48000
    assert abs(lufs(a, ra) - lufs(b, rb)) < 0.5


def test_short_song_uses_whole_song(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(40, 48000, 0.2), 48000)
    sf.write(str(ref), tone(100, 48000, 0.2, 300.0), 48000)
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path / 'cache')
    a, _ = sf.read(str(pair['song']))
    b, _ = sf.read(str(pair['reference']))
    assert len(a) == len(b) == 40 * 48000


def test_short_reference_trims_song_excerpt(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(90, 22050, 0.2), 22050)
    sf.write(str(ref), tone(30, 22050, 0.2, 300.0), 22050)
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path / 'cache')
    a, _ = sf.read(str(pair['song']))
    b, _ = sf.read(str(pair['reference']))
    assert len(a) == len(b) == 30 * 22050


def test_loudest_window_is_chosen():
    rate = 8000
    audio = np.concatenate([tone(30, rate, 0.05), tone(70, rate, 0.4)])
    start = loudest_start(audio, rate, 60.0)
    assert 30 * rate <= start <= 40 * rate  # the 60 s window sits inside the loud part


def test_cache_reused_and_settings_invalidate(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(20, 22050, 0.2), 22050)
    sf.write(str(ref), tone(20, 22050, 0.2, 300.0), 22050)
    cache = tmp_path / 'cache'
    first = prepare_car_pair(song, ref, DEFAULT_SETTINGS, cache)
    stamp = first['song'].stat().st_mtime_ns
    again = prepare_car_pair(song, ref, DEFAULT_SETTINGS, cache)
    assert again == first and again['song'].stat().st_mtime_ns == stamp
    tuned = {**DEFAULT_SETTINGS, 'car': {**DEFAULT_SETTINGS['car'], 'bass_shelf_db': 1.0}}
    other = prepare_car_pair(song, ref, tuned, cache)
    assert other['song'] != first['song']


def test_song_alone_when_no_reference(tmp_path):
    song = tmp_path / 'song.wav'
    sf.write(str(song), tone(20, 22050, 0.2), 22050)
    pair = prepare_car_pair(song, None, DEFAULT_SETTINGS, tmp_path / 'cache')
    assert set(pair) == {'song'} and pair['song'].exists()


class FakeAB:
    def __init__(self):
        self.tracks, self.selected, self.playing, self.closed = {}, None, False, False

    def load(self, paths, gains=None):
        self.tracks, self.selected = dict(paths), next(iter(paths))

    def choose(self, name):
        if name not in self.tracks:
            raise KeyError(name)
        self.selected = name

    def play(self):
        self.playing = True

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False

    def close(self):
        self.closed = True


def test_car_player_flips_without_restarting():
    ab = FakeAB()
    player = CarPlayer(ab)
    player.load({'song': 'a.wav', 'reference': 'b.wav'})
    player.play('song')
    assert player.playing and player.current == 'song'
    player.play('reference')
    assert ab.selected == 'reference' and ab.playing
    player.pause()
    assert not player.playing
    player.close()
    assert ab.closed


def test_silent_reference_does_not_mute_the_song(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(10, 22050, 0.3), 22050)
    sf.write(str(ref), tone(10, 22050, 2e-5, 300.0), 22050)  # near-silent
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path / 'cache')
    a, _ = sf.read(str(pair['song']))
    assert np.sqrt(np.mean(a ** 2)) > 0.05


def test_attenuation_is_capped_for_a_very_quiet_reference(tmp_path):
    song, ref = tmp_path / 'song.wav', tmp_path / 'ref.wav'
    sf.write(str(song), tone(10, 22050, 0.3), 22050)
    sf.write(str(ref), tone(10, 22050, 7e-4, 300.0), 22050)  # about -65 LUFS, above the silence floor
    alone = prepare_car_pair(song, None, DEFAULT_SETTINGS, tmp_path / 'c1')
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path / 'c2')
    a0, _ = sf.read(str(alone['song']))
    a, ra = sf.read(str(pair['song']))
    b, _ = sf.read(str(pair['reference']))
    assert SILENCE_FLOOR < lufs(b, ra) < -55  # reference really is quiet but not skipped
    assert lufs(a0, ra) - lufs(a, ra) <= MAX_MATCH_ATTENUATION_DB + 0.1


def test_car_pair_song_only_matched_to_target(tmp_path, monkeypatch):
    from mastering_lab import learning_player
    song = tmp_path / 'song.wav'
    sf.write(str(song), tone(20, 22050, 0.5), 22050)
    heard = []

    def spy(audio, rate, system, settings, noise=True):
        heard.append((audio.copy(), rate))
        return audio  # what goes in is what the car hears before its noise
    monkeypatch.setattr(learning_player, 'simulate', spy)
    pair = prepare_car_pair(song, None, DEFAULT_SETTINGS, tmp_path / 'cache', target_lufs=-20.0)
    assert set(pair) == {'song'}
    audio, rate = heard[0]
    assert abs(lufs(audio, rate) - -20.0) < 0.5


def test_car_pair_target_is_part_of_the_cache_key(tmp_path):
    song = tmp_path / 'song.wav'
    sf.write(str(song), tone(10, 22050, 0.3), 22050)
    cache = tmp_path / 'cache'
    plain = prepare_car_pair(song, None, DEFAULT_SETTINGS, cache)
    matched = prepare_car_pair(song, None, DEFAULT_SETTINGS, cache, target_lufs=-20.0)
    other = prepare_car_pair(song, None, DEFAULT_SETTINGS, cache, target_lufs=-14.0)
    assert len({plain['song'], matched['song'], other['song']}) == 3
