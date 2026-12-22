"""Replaces the real module in tests. Importing that one fails on Linux when no audio server is running."""
InputStream = query_devices = query_hostapis = None  # tests patch what they use


class PortAudioError(Exception):
    pass


class WasapiSettings:
    def __init__(self, exclusive=False, auto_convert=False):
        self.auto_convert = auto_convert


def check_input_settings(device=None, channels=None, dtype=None, extra_settings=None, samplerate=None):
    raise PortAudioError("Invalid sample rate")  # no device accepts anything unless a test patches this
