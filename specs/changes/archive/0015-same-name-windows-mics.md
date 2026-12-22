# 0015 Windows input devices with the same name

Status: implemented
Capabilities: audio-capture, ui-sessions

The user decided on 2026-12-22, as the open item of 0013, that Windows devices with exactly the same name each get an entry.

## Why

With two input devices that have exactly the same name, such as two identical USB headsets, the Windows source list shows only one of them. The user cannot choose the other.

- **Equal names count as one device.** `_one_entry_per_device` groups the `sounddevice` entries by name (`audio_detector_gui.py:938-946`) and keeps one entry of each group (`:947-948`). Two WASAPI entries with the same name fall into one group, and the second is dropped.
- **The saved identifier could not tell them apart.** It is the device name and the host API name (`audio_detector_gui.py:960`). With both devices listed, they would have the same identifier, and `findData` (`:1527`) would always select the first.

Linux already adds a number to equal descriptions (CAP-009, `audio_detector_gui.py:884-891`).

## Requirement deltas

### MODIFIED

#### CAP-008 Each Windows device once
WHERE the app runs on Windows, THE source list SHALL show each input device once, and SHALL add a number when two devices have the same name. Entries of different host APIs belong to the same device when their names are equal, or when the MME name has 31 characters, the length at which MME cuts names, and the other name starts with it. WASAPI entries with equal names are different devices. For each name, the list SHALL use all WASAPI entries where any exist, and otherwise only the first entry.
Example: two headsets named `Headset (USB Audio)`, each under MME and WASAPI, appear as `Headset (USB Audio)` and `Headset (USB Audio) (2)`, both with their WASAPI entry. Without WASAPI entries, only the first `Headset (USB Audio)` appears.
Known limits: a device whose WDM-KS name differs appears again under that name. If WASAPI has fewer entries with a name than another host API, only the WASAPI entries appear. Devices with the same name and no WASAPI entry appear as one.
Verify: test

#### UI-017 Saved source is selected exactly
WHEN the settings window opens, it SHALL select the saved audio source by an identifier that does not change when devices with other names are added or removed: the PulseAudio source name on Linux, the device and host API names on macOS, and on Windows the device and host API names plus, from the second device with the same names on, its position among them. IF the saved source is no longer present, THEN it SHALL select the first source.
Known limits: on Windows, the choice between devices with the same name is right only while all of them stay connected and Windows lists them in the same order. On macOS, the first of several devices with the same name and host API is selected.
Verify: test

## Decisions

Decided on 2026-12-22:

- **The saved choice tells devices with the same name apart by their position among them (UI-017).** The first device keeps today's identifier, `name [host API]`, so existing settings stay valid. The next ones get `name [host API] (2)`, and so on. This does not guarantee the right device after every restart:
  - Windows documents no order for the device list, so the two devices could swap places.
  - If the first device is unplugged, the second takes its place. A saved first device then silently selects the second one, and a saved second device counts as gone, so the first source in the list is selected.
  - The Windows endpoint ID was not chosen. `sounddevice` 0.5.6 does not expose it, so the app would have to read it from the PortAudio DLL through `ctypes` and COM.
- **WASAPI decides how many entries a name gets (CAP-008).** If MME or WDM-KS has two entries with a name and WASAPI has one, the list shows one. An extra entry of another host API could be a second listing of the same device.

Changed in the code review, before the merge:

- **Only WASAPI can give a name several entries (CAP-008).** The approved draft also kept every entry of the first host API when a name had no WASAPI entry. WDM-KS lists pins, not devices, so its equal names can be one device. Such a name keeps only its first entry, as before this change.
- **System audio entries are listed in device order.** Each one was inserted at the top of the list, which put `(2)` above the entry without a number and made it the default source. They still come before the microphones. System audio entries with different names, on Windows and macOS, are now also in device order instead of reversed.

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change. `SoundDevices` in `tests/fakes.py` already accepts equal names.
  - [x] CAP-008: two devices with the same name under four host APIs give two numbered WASAPI entries
  - [x] CAP-008: the same with a name that MME cuts to 31 characters
  - [x] CAP-008: two devices with the same name and no WASAPI entry give one entry, the first (passes before the change)
  - [x] CAP-008: two loopback devices with the same name are listed in device order, the one without a number first
  - [x] CAP-008: two devices with the same name and a third whose real name already ends in `(2)` give three different names
  - [x] CAP-008: two MME entries and one WASAPI entry with the same name give one entry (passes before the change)
  - [x] UI-017: on Windows, the second of two devices with the same name is saved, and is selected again after a device with another name is added in front of them
  - [x] UI-017: on Windows, an identifier without a number selects the first of the two, and a saved second device that is gone selects the first source (the first source has another name)
  - [x] UI-017: on macOS, the first of two devices with the same name is selected (passes before the change)
- [x] The existing CAP-008 and UI-017 tests pass unchanged, including `test_cap_008_macos_list_keeps_every_input`, which expects equal names without a number
- [x] Code change in `audio_detector_gui.py`:
  - [x] `_one_entry_per_device` (`:933-948`): return every WASAPI entry of a group, or the group's first entry if it has none. Keep the matching of names. Rename the function or correct its docstring, because a group can now hold several devices
  - [x] `_get_audio_sources_windows` (`:951-967`): on Windows only, number equal display names the way `_get_audio_sources_linux` does (`:884-891`), sharing that loop, and add the position to the identifier from the second equal one on. List the system audio entries in device order
  - [x] No change to `init_ui`, `launch_mode` or `get_device_config`: they already use the identifier and the `sounddevice` index of the selected entry
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, on Windows with two identical USB headsets. No device was queried while this proposal was written. The steps apply only if Windows gives both headsets exactly the same name. If it does not, both were already listed before this change: say in the pull request that the steps could not run.
  1. Open the settings. Both headsets are in the list, the second one with `(2)`. Every other device appears as before.
  2. Start a Test Mode session with each entry and speak into one headset at a time. Each entry hears a different headset.
  3. Choose the entry with `(2)`, start and stop a session, and restart the app. The same entry is selected, and a new session hears the same headset.
  4. Restart Windows and repeat the check of step 3. This checks that Windows keeps the order.
  5. Plug in another USB microphone with a different name and restart the app. The same headset is still selected and heard.
