# 0013 Audio sources: distinct names and an exact saved choice

Status: implemented
Capabilities: ui-sessions, audio-capture

UI-017, CAP-008 and CAP-009 move here from proposal 0007 with their IDs. 0007 drops them.

## Why

With more than one microphone or output, the user cannot tell the entries of the Audio Source list apart, and the app may select a different source from the one the user saved. The session then listens to the wrong device.

- **Linux sources share a name.**
  - `_get_audio_sources_linux` names every ALSA monitor "System Audio (Monitor)" (`audio_detector_gui.py:815-816`) and every ALSA input "Microphone" (`:823`).
  - The other sources show their raw PulseAudio name (`:820`, `:823`).
  - The list comes from `pactl list sources short` (`:807`), which does not contain the descriptions.
- **Windows lists each device several times.**
  - `_get_audio_sources_windows` (`:864-877`) adds every input entry of `sd.query_devices()`. `sounddevice` has one entry per host API (MME, DirectSound, WASAPI and WDM-KS), so a microphone appears up to four times.
  - The entries do not say which host API they belong to.
- **The saved source is matched by part of its display name.**
  - `launch_mode` saves the text of the selected entry (`:1558`). `init_ui` selects the first entry that contains this text (`:1420-1424`).
  - With two ALSA microphones on Linux, both are saved as "Microphone", so the first one is always selected.
  - On Windows, the first host API entry with that name is always selected.
  - The value behind each entry is not saved. On Linux it is the PulseAudio source name, which is stable. Elsewhere it is the `sounddevice` index (`:868-874`), which can change when a device is added or removed.
- **The device with index 0 cannot be used.** `get_device_config` refuses any falsy value (`:1499-1502`). On Windows and macOS, choosing the device with `sounddevice` index 0 therefore shows "Please select an audio source!".

## Requirement deltas

### ADDED

#### UI-017 Saved source is selected exactly
WHEN the settings window opens, it SHALL select the saved audio source by an identifier that does not change when other devices are added or removed: the PulseAudio source name on Linux, and the device and host API names elsewhere. IF the saved source is no longer present, THEN it SHALL select the first source.
Verify: test

#### CAP-008 Each Windows device once
WHERE the app runs on Windows, THE source list SHALL show each input device once. It SHALL use the device's WASAPI entry where one exists, and the first entry otherwise. Two entries are the same device when their names are equal, or when the MME name has 31 characters, the length at which MME cuts names, and the other name starts with it.
Known limit: a device whose WDM-KS name differs appears again under that name.
Verify: test

#### CAP-009 Distinct Linux source names
WHERE the app runs on Linux, THE source list SHALL name each source by its PulseAudio description, and SHALL add a number when two sources have the same description.
Verify: test

#### CAP-014 Every listed source can be used
WHEN a session starts, THE app SHALL accept any source in the source list, including the device with `sounddevice` index 0. IF no source is available, THEN THE app SHALL ask the user to select one and SHALL NOT start the session.
Verify: test

## Decisions

Decided on 2026-12-22:

- **Settings saved by older versions are not migrated (UI-017).** They hold a display name, not an identifier. The first source is selected once, and the next session start saves the identifier.
- **Capture through WASAPI is checked on Windows before the merge (CAP-008).**
  - WASAPI may refuse 16 kHz. The app then records at the device's default rate (CAP-011, `audio_detector_gui.py:1518-1526`), and at 44.1 kHz speech detection falls back to the RMS threshold (CAP-001). WASAPI may also refuse one channel on a stereo device, and then the session cannot start.
  - If a device refuses either one, the fix is to open WASAPI devices with `sd.WasapiSettings(auto_convert=True)`, after checking that the installed `sounddevice` supports it.

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change:
  - [x] UI-017: two sources, the second one saved, and the same sources in another order with other `sounddevice` indexes; a saved source that is gone
  - [x] CAP-008: one microphone under four host APIs, a device without a WASAPI entry, an MME name cut to 31 characters, and a shorter MME name that another device's name starts with, which stays a separate device
  - [x] CAP-009: two ALSA inputs with different descriptions, and two with the same description
  - [x] CAP-014: the device with index 0 is accepted, and an empty source list is still refused
- [x] Test support: `query_hostapis` in `tests/stubs/sounddevice.py`, and the `get_audio_sources` replacements in `tests/conftest.py:68` and `tests/test_audio_pipeline.py:192` if its return value changes
- [x] Code change in `audio_detector_gui.py`:
  - [x] `_get_audio_sources_linux`: read names and descriptions from `pactl list sources`, with `LC_ALL=C` as in `_get_default_source` (`:854-856`), because pactl translates its labels. Keep monitors first and keep the current choice of which sources to list
  - [x] `_get_audio_sources_windows`: one entry per device on Windows. macOS uses this function too (`:792-797`), and its list stays as it is
  - [x] `launch_mode` and `init_ui`: save the identifier in `source_name` and select by equality. Sessions still get the current `sounddevice` index
  - [x] `get_device_config`: refuse only `None`, not index 0
- [ ] Before the merge: run the Windows manual steps (1, 2, 5 and 7). If a WASAPI device refuses 16 kHz or one channel, check that the installed `sounddevice` supports `sd.WasapiSettings(auto_convert=True)`, use it both in the rate check (`:1519`) and in the capture stream (`:618-624`), and run the steps again
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, on real devices. No device was queried while this proposal was written. The Windows steps (1, 2, 5 and 7) run before the merge.
  1. On Windows, open the settings. The source list shows each microphone once, and Stereo Mix once if it is enabled. A second entry under a different WDM-KS name is the known limit of CAP-008.
  2. On Windows, start a Test Mode session with each listed microphone and speak. The transcript appears, the log shows no stream error, and it names WebRTC VAD as the speech detection if `webrtcvad` is installed. A stream error can mean that WASAPI refused one channel. The RMS threshold because of the sample rate means that it refused 16 kHz. In both cases, apply the `auto_convert` fix from Tasks and repeat this step. A device that defaults to 48 kHz hides a refusal of 16 kHz, because WebRTC VAD supports 48 kHz too, so also check with `sd.check_input_settings(device=<index>, channels=1, samplerate=16000)`, which raises an error if the device refuses.
  3. On Linux with two microphones and two outputs, open the settings. Each source shows its own description, the one `pactl list sources` prints.
  4. On Linux with two microphones, choose the second one, start and stop a session, and restart the app. The second microphone is selected, and a new session hears it.
  5. Repeat step 4 on Windows, and plug in another USB microphone before the restart. The chosen microphone is still selected.
  6. Unplug the chosen microphone and restart the app. The first source is selected.
  7. On Windows or macOS, if the device with `sounddevice` index 0 is in the source list, start a session with it. No "Please select an audio source!" message appears.
